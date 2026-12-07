"""Day 20 - employer dashboard tests.

Run with:  python manage.py test apps.applications.tests_dashboard
Applications are created straight in the database (no resume upload needed), so the
tests stay fast; the status rules themselves are tested in tests_ats.py.
"""
from datetime import timedelta

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.jobs.models import Job

from .models import Application, ApplicationEvent
from .tests_applications import ApplicationBase, body


class DashBase(ApplicationBase):
    def setUp(self):
        super().setUp()
        self.cand3 = self.make_candidate("c3@z.com", "9000000003", "Python, Flask", "Mumbai", 6)
        self.cand4 = self.make_candidate("c4@z.com", "9000000004", "Java, Spring", "Kochi", 1)
        self.job3 = Job.objects.create(employer=self.emp1.employer_profile, title="Data Analyst",
                                       description="SQL and dashboards", location="Goa")
        self.other_job = Job.objects.create(employer=self.emp2.employer_profile, title="Other Co Job",
                                            description="Not yours", location="Delhi")
        self.login(self.emp1)

    def make_candidate(self, email, phone, skills, location, years):
        user = User.objects.create_user(email=email, password=self.pw, role=Role.CANDIDATE, phone=phone)
        p = user.candidate_profile
        p.skills, p.location, p.experience_years = skills, location, years
        p.save()
        return user

    def login(self, user):
        cache.clear()                              # the login throttle is not what these tests are about
        super().login(user)

    def mk(self, job, cand, status="applied", score=None, days_ago=0, **extra):
        a = Application.objects.create(job=job, candidate=cand.candidate_profile, status=status,
                                       ats_score=score, **extra)
        Application.objects.filter(pk=a.pk).update(applied_at=timezone.now() - timedelta(days=days_ago, minutes=1))
        a.refresh_from_db()
        return a

    def get(self, name, args=(), **params):
        return self.client.get(reverse(name, args=args), params)

    def results(self, r):
        self.assertEqual(r.status_code, 200, r.content)
        return body(r)["results"] if "results" in body(r) else body(r)

    def count(self, r):
        self.assertEqual(r.status_code, 200, r.content)
        return body(r)["count"]


# ---------------------------------------------------------------- overview

