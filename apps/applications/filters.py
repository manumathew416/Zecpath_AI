"""Day 14 - application filters.  Example:  ?status=shortlisted&min_score=60&applied_after=2026-11-01"""
import django_filters

from apps.core.filters import DateAfterFilter, DateBeforeFilter, RangeCheckedFilterSet

from apps.jobs.filters import ChoiceInFilter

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


class EmployerApplicantFilter(ApplicationFilter):
    """Day 20 - candidate pipeline filters for employers.

    ?status=applied,shortlisted      one or more ATS stages
    ?job=12                          one of my jobs (another employer's job just gives an empty list)
    ?experience_from=2&experience_to=5   candidate's years of experience
    ?location=kochi  ?skill=django   candidate details
    plus everything from ApplicationFilter (min_score, applied_after, interview_after ...)
    """
    status = ChoiceInFilter(choices=Application.Status.choices)
    experience_from = django_filters.NumberFilter(field_name="candidate__experience_years", lookup_expr="gte", min_value=0)
    experience_to = django_filters.NumberFilter(field_name="candidate__experience_years", lookup_expr="lte", min_value=0)
    location = django_filters.CharFilter(field_name="candidate__location", lookup_expr="icontains")
    skill = django_filters.CharFilter(field_name="candidate__skills", lookup_expr="icontains")

    range_pairs = ApplicationFilter.range_pairs + [("experience_from", "experience_to")]

    class Meta:
        model = Application
        fields = ["status", "job"]
