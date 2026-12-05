"""Run once after `migrate` when upgrading from Day 18 to Day 19.

Day 18 used the stage names "interview" and "hired". Day 19 uses the names from the
ATS design: "interview_scheduled" and "selected". This renames them in existing rows
(applications and their history). It is safe to run twice.

    python manage.py migrate_ats_statuses
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.applications.models import Application, ApplicationEvent
from apps.applications import workflow as wf

RENAMES = {"interview": wf.INTERVIEW_SCHEDULED, "hired": wf.SELECTED}


class Command(BaseCommand):
    help = "Rename Day 18 stage names (interview, hired) to the Day 19 names."

    @transaction.atomic
    def handle(self, *args, **options):
        total = 0
        for old, new in RENAMES.items():
            n = Application.objects.filter(status=old).update(status=new)
            ApplicationEvent.objects.filter(from_status=old).update(from_status=new)
            ApplicationEvent.objects.filter(to_status=old).update(to_status=new)
            total += n
            self.stdout.write(f"{old} -> {new}: {n} application(s)")
        # history rows written on Day 18 have no action name
        for stage, action in wf.ACTION_FOR_STAGE.items():
            ApplicationEvent.objects.filter(action="", to_status=stage).update(action=action)
        self.stdout.write(self.style.SUCCESS(f"Done. {total} application(s) renamed."))
