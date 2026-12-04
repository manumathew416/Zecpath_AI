from django.db.models import Count
import os

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.resume_services import serve_resume
from apps.accounts.resume_utils import ALLOWED_TYPES
from apps.core.permissions import IsCandidate, IsEmployer
from apps.jobs.models import Job

from . import services
from .filters import ApplicationFilter
from .models import Application
from .serializers import (
    ApplicantSerializer, ApplicationDetailSerializer, ApplicationEventSerializer,
    ApplicationSerializer, ApplicationStatusSerializer, ApplySerializer,
    EmployerApplicationDetailSerializer)


def _download(application):
    """The only way a stored resume copy leaves the server."""
    if not application.resume_snapshot:
        # applications made before Day 18 have no copy: use the candidate's current resume
        return serve_resume(application.candidate)
    ext = os.path.splitext(application.resume_snapshot.name)[1].lower()
    try:
        handle = application.resume_snapshot.open("rb")
    except FileNotFoundError:
        raise NotFound("The resume file is missing.")
    response = FileResponse(
        handle, as_attachment=True,
        filename=application.resume_original_name or f"resume{ext}",
        content_type=ALLOWED_TYPES.get(ext, "application/octet-stream"))
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


# ---------------------------------------------------------------- candidate

class ApplyView(APIView):
    """Only candidates can apply, once per open job. The resume is bound at this moment."""
    permission_classes = [IsCandidate]

    def post(self, request, job_id):
        body = ApplySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        application = services.apply_to_job(
            request.user, job_id, body.validated_data["cover_note"])
        return Response(ApplicationDetailSerializer(application).data,
                        status=status.HTTP_201_CREATED)


class CandidateApplicationMixin:
    """Every candidate query starts from the logged-in candidate: another
    candidate's application id answers 404, never 403 (no information leak)."""
    permission_classes = [IsCandidate]

    def get_queryset(self):
        return (Application.objects
                .filter(candidate=self.request.user.candidate_profile)
                .select_related("job__employer", "candidate"))


class MyApplicationsView(CandidateApplicationMixin, generics.ListAPIView):
    """The candidate's applied job list.

    Filters  ?status=shortlisted &job=12 &applied_after=2026-11-01 &applied_before=2026-11-30
    Search   ?search=django        (job title, job location or company name)
    Ordering ?ordering=-applied_at | status
    """
    serializer_class = ApplicationSerializer
    filterset_class = ApplicationFilter
    search_fields = ["job__title", "job__location", "job__employer__company_name"]
    ordering_fields = ["applied_at", "status"]
    ordering = ["-applied_at", "-id"]


class MyApplicationDetailView(CandidateApplicationMixin, generics.RetrieveAPIView):
    serializer_class = ApplicationDetailSerializer

    def get_queryset(self):
        return super().get_queryset().prefetch_related("history__changed_by")


class MyApplicationHistoryView(CandidateApplicationMixin, APIView):
    """GET /api/candidate/applications/<id>/history/ - every status change, oldest first."""

    def get(self, request, pk):
        application = get_object_or_404(self.get_queryset(), pk=pk)
        events = application.history.select_related("changed_by")
        return Response(ApplicationEventSerializer(events, many=True).data)


class MyApplicationWithdrawView(CandidateApplicationMixin, APIView):
    """POST /api/candidate/applications/<id>/withdraw/"""

    def post(self, request, pk):
        application = get_object_or_404(self.get_queryset(), pk=pk)
        application = services.withdraw(application, request.user,
                                        note=str(request.data.get("note", ""))[:500])
        return Response(ApplicationSerializer(application).data)


class MyApplicationResumeView(CandidateApplicationMixin, APIView):
    """The candidate can download the copy that was sent with the application."""

    def get(self, request, pk):
        return _download(get_object_or_404(self.get_queryset(), pk=pk))


class MyApplicationSummaryView(CandidateApplicationMixin, APIView):
    """GET /api/candidate/applications/summary/ - how many applications per status."""

    def get(self, request):
        rows = (self.get_queryset().order_by().values("status").annotate(n=Count("id")))
        counts = {s: 0 for s, _ in Application.Status.choices}
        counts.update({row["status"]: row["n"] for row in rows})
        return Response({"total": sum(counts.values()), "by_status": counts})


# ----------------------------------------------------------------- employer

class EmployerApplicationMixin:
    """An employer reaches only applications to their own jobs (404 otherwise)."""
    permission_classes = [IsEmployer]

    def get_queryset(self):
        return (Application.objects
                .filter(job__employer=self.request.user.employer_profile,
                        candidate__is_deleted=False)
                .select_related("candidate__user", "job"))


class JobApplicantsView(generics.ListAPIView):
    """An employer sees applicants only for their own jobs.

    Filters  ?status=applied &min_score=60 &max_score=90 &applied_after=... &applied_before=...
    Search   ?search=python        (candidate skills, location or email)
    Ordering ?ordering=-ats_score | applied_at
    """
    serializer_class = ApplicantSerializer
    permission_classes = [IsEmployer]
    filterset_class = ApplicationFilter
    search_fields = ["candidate__skills", "candidate__location", "candidate__user__email"]
    ordering_fields = ["ats_score", "applied_at", "status"]
    ordering = ["-applied_at", "-id"]

    def get_queryset(self):
        job = get_object_or_404(Job, pk=self.kwargs["job_id"],
                                employer=self.request.user.employer_profile)
        # candidates who deactivated their profile are not shown to employers
        return (job.applications
                .filter(candidate__is_deleted=False)
                .select_related("candidate__user"))


class EmployerApplicationDetailView(EmployerApplicationMixin, generics.RetrieveAPIView):
    serializer_class = EmployerApplicationDetailSerializer

    def get_queryset(self):
        return super().get_queryset().prefetch_related("history__changed_by")


class ApplicationStatusView(EmployerApplicationMixin, APIView):
    """PATCH: shortlist, move to interview, reject or hire. Every change is written to the history."""

    def patch(self, request, pk):
        application = get_object_or_404(self.get_queryset(), pk=pk)
        body = ApplicationStatusSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        application = services.change_status(
            application, body.validated_data["status"], request.user,
            note=body.validated_data["note"])
        return Response({"id": application.pk, "status": application.status,
                         "status_updated_at": application.status_updated_at})


class ApplicationResumeView(EmployerApplicationMixin, APIView):
    """An employer downloads the resume that came WITH the application, only for their own jobs."""

    def get(self, request, pk):
        return _download(get_object_or_404(self.get_queryset(), pk=pk))
