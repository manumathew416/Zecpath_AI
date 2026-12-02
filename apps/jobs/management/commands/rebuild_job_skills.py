"""Run ONCE after the Day 17 migration:   python manage.py rebuild_job_skills

Fills the JobSkill table for jobs that were posted before Day 17. After that the
table is kept in step automatically whenever a job is saved. Safe to run again.
"""
from django.core.management.base import BaseCommand

from apps.jobs.models import Job, sync_job_skills


class Command(BaseCommand):
    help = "Create the JobSkill rows for every existing job (safe to run again)."

    def handle(self, *args, **options):
        total = 0
        for job in Job.objects.only("id", "skills_required").iterator(chunk_size=500):
            sync_job_skills(job)
            total += 1
        self.stdout.write(self.style.SUCCESS(f"Skills checked for {total} jobs."))
