"""DEVELOPMENT ONLY - fill the database with fake jobs to try paging, filters and search.

    python manage.py seed_jobs --count 20000

Creates employers named "Seed Co 1..N" (login disabled) and jobs spread over the
last 120 days. Delete them again with:   python manage.py seed_jobs --clear
It refuses to run when DEBUG is False unless you add --force.
"""
import random
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.models import Employer, Role, User
from apps.jobs.models import Job, JobSkill
from apps.jobs.skills import split_skills

TITLES = ["Python Developer", "Backend Engineer", "Django Developer", "React Developer", "Data Analyst",
          "QA Engineer", "DevOps Engineer", "Full Stack Developer", "Machine Learning Engineer",
          "Support Executive", "Android Developer", "UI Designer", "Business Analyst", "Java Developer"]
LEVELS = ["", "Junior ", "Senior ", "Lead "]
SKILLS = ["python", "django", "flask", "sql", "postgresql", "mysql", "react", "javascript", "typescript", "node",
          "java", "spring", "docker", "kubernetes", "aws", "git", "linux", "rest api", "pandas", "numpy",
          "selenium", "figma", "excel", "power bi", "kotlin", "swift", "c++", "redis", "celery", "html", "css"]
CITIES = ["Kochi", "Bengaluru", "Chennai", "Hyderabad", "Pune", "Mumbai", "Delhi", "Kozhikode",
          "Thiruvananthapuram", "Coimbatore", "Remote", "Noida", "Gurugram", "Kolkata", "Ahmedabad"]
TEXT = ("We are looking for a motivated person to join our team. You will design, build and test "
        "features, work with other teams, write clean code and help us improve our product. ")


class Command(BaseCommand):
    help = "DEVELOPMENT ONLY: create many fake jobs, or remove them with --clear."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=5000)
        parser.add_argument("--employers", type=int, default=30)
        parser.add_argument("--featured", type=float, default=0.01, help="share of jobs that are featured")
        parser.add_argument("--closed", type=float, default=0.10, help="share of jobs that are closed")
        parser.add_argument("--clear", action="store_true", help="delete the seeded employers and their jobs")
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **o):
        if not settings.DEBUG and not o["force"]:
            raise CommandError("DEBUG is False. This command is for development. Use --force if you are sure.")
        if o["clear"]:
            n, _ = User.objects.filter(email__startswith="seed_employer_").delete()
            self.stdout.write(self.style.SUCCESS(f"Removed seeded users and their jobs ({n} rows)."))
            return

        rnd = random.Random(17)
        profiles = []
        for i in range(1, o["employers"] + 1):
            user = User.objects.filter(email=f"seed_employer_{i}@example.com").first()
            if user is None:
                user = User.objects.create_user(email=f"seed_employer_{i}@example.com", password=None,
                                                role=Role.EMPLOYER)
            Employer.objects.filter(user=user).update(company_name=f"Seed Co {i}", domain=f"seed{i}.example.com")
            profiles.append(Employer.objects.get(user=user))

        now = timezone.now()
        count = o["count"]
        field = Job._meta.get_field("posted_at")
        field.auto_now_add = False                 # so we can spread posted_at over past days
        try:
            for start in range(0, count, 2000):
                jobs = []
                for k in range(start, min(start + 2000, count)):
                    skills = rnd.sample(SKILLS, rnd.randint(2, 6))
                    lo = rnd.choice([0, 0, 1, 2, 3, 5])
                    has_pay = rnd.random() < 0.7
                    pay_lo = rnd.choice([200000, 300000, 450000, 600000, 900000, 1200000]) if has_pay else None
                    # older jobs first, so a higher id is a newer job, as in real life
                    posted = now - timedelta(days=120) + timedelta(seconds=(k + 1) * 120 * 86400 / count)
                    closed = rnd.random() < o["closed"]
                    jobs.append(Job(
                        employer=rnd.choice(profiles),
                        title=f"{rnd.choice(LEVELS)}{rnd.choice(TITLES)}",
                        description=TEXT * rnd.randint(1, 3) + f"Skills: {', '.join(skills)}.",
                        location=rnd.choice(CITIES), job_type=rnd.choice(Job.JobType.values),
                        skills_required=", ".join(skills), min_experience=lo,
                        max_experience=lo + rnd.randint(1, 4) if rnd.random() < 0.6 else None,
                        salary_min=pay_lo, salary_max=pay_lo + rnd.choice([100000, 300000, 600000]) if has_pay else None,
                        salary_currency="USD" if has_pay and rnd.random() < 0.05 else "INR",
                        status=Job.Status.CLOSED if closed else Job.Status.OPEN,
                        closed_at=posted if closed else None,
                        featured_until=(now + timedelta(days=rnd.randint(1, 30)))
                        if not closed and rnd.random() < o["featured"] else None,
                        posted_at=posted))
                created = Job.objects.bulk_create(jobs)        # bulk_create skips the skills signal ...
                tags = [JobSkill(job=j, name=n) for j in created for n in split_skills(j.skills_required)]
                JobSkill.objects.bulk_create(tags, batch_size=5000)       # ... so we add them here
                self.stdout.write(f"  {min(start + 2000, count)} / {count}")
        finally:
            field.auto_now_add = True
        self.stdout.write(self.style.SUCCESS(f"Created {count} jobs for {len(profiles)} employers."))
