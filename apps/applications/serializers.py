from rest_framework import serializers

from .models import Application, ApplicationEvent


class ApplySerializer(serializers.Serializer):
    """Body of POST /api/jobs/<id>/apply/ . Only a cover note is accepted;
    status, score and resume details are decided by the server."""
    cover_note = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default="")


class ApplicationEventSerializer(serializers.ModelSerializer):
    changed_by_role = serializers.CharField(source="changed_by.role", read_only=True, default=None)

    class Meta:
        model = ApplicationEvent
        fields = ["id", "from_status", "to_status", "changed_by_role", "note", "created_at"]
        read_only_fields = fields


class ApplicationSerializer(serializers.ModelSerializer):
    """One row in the candidate's 'applied jobs' list."""
    job_title = serializers.CharField(source="job.title", read_only=True)
    job_location = serializers.CharField(source="job.location", read_only=True)
    job_status = serializers.CharField(source="job.status", read_only=True)
    company_name = serializers.CharField(source="job.employer.company_name", read_only=True)
    can_withdraw = serializers.SerializerMethodField()

    class Meta:
        model = Application
        fields = ["id", "job", "job_title", "job_location", "job_status", "company_name",
                  "candidate", "status", "ats_score", "applied_at", "status_updated_at",
                  "can_withdraw"]
        read_only_fields = fields

    def get_can_withdraw(self, obj):
        return "withdrawn" in Application.TRANSITIONS[obj.status]


class ApplicationDetailSerializer(ApplicationSerializer):
    """Candidate view of one application, with the full history."""
    history = ApplicationEventSerializer(many=True, read_only=True)
    resume_name = serializers.CharField(source="resume_original_name", read_only=True)

    class Meta(ApplicationSerializer.Meta):
        fields = ApplicationSerializer.Meta.fields + [
            "cover_note", "resume_name", "resume_size", "profile_snapshot", "history"]
        read_only_fields = fields


class ApplicantSerializer(serializers.ModelSerializer):
    """What an employer sees in the applicants list of their own job."""
    candidate_email = serializers.EmailField(source="candidate.user.email", read_only=True)
    candidate_skills = serializers.CharField(source="candidate.skills", read_only=True)
    candidate_experience_years = serializers.IntegerField(
        source="candidate.experience_years", read_only=True)
    candidate_location = serializers.CharField(source="candidate.location", read_only=True)

    class Meta:
        model = Application
        fields = ["id", "job", "candidate", "candidate_email", "candidate_skills",
                  "candidate_experience_years", "candidate_location", "status",
                  "ats_score", "applied_at", "status_updated_at"]
        read_only_fields = fields


class EmployerApplicationDetailSerializer(ApplicantSerializer):
    """Employer view of one application: snapshot data and history."""
    history = ApplicationEventSerializer(many=True, read_only=True)
    job_title = serializers.CharField(source="job.title", read_only=True)
    resume_name = serializers.CharField(source="resume_original_name", read_only=True)

    class Meta(ApplicantSerializer.Meta):
        fields = ApplicantSerializer.Meta.fields + [
            "job_title", "cover_note", "resume_name", "resume_size", "profile_snapshot", "history"]
        read_only_fields = fields


class ApplicationStatusSerializer(serializers.Serializer):
    """Employer decision. Only these statuses can be set by an employer."""
    status = serializers.ChoiceField(choices=Application.EMPLOYER_STATUSES)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