class OverviewTests(DashBase):
    def test_numbers_and_shortlist_ratio(self):
        self.mk(self.job, self.cand, "applied")
        self.mk(self.job, self.cand2, "shortlisted", shortlisted_at=timezone.now())
        self.mk(self.job2, self.cand3, "interview_scheduled", interview_at=timezone.now() + timedelta(days=2))
        self.mk(self.job2, self.cand4, "rejected", shortlisted_at=timezone.now())        # was shortlisted, then rejected
        d = body(self.get("dashboard"))
        self.assertEqual(d["jobs"], {"total": 3, "open": 3, "closed": 0})
        a = d["applications"]
        self.assertEqual(a["applications"], 4)
        self.assertEqual(a["by_stage"]["applied"], 1)
        self.assertEqual(a["by_stage"]["rejected"], 1)
        self.assertEqual(a["funnel"], {"applied": 4, "shortlisted": 3, "interview_scheduled": 1, "selected": 0})
        self.assertEqual(a["shortlist_ratio"], {"count": 3, "total": 4, "ratio": 0.75, "percent": 75.0})
        self.assertEqual(a["interview_ratio"]["percent"], 33.3)                    # 1 interview of 3 shortlisted
        self.assertEqual(a["rejection_rate"]["count"], 1)
        self.assertEqual(a["open"], 3)

    def test_empty_dashboard_has_zero_ratios_not_errors(self):
        d = body(self.get("dashboard"))
        self.assertEqual(d["applications"]["applications"], 0)
        self.assertEqual(d["applications"]["shortlist_ratio"], {"count": 0, "total": 0, "ratio": 0.0, "percent": 0.0})
        self.assertEqual(d["recent_applications"], [])
        self.assertEqual(d["top_jobs"], [])

    def test_job_counts_include_closed_jobs(self):
        Job.objects.filter(pk=self.job2.pk).update(status="closed")
        self.assertEqual(body(self.get("dashboard"))["jobs"], {"total": 3, "open": 2, "closed": 1})

    def test_recent_upcoming_and_attention_lists(self):
        old = self.mk(self.job, self.cand, "applied", days_ago=10)
        newest = self.mk(self.job, self.cand2, "applied", days_ago=0)
        soon = self.mk(self.job2, self.cand3, "interview_scheduled", interview_at=timezone.now() + timedelta(days=1))
        past = self.mk(self.job2, self.cand4, "interview_scheduled", interview_at=timezone.now() - timedelta(days=1))   # already happened
        d = body(self.get("dashboard"))
        self.assertEqual(d["recent_applications"][0]["id"], past.pk)               # newest first (ties: highest id)
        self.assertEqual([r["id"] for r in d["upcoming_interviews"]], [soon.pk])
        self.assertEqual(d["needs_attention"]["unreviewed_applications"], 1)       # only `old` is over 3 days
        self.assertEqual(d["needs_attention"]["open_jobs_without_applicants"], 1)  # job3
        self.assertEqual(d["last_7_days"]["applications"], 3)
        self.assertEqual({r["id"] for r in d["top_jobs"]}, {self.job.pk, self.job2.pk})
        self.assertIn(old.pk, [r["id"] for r in d["recent_applications"]])
        self.assertIn(newest.pk, [r["id"] for r in d["recent_applications"]])

    def test_only_my_data_and_no_deactivated_candidates(self):
        self.mk(self.job, self.cand)
        gone = self.mk(self.job, self.cand2)
        self.mk(self.other_job, self.cand3)
        profile = self.cand2.candidate_profile
        profile.is_deleted = True
        profile.save()
        d = body(self.get("dashboard"))
        self.assertEqual(d["applications"]["applications"], 1)
        self.assertNotIn(gone.pk, [r["id"] for r in d["recent_applications"]])
        self.login(self.emp2)
        d2 = body(self.get("dashboard"))
        self.assertEqual(d2["applications"]["applications"], 1)
        self.assertEqual(d2["jobs"]["total"], 1)
        self.assertEqual([r["job_title"] for r in d2["recent_applications"]], ["Other Co Job"])

    def test_fixed_number_of_queries(self):
        self.mk(self.job, self.cand)
        with CaptureQueriesContext(connection) as small:
            self.get("dashboard")
        for i, u in enumerate((self.cand2, self.cand3, self.cand4)):
            for j in (self.job, self.job2, self.job3):
                self.mk(j, u, "shortlisted" if i else "applied")
        with CaptureQueriesContext(connection) as large:
            self.get("dashboard")
        self.assertEqual(len(small), len(large))


# ---------------------------------------------------------------- jobs

