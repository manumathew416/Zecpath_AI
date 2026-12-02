"""Job rules for employers (Day 16).

Views stay thin: they read the request and call these functions.
"""
import logging

from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.core.exceptions import BadRequestError

from .models import Job

logger = logging.getLogger("security")


def ensure_employer_active(profile):
    """A deactivated (soft-deleted) employer profile cannot manage jobs."""
    if profile.is_deleted:
        raise PermissionDenied("Your employer profile is deactivated.")


def create_job(user, serializer):
    """Save a validated job for this employer. The owner is always the logged-in user."""
    profile = user.employer_profile
    ensure_employer_active(profile)
    job = serializer.save(employer=profile)
    logger.info("job created: id=%s by=%s", job.pk, user.email)
    return job


def update_job(user, serializer):
    """Save an edit. `user` must already be confirmed as the owner by the view's queryset."""
    ensure_employer_active(user.employer_profile)
    job = serializer.save()
    logger.info("job edited: id=%s by=%s", job.pk, user.email)
    return job


def set_job_status(user, job, status):
    """Activate (open) or deactivate (closed) a job. Doing it twice is harmless.

    Deactivating hides the job from candidates but keeps it and its applications.
    """
    ensure_employer_active(user.employer_profile)
    if job.employer_id != user.employer_profile.pk:         # second line of defence
        raise PermissionDenied("You can only manage your own jobs.")
    if job.status != status:
        job.status = status
        job.closed_at = timezone.now() if status == Job.Status.CLOSED else None
        job.save(update_fields=["status", "closed_at", "updated_at"])
        logger.info("job %s: id=%s by=%s",
                    "activated" if status == Job.Status.OPEN else "deactivated",
                    job.pk, user.email)
    return job


def set_job_featured(admin, job, featured, days=30):
    """Admin promotes a job for `days` days, or stops promoting it.

    Only an open job can be featured: a closed job is hidden from candidates, so
    promoting it would charge for nothing. Stopping is always allowed.
    """
    if featured:
        if job.status != Job.Status.OPEN:
            raise BadRequestError("Only an open job can be featured.")
        job.featured_until = timezone.now() + timedelta(days=days)
    else:
        job.featured_until = None
    job.save(update_fields=["featured_until", "updated_at"])
    logger.info("job %s: id=%s by admin=%s", "featured" if featured else "unfeatured", job.pk, admin.email)
    return job
