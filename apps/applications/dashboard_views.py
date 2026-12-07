"""Day 20 - employer dashboard endpoints (all under /api/employer/dashboard/).

Every view uses IsEmployer and starts from the logged-in employer profile
(see dashboard.py), so another employer's job or application is simply not there:
the answer is 404 (or an empty list), never 403 and never the data.
"""
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsEmployer
from apps.jobs.models import Job
from apps.jobs.serializers import EmployerJobSerializer

from . import dashboard, dashboard_services
from . import workflow as wf
from .dashboard_serializers import (
    BulkStatusSerializer, CloseHiringSerializer, DashboardApplicantSerializer,
    DashboardJobSerializer)
from .filters import EmployerApplicantFilter
from .views import client_ip


def int_param(request, name, default, low, high):
    """Read ?name=<whole number between low and high>; anything else is a 400."""
    raw = request.query_params.get(name)
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValidationError({name: ["A whole number is required."]})
    if not low <= value <= high:
        raise ValidationError({name: [f"Must be between {low} and {high}."]})
    return value


def own_job(request, pk):
    """The job, only if it belongs to the logged-in employer (else 404)."""
    return get_object_or_404(Job, pk=pk, employer=request.user.employer_profile)


def applicant_rows(queryset):
    return DashboardApplicantSerializer(queryset, many=True).data


# ----------------------------------------------------------------- 1. overview + jobs

class DashboardOverviewView(APIView):
    """GET /api/employer/dashboard/ - the home screen in one call.

    jobs (total/open/closed), application counts, shortlist ratio, last 7 days, things that
    need attention, the 5 busiest jobs, the 5 newest applications and the next 5 interviews.
    """
    permission_classes = [IsEmployer]

    def get(self, request):
        employer = request.user.employer_profile
        data = dashboard.overview(employer)
        busiest = dashboard.employer_job_stats(employer).filter(n_total__gt=0).order_by("-n_total", "-id")[:5]
        data["top_jobs"] = DashboardJobSerializer(busiest, many=True).data
        apps = dashboard.employer_applications(employer)
        data["recent_applications"] = applicant_rows(apps.order_by("-applied_at", "-id")[:5])
        upcoming = apps.filter(status=wf.INTERVIEW_SCHEDULED, interview_at__gte=timezone.now())
        data["upcoming_interviews"] = applicant_rows(upcoming.order_by("interview_at", "id")[:5])
        return Response(data)


class DashboardJobsView(generics.ListAPIView):
    """GET /api/employer/dashboard/jobs/ - my jobs with their numbers.

    Filter   ?status=open|closed
    Search   ?search=django      (title or location)
    Ordering ?ordering=-n_total | -n_new_7d | -latest_application_at | posted_at | title
    (n_total = applications, n_new_7d = applications in the last 7 days)
    To edit a job use PATCH /api/employer/jobs/<id>/ (Day 16).
    """
    serializer_class = DashboardJobSerializer
    permission_classes = [IsEmployer]
    filterset_fields = ["status"]
    search_fields = ["title", "location"]
    ordering_fields = ["posted_at", "title", "n_total", "n_new_7d", "latest_application_at"]
    ordering = ["-posted_at", "-id"]

    def get_queryset(self):
        return dashboard.employer_job_stats(self.request.user.employer_profile)


class DashboardJobDetailView(APIView):
    """GET /api/employer/dashboard/jobs/<id>/ - one job, its numbers and its 5 newest applicants."""
    permission_classes = [IsEmployer]

    def get(self, request, pk):
        employer = request.user.employer_profile
        job = get_object_or_404(dashboard.employer_job_stats(employer), pk=pk)
        data = DashboardJobSerializer(job).data
        newest = dashboard.employer_applications(employer).filter(job=job).order_by("-applied_at", "-id")[:5]
        data["recent_applicants"] = applicant_rows(newest)
        data["job"] = EmployerJobSerializer(job, context={"request": request}).data
        return Response(data)