class DashboardJobsTests(DashBase):
    def test_each_job_has_its_numbers(self):
        self.mk(self.job, self.cand, "applied", days_ago=20)
        self.mk(self.job, self.cand2, "shortlisted", shortlisted_at=timezone.now())
        self.mk(self.job, self.cand3, "selected", shortlisted_at=timezone.now())
        rows = {r["id"]: r for r in self.results(self.get("dashboard-jobs"))}
        s = rows[self.job.pk]["stats"]
        self.assertEqual(s["applications"], 3)
        self.assertEqual(s["by_stage"]["selected"], 1)
        self.assertEqual(s["shortlisted"]["count"], 2)
        self.assertEqual(s["shortlisted"]["percent"], 66.7)
        self.assertEqual(s["new_last_7_days"], 2)
        self.assertEqual(s["open_applications"], 2)
        self.assertIsNotNone(s["latest_application_at"])
        self.assertEqual(rows[self.job3.pk]["stats"]["applications"], 0)
        self.assertIsNone(rows[self.job3.pk]["stats"]["latest_application_at"])

    def test_only_own_jobs_open_and_closed(self):
        Job.objects.filter(pk=self.job2.pk).update(status="closed")
        ids = {r["id"] for r in self.results(self.get("dashboard-jobs"))}
        self.assertEqual(ids, {self.job.pk, self.job2.pk, self.job3.pk})
        self.assertNotIn(self.other_job.pk, ids)

    def test_filter_search_ordering_and_paging(self):
        self.mk(self.job, self.cand)
        self.mk(self.job, self.cand2)
        self.mk(self.job2, self.cand3)
        Job.objects.filter(pk=self.job3.pk).update(status="closed")
        self.assertEqual(self.count(self.get("dashboard-jobs", status="closed")), 1)
        self.assertEqual(self.get("dashboard-jobs", status="bogus").status_code, 400)
        self.assertEqual(self.count(self.get("dashboard-jobs", search="django")), 1)
        self.assertEqual(self.count(self.get("dashboard-jobs", search="goa")), 1)
        first = self.results(self.get("dashboard-jobs", ordering="-n_total"))[0]
        self.assertEqual(first["id"], self.job.pk)
        page = self.get("dashboard-jobs", page_size=2)
        self.assertEqual(len(body(page)["results"]), 2)
        self.assertEqual(body(page)["count"], 3)

    def test_job_list_uses_a_fixed_number_of_queries(self):
        self.mk(self.job, self.cand)
        with CaptureQueriesContext(connection) as small:
            self.get("dashboard-jobs")
        for i in range(6):
            j = Job.objects.create(employer=self.emp1.employer_profile, title=f"J{i}", description="d", location="Pune")
            self.mk(j, self.cand2)
        with CaptureQueriesContext(connection) as large:
            self.get("dashboard-jobs")
        self.assertEqual(len(small), len(large))

    def test_job_detail(self):
        a = self.mk(self.job, self.cand)
        d = body(self.get("dashboard-job", [self.job.pk]))
        self.assertEqual(d["id"], self.job.pk)
        self.assertEqual(d["stats"]["applications"], 1)
        self.assertEqual([r["id"] for r in d["recent_applicants"]], [a.pk])
        self.assertEqual(d["job"]["title"], "Django Dev")
        self.assertEqual(self.get("dashboard-job", [self.other_job.pk]).status_code, 404)
        self.assertEqual(self.get("dashboard-job", [99999]).status_code, 404)

    def test_editing_a_job_uses_the_day_16_endpoint_and_shows_in_the_dashboard(self):
        r = self.client.patch(reverse("employer-job-detail", args=[self.job.pk]), {"title": "Senior Django Dev"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(body(self.get("dashboard-job", [self.job.pk]))["title"], "Senior Django Dev")
        self.login(self.emp2)
        r = self.client.patch(reverse("employer-job-detail", args=[self.job.pk]), {"title": "Hacked"}, format="json")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(Job.objects.get(pk=self.job.pk).title, "Senior Django Dev")


# ---------------------------------------------------------------- close hiring

class CloseHiringTests(DashBase):
    def close(self, job=None, **data):
        return self.client.post(reverse("dashboard-close-hiring", args=[(job or self.job).pk]), data, format="json")

    def test_close_hiring_closes_the_job(self):
        r = self.close()
        self.assertEqual(r.status_code, 200, r.content)
        d = body(r)
        self.assertEqual(d["job"]["status"], "closed")
        self.assertEqual((d["rejected"], d["skipped"]), (0, 0))
        job = Job.objects.get(pk=self.job.pk)
        self.assertEqual(job.status, "closed")
        self.assertIsNotNone(job.closed_at)

    def test_without_reject_pending_applications_are_untouched(self):
        a = self.mk(self.job, self.cand, "applied")
        self.close()
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")

    def test_reject_pending_rejects_only_open_stages(self):
        a = self.mk(self.job, self.cand, "applied")
        b = self.mk(self.job, self.cand2, "shortlisted")
        c = self.mk(self.job, self.cand3, "interview_scheduled", interview_at=timezone.now() + timedelta(days=2))
        keep_selected = self.mk(self.job, self.cand4, "selected")
        other_job = self.mk(self.job2, self.cand, "applied")
        r = self.close(reject_pending=True, reason="Position filled")
        self.assertEqual(body(r)["rejected"], 3)
        for app in (a, b, c):
            app.refresh_from_db()
            self.assertEqual(app.status, "rejected")
            self.assertEqual(app.rejection_reason, "Position filled")
            last = app.history.last()
            self.assertEqual((last.action, last.changed_by, last.metadata["close_hiring"]), ("reject", self.emp1, True))
        self.assertEqual(Application.objects.get(pk=keep_selected.pk).status, "selected")
        self.assertEqual(Application.objects.get(pk=other_job.pk).status, "applied")      # another job: untouched

    def test_default_reason_and_running_it_again(self):
        a = self.mk(self.job, self.cand, "applied")
        self.close(reject_pending=True)
        self.assertEqual(Application.objects.get(pk=a.pk).rejection_reason, "Hiring closed")
        again = self.close(reject_pending=True)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(body(again)["rejected"], 0)
        self.assertEqual(a.history.filter(action="reject").count(), 1)

    def test_closed_job_can_still_clear_its_pending_applications(self):
        self.client.post(reverse("employer-job-deactivate", args=[self.job.pk]))
        a = self.mk(self.job, self.cand, "applied")
        self.assertEqual(body(self.close(reject_pending=True))["rejected"], 1)
        self.assertEqual(Application.objects.get(pk=a.pk).status, "rejected")

    def test_reopen_with_the_day_16_endpoint(self):
        self.close()
        r = self.client.post(reverse("employer-job-activate", args=[self.job.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Job.objects.get(pk=self.job.pk).status, "open")

    def test_closed_job_disappears_for_candidates(self):
        self.close()
        self.login(self.cand)
        self.assertEqual(self.client.get(reverse("job-detail", args=[self.job.pk])).status_code, 404)

    def test_ownership_and_roles(self):
        a = self.mk(self.job, self.cand, "applied")
        self.login(self.emp2)
        self.assertEqual(self.close(reject_pending=True).status_code, 404)
        for user in (self.cand, self.admin):
            self.login(user)
            self.assertEqual(self.close().status_code, 403)
        self.client.credentials()
        self.assertEqual(self.close().status_code, 401)
        self.assertEqual(Job.objects.get(pk=self.job.pk).status, "open")
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")

    def test_deactivated_employer_cannot_close(self):
        p = self.emp1.employer_profile
        p.is_deleted = True
        p.save()
        self.assertEqual(self.close().status_code, 403)


# ---------------------------------------------------------------- applicants

class ApplicantsTests(DashBase):
    def setUp(self):
        super().setUp()
        self.a1 = self.mk(self.job, self.cand, "applied", 40, days_ago=10)                      # Python, Django, Kochi, 3y
        self.a2 = self.mk(self.job, self.cand2, "shortlisted", 70, days_ago=5)
        self.a3 = self.mk(self.job2, self.cand3, "interview_scheduled", 85, days_ago=2,
                          interview_at=timezone.now() + timedelta(days=3))                     # Python, Flask, Mumbai, 6y
        self.a4 = self.mk(self.job2, self.cand4, "rejected", 20, days_ago=1)                    # Java, Spring, Kochi, 1y
        self.foreign = self.mk(self.other_job, self.cand, "applied", 99)

    def ids(self, **params):
        return {r["id"] for r in self.results(self.get("dashboard-applicants", **params))}

    def test_lists_candidates_of_all_my_jobs_and_nobody_elses(self):
        r = self.get("dashboard-applicants")
        self.assertEqual(self.count(r), 4)
        self.assertNotIn(self.foreign.pk, self.ids())
        row = self.results(r)[0]
        self.assertEqual(row["id"], self.a4.pk)                                                 # newest first
        self.assertEqual(set(row), {"id", "job", "job_title", "candidate", "candidate_email", "candidate_skills",
                                    "candidate_experience_years", "candidate_location", "status", "is_locked",
                                    "ats_score", "applied_at", "status_updated_at", "interview_at"})

    def test_filter_by_one_or_more_ats_stages(self):
        self.assertEqual(self.ids(status="shortlisted"), {self.a2.pk})
        self.assertEqual(self.ids(status="applied,shortlisted"), {self.a1.pk, self.a2.pk})
        self.assertEqual(self.get("dashboard-applicants", status="applied,bogus").status_code, 400)
        self.assertEqual(self.ids(status="interview_scheduled,rejected"), {self.a3.pk, self.a4.pk})

    def test_filter_by_job_score_experience_location_skill_and_dates(self):
        self.assertEqual(self.ids(job=self.job2.pk), {self.a3.pk, self.a4.pk})
        self.assertEqual(self.ids(min_score=60), {self.a2.pk, self.a3.pk})
        self.assertEqual(self.ids(min_score=30, max_score=80), {self.a1.pk, self.a2.pk})
        self.assertEqual(self.ids(experience_from=2, experience_to=5), {self.a1.pk})
        self.assertEqual(self.ids(location="kochi"), {self.a1.pk, self.a4.pk})
        self.assertEqual(self.ids(skill="python"), {self.a1.pk, self.a3.pk})
        day = lambda n: (timezone.now() - timedelta(days=n)).date().isoformat()
        self.assertEqual(self.ids(applied_after=day(6)), {self.a2.pk, self.a3.pk, self.a4.pk})
        self.assertEqual(self.ids(applied_before=day(6)), {self.a1.pk})
        self.assertEqual(self.ids(interview_after=day(0)), {self.a3.pk})

    def test_another_employers_job_id_gives_an_empty_list_not_their_data(self):
        self.assertEqual(self.count(self.get("dashboard-applicants", job=self.other_job.pk)), 0)

    def test_reversed_ranges_are_a_400(self):
        for params in ({"min_score": 90, "max_score": 10}, {"experience_from": 9, "experience_to": 1},
                       {"applied_after": "2026-12-01", "applied_before": "2026-01-01"}):
            self.assertEqual(self.get("dashboard-applicants", **params).status_code, 400, params)

    def test_search_candidates(self):
        self.assertEqual(self.ids(search="flask"), {self.a3.pk})
        self.assertEqual(self.ids(search="mumbai"), {self.a3.pk})
        self.assertEqual(self.ids(search="c2@z.com"), {self.a2.pk})
        self.assertEqual(self.ids(search="QA Engineer"), {self.a3.pk, self.a4.pk})
        self.assertEqual(self.ids(search="nothing-matches-this"), set())

    def test_ordering_and_paging(self):
        by_score = [r["id"] for r in self.results(self.get("dashboard-applicants", ordering="-ats_score"))]
        self.assertEqual(by_score, [self.a3.pk, self.a2.pk, self.a1.pk, self.a4.pk])
        by_exp = [r["id"] for r in self.results(self.get("dashboard-applicants", ordering="-candidate__experience_years"))]
        self.assertEqual(by_exp[0], self.a3.pk)
        page = body(self.get("dashboard-applicants", page_size=2))
        self.assertEqual((len(page["results"]), page["count"]), (2, 4))
        self.assertEqual(self.get("dashboard-applicants", ordering="candidate__user__password").status_code, 200)   # unknown ordering is ignored

    def test_deactivated_candidates_are_hidden(self):
        p = self.cand2.candidate_profile
        p.is_deleted = True
        p.save()
        self.assertNotIn(self.a2.pk, self.ids())

    def test_the_job_applicant_list_has_the_same_filters(self):
        r = self.client.get(reverse("job-applicants", args=[self.job.pk]), {"status": "applied,shortlisted", "experience_from": 2})
        self.assertEqual(self.count(r), 1)
        self.assertEqual(body(r)["results"][0]["id"], self.a1.pk)               # the 3-year candidate
        r = self.client.get(reverse("job-applicants", args=[self.job.pk]), {"status": "applied,shortlisted"})
        self.assertEqual(self.count(r), 2)
        self.assertEqual(self.client.get(reverse("job-applicants", args=[self.other_job.pk])).status_code, 404)

    def test_applicant_list_uses_a_fixed_number_of_queries(self):
        with CaptureQueriesContext(connection) as small:
            self.get("dashboard-applicants")
        for i in range(8):
            u = self.make_candidate(f"x{i}@z.com", f"91000000{i:02d}", "Go", "Pune", i)
            self.mk(self.job, u)
        with CaptureQueriesContext(connection) as large:
            self.get("dashboard-applicants", page_size=50)
        self.assertEqual(len(small), len(large))


class BoardTests(DashBase):
    def test_board_has_one_column_per_stage(self):
        a = self.mk(self.job, self.cand, "applied", days_ago=3)
        b = self.mk(self.job, self.cand2, "applied", days_ago=1)
        c = self.mk(self.job, self.cand3, "shortlisted")
        d = body(self.get("dashboard-board", [self.job.pk]))
        self.assertEqual([col["stage"] for col in d["columns"]],
                         ["applied", "shortlisted", "interview_scheduled", "rejected", "selected", "withdrawn"])
        cols = {col["stage"]: col for col in d["columns"]}
        self.assertEqual(cols["applied"]["count"], 2)
        self.assertEqual([x["id"] for x in cols["applied"]["applicants"]], [b.pk, a.pk])    # newest first
        self.assertEqual(cols["shortlisted"]["count"], 1)
        self.assertEqual(cols["selected"], {"stage": "selected", "count": 0, "applicants": []})
        self.assertEqual(d["total"], 3)

    def test_limit_caps_each_column_but_not_the_count(self):
        for u in (self.cand, self.cand2, self.cand3, self.cand4):
            self.mk(self.job, u, "applied")
        d = body(self.get("dashboard-board", [self.job.pk], limit=2))
        applied = [c for c in d["columns"] if c["stage"] == "applied"][0]
        self.assertEqual((applied["count"], len(applied["applicants"])), (4, 2))
        for bad in ("0", "21", "abc"):
            self.assertEqual(self.get("dashboard-board", [self.job.pk], limit=bad).status_code, 400, bad)

    def test_other_employers_board_is_404(self):
        self.assertEqual(self.get("dashboard-board", [self.other_job.pk]).status_code, 404)


# ---------------------------------------------------------------- bulk

class BulkTests(DashBase):
    def bulk(self, ids, action, **extra):
        return self.client.post(reverse("dashboard-bulk-status"),
                                {"application_ids": ids, "action": action, **extra}, format="json")

    def test_bulk_shortlist(self):
        apps = [self.mk(self.job, u) for u in (self.cand, self.cand2, self.cand3)]
        r = self.bulk([a.pk for a in apps], "shortlist")
        self.assertEqual(r.status_code, 200, r.content)
        d = body(r)
        self.assertEqual((d["requested"], d["succeeded"], d["failed"]), (3, 3, 0))
        self.assertTrue(all(x["ok"] and x["status"] == "shortlisted" for x in d["results"]))
        for a in apps:
            a.refresh_from_db()
            self.assertEqual(a.status, "shortlisted")
            last = a.history.last()
            self.assertEqual((last.action, last.metadata.get("bulk"), last.changed_by, last.ip_address),
                             ("shortlist", True, self.emp1, "127.0.0.1"))

    def test_bulk_reject_needs_a_reason(self):
        a = self.mk(self.job, self.cand)
        self.assertEqual(self.bulk([a.pk], "reject").status_code, 400)
        self.assertEqual(self.bulk([a.pk], "reject", reason="no").status_code, 400)
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")
        r = self.bulk([a.pk], "reject", reason="Position filled")
        self.assertEqual(body(r)["succeeded"], 1)
        self.assertEqual(Application.objects.get(pk=a.pk).rejection_reason, "Position filled")

    def test_each_application_is_judged_on_its_own(self):
        ok = self.mk(self.job, self.cand, "applied")
        locked = self.mk(self.job, self.cand2, "selected")
        wrong_step = self.mk(self.job, self.cand3, "shortlisted")
        foreign = self.mk(self.other_job, self.cand4, "applied")
        r = self.bulk([ok.pk, locked.pk, foreign.pk, 99999, wrong_step.pk], "select")
        d = body(r)
        self.assertEqual((d["requested"], d["succeeded"], d["failed"]), (5, 0, 5))
        by_id = {x["id"]: x for x in d["results"]}
        self.assertEqual(by_id[ok.pk]["error_code"], "invalid_transition")
        self.assertEqual(by_id[locked.pk]["error_code"], "stage_locked")
        self.assertEqual(by_id[wrong_step.pk]["error_code"], "invalid_transition")
        self.assertEqual(by_id[foreign.pk]["error_code"], "not_found")
        self.assertEqual(by_id[99999]["error_code"], "not_found")
        self.assertEqual(by_id[foreign.pk]["message"], by_id[99999]["message"])     # no hint that it exists
        self.assertEqual(Application.objects.get(pk=foreign.pk).status, "applied")

    def test_a_failure_does_not_block_the_others(self):
        a = self.mk(self.job, self.cand, "applied")
        locked = self.mk(self.job, self.cand2, "rejected")
        b = self.mk(self.job, self.cand3, "applied")
        d = body(self.bulk([a.pk, locked.pk, b.pk], "shortlist"))
        self.assertEqual((d["succeeded"], d["failed"]), (2, 1))
        self.assertEqual(Application.objects.get(pk=a.pk).status, "shortlisted")
        self.assertEqual(Application.objects.get(pk=b.pk).status, "shortlisted")
        self.assertEqual(Application.objects.get(pk=locked.pk).status, "rejected")
        self.assertEqual(locked.history.count(), 0)

    def test_input_limits(self):
        a = self.mk(self.job, self.cand)
        self.assertEqual(self.bulk([], "shortlist").status_code, 400)
        self.assertEqual(self.bulk([a.pk, a.pk], "shortlist").status_code, 400)
        self.assertEqual(self.bulk(list(range(1, 52)), "shortlist").status_code, 400)
        self.assertEqual(self.bulk([a.pk], "withdraw").status_code, 400)
        self.assertEqual(self.bulk([a.pk], "hire").status_code, 400)
        self.assertEqual(self.bulk(["x"], "shortlist").status_code, 400)
        self.assertEqual(self.bulk([0], "shortlist").status_code, 400)
        self.assertEqual(self.client.post(reverse("dashboard-bulk-status"), {}, format="json").status_code, 400)
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")

    def test_fifty_ids_are_allowed(self):
        a = self.mk(self.job, self.cand)
        d = body(self.bulk([a.pk] + list(range(10_000, 10_049)), "shortlist"))
        self.assertEqual((d["requested"], d["succeeded"], d["failed"]), (50, 1, 49))

    def test_roles_and_deactivated_employer(self):
        a = self.mk(self.job, self.cand)
        for user in (self.cand, self.admin):
            self.login(user)
            self.assertEqual(self.bulk([a.pk], "shortlist").status_code, 403)
        self.client.credentials()
        self.assertEqual(self.bulk([a.pk], "shortlist").status_code, 401)
        self.login(self.emp1)
        p = self.emp1.employer_profile
        p.is_deleted = True
        p.save()
        self.assertEqual(self.bulk([a.pk], "shortlist").status_code, 403)
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")

    def test_other_employer_cannot_bulk_change_my_applications(self):
        a = self.mk(self.job, self.cand)
        self.login(self.emp2)
        d = body(self.bulk([a.pk], "shortlist"))
        self.assertEqual(d["results"][0]["error_code"], "not_found")
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")


# ---------------------------------------------------------------- analytics

class AnalyticsTests(DashBase):
    def test_application_counts_and_shortlist_ratio(self):
        self.mk(self.job, self.cand, "applied", days_ago=1)
        self.mk(self.job, self.cand2, "shortlisted", days_ago=2, shortlisted_at=timezone.now())
        self.mk(self.job2, self.cand3, "selected", days_ago=40, shortlisted_at=timezone.now())      # old
        self.mk(self.job2, self.cand4, "rejected", days_ago=3)
        d = body(self.get("dashboard-analytics"))
        self.assertEqual(d["period_days"], 30)
        self.assertEqual(d["all_time"]["applications"], 4)
        self.assertEqual(d["all_time"]["shortlist_ratio"]["count"], 2 + 0)         # shortlisted + selected(with time)
        self.assertEqual(d["all_time"]["shortlist_ratio"]["percent"], 50.0)
        self.assertEqual(d["period"]["applications"], 3)                           # the 40-day-old one is outside
        self.assertEqual(d["period"]["shortlist_ratio"]["count"], 1)
        self.assertEqual(d["period"]["by_stage"]["rejected"], 1)
        self.assertEqual(d["all_time"]["selection_ratio"]["count"], 1)
        self.assertIsNone(d["job"])

    def test_wider_window_includes_older_applications(self):
        self.mk(self.job, self.cand, days_ago=40)
        self.assertEqual(body(self.get("dashboard-analytics", days=30))["period"]["applications"], 0)
        self.assertEqual(body(self.get("dashboard-analytics", days=60))["period"]["applications"], 1)

    def test_no_data_means_zeroes(self):
        d = body(self.get("dashboard-analytics"))
        self.assertEqual(d["all_time"]["shortlist_ratio"], {"count": 0, "total": 0, "ratio": 0.0, "percent": 0.0})
        self.assertIsNone(d["average_hours_to_shortlist"])
        self.assertEqual(len(d["daily_applications"]), 30)
        self.assertTrue(all(x["applications"] == 0 for x in d["daily_applications"]))

    def test_average_hours_to_shortlist(self):
        now = timezone.now()
        a = self.mk(self.job, self.cand, "shortlisted", shortlisted_at=now)
        Application.objects.filter(pk=a.pk).update(applied_at=now - timedelta(hours=10))
        b = self.mk(self.job, self.cand2, "shortlisted", shortlisted_at=now)
        Application.objects.filter(pk=b.pk).update(applied_at=now - timedelta(hours=20))
        self.mk(self.job, self.cand3, "applied")                                   # never shortlisted: ignored
        self.assertEqual(body(self.get("dashboard-analytics"))["average_hours_to_shortlist"], 15.0)

    def test_daily_trend(self):
        self.mk(self.job, self.cand, days_ago=0)
        self.mk(self.job, self.cand2, days_ago=0)
        self.mk(self.job, self.cand3, days_ago=2)
        trend = body(self.get("dashboard-analytics", days=7))["daily_applications"]
        self.assertEqual(len(trend), 7)
        today = timezone.localdate()
        by_date = {x["date"]: x["applications"] for x in trend}
        self.assertEqual(by_date[today.isoformat()], 2)
        self.assertEqual(by_date[(today - timedelta(days=2)).isoformat()], 1)
        self.assertEqual(sum(by_date.values()), 3)
        self.assertEqual(len(body(self.get("dashboard-analytics", days=365))["daily_applications"]), 90)   # capped

    def test_narrow_to_one_job(self):
        self.mk(self.job, self.cand)
        self.mk(self.job2, self.cand2)
        self.mk(self.job2, self.cand3)
        d = body(self.get("dashboard-analytics", job=self.job2.pk))
        self.assertEqual(d["job"], self.job2.pk)
        self.assertEqual(d["all_time"]["applications"], 2)

    def test_foreign_job_is_404_and_bad_parameters_are_400(self):
        self.assertEqual(self.get("dashboard-analytics", job=self.other_job.pk).status_code, 404)
        self.assertEqual(self.get("dashboard-analytics", job=99999).status_code, 404)
        for params in ({"days": 0}, {"days": 366}, {"days": "abc"}, {"days": -5}, {"job": "abc"}, {"job": 0}):
            self.assertEqual(self.get("dashboard-analytics", **params).status_code, 400, params)

    def test_analytics_use_a_fixed_number_of_queries(self):
        self.mk(self.job, self.cand)
        with CaptureQueriesContext(connection) as small:
            self.get("dashboard-analytics")
        for u in (self.cand2, self.cand3, self.cand4):
            for j in (self.job, self.job2, self.job3):
                self.mk(j, u, "shortlisted", shortlisted_at=timezone.now())
        with CaptureQueriesContext(connection) as large:
            self.get("dashboard-analytics")
        self.assertEqual(len(small), len(large))

    def test_only_my_applications_are_counted(self):
        self.mk(self.job, self.cand)
        self.mk(self.other_job, self.cand2)
        self.assertEqual(body(self.get("dashboard-analytics"))["all_time"]["applications"], 1)
        self.login(self.emp2)
        self.assertEqual(body(self.get("dashboard-analytics"))["all_time"]["applications"], 1)


# ---------------------------------------------------------------- security

class SecurityTests(DashBase):
    def urls(self):
        return [reverse("dashboard"), reverse("dashboard-analytics"), reverse("dashboard-jobs"),
                reverse("dashboard-job", args=[self.job.pk]), reverse("dashboard-board", args=[self.job.pk]),
                reverse("dashboard-applicants")]

    def test_every_dashboard_page_is_for_employers_only(self):
        self.mk(self.job, self.cand)
        self.client.credentials()
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 401, url)
        for user in (self.cand, self.admin):
            self.login(user)
            for url in self.urls():
                self.assertEqual(self.client.get(url).status_code, 403, (user.role, url))

    def test_other_employer_sees_nothing_of_mine_anywhere(self):
        a = self.mk(self.job, self.cand, "applied", 50)
        self.login(self.emp2)
        self.assertEqual(self.get("dashboard-job", [self.job.pk]).status_code, 404)
        self.assertEqual(self.get("dashboard-board", [self.job.pk]).status_code, 404)
        self.assertEqual(self.get("dashboard-analytics", job=self.job.pk).status_code, 404)
        self.assertEqual(self.client.post(reverse("dashboard-close-hiring", args=[self.job.pk])).status_code, 404)
        payload = repr([self.get(n).json() for n in ("dashboard", "dashboard-jobs", "dashboard-applicants")])
        for secret in ("Django Dev", "c1@z.com", "Python, Django"):
            self.assertNotIn(secret, payload)
        self.assertEqual(Application.objects.get(pk=a.pk).status, "applied")

    def test_dashboard_is_read_only_apart_from_its_two_actions(self):
        for url in self.urls():
            for method in ("post", "put", "patch", "delete"):
                r = getattr(self.client, method)(url, {}, format="json")
                self.assertEqual(r.status_code, 405, (method, url))

    def test_rows_never_contain_private_fields(self):
        self.mk(self.job, self.cand)
        text = self.client.get(reverse("dashboard-applicants")).content.decode()
        for private in ("password", "9000000001", "resume_snapshot", "profile_snapshot", "rejection_reason"):
            self.assertNotIn(private, text)
