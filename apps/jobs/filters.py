"""Job filters (Day 14, extended on Day 17).

Example:  /api/jobs/?skills=python,django&experience=2&salary_from=400000&job_type=internship,full_time
"""
import django_filters
from django.db.models import Q
from django_filters.rest_framework import BaseInFilter
from rest_framework.exceptions import ValidationError

from apps.core.filters import DateAfterFilter, DateBeforeFilter, RangeCheckedFilterSet

from .models import Job, JobSkill
from .selectors import featured_ids
from .skills import split_skills

MAX_SKILL_FILTERS = 10


class ChoiceInFilter(BaseInFilter, django_filters.ChoiceFilter):
    """?job_type=full_time,internship  - one or more values, each checked against the choices."""


class JobFilter(RangeCheckedFilterSet):
    location = django_filters.CharFilter(lookup_expr="icontains")
    company = django_filters.CharFilter(field_name="employer__company_name", lookup_expr="icontains")
    experience_from = django_filters.NumberFilter(field_name="min_experience", lookup_expr="gte")
    experience_to = django_filters.NumberFilter(field_name="min_experience", lookup_expr="lte")
    # Day 17: "I have N years - which jobs fit me?"  (min_experience <= N <= max_experience)
    experience = django_filters.NumberFilter(method="filter_experience", min_value=0, max_value=50)
    job_type = ChoiceInFilter(choices=Job.JobType.choices)
    salary_currency = django_filters.ChoiceFilter(choices=Job.Currency.choices)
    # Salary is per year. salary_from / salary_to compare in ONE currency (INR unless
    # salary_currency says otherwise). Jobs that show no salary are left out.
    salary_from = django_filters.NumberFilter(method="filter_salary_from", min_value=0)
    salary_to = django_filters.NumberFilter(method="filter_salary_to", min_value=0)
    # Day 17: skills, matched as whole skills ("java" does not match "javascript")
    skills = django_filters.CharFilter(method="filter_skills")
    skills_match = django_filters.ChoiceFilter(choices=[("any", "any"), ("all", "all")],
                                               method="filter_nothing")
    featured = django_filters.ChoiceFilter(choices=[("true", "true"), ("false", "false")],
                                           method="filter_featured")
    posted_after = DateAfterFilter(field_name="posted_at")
    posted_before = DateBeforeFilter(field_name="posted_at")

    range_pairs = [("experience_from", "experience_to"), ("posted_after", "posted_before"),
                   ("salary_from", "salary_to")]

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        data = self.form.cleaned_data
        wants_salary = data.get("salary_from") is not None or data.get("salary_to") is not None
        if wants_salary and not data.get("salary_currency"):
            queryset = queryset.filter(salary_currency=Job.Currency.INR)
        return queryset

    def filter_experience(self, queryset, name, value):
        return queryset.filter(Q(max_experience__isnull=True) | Q(max_experience__gte=value),
                               min_experience__lte=value)

    def filter_salary_from(self, queryset, name, value):
        """The job can pay at least `value` a year (its top figure reaches it)."""
        return queryset.filter(Q(salary_max__gte=value) |
                               Q(salary_max__isnull=True, salary_min__gte=value))

    def filter_salary_to(self, queryset, name, value):
        """The job's lowest figure is not above `value` (it is within budget)."""
        return queryset.filter(Q(salary_min__lte=value) |
                               Q(salary_min__isnull=True, salary_max__lte=value))

    def filter_skills(self, queryset, name, value):
        wanted = split_skills(value, limit=MAX_SKILL_FILTERS + 1)
        if not wanted:
            raise ValidationError({"skills": ["Give at least one skill, for example skills=python,django."]})
        if len(wanted) > MAX_SKILL_FILTERS:
            raise ValidationError({"skills": [f"Use at most {MAX_SKILL_FILTERS} skills."]})
        mode = self.form.cleaned_data.get("skills_match") or "any"
        # "id IN (subquery)" is 2 to 4 times faster than a per-row EXISTS here (measured on
        # 50,000 jobs): the database builds the list of matching job ids once and checks each job against it.
        if mode == "all":                          # one IN per skill: the job must have every one
            for skill in wanted:
                queryset = queryset.filter(
                    pk__in=JobSkill.objects.filter(name=skill).values("job_id"))
            return queryset
        return queryset.filter(                    # any: one IN, never repeats a job
            pk__in=JobSkill.objects.filter(name__in=wanted).values("job_id"))

    def filter_nothing(self, queryset, name, value):
        return queryset                            # skills_match only changes how `skills` works

    def filter_featured(self, queryset, name, value):
        if value == "true":
            return queryset.filter(pk__in=featured_ids())        # uses the small partial index
        return queryset.exclude(pk__in=featured_ids())

    class Meta:
        model = Job
        fields = []


class EmployerJobFilter(JobFilter):
    """Employers also see closed jobs, so they can filter by status."""
    status = django_filters.ChoiceFilter(choices=Job.Status.choices)

    class Meta(JobFilter.Meta):
        fields = ["status"]
