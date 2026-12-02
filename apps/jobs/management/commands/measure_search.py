"""Measure the job discovery queries.   python manage.py measure_search

For each request it calls the real view, then prints how many SQL queries ran,
how long the request took, and how the database plans the page query
(SEARCH ... USING INDEX = good, SCAN = reads the whole table).
Run   python manage.py seed_jobs --count 50000   first so there is data to measure.
"""
import base64
import re
import time

from django.core.management.base import BaseCommand
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import Role, User
from apps.jobs import views
from apps.jobs.models import Job

SCENARIOS = [
    # name,                       view,              query string
    ("list, page 1",              "JobListView",     ""),
    ("list, page 500",            "JobListView",     "page=500&page_size=10"),
    ("feed (cursor), page 1",     "JobFeedView",     ""),
    ("feed (cursor), deep page",  "JobFeedView",     "@deep"),
    ("job_type",                  "JobListView",     "job_type=internship"),
    ("job_type (two values)",     "JobListView",     "job_type=internship,contract"),
    ("skills any",                "JobListView",     "skills=python,django"),
    ("skills all",                "JobListView",     "skills=python,django,sql&skills_match=all"),
    ("experience (my years)",     "JobListView",     "experience=3"),
    ("experience range",          "JobListView",     "experience_from=0&experience_to=2"),
    ("salary range",              "JobListView",     "salary_from=400000&salary_to=900000"),
    ("location",                  "JobListView",     "location=kochi"),
    ("featured",                  "JobFeaturedView", ""),
    ("latest 7 days",             "JobLatestView",   "days=7"),
    ("search, one word",          "JobListView",     "search=django"),
    ("search, three words",       "JobListView",     "search=senior python kochi"),
    ("combined filters",          "JobListView",     "skills=python&job_type=full_time&experience=2&salary_from=300000&location=bengaluru"),
]


def plan_of(sql, params):
    with connection.cursor() as cur:
        cur.execute("EXPLAIN QUERY PLAN " + sql, params)
        rows = [r[-1] for r in cur.fetchall()]
    return "; ".join(re.sub(r"\s+", " ", r) for r in rows)


class Command(BaseCommand):
    help = "Print query count, time and query plan for the job listing and search requests."

    def handle(self, *args, **options):
        if connection.vendor != "sqlite":
            self.stdout.write("Query plans are printed for SQLite only; counts and times still work.")
        factory = APIRequestFactory()
        user, made = User.objects.get_or_create(
            email="measure_candidate@example.com", defaults={"role": Role.CANDIDATE})
        total = Job.objects.count()
        pivot = Job.objects.order_by("id").values_list("id", flat=True)[total // 2]
        deep = base64.b64encode(f"p={pivot}".encode()).decode()
        self.stdout.write(f"{total} jobs in the table\n")
        self.stdout.write(f"{'request':27} {'queries':>7} {'total ms':>9} {'count ms':>9} {'page ms':>8}   plan of the page query")
        for name, view, qs in SCENARIOS:
            qs = f"cursor={deep}" if qs == "@deep" else qs
            best, nq, sql, count_ms, page_ms = None, 0, None, 0.0, 0.0
            for _ in range(3):
                request = factory.get("/api/jobs/?" + qs, HTTP_HOST="localhost")
                force_authenticate(request, user=user)
                with CaptureQueriesContext(connection) as ctx:
                    t0 = time.perf_counter()
                    response = getattr(views, view).as_view()(request)
                    response.render()
                    ms = (time.perf_counter() - t0) * 1000
                if response.status_code != 200:
                    raise SystemExit(f"{name}: HTTP {response.status_code} {response.content[:200]}")
                if best is None or ms < best:
                    best, nq = ms, len(ctx)
                    # the page query is the SELECT that has the row limit, or the biggest one
                    pages = [q for q in ctx.captured_queries if "LIMIT" in q["sql"] and "COUNT(" not in q["sql"]]
                    counts = [q for q in ctx.captured_queries if "COUNT(" in q["sql"]]
                    sql = pages[-1]["sql"] if pages else None
                    page_ms = float(pages[-1]["time"]) * 1000 if pages else 0.0
                    count_ms = float(counts[0]["time"]) * 1000 if counts else 0.0
            plan = ""
            if sql and connection.vendor == "sqlite":
                plan = plan_of(sql, ())
            short = re.sub(r"SEARCH accounts_(employer|user) USING INTEGER PRIMARY KEY \(rowid=\?\)(; )?", "", plan).rstrip("; ")
            self.stdout.write(f"{name:27} {nq:7d} {best:9.1f} {count_ms:9.1f} {page_ms:8.1f}   {short}")
        if made:
            user.delete()
