"""Application rules (Day 15, extended on Day 18).

Views call these functions, so every rule is written once:
apply, change status, withdraw.
"""
import hashlib

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.core.exceptions import BadRequestError, ConflictError
from apps.jobs.selectors import public_jobs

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


def record_event(application, to_status, user=None, from_status="", note=""):
    return ApplicationEvent.objects.create(
        application=application, from_status=from_status, to_status=to_status,
        changed_by=user, note=note[:500])


def apply_to_job(user, job_id, cover_note=""):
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
            record_event(application, Application.Status.APPLIED, user, note="Application submitted")
    except IntegrityError:
        # lost a race with an identical request: the file copy is removed again
        if application.resume_snapshot:
            application.resume_snapshot.storage.delete(application.resume_snapshot.name)
        raise BadRequestError("You have already applied to this job.")
    return application


def change_status(application, new_status, user, note=""):
    """Move an application along the pipeline and write the history row."""
    with transaction.atomic():
        application = Application.objects.select_for_update().get(pk=application.pk)
        old = application.status
        if new_status == old:
            raise BadRequestError(f"The application is already '{old}'.")
        if new_status not in Application.TRANSITIONS[old]:
            allowed = ", ".join(Application.TRANSITIONS[old]) or "none (final state)"
            raise ConflictError(
                f"Cannot move an application from '{old}' to '{new_status}'. Allowed: {allowed}.")
        application.status = new_status
        application.status_updated_at = timezone.now()
        application.save(update_fields=["status", "status_updated_at"])
        record_event(application, new_status, user, from_status=old, note=note)
    return application


def withdraw(application, user, note=""):
    return change_status(application, Application.Status.WITHDRAWN, user, note or "Withdrawn by candidate")
