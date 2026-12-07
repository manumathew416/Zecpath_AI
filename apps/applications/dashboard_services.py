"""Day 20 - actions behind the dashboard: bulk status change and closing hiring.

Both reuse services.change_status, so every rule from Day 19 (transition table,
locked stages, required reason, audit row with action and IP) still applies to
each single application.
"""
from django.db import transaction
from rest_framework.exceptions import APIException

from apps.jobs import services as job_services
from apps.jobs.models import Job

from . import dashboard
from . import services
from . import workflow as wf
from .models import Application

BULK_ACTIONS = {"shortlist": wf.SHORTLISTED, "reject": wf.REJECTED, "select": wf.SELECTED}


def _error(exc):
    code = getattr(exc, "default_code", "error")
    detail = getattr(exc, "detail", None)
    if hasattr(detail, "code"):
        code = detail.code
    message = str(detail) if not isinstance(detail, (list, dict)) else "Request failed."
    return {"error_code": str(code), "message": message}


def bulk_change_status(user, ids, action, reason="", note="", ip=None):
    """Apply one action to many applications. Each one is its own small transaction,
    so a locked or foreign application never blocks the others.

    An id that is not the employer's own is reported as 'not_found', exactly like an id
    that does not exist: nothing about other employers' data leaks.
    """
    job_services.ensure_employer_active(user.employer_profile)
    owned = {a.pk: a for a in dashboard.employer_applications(user.employer_profile).filter(pk__in=ids)}
    results, done = [], 0
    for pk in ids:
        application = owned.get(pk)
        if application is None:
            results.append({"id": pk, "ok": False, "error_code": "not_found",
                            "message": "Application not found."})
            continue
        try:
            with transaction.atomic():
                updated = services.change_status(
                    application, BULK_ACTIONS[action], user, ip=ip, note=note, reason=reason,
                    extra_metadata={"bulk": True})
            results.append({"id": pk, "ok": True, "status": updated.status})
            done += 1
        except APIException as exc:
            results.append({"id": pk, "ok": False, **_error(exc)})
    return {"requested": len(ids), "succeeded": done, "failed": len(ids) - done, "results": results}


def close_hiring(user, job, reject_pending=False, reason="Hiring closed", note="", ip=None):
    """Close a job. With reject_pending, applications still in applied / shortlisted /
    interview_scheduled are rejected too (with the reason) so no candidate waits for ever.
    Selected applications are never touched.
    """
    job_services.set_job_status(user, job, Job.Status.CLOSED)
    rejected = skipped = 0
    if reject_pending:
        pending = (dashboard.employer_applications(user.employer_profile)
                   .filter(job=job, status__in=dashboard.OPEN_STAGES))
        for application in pending:
            try:
                with transaction.atomic():
                    services.change_status(application, wf.REJECTED, user, ip=ip, note=note,
                                           reason=reason, extra_metadata={"close_hiring": True})
                rejected += 1
            except APIException:
                skipped += 1
    return {"rejected": rejected, "skipped": skipped}