class CloseHiringView(APIView):
    """POST /api/employer/dashboard/jobs/<id>/close-hiring/

    Body (all optional): {"reject_pending": true, "reason": "Position filled", "note": "..."}
    Closes the job (candidates no longer see it). With reject_pending the applications
    that are still open are rejected too; selected ones are never touched.
    Reopen with POST /api/employer/jobs/<id>/activate/.
    """
    permission_classes = [IsEmployer]

    def post(self, request, pk):
        job = own_job(request, pk)
        body = CloseHiringSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        result = dashboard_services.close_hiring(
            request.user, job, d["reject_pending"], d["reason"], d["note"], ip=client_ip(request))
        job.refresh_from_db()
        return Response({"job": EmployerJobSerializer(job, context={"request": request}).data, **result})


# ----------------------------------------------------------------- 2. candidate pipeline

class DashboardApplicantsView(generics.ListAPIView):
    """GET /api/employer/dashboard/applicants/ - candidates across ALL my jobs.

    Filter   ?status=applied,shortlisted   ?job=12   ?min_score=60&max_score=90
             ?experience_from=2&experience_to=5   ?location=kochi   ?skill=django
             ?applied_after=2026-11-01&applied_before=2026-11-30   ?interview_after=...
    Search   ?search=python   (candidate skills, location, email, or job title)
    Ordering ?ordering=-applied_at | -ats_score | status | interview_at | candidate__experience_years
    """
    serializer_class = DashboardApplicantSerializer
    permission_classes = [IsEmployer]
    filterset_class = EmployerApplicantFilter
    search_fields = ["candidate__skills", "candidate__location", "candidate__user__email", "job__title"]
    ordering_fields = ["applied_at", "ats_score", "status", "interview_at", "candidate__experience_years"]
    ordering = ["-applied_at", "-id"]

    def get_queryset(self):
        return dashboard.employer_applications(self.request.user.employer_profile)


class DashboardBoardView(APIView):
    """GET /api/employer/dashboard/jobs/<id>/board/?limit=10 - the pipeline as columns.

    One column per ATS stage: how many applicants are in it and the newest `limit` of them.
    """
    permission_classes = [IsEmployer]

    def get(self, request, pk):
        job = own_job(request, pk)
        limit = int_param(request, "limit", 10, 1, 20)
        apps = dashboard.employer_applications(request.user.employer_profile).filter(job=job)
        counts = dashboard.stage_counts(apps)
        columns = []
        for stage in dashboard.STAGES:
            rows = apps.filter(status=stage).order_by("-applied_at", "-id")[:limit] if counts[stage] else []
            columns.append({"stage": stage, "count": counts[stage], "applicants": applicant_rows(rows)})
        return Response({"job": job.pk, "total": sum(counts.values()), "limit": limit, "columns": columns})


class BulkStatusView(APIView):
    """POST /api/employer/dashboard/applicants/bulk-status/

    {"application_ids": [1, 2, 3], "action": "shortlist" | "reject" | "select", "reason": "...", "note": "..."}
    Answers 200 with one result per id (ok, or the error_code why not). Ids that are not
    yours come back as not_found. Rules of Day 19 apply to every single application.
    """
    permission_classes = [IsEmployer]

    def post(self, request):
        body = BulkStatusSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        return Response(dashboard_services.bulk_change_status(
            request.user, d["application_ids"], d["action"], d["reason"], d["note"], ip=client_ip(request)))


# ----------------------------------------------------------------- 3. analytics

class DashboardAnalyticsView(APIView):
    """GET /api/employer/dashboard/analytics/?days=30&job=12

    application counts, shortlist ratio and the rest of the funnel, for all time and for the last
    `days` days (1-365, default 30); average hours to shortlist; applications per day.
    ?job=<id> narrows everything to one of my jobs (another employer's job is a 404).
    """
    permission_classes = [IsEmployer]

    def get(self, request):
        days = int_param(request, "days", 30, 1, 365)
        job = None
        if request.query_params.get("job") not in (None, ""):
            job = own_job(request, int_param(request, "job", None, 1, 2**31 - 1))
        return Response(dashboard.analytics(request.user.employer_profile, days, job))
