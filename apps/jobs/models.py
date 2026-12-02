from django.db import models
from django.db.models import Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .skills import split_skills


class Job(models.Model):
    """A job post. One Employer has many Jobs (Employer -> Jobs, one-to-many)."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"          # active: candidates can see it and apply
        CLOSED = "closed", "Closed"    # deactivated: hidden from candidates, kept for records

    class JobType(models.TextChoices):
        FULL_TIME = "full_time", "Full time"
        PART_TIME = "part_time", "Part time"
        CONTRACT = "contract", "Contract"
        INTERNSHIP = "internship", "Internship"
        FREELANCE = "freelance", "Freelance"

    class Currency(models.TextChoices):
        INR = "INR", "Indian rupee"
        USD = "USD", "US dollar"
        EUR = "EUR", "Euro"
        GBP = "GBP", "Pound sterling"

    # --- who posted it -------------------------------------------------
    employer = models.ForeignKey(
        "accounts.Employer", on_delete=models.CASCADE, related_name="jobs")

    # --- what the job is -----------------------------------------------
    title = models.CharField(max_length=150)
    description = models.TextField()
    location = models.CharField(max_length=100)
    job_type = models.CharField(
        max_length=12, choices=JobType.choices, default=JobType.FULL_TIME)

    # --- what the candidate needs --------------------------------------
    skills_required = models.TextField(blank=True)             # "Python, Django, SQL"
    min_experience = models.PositiveIntegerField(default=0)    # years
    max_experience = models.PositiveIntegerField(null=True, blank=True)   # years, optional

    # --- pay (optional: many employers do not publish it) ---------------
    # Whole units per YEAR in salary_currency, e.g. 600000 = 6 lakh INR per year
    salary_min = models.PositiveIntegerField(null=True, blank=True)
    salary_max = models.PositiveIntegerField(null=True, blank=True)
    salary_currency = models.CharField(
        max_length=3, choices=Currency.choices, default=Currency.INR)

    # --- state and timestamps --------------------------------------------
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.OPEN)
    posted_at = models.DateTimeField(auto_now_add=True)         # created
    updated_at = models.DateTimeField(auto_now=True, null=True)  # last edit
    closed_at = models.DateTimeField(null=True, blank=True)     # when it was last deactivated

    # --- Day 17: featured jobs --------------------------------------------
    # One field instead of a flag + a date, so they can never disagree:
    # a job is featured while featured_until is in the future. Only an admin sets it.
    featured_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        # Day 14 - each index matches a real query (see DAY14 notes)
        indexes = [
            # public list: WHERE status='open' ORDER BY posted_at DESC
            models.Index(fields=["status", "-posted_at", "-id"], name="job_status_posted_idx"),
            # employer's own list: WHERE employer_id=? ORDER BY posted_at DESC
            models.Index(fields=["employer", "-posted_at", "-id"], name="job_employer_posted_idx"),
            # ---- Day 17 (each one was measured on 50,000 jobs, see the design document) ----
            # Counting public jobs: WHERE status='open' AND employer NOT IN (hidden ones).
            # Covers the query, so the database never reads the table rows.  25 ms -> 4 ms
            models.Index(fields=["status", "employer"], name="job_status_employer_idx"),
            # Same idea for the most used filter, job_type.                  45 ms -> 1 ms
            models.Index(fields=["status", "job_type", "employer"], name="job_status_type_idx"),
            # Cursor feed: WHERE status='open' AND id < ? ORDER BY id DESC. No sorting left. 7 ms -> 0.5 ms
            models.Index(fields=["status", "-id"], name="job_status_id_idx"),
            # Featured jobs are few, so only they are indexed (a small index, cheap to keep up to date)
            models.Index(fields=["featured_until"], condition=Q(featured_until__isnull=False),
                         name="job_featured_idx"),
        ]

    @property
    def is_active(self):
        return self.status == self.Status.OPEN

    @property
    def is_featured(self):
        return self.featured_until is not None and self.featured_until > timezone.now()

    def __str__(self):
        return f"{self.title} at {self.employer.company_name}"


class JobSkill(models.Model):
    """One row per skill of a job (Day 17), for fast "jobs that need X" searches.

    Kept in step with Job.skills_required automatically (see the signal below),
    so nobody has to write to this table by hand.
    """
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="skill_tags")
    name = models.CharField(max_length=50)             # always lower case

    class Meta:
        constraints = [
            # also gives an index on (job, name): "which skills does this job have?"
            models.UniqueConstraint(fields=["job", "name"], name="jobskill_job_name_uniq"),
        ]
        indexes = [
            # "which jobs need django?"  The filter and the suggestions use this one.
            models.Index(fields=["name", "job"], name="jobskill_name_job_idx"),
        ]

    def __str__(self):
        return self.name


def sync_job_skills(job, created=False):
    """Make the JobSkill rows match job.skills_required. Only changes what differs."""
    wanted = split_skills(job.skills_required)
    existing = set() if created else set(job.skill_tags.values_list("name", flat=True))
    stale = existing - set(wanted)
    if stale:
        job.skill_tags.filter(name__in=stale).delete()
    new = [JobSkill(job=job, name=n) for n in wanted if n not in existing]
    if new:
        JobSkill.objects.bulk_create(new)


@receiver(post_save, sender=Job)
def _keep_skills_in_step(sender, instance, created, raw=False, update_fields=None, **kwargs):
    if raw:                                    # loading fixtures
        return
    if update_fields is not None and "skills_required" not in update_fields:
        return                                 # e.g. activate / deactivate: skills did not change
    sync_job_skills(instance, created=created)
