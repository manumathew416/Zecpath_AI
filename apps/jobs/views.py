from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import generics
from rest_framework.exceptions import ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.pagination import FeedCursorPagination
from apps.core.permissions import IsEmployer, IsJobOwner

from . import services
from .filters import EmployerJobFilter, JobFilter
from .models import Job
from .search import JobOrderingFilter, JobSearchFilter
from .selectors import (employer_jobs, featured_jobs, jobs_visible_to, latest_jobs,
                        popular_skills, public_jobs)
from .serializers import EmployerJobSerializer, JobSerializer
from .skills import MAX_SKILL_LENGTH


class JobListView(generics.ListAPIView):
    """All active jobs. Any logged-in user can browse them.   GET /api/jobs/

    Pagination  ?page=2&page_size=20
    Search      ?search=django remote   every word must match the title, description,
                skills, location or company. Best matches come first.
    Skills      ?skills=python,django            jobs that need ANY of these skills
                ?skills=python,django&skills_match=all     ... or ALL of them
    Experience  ?experience=3                    jobs that fit someone with 3 years
                ?experience_from=0&experience_to=2         jobs asking for 0 to 2 years
    Salary      ?salary_from=400000&salary_to=900000       per year, one currency
                &salary_currency=INR (the default)
    Where/what  ?location=kochi  ?job_type=internship,full_time  ?company=zec
    Other       ?featured=true  ?posted_after=2026-11-01  ?posted_before=2026-11-30
    Ordering    ?ordering=relevance | -posted_at | title | min_experience
    """
    serializer_class = JobSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, JobSearchFilter, JobOrderingFilter]
    filterset_class = JobFilter
    search_fields = ["title", "description", "skills_required", "location",
                     "employer__company_name"]
    ordering_fields = ["posted_at", "title", "min_experience", "relevance"]
    ordering = ["-posted_at", "-id"]            # "-id" keeps pages stable when dates tie

    def get_queryset(self):
        return public_jobs()          # one rule for "who sees what" (selectors.py)


class JobFeaturedView(JobListView):
    """Featured jobs: promoted by an admin and not expired.   GET /api/jobs/featured/

    Same filters, search and paging as the main list.
    """

    def get_queryset(self):
        return featured_jobs()


class JobLatestView(JobListView):
    """Latest jobs: posted in the last N days, newest first.   GET /api/jobs/latest/?days=7

    days is 1 to 365 (default 7). Same filters, search and paging as the main list.
    """
    DEFAULT_DAYS, MAX_DAYS = 7, 365

    def get_queryset(self):
        raw = self.request.query_params.get("days", self.DEFAULT_DAYS)
        try:
            days = int(raw)
        except (TypeError, ValueError):
            days = 0
        if not 1 <= days <= self.MAX_DAYS:
            raise ValidationError({"days": [f"Use a whole number from 1 to {self.MAX_DAYS}."]})
        return latest_jobs(days)


class JobFeedView(JobListView):
    """Same jobs and same filters, but with CURSOR pagination: /api/jobs/feed/

    Use it for an infinite-scroll list. Newest first (by id), no total count, fast on any page.
    Search works here too, but results are not ranked: a cursor needs a fixed order.
    """
    pagination_class = FeedCursorPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]   # cursor fixes its own ordering
    ordering = None


class JobSkillSuggestView(APIView):
    """Skills people can search by.   GET /api/jobs/skills/?q=py&limit=10

    Returns [{"skill": "python", "jobs": 12}, ...] for open jobs, most wanted first.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        q = " ".join(request.query_params.get("q", "").split()).lower()
        if len(q) > MAX_SKILL_LENGTH:
            raise ValidationError({"q": [f"At most {MAX_SKILL_LENGTH} characters."]})
        try:
            limit = int(request.query_params.get("limit", 10))
        except ValueError:
            limit = 0
        if not 1 <= limit <= 50:
            raise ValidationError({"limit": ["Use a whole number from 1 to 50."]})
        rows = popular_skills(q, limit)
        return Response([{"skill": r["name"], "jobs": r["jobs"]} for r in rows])


class JobCreateView(generics.CreateAPIView):
    """Only employers can post jobs.  (Same as POST /api/employer/jobs/)"""
    serializer_class = JobSerializer
    permission_classes = [IsEmployer]

    def perform_create(self, serializer):
        services.create_job(self.request.user, serializer)


class JobDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Read: any logged-in user. Edit/delete: the owner employer or an admin.

    Someone else's open job answers 403 on edit (the job is public, so it exists).
    """
    serializer_class = JobSerializer
    permission_classes = [IsAuthenticated, IsJobOwner]

    def get_queryset(self):
        return jobs_visible_to(self.request.user)


# =====================================================================
#  Day 16 - employer job APIs        /api/employer/jobs/...
#  Only employers get in (permission + RoleAccessMiddleware), and only
#  to their OWN jobs: another employer's job answers 404.
# =====================================================================

class EmployerJobListCreateView(generics.ListCreateAPIView):
    """GET  /api/employer/jobs/   my jobs, open and closed (filters, search, paging)
    POST /api/employer/jobs/   create a job

    Extra filters: ?status=open|closed  ?job_type=  ?salary_from=  ?salary_currency=
    Each row has applications_count.
    """
    serializer_class = EmployerJobSerializer
    permission_classes = [IsEmployer]
    filterset_class = EmployerJobFilter
    search_fields = ["title", "description", "skills_required", "location"]
    ordering_fields = ["posted_at", "title", "min_experience", "applications_count"]
    ordering = ["-posted_at", "-id"]

    def get_queryset(self):
        return employer_jobs(self.request.user)

    def perform_create(self, serializer):
        services.create_job(self.request.user, serializer)


class EmployerJobDetailView(generics.RetrieveUpdateAPIView):
    """GET / PUT / PATCH  /api/employer/jobs/<id>/    (no delete: deactivate instead)

    The employer, status and timestamps cannot be changed here. To open or close a
    job use the activate / deactivate endpoints.
    """
    serializer_class = EmployerJobSerializer
    permission_classes = [IsEmployer]

    def get_queryset(self):
        return employer_jobs(self.request.user)

    def perform_update(self, serializer):
        services.update_job(self.request.user, serializer)


class EmployerJobStatusView(APIView):
    """POST /api/employer/jobs/<id>/activate/   or   .../deactivate/"""
    permission_classes = [IsEmployer]
    target_status = None
    message = ""

    def post(self, request, pk):
        job = get_object_or_404(employer_jobs(request.user), pk=pk)
        services.set_job_status(request.user, job, self.target_status)
        data = EmployerJobSerializer(job, context={"request": request}).data
        return Response(data)


class EmployerJobActivateView(EmployerJobStatusView):
    target_status = Job.Status.OPEN


class EmployerJobDeactivateView(EmployerJobStatusView):
    target_status = Job.Status.CLOSED
