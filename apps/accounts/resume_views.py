from django.shortcuts import get_object_or_404
from django.urls import reverse
from rest_framework import status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.core.permissions import IsAdmin, IsCandidate

from . import profile_services, resume_services
from .models import Candidate
from .resume_utils import describe_resume, validate_resume_file


class ResumeUploadThrottle(UserRateThrottle):
    """Stops upload spam: 10 uploads per hour per user."""
    scope = "resume_upload"
    rate = "10/hour"


def own_resume_summary(profile):
    return describe_resume(profile, reverse("candidate-resume-download"))


# ---------- candidate: own resume ----------

class CandidateResumeView(APIView):
    """POST = upload (or replace), GET = details, DELETE = remove."""
    permission_classes = [IsCandidate]
    parser_classes = [MultiPartParser]

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.request.method == "POST":
            throttles.append(ResumeUploadThrottle())
        return throttles

    def get(self, request):
        profile = profile_services.get_active_profile(Candidate, request.user)
        if not profile.resume:
            raise NotFound("No resume uploaded.")
        return Response(own_resume_summary(profile))

    def post(self, request):
        profile = profile_services.get_active_profile(Candidate, request.user)
        upload = request.FILES.get("resume")
        if upload is None:
            raise ValidationError(
                {"resume": ["No file sent. Use form-data with the key 'resume'."]})
        info = validate_resume_file(upload)
        replaced = resume_services.store_resume(profile, upload, info)
        return Response(own_resume_summary(profile),
                        status=status.HTTP_200_OK if replaced else status.HTTP_201_CREATED)

    def delete(self, request):
        profile = profile_services.get_active_profile(Candidate, request.user)
        resume_services.remove_resume(profile)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CandidateResumeDownloadView(APIView):
    permission_classes = [IsCandidate]

    def get(self, request):
        profile = profile_services.get_active_profile(Candidate, request.user)
        return resume_services.serve_resume(profile)


# ---------- admin override ----------

class AdminCandidateResumeView(APIView):
    """Admin can download or remove any candidate's resume."""
    permission_classes = [IsAdmin]

    def get(self, request, pk):
        return resume_services.serve_resume(get_object_or_404(Candidate, pk=pk))

    def delete(self, request, pk):
        resume_services.remove_resume(get_object_or_404(Candidate, pk=pk))
        return Response(status=status.HTTP_204_NO_CONTENT)
