"""Day 20 - employer dashboard: queries and numbers.

Everything here starts from ONE employer profile. There is no function that
takes a job or application id on its own, so a view cannot forget the
ownership check.

Counting rules (the same everywhere in the dashboard):
  * candidates who deactivated their profile are not counted (same as the applicants list);
  * "shortlisted" in the ratio means "was shortlisted at some point": the application
    has a shortlisted_at time or is now shortlisted, in an interview or selected;
  * a ratio is shown as a fraction and as a percent with one decimal, and is 0 when
    there is nothing to divide by.
"""
from datetime import datetime, time, timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Max, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.jobs.models import Job

from . import workflow as wf
from .models import Application

STAGES = [s for s, _ in Application.Status.choices]
OPEN_STAGES = (wf.APPLIED, wf.SHORTLISTED, wf.INTERVIEW_SCHEDULED)
UNREVIEWED_AFTER_DAYS = 3


def _ever_shortlisted(prefix=""):
    return (Q(**{f"{prefix}shortlisted_at__isnull": False})
            | Q(**{f"{prefix}status__in": [wf.SHORTLISTED, wf.INTERVIEW_SCHEDULED, wf.SELECTED]}))


def _ever_interviewed(prefix=""):
    return (Q(**{f"{prefix}interview_scheduled_at__isnull": False})
            | Q(**{f"{prefix}status__in": [wf.INTERVIEW_SCHEDULED, wf.SELECTED]}))


def ratio(count, total):
    r = (count / total) if total else 0.0
    return {"count": count, "total": total, "ratio": round(r, 4), "percent": round(r * 100, 1)}


# ------------------------------------------------------------------ querysets

def employer_applications(employer):
    """Every application to this employer's jobs (without deactivated candidates)."""
    return (Application.objects
            .filter(job__employer=employer, candidate__is_deleted=False)
            .select_related("candidate__user", "job"))


def employer_job_stats(employer):
    """The employer's jobs, each with its numbers, computed in ONE query.

    Count(..., filter=Q(...)) lets the database count several things per job in a
    single pass. Doing it per job in Python would be one query per row.
    """
    now = timezone.now()
    live = Q(applications__candidate__is_deleted=False)
    ann = {"n_total": Count("applications", filter=live),
           "n_shortlisted_ever": Count("applications", filter=live & _ever_shortlisted("applications__")),
           "n_new_7d": Count("applications", filter=live & Q(applications__applied_at__gte=now - timedelta(days=7))),
           "latest_application_at": Max("applications__applied_at", filter=live)}
    for stage in STAGES:
        ann[f"n_{stage}"] = Count("applications", filter=live & Q(applications__status=stage))
    return Job.objects.filter(employer=employer).annotate(**ann)


# ----------------------------------------------------------------- the numbers

def stage_counts(applications):
    counts = {s: 0 for s in STAGES}
    for row in applications.order_by().values("status").annotate(n=Count("id")):
        counts[row["status"]] = row["n"]
    return counts


def funnel(applications):
    """How far applications got, plus the ratios the PDF asks for. One query."""
    agg = applications.order_by().aggregate(
        total=Count("id"),
        shortlisted=Count("id", filter=_ever_shortlisted()),
        interviewed=Count("id", filter=_ever_interviewed()),
        selected=Count("id", filter=Q(status=wf.SELECTED)),
        rejected=Count("id", filter=Q(status=wf.REJECTED)),
        withdrawn=Count("id", filter=Q(status=wf.WITHDRAWN)),
        open=Count("id", filter=Q(status__in=OPEN_STAGES)),
    )
    total = agg["total"]
    return {
        "applications": total,
        "open": agg["open"],
        "funnel": {"applied": total, "shortlisted": agg["shortlisted"],
                   "interview_scheduled": agg["interviewed"], "selected": agg["selected"]},
        "shortlist_ratio": ratio(agg["shortlisted"], total),
        "interview_ratio": ratio(agg["interviewed"], agg["shortlisted"]),     # of those shortlisted
        "selection_ratio": ratio(agg["selected"], total),
        "rejection_rate": ratio(agg["rejected"], total),
        "withdrawal_rate": ratio(agg["withdrawn"], total),
    }


def daily_trend(applications, days):
    """Applications per day for the last `days` days, with zeros for quiet days."""
    today = timezone.localdate()
    first = today - timedelta(days=days - 1)
    start = timezone.make_aware(datetime.combine(first, time.min))
    rows = (applications.filter(applied_at__gte=start).order_by()
            .annotate(day=TruncDate("applied_at")).values("day").annotate(n=Count("id")))
    by_day = {row["day"]: row["n"] for row in rows}
    return [{"date": (first + timedelta(days=i)).isoformat(),
             "applications": by_day.get(first + timedelta(days=i), 0)} for i in range(days)]


def average_hours_to_shortlist(applications):
    delta = applications.filter(shortlisted_at__isnull=False).order_by().aggregate(
        avg=Avg(ExpressionWrapper(F("shortlisted_at") - F("applied_at"), output_field=DurationField())))["avg"]
    return round(delta.total_seconds() / 3600, 1) if delta else None


def job_row(job):
    """Turn one annotated job (employer_job_stats) into a dictionary of numbers."""
    by_stage = {s: getattr(job, f"n_{s}") for s in STAGES}
    return {"applications": job.n_total, "by_stage": by_stage,
            "shortlisted": ratio(job.n_shortlisted_ever, job.n_total),
            "new_last_7_days": job.n_new_7d,
            "latest_application_at": job.latest_application_at,
            "open_applications": sum(by_stage[s] for s in OPEN_STAGES)}


def overview(employer):
    """Everything the dashboard home screen needs. A fixed number of queries,
    however many jobs or applications the employer has."""
    now = timezone.now()
    apps = employer_applications(employer)
    jobs = Job.objects.filter(employer=employer).order_by().aggregate(
        total=Count("id"), open=Count("id", filter=Q(status=Job.Status.OPEN)),
        closed=Count("id", filter=Q(status=Job.Status.CLOSED)))
    stats = funnel(apps)
    stats["by_stage"] = stage_counts(apps)
    last7 = apps.filter(applied_at__gte=now - timedelta(days=7)).count()
    unreviewed = apps.filter(status=wf.APPLIED,
                             applied_at__lt=now - timedelta(days=UNREVIEWED_AFTER_DAYS)).count()
    no_applicants = (employer_job_stats(employer).filter(status=Job.Status.OPEN, n_total=0).count())
    return {
        "jobs": jobs,
        "applications": stats,
        "last_7_days": {"applications": last7},
        "needs_attention": {"unreviewed_applications": unreviewed,
                            "unreviewed_after_days": UNREVIEWED_AFTER_DAYS,
                            "open_jobs_without_applicants": no_applicants},
    }


def analytics(employer, days, job=None):
    apps = employer_applications(employer)
    if job is not None:
        apps = apps.filter(job=job)
    since = timezone.now() - timedelta(days=days)
    period = apps.filter(applied_at__gte=since)
    data = {
        "period_days": days,
        "since": since,
        "job": job.pk if job is not None else None,
        "all_time": {**funnel(apps), "by_stage": stage_counts(apps)},
        "period": {**funnel(period), "by_stage": stage_counts(period)},
        "average_hours_to_shortlist": average_hours_to_shortlist(apps),
        "daily_applications": daily_trend(apps, min(days, 90)),
    }
    return data
