"""Day 16 - Job model and employer job APIs.

Run with:  python manage.py test apps.jobs
Covers: the Job model, create / edit / activate / deactivate, validation,
"only employers" and "only the owner" security, and the list filters.
"""
import time

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.models import Employer, Role, User
from apps.applications.models import Application
from apps.jobs.models import Job

PW = "Str0ng#Pass99"
VALID = {
    "title": "Python Backend Developer",
    "description": "Build and maintain REST APIs with Django for our hiring platform.",
    "location": "Kochi",
    "skills_required": "Python, Django, SQL",
    "min_experience": 1,
}


class Base(APITestCase):
    def setUp(self):
        cache.clear()
        self.client.raise_request_exception = False
        self.admin = User.objects.create_superuser(email="admin@z.com", password=PW)
        self.emp1 = User.objects.create_user(email="e1@z.com", password=PW, role=Role.EMPLOYER)
        self.emp2 = User.objects.create_user(email="e2@z.com", password=PW, role=Role.EMPLOYER)
        self.cand = User.objects.create_user(email="c1@z.com", password=PW, role=Role.CANDIDATE)
        for e, name in ((self.emp1, "Alpha Tech"), (self.emp2, "Beta Soft")):
            Employer.objects.filter(user=e).update(company_name=name, domain="x.com")

    def login(self, user):
        r = self.client.post(reverse("login"), {"email": user.email, "password": PW}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['data']['access']}")

    def anon(self):
        self.client.credentials()

    def profile(self, user):
        return Employer.objects.get(user=user)

    def make_job(self, user=None, **kw):
        data = dict(title="Django Developer", description="Build APIs with Django and DRF.",
                    location="Kochi", skills_required="Python, Django")
        data.update(kw)
        return Job.objects.create(employer=self.profile(user or self.emp1), **data)

    def post_job(self, **override):
        body = {**VALID, **override}
        return self.client.post(reverse("employer-jobs"), body, format="json")


# ---------------------------------------------------------------------
# 1. the Job model
# ---------------------------------------------------------------------
class JobModelTests(Base):
    def test_defaults(self):
        job = self.make_job()
        self.assertEqual(job.status, Job.Status.OPEN)
        self.assertTrue(job.is_active)
        self.assertEqual(job.job_type, Job.JobType.FULL_TIME)
        self.assertEqual(job.salary_currency, "INR")
        self.assertIsNone(job.salary_min)
        self.assertIsNone(job.salary_max)
        self.assertIsNone(job.max_experience)
        self.assertIsNone(job.closed_at)
        self.assertIsNotNone(job.posted_at)
        self.assertIsNotNone(job.updated_at)

    def test_one_employer_has_many_jobs(self):
        self.make_job()
        self.make_job(title="Second job")
        self.make_job(self.emp2, title="Other company")
        self.assertEqual(self.profile(self.emp1).jobs.count(), 2)
        self.assertEqual(self.profile(self.emp2).jobs.count(), 1)

    def test_deleting_the_employer_removes_their_jobs(self):
        self.make_job()
        self.emp1.delete()
        self.assertEqual(Job.objects.count(), 0)

    def test_updated_at_moves_but_posted_at_does_not(self):
        job = self.make_job()
        first_posted, first_updated = job.posted_at, job.updated_at
        time.sleep(0.01)
        job.title = "Changed"
        job.save()
        job.refresh_from_db()
        self.assertEqual(job.posted_at, first_posted)
        self.assertGreater(job.updated_at, first_updated)

    def test_choices_cover_real_job_types(self):
        self.assertEqual(set(Job.JobType.values),
                         {"full_time", "part_time", "contract", "internship", "freelance"})


