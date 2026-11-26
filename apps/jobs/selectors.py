"""Which jobs a user is allowed to see (Day 15).

One place decides this, so the list, the feed, the detail page and "apply"
can never disagree. (Before, the list hid closed jobs but the detail page
showed them, and jobs of a blocked employer stayed public.)
"""
from django.db.models import Q

from apps.accounts.models import Role

from .models import Job


def public_jobs():
    """Open jobs of an active, non-deactivated employer. This is what candidates see."""
    return (Job.objects
            .filter(status=Job.Status.OPEN,
                    employer__is_deleted=False,
                    employer__user__is_active=True)
            .select_related("employer"))


def jobs_visible_to(user):
    """Jobs this user may open by id.

    admin     every job
    employer  public jobs + all of their own jobs (open or closed)
    others    public jobs only
    """
    base = Job.objects.select_related("employer")
    if user.role == Role.ADMIN:
        return base
    visible = Q(status=Job.Status.OPEN, employer__is_deleted=False,
                employer__user__is_active=True)
    if user.role == Role.EMPLOYER:
        visible |= Q(employer__user=user, employer__is_deleted=False)
    return base.filter(visible)
