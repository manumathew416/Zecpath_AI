from rest_framework import serializers

from . import workflow as wf
from .models import Application, ApplicationEvent


# ------------------------------------------------------------ request bodies

class ApplySerializer(serializers.Serializer):
    """Body of POST /api/jobs/<id>/apply/ . Only a cover note is accepted;
    status, score and resume details are decided by the server."""
    cover_note = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default="")


class StageRequestSerializer(serializers.Serializer):
    """Fields every employer action accepts.

    expected_status (optional) protects against a stale screen: if the
    application is no longer in that stage the answer is 409 stale_status.
    """
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    expected_status = serializers.ChoiceField(
        choices=Application.Status.choices, required=False)


class RejectSerializer(StageRequestSerializer):
    reason = serializers.CharField(min_length=3, max_length=500, trim_whitespace=True)


class ScheduleInterviewSerializer(StageRequestSerializer):
    interview_at = serializers.DateTimeField()
    interview_mode = serializers.ChoiceField(
        choices=Application.InterviewMode.choices, required=False, default="online")
    interview_details = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class ApplicationStatusSerializer(StageRequestSerializer):
    """Generic 'move to a stage' body. Which extra fields are needed depends on the stage
    (reason for rejected, interview_at for interview_scheduled); the service checks that."""
    status = serializers.ChoiceField(choices=wf.EMPLOYER_STAGES)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    interview_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    interview_mode = serializers.ChoiceField(
        choices=Application.InterviewMode.choices, required=False, default="")
    interview_details = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


# ------------------------------------------------------------------- history

class ApplicationEventSerializer(serializers.ModelSerializer):
    """Candidate view of the history. An employer's note is internal and is not shown."""
    changed_by_role = serializers.CharField(source="changed_by.role", read_only=True, default=None)
    note = serializers.SerializerMethodField()

    class Meta:
        model = ApplicationEvent
        fields = ["id", "from_status", "to_status", "action", "changed_by_role", "note", "created_at"]
        read_only_fields = fields

    def get_note(self, obj):
        return obj.note if obj.changed_by_id and obj.changed_by.role == "candidate" else ""


class EmployerEventSerializer(serializers.ModelSerializer):
    """Employer view: who did what, with the notes and details of each action."""
    changed_by_role = serializers.CharField(source="changed_by.role", read_only=True, default=None)
    changed_by_email = serializers.CharField(source="changed_by.email", read_only=True, default=None)

    class Meta:
        model = ApplicationEvent
        fields = ["id", "from_status", "to_status", "action", "changed_by_role",
                  "changed_by_email", "note", "metadata", "created_at"]
        read_only_fields = fields


class AdminEventSerializer(EmployerEventSerializer):
    """Admin audit view: adds the application, the user id and the IP address."""
    job = serializers.IntegerField(source="application.job_id", read_only=True)

    class Meta(EmployerEventSerializer.Meta):
        fields = ["id", "application", "job", "changed_by", "ip_address"] + EmployerEventSerializer.Meta.fields[:-1] + ["created_at"]
        read_only_fields = fields


# ------------------------------------------------------------ candidate views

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
                  "interview_at", "can_withdraw"]
        read_only_fields = fields

    def get_can_withdraw(self, obj):
        return wf.WITHDRAWN in wf.allowed_next(obj.status, "candidate")


class ApplicationDetailSerializer(ApplicationSerializer):
    """Candidate view of one application, with the full history.
    The internal rejection reason is never included."""
    history = ApplicationEventSerializer(many=True, read_only=True)
    resume_name = serializers.CharField(source="resume_original_name", read_only=True)

    class Meta(ApplicationSerializer.Meta):
        fields = ApplicationSerializer.Meta.fields + [
            "interview_mode", "interview_details", "shortlisted_at", "interview_scheduled_at",
            "rejected_at", "selected_at", "withdrawn_at",
            "cover_note", "resume_name", "resume_size", "profile_snapshot", "history"]
        read_only_fields = fields


# ------------------------------------------------------------ employer views

class ApplicantSerializer(serializers.ModelSerializer):
    """What an employer sees in the applicants list of their own job."""
    candidate_email = serializers.EmailField(source="candidate.user.email", read_only=True)
    candidate_skills = serializers.CharField(source="candidate.skills", read_only=True)
    candidate_experience_years = serializers.IntegerField(
        source="candidate.experience_years", read_only=True)
    candidate_location = serializers.CharField(source="candidate.location", read_only=True)
    is_locked = serializers.SerializerMethodField()

    class Meta:
        model = Application
        fields = ["id", "job", "candidate", "candidate_email", "candidate_skills",
                  "candidate_experience_years", "candidate_location", "status", "is_locked",
                  "ats_score", "applied_at", "status_updated_at", "interview_at"]
        read_only_fields = fields

    def get_is_locked(self, obj):
        return wf.is_locked(obj.status)


class EmployerApplicationDetailSerializer(ApplicantSerializer):
    """Employer view of one application: stage timestamps, interview, allowed next steps, audit log."""
    history = EmployerEventSerializer(many=True, read_only=True)
    job_title = serializers.CharField(source="job.title", read_only=True)
    resume_name = serializers.CharField(source="resume_original_name", read_only=True)
    allowed_next = serializers.SerializerMethodField()

    class Meta(ApplicantSerializer.Meta):
        fields = ApplicantSerializer.Meta.fields + [
            "job_title", "allowed_next", "shortlisted_at", "interview_scheduled_at", "rejected_at",
            "selected_at", "withdrawn_at", "interview_mode", "interview_details", "rejection_reason",
            "cover_note", "resume_name", "resume_size", "profile_snapshot", "history"]
        read_only_fields = fields

    def get_allowed_next(self, obj):
        return wf.allowed_next(obj.status, "employer")
