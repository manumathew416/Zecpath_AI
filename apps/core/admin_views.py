from django.shortcuts import get_object_or_404
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import services
from apps.accounts.filters import UserFilter
from apps.accounts.models import User
from apps.accounts.serializers import ActiveStatusSerializer, UserSerializer
from apps.core.permissions import IsAdmin
from apps.jobs import services as job_services
from apps.jobs.models import Job
from apps.jobs.serializers import FeatureJobSerializer, JobSerializer


class AdminUserListView(generics.ListAPIView):
    """Admin can see every user.

    Filters  ?role=employer &is_active=false &is_verified=true
             &joined_after=2026-11-01 &joined_before=2026-11-30
    Search   ?search=gmail.com     (email or phone)
    Ordering ?ordering=-created_at | email | id
    """
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [IsAdmin]
    filterset_class = UserFilter
    search_fields = ["email", "phone"]
    ordering_fields = ["id", "email", "created_at"]
    ordering = ["id"]


class AdminUserActiveView(APIView):
    """Admin can block or unblock a user.  Body: {"is_active": true | false}"""
    permission_classes = [IsAdmin]

    def patch(self, request, pk):
        body = ActiveStatusSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        user = get_object_or_404(User, pk=pk)
        services.set_user_active(request.user, user, body.validated_data["is_active"])
        return Response({"id": user.pk, "is_active": user.is_active})


class AdminJobFeaturedView(APIView):
    """Admin promotes a job or stops promoting it (Day 17).

    PATCH /api/admin/jobs/<id>/featured/
    Body  {"is_featured": true, "days": 30}   |   {"is_featured": false}
    """
    permission_classes = [IsAdmin]

    def patch(self, request, pk):
        body = FeatureJobSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        job = get_object_or_404(Job.objects.select_related("employer"), pk=pk)
        job_services.set_job_featured(request.user, job, body.validated_data["is_featured"],
                                      body.validated_data["days"])
        return Response(JobSerializer(job, context={"request": request}).data)
