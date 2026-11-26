"""Application rules (Day 15)."""
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied

from apps.core.exceptions import BadRequestError
from apps.jobs.selectors import public_jobs

from .models import Application


def apply_to_job(user, job_id):
    """A candidate applies once to a job that is publicly visible.

    Jobs that are closed, deactivated, or posted by a blocked employer
    answer 404, the same as a job that does not exist.
    """
    job = get_object_or_404(public_jobs(), pk=job_id)
    candidate = user.candidate_profile
    if candidate.is_deleted:
        raise PermissionDenied("Your candidate profile is deactivated.")
    application, created = Application.objects.get_or_create(job=job, candidate=candidate)
    if not created:
        raise BadRequestError("You have already applied to this job.")
    return application