# ---------------------------------------------------------------------
# 2. create
# ---------------------------------------------------------------------
class CreateJobTests(Base):
    def test_employer_creates_a_job(self):
        self.login(self.emp1)
        r = self.post_job(job_type="internship", salary_min=300000, salary_max=500000,
                          max_experience=3)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()["data"]
        self.assertEqual(d["employer"], self.profile(self.emp1).pk)
        self.assertEqual(d["company_name"], "Alpha Tech")
        self.assertEqual((d["job_type"], d["status"]), ("internship", "open"))
        self.assertEqual((d["salary_min"], d["salary_max"], d["salary_currency"]),
                         (300000, 500000, "INR"))
        self.assertEqual(d["max_experience"], 3)
        self.assertIsNotNone(d["posted_at"])
        self.assertIsNone(d["closed_at"])
        self.assertEqual(d["applications_count"], 0)
        self.assertTrue(Job.objects.filter(pk=d["id"], employer=self.profile(self.emp1)).exists())

    def test_old_create_url_works_the_same(self):
        self.login(self.emp1)
        r = self.client.post(reverse("job-create"), VALID, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["data"]["employer"], self.profile(self.emp1).pk)

    def test_salary_is_optional(self):
        self.login(self.emp1)
        d = self.post_job().json()["data"]
        self.assertIsNone(d["salary_min"])
        self.assertIsNone(d["salary_max"])
        self.assertEqual(self.post_job(salary_min=250000).status_code, 201)       # "from X"
        self.assertEqual(self.post_job(salary_max=900000).status_code, 201)       # "up to X"

    def test_client_cannot_set_owner_status_or_timestamps(self):
        self.login(self.emp1)
        r = self.post_job(employer=self.profile(self.emp2).pk, status="closed",
                          posted_at="2001-01-01T00:00:00Z", closed_at="2001-01-01T00:00:00Z",
                          id=999999)
        self.assertEqual(r.status_code, 201)
        job = Job.objects.get(pk=r.json()["data"]["id"])
        self.assertEqual(job.employer, self.profile(self.emp1))
        self.assertEqual(job.status, Job.Status.OPEN)
        self.assertIsNone(job.closed_at)
        self.assertGreater(job.posted_at.year, 2020)
        self.assertNotEqual(job.pk, 999999)

    def test_text_is_cleaned(self):
        self.login(self.emp1)
        d = self.post_job(title="   Python    Developer  ", location="  Kochi  ",
                          skills_required="python,  Django , PYTHON,, sql ").json()["data"]
        self.assertEqual(d["title"], "Python Developer")
        self.assertEqual(d["location"], "Kochi")
        self.assertEqual(d["skills_required"], "python, Django, sql")

    def test_required_fields(self):
        self.login(self.emp1)
        for field in ("title", "description", "location", "skills_required"):
            with self.subTest(missing=field):
                body = {k: v for k, v in VALID.items() if k != field}
                r = self.client.post(reverse("employer-jobs"), body, format="json")
                self.assertEqual(r.status_code, 400)
                self.assertIn(field, r.json()["errors"])

    def test_bad_values_are_rejected_with_a_clear_field_error(self):
        self.login(self.emp1)
        cases = [
            ("title", {"title": "QA"}),
            ("title", {"title": "12345"}),
            ("title", {"title": "   "}),
            ("description", {"description": "too short"}),
            ("location", {"location": "K"}),
            ("skills_required", {"skills_required": " , , "}),
            ("skills_required", {"skills_required": ", ".join(f"skill{i}" for i in range(21))}),
            ("skills_required", {"skills_required": "x" * 60}),
            ("min_experience", {"min_experience": 51}),
            ("min_experience", {"min_experience": -1}),
            ("max_experience", {"max_experience": 60}),
            ("max_experience", {"min_experience": 5, "max_experience": 2}),
            ("salary_min", {"salary_min": -5}),
            ("salary_min", {"salary_min": 2_000_000_000}),
            ("salary_max", {"salary_min": 900000, "salary_max": 400000}),
            ("salary_currency", {"salary_currency": "XYZ"}),
            ("job_type", {"job_type": "forever"}),
        ]
        for field, override in cases:
            with self.subTest(case=override):
                r = self.post_job(**override)
                self.assertEqual(r.status_code, 400, r.content)
                self.assertEqual(r.json()["error_code"], "validation_error")
                self.assertIn(field, r.json()["errors"])
        self.assertEqual(Job.objects.count(), 0)               # nothing was saved

    # ---- who may create ------------------------------------------------
    def test_anonymous_gets_401(self):
        self.assertEqual(self.post_job().status_code, 401)

    def test_candidate_gets_403_on_both_urls(self):
        self.login(self.cand)
        self.assertEqual(self.post_job().status_code, 403)
        self.assertEqual(self.client.post(reverse("job-create"), VALID, format="json").status_code, 403)
        self.assertEqual(Job.objects.count(), 0)

    def test_admin_cannot_create_jobs_for_employers(self):
        self.login(self.admin)
        self.assertEqual(self.post_job().status_code, 403)
        self.assertEqual(self.client.post(reverse("job-create"), VALID, format="json").status_code, 403)
        self.assertEqual(Job.objects.count(), 0)

    def test_deactivated_employer_profile_cannot_create(self):
        Employer.objects.filter(user=self.emp1).update(is_deleted=True)
        self.login(self.emp1)
        self.assertEqual(self.post_job().status_code, 403)
        self.assertEqual(Job.objects.count(), 0)

    def test_new_job_is_visible_to_candidates(self):
        self.login(self.emp1)
        job_id = self.post_job().json()["data"]["id"]
        self.login(self.cand)
        r = self.client.get(reverse("job-detail", args=[job_id]))
        self.assertEqual(r.status_code, 200)
        ids = [j["id"] for j in self.client.get(reverse("job-list")).json()["data"]["results"]]
        self.assertIn(job_id, ids)


