"""Which jobs a user is allowed to see (Day 15).

One place decides this, so the list, the feed, the detail page and "apply"
can never disagree. (Before, the list hid closed jobs but the detail page
showed them, and jobs of a blocked employer stayed public.)
"""
from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts.models import Employer, Role

from .models import Job, JobSkill


def hidden_employers():
    """Employers whose jobs must not be public: deactivated profile or blocked account.

    There are only a few of them. Asking "is this job's employer NOT in this short
    list?" is much cheaper than joining two tables for every job (Day 17: the
    count of public jobs went from 25 ms to 4 ms on 50,000 jobs).
    """
    return Employer.objects.filter(Q(is_deleted=True) | Q(user__is_active=False)).values("pk")


def public_jobs():
    """Open jobs of an active, non-deactivated employer. This is what candidates see."""
    return (Job.objects
            .filter(status=Job.Status.OPEN)
            .exclude(employer__in=hidden_employers())
            .select_related("employer"))


def featured_jobs():
    """Public jobs an admin has promoted and whose featured time has not run out.

    The featured jobs are looked up through the small partial index first
    (job_featured_idx) and the public rules are applied to that short list:
    7 ms instead of 18 ms on 50,000 jobs.
    """
    return public_jobs().filter(pk__in=featured_ids())


def featured_ids():
    return Job.objects.filter(featured_until__gt=timezone.now()).values("pk")


def latest_jobs(days):
    """Public jobs posted in the last `days` days (newest first is the view's ordering)."""
    return public_jobs().filter(posted_at__gte=timezone.now() - timedelta(days=days))


def popular_skills(prefix="", limit=10):
    """Skills of public jobs with how many jobs need each, most wanted first.

    Used for the skill search box: typing "py" suggests python, pyspark, ...
    """
    rows = JobSkill.objects.filter(job__in=public_jobs().values("pk"))
    if prefix:
        rows = rows.filter(name__startswith=prefix)
    return (rows.values("name").annotate(jobs=Count("job"))
            .order_by("-jobs", "name")[:limit])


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


def employer_jobs(user):
    """All jobs of this employer (open and closed), with the number of applications.

    Another employer's job is simply not in this queryset, so asking for it
    answers 404, the same as a job that does not exist.
    """
    return (Job.objects
            .filter(employer__user=user)
            .select_related("employer")
            .annotate(applications_count=Count("applications")))
