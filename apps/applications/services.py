"""Application rules (Day 15, extended on Day 18).

Views call these functions, so every rule is written once:
apply, change status, withdraw.
"""
import hashlib

from datetime import timedelta

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.core.exceptions import BadRequestError, ConflictError
from apps.jobs.selectors import public_jobs

from . import workflow as wf
from .models import Application, ApplicationEvent


def _snapshot_resume(application, candidate):
    """Copy the candidate's current resume file into the application."""
    try:
        with candidate.resume.open("rb") as handle:
            data = handle.read()
    except FileNotFoundError:
        raise BadRequestError("Your resume file is missing. Please upload it again.")
    ext = candidate.resume.name.rsplit(".", 1)[-1].lower()
    application.resume_snapshot.save(f"resume.{ext}", ContentFile(data), save=False)
    application.resume_original_name = candidate.resume_original_name
    application.resume_size = len(data)
    application.resume_hash = candidate.resume_hash or hashlib.sha256(data).hexdigest()


def _profile_snapshot(candidate):
    return {
        "email": candidate.user.email,
        "location": candidate.location,
        "skills": candidate.skills,
        "experience_years": candidate.experience_years,
        "education": candidate.education,
        "expected_salary": str(candidate.expected_salary) if candidate.expected_salary is not None else None,
    }


def record_event(application, to_status, user=None, from_status="", note="",
                 action="", ip=None, metadata=None):
    """One row of the audit log (the application history)."""
    return ApplicationEvent.objects.create(
        application=application, from_status=from_status, to_status=to_status,
        changed_by=user, note=note[:500], action=action or wf.ACTION_FOR_STAGE[to_status],
        ip_address=ip, metadata=metadata or {})


def apply_to_job(user, job_id, cover_note="", ip=None):
    """A candidate applies once to a job that is publicly visible.

    1. Job status check  - closed, deactivated or blocked-employer jobs answer 404,
                           the same as a job that does not exist.
    2. Resume binding    - a resume must be uploaded; a private copy is stored with
                           the application.
    3. Duplicate check   - one application per candidate and job (also enforced by
                           a database constraint, so two clicks at the same time
                           still create only one).
    """
    job = get_object_or_404(public_jobs(), pk=job_id)
    candidate = user.candidate_profile
    if candidate.is_deleted:
        raise PermissionDenied("Your candidate profile is deactivated.")
    if Application.objects.filter(job=job, candidate=candidate).exists():
        raise BadRequestError("You have already applied to this job.")
    if not candidate.resume:
        raise BadRequestError("Upload a resume before applying.", code="resume_required")

    application = Application(job=job, candidate=candidate, cover_note=cover_note.strip())
    try:
        with transaction.atomic():
            _snapshot_resume(application, candidate)
            application.profile_snapshot = _profile_snapshot(candidate)
            application.save()
            record_event(application, Application.Status.APPLIED, user, note="Application submitted",
                         action=wf.ACTION_APPLY, ip=ip)
    except IntegrityError:
        # lost a race with an identical request: the file copy is removed again
        if application.resume_snapshot:
            application.resume_snapshot.storage.delete(application.resume_snapshot.name)
        raise BadRequestError("You have already applied to this job.")
    return application


STAGE_TIME_FIELD = {
    wf.SHORTLISTED: "shortlisted_at",
    wf.INTERVIEW_SCHEDULED: "interview_scheduled_at",
    wf.REJECTED: "rejected_at",
    wf.SELECTED: "selected_at",
    wf.WITHDRAWN: "withdrawn_at",
}


def _role(user):
    return "candidate" if user.role == "candidate" else "employer"


def _check_interview_time(interview_at):
    now = timezone.now()
    if interview_at < now + timedelta(minutes=wf.INTERVIEW_MIN_LEAD_MINUTES):
        raise BadRequestError("The interview time must be in the future.", code="interview_in_past")
    if interview_at > now + timedelta(days=wf.INTERVIEW_MAX_DAYS_AHEAD):
        raise BadRequestError(
            f"The interview cannot be more than {wf.INTERVIEW_MAX_DAYS_AHEAD} days ahead.",
            code="interview_too_far")