# ---------------------------------------------------------------------
# 3. edit
# ---------------------------------------------------------------------
class EditJobTests(Base):
    def setUp(self):
        super().setUp()
        self.job = self.make_job(min_experience=3, max_experience=6,
                                 salary_min=400000, salary_max=800000)
        self.url = reverse("employer-job-detail", args=[self.job.pk])

    def test_owner_reads_own_job_with_count(self):
        self.login(self.emp1)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["data"]["applications_count"], 0)

    def test_patch_changes_only_the_sent_fields(self):
        self.login(self.emp1)
        before = Job.objects.get(pk=self.job.pk)
        time.sleep(0.01)
        r = self.client.patch(self.url, {"title": "Senior Django Developer", "job_type": "contract"},
                              format="json")
        self.assertEqual(r.status_code, 200, r.content)
        after = Job.objects.get(pk=self.job.pk)
        self.assertEqual((after.title, after.job_type), ("Senior Django Developer", "contract"))
        self.assertEqual(after.location, before.location)
        self.assertEqual(after.posted_at, before.posted_at)
        self.assertGreater(after.updated_at, before.updated_at)

    def test_put_replaces_the_job(self):
        self.login(self.emp1)
        body = {**VALID, "title": "Replaced Title", "job_type": "part_time", "min_experience": 0}
        r = self.client.put(self.url, body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.job.refresh_from_db()
        self.assertEqual((self.job.title, self.job.job_type), ("Replaced Title", "part_time"))

    def test_put_without_required_fields_is_400(self):
        self.login(self.emp1)
        r = self.client.put(self.url, {"title": "Only a title"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_edit_checks_against_the_values_already_stored(self):
        """A partial edit is still checked together with the saved values."""
        self.login(self.emp1)
        for body, field in (({"max_experience": 1}, "max_experience"),       # saved min is 3
                            ({"min_experience": 9}, "max_experience"),       # saved max is 6
                            ({"salary_max": 100000}, "salary_max"),          # saved min is 400000
                            ({"salary_min": 900000}, "salary_max")):         # saved max is 800000
            with self.subTest(body=body):
                r = self.client.patch(self.url, body, format="json")
                self.assertEqual(r.status_code, 400, r.content)
                self.assertIn(field, r.json()["errors"])
        self.job.refresh_from_db()
        self.assertEqual((self.job.min_experience, self.job.max_experience), (3, 6))
        self.assertEqual((self.job.salary_min, self.job.salary_max), (400000, 800000))

    def test_valid_partial_edit_of_a_range_passes(self):
        self.login(self.emp1)
        r = self.client.patch(self.url, {"max_experience": 10, "salary_max": 1200000}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_owner_status_and_timestamps_cannot_be_changed_by_editing(self):
        self.login(self.emp1)
        before = Job.objects.get(pk=self.job.pk)
        r = self.client.patch(self.url, {"status": "closed", "employer": self.profile(self.emp2).pk,
                                         "posted_at": "2001-01-01T00:00:00Z"}, format="json")
        self.assertEqual(r.status_code, 200)
        after = Job.objects.get(pk=self.job.pk)
        self.assertEqual(after.status, Job.Status.OPEN)
        self.assertEqual(after.employer_id, before.employer_id)
        self.assertEqual(after.posted_at, before.posted_at)

    def test_invalid_edit_changes_nothing(self):
        self.login(self.emp1)
        r = self.client.patch(self.url, {"title": "ok title", "description": "short"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.job.refresh_from_db()
        self.assertEqual(self.job.title, "Django Developer")

    # ---- ownership ---------------------------------------------------------
    def test_other_employer_gets_404_and_nothing_changes(self):
        self.login(self.emp2)
        for method, body in (("get", None), ("patch", {"title": "Hacked job"}),
                             ("put", {**VALID, "title": "Hacked job"})):
            with self.subTest(method=method):
                r = getattr(self.client, method)(self.url, body, format="json") if body else self.client.get(self.url)
                self.assertEqual(r.status_code, 404)
        self.job.refresh_from_db()
        self.assertEqual(self.job.title, "Django Developer")

    def test_other_employer_gets_403_on_the_shared_job_url(self):
        self.login(self.emp2)
        url = reverse("job-detail", args=[self.job.pk])
        self.assertEqual(self.client.patch(url, {"title": "Hacked job"}, format="json").status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.job.refresh_from_db()
        self.assertEqual(self.job.title, "Django Developer")

    def test_candidate_anonymous_and_admin_are_refused(self):
        for who, code in ((self.cand, 403), (self.admin, 403), (None, 401)):
            with self.subTest(who=who and who.role):
                self.anon() if who is None else self.login(who)
                self.assertEqual(self.client.patch(self.url, {"title": "Hacked job"}, format="json").status_code, code)
        self.job.refresh_from_db()
        self.assertEqual(self.job.title, "Django Developer")

    def test_deactivated_employer_cannot_edit(self):
        self.login(self.emp1)
        Employer.objects.filter(user=self.emp1).update(is_deleted=True)
        r = self.client.patch(self.url, {"title": "New title here"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_editing_a_missing_job_is_404(self):
        self.login(self.emp1)
        url = reverse("employer-job-detail", args=[999999])
        self.assertEqual(self.client.patch(url, {"title": "Whatever job"}, format="json").status_code, 404)

    def test_no_delete_on_the_employer_url(self):
        self.login(self.emp1)
        self.assertEqual(self.client.delete(self.url).status_code, 405)
        self.assertTrue(Job.objects.filter(pk=self.job.pk).exists())

    def test_only_admin_can_write_status_on_the_shared_url(self):
        url = reverse("job-detail", args=[self.job.pk])
        self.login(self.emp1)
        self.client.patch(url, {"status": "closed"}, format="json")
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.OPEN)
        self.login(self.admin)
        r = self.client.patch(url, {"status": "closed"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.CLOSED)


# ---------------------------------------------------------------------
# 4. activate / deactivate
# ---------------------------------------------------------------------
class StatusTests(Base):
    def setUp(self):
        super().setUp()
        self.job = self.make_job()
        self.off = reverse("employer-job-deactivate", args=[self.job.pk])
        self.on = reverse("employer-job-activate", args=[self.job.pk])

    def public_ids(self):
        return [j["id"] for j in self.client.get(reverse("job-list")).json()["data"]["results"]]

    def test_deactivate_hides_the_job_from_candidates(self):
        self.login(self.emp1)
        r = self.client.post(self.off)
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()["data"]
        self.assertEqual(d["status"], "closed")
        self.assertIsNotNone(d["closed_at"])
        self.login(self.cand)
        self.assertNotIn(self.job.pk, self.public_ids())
        self.assertEqual(self.client.get(reverse("job-detail", args=[self.job.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("apply", args=[self.job.pk])).status_code, 404)

    def test_deactivated_job_stays_in_the_owners_list_with_its_applications(self):
        Application.objects.create(job=self.job, candidate=self.cand.candidate_profile)
        self.login(self.emp1)
        self.client.post(self.off)
        r = self.client.get(reverse("employer-jobs") + "?status=closed").json()["data"]
        self.assertEqual([j["id"] for j in r["results"]], [self.job.pk])
        self.assertEqual(r["results"][0]["applications_count"], 1)
        self.assertEqual(Application.objects.filter(job=self.job).count(), 1)

    def test_activate_brings_it_back(self):
        self.login(self.emp1)
        self.client.post(self.off)
        r = self.client.post(self.on)
        self.assertEqual(r.status_code, 200)
        d = r.json()["data"]
        self.assertEqual(d["status"], "open")
        self.assertIsNone(d["closed_at"])
        self.login(self.cand)
        self.assertIn(self.job.pk, self.public_ids())
        # the job is open for applications again: the candidate gets past the job check and
        # is stopped only by the Day 18 rule "upload a resume first" (404 would mean hidden)
        r = self.client.post(reverse("apply", args=[self.job.pk]))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error_code"], "resume_required")

    def test_doing_it_twice_is_harmless(self):
        self.login(self.emp1)
        first = self.client.post(self.off).json()["data"]["closed_at"]
        time.sleep(0.01)
        second = self.client.post(self.off)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["data"]["closed_at"], first)     # not reset
        self.assertEqual(self.client.post(self.on).status_code, 200)
        self.assertEqual(self.client.post(self.on).status_code, 200)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.OPEN)

    def test_other_employer_cannot_change_status(self):
        self.login(self.emp2)
        self.assertEqual(self.client.post(self.off).status_code, 404)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.OPEN)
        mine = self.make_job(self.emp1, status=Job.Status.CLOSED)
        r = self.client.post(reverse("employer-job-activate", args=[mine.pk]))
        self.assertEqual(r.status_code, 404)
        mine.refresh_from_db()
        self.assertEqual(mine.status, Job.Status.CLOSED)

    def test_candidate_admin_and_anonymous_are_refused(self):
        for who, code in ((self.cand, 403), (self.admin, 403), (None, 401)):
            with self.subTest(who=who and who.role):
                self.anon() if who is None else self.login(who)
                self.assertEqual(self.client.post(self.off).status_code, code)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.OPEN)

    def test_deactivated_employer_cannot_change_status(self):
        self.login(self.emp1)
        Employer.objects.filter(user=self.emp1).update(is_deleted=True)
        self.assertEqual(self.client.post(self.off).status_code, 403)
        self.assertEqual(self.client.post(self.on).status_code, 403)

    def test_only_post_is_allowed(self):
        self.login(self.emp1)
        for method in ("get", "put", "patch", "delete"):
            with self.subTest(method=method):
                self.assertEqual(getattr(self.client, method)(self.off).status_code, 405)

    def test_status_change_is_logged(self):
        self.login(self.emp1)
        with self.assertLogs("security", level="INFO") as cm:
            self.client.post(self.off)
            self.client.post(self.on)
        text = "\n".join(cm.output)
        self.assertIn("job deactivated", text)
        self.assertIn("job activated", text)

    def test_status_change_updates_updated_at(self):
        self.login(self.emp1)
        before = Job.objects.get(pk=self.job.pk).updated_at
        time.sleep(0.01)
        self.client.post(self.off)
        self.assertGreater(Job.objects.get(pk=self.job.pk).updated_at, before)


# ---------------------------------------------------------------------
# 5. employer list, filters
# ---------------------------------------------------------------------
class ListAndFilterTests(Base):
    def setUp(self):
        super().setUp()
        self.a = self.make_job(title="Python Intern", job_type="internship", salary_min=200000, salary_max=300000)
        self.b = self.make_job(title="Senior Django Dev", job_type="full_time", salary_min=1200000, salary_max=1800000)
        self.c = self.make_job(title="React Freelancer", job_type="freelance", salary_currency="USD",
                               salary_min=40000, salary_max=60000, status=Job.Status.CLOSED)
        self.d = self.make_job(title="Support Executive", job_type="part_time")      # no salary
        self.other = self.make_job(self.emp2, title="Other Company Job")

    def ids(self, qs=""):
        r = self.client.get(reverse("employer-jobs") + qs)
        self.assertEqual(r.status_code, 200, r.content)
        return {j["id"] for j in r.json()["data"]["results"]}

    def test_employer_sees_only_own_jobs_open_and_closed(self):
        self.login(self.emp1)
        self.assertEqual(self.ids(), {self.a.pk, self.b.pk, self.c.pk, self.d.pk})

    def test_applications_count_is_correct(self):
        other_cand = User.objects.create_user(email="c2@z.com", password=PW, role=Role.CANDIDATE)
        Application.objects.create(job=self.a, candidate=self.cand.candidate_profile)
        Application.objects.create(job=self.a, candidate=other_cand.candidate_profile)
        self.login(self.emp1)
        rows = {j["id"]: j["applications_count"]
                for j in self.client.get(reverse("employer-jobs")).json()["data"]["results"]}
        self.assertEqual(rows[self.a.pk], 2)
        self.assertEqual(rows[self.b.pk], 0)

    def test_filter_by_status_and_job_type(self):
        self.login(self.emp1)
        self.assertEqual(self.ids("?status=closed"), {self.c.pk})
        self.assertEqual(self.ids("?status=open&job_type=internship"), {self.a.pk})
        self.assertEqual(self.ids("?job_type=part_time"), {self.d.pk})

    def test_filter_salary_from(self):
        self.login(self.emp1)
        # can pay at least 1,000,000 a year
        self.assertEqual(self.ids("?salary_from=1000000&salary_currency=INR"), {self.b.pk})
        # at least 250,000: a (max 300000) and b
        self.assertEqual(self.ids("?salary_from=250000&salary_currency=INR"), {self.a.pk, self.b.pk})
        self.assertEqual(self.ids("?salary_currency=USD"), {self.c.pk})

    def test_search_inside_own_jobs(self):
        self.login(self.emp1)
        self.assertEqual(self.ids("?search=django"), {self.a.pk, self.b.pk, self.c.pk, self.d.pk})
        self.assertEqual(self.ids("?search=react"), {self.c.pk})
        self.assertNotIn(self.other.pk, self.ids("?search=company"))

    def test_bad_choice_is_400(self):
        self.login(self.emp1)
        for qs in ("?job_type=forever", "?status=banana", "?salary_currency=XYZ", "?salary_from=abc"):
            with self.subTest(qs=qs):
                r = self.client.get(reverse("employer-jobs") + qs)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.json()["error_code"], "validation_error")

    def test_public_list_filters_by_type_and_salary(self):
        self.login(self.cand)
        def public(qs):
            return {j["id"] for j in self.client.get(reverse("job-list") + qs).json()["data"]["results"]}
        self.assertEqual(public("?job_type=internship"), {self.a.pk})
        self.assertEqual(public("?salary_from=1000000"), {self.b.pk})
        self.assertNotIn(self.c.pk, public("?job_type=freelance"))      # closed job is never public

    def test_job_fields_appear_in_the_public_list(self):
        self.login(self.cand)
        row = next(j for j in self.client.get(reverse("job-list")).json()["data"]["results"]
                   if j["id"] == self.a.pk)
        for key in ("job_type", "salary_min", "salary_max", "salary_currency",
                    "min_experience", "max_experience", "updated_at"):
            self.assertIn(key, row)

    def test_employer_list_query_count_does_not_grow_with_rows(self):
        self.login(self.emp1)
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get(reverse("employer-jobs") + "?page_size=100").status_code, 200)
            return len(ctx)
        small = count()
        for i in range(25):
            self.make_job(title=f"Extra job {i}")
        self.assertEqual(count(), small)
