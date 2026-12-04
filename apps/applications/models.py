import os
import uuid

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


def snapshot_upload_path(instance, filename):
    """application_resumes/job_<id>/candidate_<id>_<date-time>_<random>.<ext>

    The name is built by the server. Nothing the user typed is used.
    """
    ext = os.path.splitext(filename)[1].lower()
    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    return (f"application_resumes/job_{instance.job_id}/"
            f"candidate_{instance.candidate_id}_{stamp}_{uuid.uuid4().hex[:8]}{ext}")


class Application(models.Model):
    class Status(models.TextChoices):
        APPLIED = "applied", "Applied"
        SHORTLISTED = "shortlisted", "Shortlisted"
        REJECTED = "rejected", "Rejected"
        INTERVIEW = "interview", "Interview"
        HIRED = "hired", "Hired"
        WITHDRAWN = "withdrawn", "Withdrawn"

    # Who may move an application where. Hired, rejected and withdrawn are final.
    TRANSITIONS = {
        "applied": ("shortlisted", "rejected", "withdrawn"),
        "shortlisted": ("interview", "rejected", "withdrawn"),
        "interview": ("hired", "rejected", "withdrawn"),
        "hired": (),
        "rejected": (),
        "withdrawn": (),
    }
    EMPLOYER_STATUSES = ("shortlisted", "interview", "rejected", "hired")

    job = models.ForeignKey(
        "jobs.Job", on_delete=models.CASCADE, related_name="applications")
    candidate = models.ForeignKey(
        "accounts.Candidate", on_delete=models.CASCADE, related_name="applications")
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.APPLIED)
    ats_score = models.FloatField(null=True, blank=True)
    applied_at = models.DateTimeField(auto_now_add=True)
    status_updated_at = models.DateTimeField(null=True, blank=True)
    cover_note = models.TextField(blank=True, max_length=1000)

    # Day 18 - resume snapshot: a private copy of the resume as it was at the
    # moment of applying. A later replacement or deletion of the candidate's
    # resume never changes what the employer reviews.
    resume_snapshot = models.FileField(upload_to=snapshot_upload_path, blank=True)
    resume_original_name = models.CharField(max_length=255, blank=True)
    resume_size = models.PositiveIntegerField(null=True, blank=True)
    resume_hash = models.CharField(max_length=64, blank=True)
    # candidate details as they were when applying
    profile_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["job", "candidate"], name="unique_application")
        ]
        # Day 14 - each index matches a real query
        indexes = [
            # employer's applicants: WHERE job_id=? AND status=?
            models.Index(fields=["job", "status"], name="app_job_status_idx"),
            # candidate's own list: WHERE candidate_id=? ORDER BY applied_at DESC
            models.Index(fields=["candidate", "-applied_at", "-id"], name="app_cand_applied_idx"),
        ]

    def __str__(self):
        return f"{self.candidate} -> {self.job.title}"


class ApplicationEvent(models.Model):
    """One row per change of status. Application history = these rows in order."""
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=15, blank=True)     # empty for the first row
    to_status = models.CharField(max_length=15, choices=Application.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["application", "created_at"], name="appevent_app_time_idx")]

    def __str__(self):
        return f"{self.application_id}: {self.from_status or '-'} -> {self.to_status}"


@receiver(post_delete, sender=Application)
def delete_snapshot_file(sender, instance, **kwargs):
    """No orphan files: removing an application removes its resume copy."""
    if instance.resume_snapshot:
        instance.resume_snapshot.storage.delete(instance.resume_snapshot.name)