def _lock(application, expected_status=None):
    """Re-read the row under a lock: two employers clicking at the same moment
    are handled one after the other, and the second one sees the new stage."""
    application = (Application.objects.select_for_update()
                   .select_related("job", "candidate").get(pk=application.pk))
    if expected_status and application.status != expected_status:
        raise ConflictError(
            f"The application is now '{application.status}', not '{expected_status}'. "
            "Refresh and try again.", code="stale_status")
    if wf.is_locked(application.status):
        raise ConflictError(
            f"This application is '{application.status}'. It is locked and cannot be changed.",
            code="stage_locked")
    return application


def change_status(application, to_status, user, *, ip=None, note="", reason="",
                  interview_at=None, interview_mode="", interview_details="",
                  expected_status=None, extra_metadata=None):
    """The single door for every status change (shortlist, reject, interview,
    select, withdraw and the generic 'move to' endpoint).

    Checks in this order:  stale view -> locked stage -> same status -> role ->
    transition -> required details -> save + timestamps + audit row.
    """
    with transaction.atomic():
        application = _lock(application, expected_status)
        old = application.status
        role = _role(user)
        if to_status == old:
            raise BadRequestError(f"The application is already '{old}'.")
        if to_status not in wf.TRANSITIONS[old]:
            allowed = ", ".join(wf.allowed_next(old, role)) or "none"
            raise ConflictError(
                f"Cannot move an application from '{old}' to '{to_status}'. Allowed: {allowed}.",
                code="invalid_transition")
        if to_status not in (wf.CANDIDATE_STAGES if role == "candidate" else wf.EMPLOYER_STAGES):
            raise BadRequestError(f"You cannot set the status '{to_status}'.", code="status_not_allowed")

        now = timezone.now()
        metadata = {}
        fields = ["status", "status_updated_at", STAGE_TIME_FIELD[to_status]]

        if to_status == wf.REJECTED:
            reason = (reason or "").strip()
            if len(reason) < 3:
                raise BadRequestError("A reason is required to reject an application.", code="reason_required")
            application.rejection_reason = reason
            fields.append("rejection_reason")
            metadata["reason"] = reason
        if to_status == wf.INTERVIEW_SCHEDULED:
            _set_interview(application, interview_at, interview_mode, interview_details, fields, metadata)

        metadata.update(extra_metadata or {})          # e.g. {"bulk": true} from the dashboard
        application.status = to_status
        application.status_updated_at = now
        setattr(application, STAGE_TIME_FIELD[to_status], now)
        application.save(update_fields=fields)
        record_event(application, to_status, user, from_status=old, note=note,
                     action=wf.ACTION_FOR_STAGE[to_status], ip=ip, metadata=metadata)
    return application


def _set_interview(application, interview_at, mode, details, fields, metadata):
    if interview_at is None:
        raise BadRequestError("interview_at is required to schedule an interview.", code="interview_at_required")
    _check_interview_time(interview_at)
    application.interview_at = interview_at
    application.interview_mode = mode or Application.InterviewMode.ONLINE
    application.interview_details = (details or "").strip()
    fields += ["interview_at", "interview_mode", "interview_details"]
    metadata.update(interview_at=interview_at.isoformat(), mode=application.interview_mode,
                    details=application.interview_details)


def reschedule_interview(application, user, *, ip=None, note="", interview_at=None,
                         interview_mode="", interview_details="", expected_status=None):
    """Change the time of an interview that is already booked. The stage stays
    'interview_scheduled', but the change is logged like every other action."""
    with transaction.atomic():
        application = _lock(application, expected_status)
        if application.status != wf.INTERVIEW_SCHEDULED:
            raise ConflictError("Only an application with a scheduled interview can be rescheduled.",
                                code="invalid_transition")
        previous = application.interview_at
        fields, metadata = ["status_updated_at"], {}
        _set_interview(application, interview_at, interview_mode, interview_details, fields, metadata)
        metadata["previous_interview_at"] = previous.isoformat() if previous else None
        application.status_updated_at = timezone.now()
        application.save(update_fields=fields)
        record_event(application, wf.INTERVIEW_SCHEDULED, user, from_status=wf.INTERVIEW_SCHEDULED,
                     note=note, action=wf.ACTION_RESCHEDULE, ip=ip, metadata=metadata)
    return application


def withdraw(application, user, note="", ip=None):
    return change_status(application, wf.WITHDRAWN, user, ip=ip,
                         note=note or "Withdrawn by candidate")
