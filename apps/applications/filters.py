"""Day 14 - application filters.  Example:  ?status=shortlisted&min_score=60&applied_after=2026-11-01"""
import django_filters

from apps.core.filters import DateAfterFilter, DateBeforeFilter, RangeCheckedFilterSet

from . import workflow as wf
from .models import Application, ApplicationEvent


class ApplicationFilter(RangeCheckedFilterSet):
    status = django_filters.ChoiceFilter(choices=Application.Status.choices)
    job = django_filters.NumberFilter(field_name="job_id")
    min_score = django_filters.NumberFilter(field_name="ats_score", lookup_expr="gte")
    max_score = django_filters.NumberFilter(field_name="ats_score", lookup_expr="lte")
    applied_after = DateAfterFilter(field_name="applied_at")
    applied_before = DateBeforeFilter(field_name="applied_at")
    interview_after = DateAfterFilter(field_name="interview_at")
    interview_before = DateBeforeFilter(field_name="interview_at")

    range_pairs = [("min_score", "max_score"), ("applied_after", "applied_before"),
                   ("interview_after", "interview_before")]

    class Meta:
        model = Application
        fields = ["status", "job"]


class ApplicationEventFilter(RangeCheckedFilterSet):
    """Admin audit log: ?application=5 &job=2 &action=reject &changed_by=7 &from_date=... &to_date=..."""
    application = django_filters.NumberFilter(field_name="application_id")
    job = django_filters.NumberFilter(field_name="application__job_id")
    changed_by = django_filters.NumberFilter(field_name="changed_by_id")
    action = django_filters.ChoiceFilter(choices=[(a, a) for a in wf.ACTIONS])
    to_status = django_filters.ChoiceFilter(choices=Application.Status.choices)
    from_date = DateAfterFilter(field_name="created_at")
    to_date = DateBeforeFilter(field_name="created_at")

    range_pairs = [("from_date", "to_date")]

    class Meta:
        model = ApplicationEvent
        fields = ["application", "job", "changed_by", "action", "to_status"]
