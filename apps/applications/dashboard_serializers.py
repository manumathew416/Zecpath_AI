from rest_framework import serializers

from apps.jobs.models import Job

from . import dashboard
from .models import Application
from .serializers import ApplicantSerializer


class DashboardApplicantSerializer(ApplicantSerializer):
    """A row of the employer's candidate pipeline (the same safe fields as the job's applicant list)."""
    job_title = serializers.CharField(source="job.title", read_only=True)

    class Meta(ApplicantSerializer.Meta):
        fields = ApplicantSerializer.Meta.fields + ["job_title"]
        read_only_fields = fields


class DashboardJobSerializer(serializers.ModelSerializer):
    """One job with its numbers. Needs the queryset from dashboard.employer_job_stats()."""
    stats = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = ["id", "title", "location", "job_type", "status", "posted_at", "closed_at", "stats"]
        read_only_fields = fields

    def get_stats(self, job):
        return dashboard.job_row(job)


class BulkStatusSerializer(serializers.Serializer):
    """Change many applications in one request (at most 50, each checked on its own)."""
    application_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), min_length=1, max_length=50, allow_empty=False)
    action = serializers.ChoiceField(choices=["shortlist", "reject", "select"])
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")

    def validate_application_ids(self, ids):
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("Each application id may appear only once.")
        return ids

    def validate(self, data):
        if data["action"] == "reject" and len(data["reason"].strip()) < 3:
            raise serializers.ValidationError({"reason": ["A reason is required to reject applications."]})
        return data


class CloseHiringSerializer(serializers.Serializer):
    reject_pending = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="Hiring closed")
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
