"""Day 17 - job discovery: listings, filters, search, skills, pagination.

Run with:  python manage.py test apps.jobs.tests_discovery
Users are created once per class and tokens are made directly (no password
hashing), so this file runs fast even on a slow machine.
"""
from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Employer, Role, User
from apps.jobs import services
from apps.jobs.models import Job, JobSkill
from apps.jobs.skills import split_skills


class Base(APITestCase):
    @classmethod
    def setUpTestData(cls):
        mk = lambda email, role: User.objects.create_user(email=email, password=None, role=role)
        cls.admin = User.objects.create_superuser(email="admin@z.com", password=None)
        cls.emp1 = mk("e1@z.com", Role.EMPLOYER)
        cls.emp2 = mk("e2@z.com", Role.EMPLOYER)
        cls.cand = mk("c1@z.com", Role.CANDIDATE)
        for user, name in ((cls.emp1, "Alpha Tech"), (cls.emp2, "Beta Soft")):
            Employer.objects.filter(user=user).update(company_name=name, domain="x.com")
        cls.p1 = Employer.objects.get(user=cls.emp1)
        cls.p2 = Employer.objects.get(user=cls.emp2)

        def job(owner, title, skills, location, job_type, lo, hi, smin, smax, cur="INR", **kw):
            return Job.objects.create(
                employer=owner, title=title, description="Work with our team on real products every day.",
                skills_required=skills, location=location, job_type=job_type, min_experience=lo,
                max_experience=hi, salary_min=smin, salary_max=smax, salary_currency=cur, **kw)
        cls.py = job(cls.p1, "Python Developer", "Python, Django, SQL", "Kochi", "full_time", 1, 3, 400000, 800000)
        cls.js = job(cls.p1, "JavaScript Developer", "JavaScript, React", "Bengaluru", "part_time", 0, None, None, None)
        cls.java = job(cls.p1, "Java Developer", "Java, Spring, SQL", "Chennai", "contract", 3, 6, 900000, 1500000)
        cls.intern = job(cls.p1, "Data Intern", "Python, Pandas", "Remote", "internship", 0, 1, 40000, 60000, "USD")
        cls.closed = job(cls.p1, "Closed Role", "Python", "Kochi", "full_time", 0, None, None, None,
                         status=Job.Status.CLOSED)
        cls.qa = job(cls.p2, "QA Engineer", "Selenium, Python", "Kochi", "full_time", 2, None, None, None)
        cls.public = {cls.py.pk, cls.js.pk, cls.java.pk, cls.intern.pk, cls.qa.pk}

    def setUp(self):
        cache.clear()
        self.client.raise_request_exception = False
        self.login(self.cand)

    def login(self, user):
        token = RefreshToken.for_user(user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def anon(self):
        self.client.credentials()

    def data(self, url, qs="", status=200):
        r = self.client.get(url + qs)
        self.assertEqual(r.status_code, status, r.content)
        return r.json()["data"]

    def ids(self, qs="", url=None):
        d = self.data(url or reverse("job-list"), qs)
        return {j["id"] for j in d["results"]}

    def ordered(self, qs="", url=None):
        return [j["id"] for j in self.data(url or reverse("job-list"), qs)["results"]]

    def make(self, owner=None, **kw):
        fields = dict(title="Filler Role", description="Work with our team on real products.",
                      skills_required="Excel", location="Kochi")
        fields.update(kw)
        return Job.objects.create(employer=owner or self.p1, **fields)


# ---------------------------------------------------------------------
# 1. skills table kept in step with skills_required
# ---------------------------------------------------------------------
class SkillTableTests(Base):
    def names(self, job):
        return sorted(JobSkill.objects.filter(job=job).values_list("name", flat=True))

    def test_split_skills(self):
        self.assertEqual(split_skills("python,  Django , PYTHON,, sql "), ["python", "django", "sql"])
        self.assertEqual(split_skills(""), [])
        self.assertEqual(split_skills(None), [])
        self.assertEqual(split_skills(", ,"), [])
        self.assertEqual(len(split_skills(",".join(f"s{i}" for i in range(40)))), 20)

    def test_rows_are_created_lower_case_without_repeats(self):
        job = self.make(skills_required="Python, DJANGO, python")
        self.assertEqual(self.names(job), ["django", "python"])

    def test_editing_skills_updates_the_rows(self):
        job = self.make(skills_required="Python, Django")
        job.skills_required = "Django, Docker"
        job.save()
        self.assertEqual(self.names(job), ["django", "docker"])

    def test_edit_through_the_api_updates_the_rows(self):
        self.login(self.emp1)
        r = self.client.patch(reverse("employer-job-detail", args=[self.py.pk]),
                              {"skills_required": "Rust, Go"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.names(self.py), ["go", "rust"])

    def test_create_through_the_api_creates_the_rows(self):
        self.login(self.emp1)
        r = self.client.post(reverse("employer-jobs"), {
            "title": "Rust Developer", "description": "Build fast services for our platform.",
            "location": "Kochi", "skills_required": "rust,  Rust , Tokio"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.names(Job.objects.get(pk=r.json()["data"]["id"])), ["rust", "tokio"])

    def test_status_change_does_not_touch_the_skill_table(self):
        with CaptureQueriesContext(connection) as ctx:
            services.set_job_status(self.emp1, self.py, Job.Status.CLOSED)
        self.assertFalse([q for q in ctx.captured_queries if "jobs_jobskill" in q["sql"]])

    def test_deleting_a_job_deletes_its_skill_rows(self):
        job = self.make(skills_required="Python, Django")
        job.delete()
        self.assertFalse(JobSkill.objects.filter(job_id=job.pk).exists())

    def test_rebuild_command_repairs_missing_rows(self):
        JobSkill.objects.all().delete()
        out = StringIO()
        call_command("rebuild_job_skills", stdout=out)
        self.assertIn("Skills checked for 6 jobs", out.getvalue())
        self.assertEqual(self.names(self.py), ["django", "python", "sql"])
        call_command("rebuild_job_skills", stdout=StringIO())           # safe to run twice
        self.assertEqual(self.names(self.py), ["django", "python", "sql"])

    def test_rows_are_unique_per_job(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            JobSkill.objects.create(job=self.py, name="python")


# ---------------------------------------------------------------------
# 2. listing APIs
# ---------------------------------------------------------------------
class ListingTests(Base):
    def test_all_active_jobs(self):
        self.assertEqual(self.ids(), self.public)                      # closed job is not listed

    def test_jobs_of_blocked_or_deactivated_employers_are_hidden(self):
        User.objects.filter(pk=self.emp2.pk).update(is_active=False)
        self.assertNotIn(self.qa.pk, self.ids())
        User.objects.filter(pk=self.emp2.pk).update(is_active=True)
        Employer.objects.filter(pk=self.p2.pk).update(is_deleted=True)
        self.assertNotIn(self.qa.pk, self.ids())

    def test_login_is_required_and_every_role_may_browse(self):
        urls = [reverse(n) for n in ("job-list", "job-featured", "job-latest", "job-feed", "job-skills")]
        self.anon()
        for url in urls:
            with self.subTest(url=url, who="anonymous"):
                self.assertEqual(self.client.get(url).status_code, 401)
        for user in (self.cand, self.emp1, self.admin):
            self.login(user)
            for url in urls:
                with self.subTest(url=url, who=user.role):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_rows_show_the_new_fields(self):
        row = self.data(reverse("job-list"))["results"][0]
        for key in ("job_type", "skills_required", "min_experience", "max_experience", "salary_min",
                    "salary_max", "salary_currency", "company_name", "is_featured", "featured_until",
                    "posted_at"):
            self.assertIn(key, row)

    # ---- featured ---------------------------------------------------------
    def test_featured_lists_only_current_open_featured_jobs(self):
        now = timezone.now()
        Job.objects.filter(pk=self.py.pk).update(featured_until=now + timedelta(days=5))
        Job.objects.filter(pk=self.java.pk).update(featured_until=now - timedelta(days=1))   # expired
        Job.objects.filter(pk=self.closed.pk).update(featured_until=now + timedelta(days=5))  # closed
        self.assertEqual(self.ids(url=reverse("job-featured")), {self.py.pk})

    def test_featured_flag_on_rows(self):
        Job.objects.filter(pk=self.py.pk).update(featured_until=timezone.now() + timedelta(days=5))
        Job.objects.filter(pk=self.java.pk).update(featured_until=timezone.now() - timedelta(days=1))
        rows = {j["id"]: j for j in self.data(reverse("job-list"))["results"]}
        self.assertTrue(rows[self.py.pk]["is_featured"])
        self.assertIsNotNone(rows[self.py.pk]["featured_until"])
        self.assertFalse(rows[self.java.pk]["is_featured"])           # expired
        self.assertFalse(rows[self.js.pk]["is_featured"])

    def test_featured_hides_jobs_of_blocked_employers(self):
        Job.objects.filter(pk=self.qa.pk).update(featured_until=timezone.now() + timedelta(days=5))
        self.assertEqual(self.ids(url=reverse("job-featured")), {self.qa.pk})
        User.objects.filter(pk=self.emp2.pk).update(is_active=False)
        self.assertEqual(self.ids(url=reverse("job-featured")), set())

    def test_featured_filter_on_the_main_list(self):
        Job.objects.filter(pk=self.py.pk).update(featured_until=timezone.now() + timedelta(days=5))
        self.assertEqual(self.ids("?featured=true"), {self.py.pk})
        self.assertEqual(self.ids("?featured=false"), self.public - {self.py.pk})
        self.assertEqual(self.client.get(reverse("job-list") + "?featured=maybe").status_code, 400)

    def test_featured_supports_filters_and_search(self):
        Job.objects.filter(pk__in=[self.py.pk, self.java.pk]).update(
            featured_until=timezone.now() + timedelta(days=5))
        url = reverse("job-featured")
        self.assertEqual(self.ids("?job_type=contract", url), {self.java.pk})
        self.assertEqual(self.ids("?search=python", url), {self.py.pk})

    # ---- latest -----------------------------------------------------------
    def test_latest_defaults_to_the_last_7_days_newest_first(self):
        now = timezone.now()
        Job.objects.filter(pk=self.js.pk).update(posted_at=now - timedelta(days=10))
        Job.objects.filter(pk=self.py.pk).update(posted_at=now - timedelta(days=1))
        url = reverse("job-latest")
        got = self.ordered(url=url)
        self.assertNotIn(self.js.pk, got)              # 10 days old
        self.assertEqual(set(got), self.public - {self.js.pk})

    def test_latest_orders_by_posted_at_newest_first(self):
        now = timezone.now()
        Job.objects.filter(pk=self.py.pk).update(posted_at=now - timedelta(hours=1))
        Job.objects.filter(pk=self.js.pk).update(posted_at=now - timedelta(hours=2))
        Job.objects.filter(pk=self.java.pk).update(posted_at=now - timedelta(hours=3))
        Job.objects.filter(pk__in=[self.intern.pk, self.qa.pk]).update(posted_at=now - timedelta(days=3))
        got = self.ordered(url=reverse("job-latest"))
        self.assertEqual(got[:3], [self.py.pk, self.js.pk, self.java.pk])

    def test_latest_days_parameter(self):
        Job.objects.filter(pk=self.js.pk).update(posted_at=timezone.now() - timedelta(days=10))
        url = reverse("job-latest")
        self.assertIn(self.js.pk, self.ids("?days=30", url))
        self.assertNotIn(self.js.pk, self.ids("?days=7", url))
        for bad in ("0", "-1", "366", "abc", "1.5"):
            with self.subTest(days=bad):
                r = self.client.get(url + f"?days={bad}")
                self.assertEqual(r.status_code, 400)
                self.assertIn("days", r.json()["errors"])

    def test_latest_supports_filters(self):
        self.assertEqual(self.ids("?job_type=internship", reverse("job-latest")), {self.intern.pk})

    # ---- paging -----------------------------------------------------------
    def test_pagination_shape_and_size(self):
        d = self.data(reverse("job-list"), "?page_size=2")
        self.assertEqual(set(d), {"count", "total_pages", "current_page", "page_size", "next", "previous", "results"})
        self.assertEqual((d["count"], d["total_pages"], len(d["results"])), (5, 3, 2))

    def test_feed_works_with_filters_and_walks_every_job_once(self):
        for i in range(12):
            self.make(title=f"Python Filler {i}", skills_required="Python, Excel")
        want = set(Job.objects.filter(status="open", skill_tags__name="python").values_list("pk", flat=True))
        seen, url = [], reverse("job-feed") + "?skills=python&page_size=4"
        for _ in range(20):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, r.content)
            d = r.json()["data"]
            self.assertEqual(set(d), {"page_size", "next", "previous", "results"})     # no count
            seen += [j["id"] for j in d["results"]]
            if not d["next"]:
                break
            url = d["next"]
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(set(seen), want)
        self.assertEqual(seen, sorted(seen, reverse=True))                              # newest first

    def test_feed_is_not_hit_by_new_jobs_during_scrolling(self):
        for i in range(8):
            self.make(title=f"Extra {i}")
        d = self.data(reverse("job-feed"), "?page_size=4")
        first = [j["id"] for j in d["results"]]
        self.make(title="Posted while scrolling")
        d2 = self.data(d["next"].replace("http://testserver", ""))
        self.assertFalse(set(first) & {j["id"] for j in d2["results"]})            # nothing repeated


# ---------------------------------------------------------------------
# 3. filters
# ---------------------------------------------------------------------
class FilterTests(Base):
    def test_skills_any(self):
        self.assertEqual(self.ids("?skills=python,sql"),
                         {self.py.pk, self.java.pk, self.intern.pk, self.qa.pk})
        self.assertEqual(self.ids("?skills=react"), {self.js.pk})

    def test_skills_all(self):
        self.assertEqual(self.ids("?skills=python,sql&skills_match=all"), {self.py.pk})
        self.assertEqual(self.ids("?skills=python,pandas&skills_match=all"), {self.intern.pk})
        self.assertEqual(self.ids("?skills=python,react&skills_match=all"), set())

    def test_skills_are_whole_words_and_ignore_case(self):
        self.assertEqual(self.ids("?skills=java"), {self.java.pk})            # not JavaScript
        self.assertEqual(self.ids("?skills=JAVASCRIPT"), {self.js.pk})
        self.assertEqual(self.ids("?skills=%20Python%20,%20DJANGO"), self.ids("?skills=python,django"))

    def test_skills_does_not_repeat_a_job_that_matches_several(self):
        rows = self.ordered("?skills=python,django,sql&page_size=50")
        self.assertEqual(len(rows), len(set(rows)))

    def test_skills_bad_input(self):
        url = reverse("job-list")
        for qs in ("?skills=,,,", "?skills=" + ",".join(f"s{i}" for i in range(11)), "?skills=a&skills_match=some"):
            with self.subTest(qs=qs):
                r = self.client.get(url + qs)
                self.assertEqual(r.status_code, 400, r.content)
                self.assertEqual(r.json()["error_code"], "validation_error")

    def test_skills_filter_sees_edits_and_closed_jobs_stay_hidden(self):
        self.assertNotIn(self.closed.pk, self.ids("?skills=python"))
        self.py.skills_required = "Rust"
        self.py.save()
        self.assertNotIn(self.py.pk, self.ids("?skills=python"))
        self.assertIn(self.py.pk, self.ids("?skills=rust"))

    def test_experience_means_jobs_that_fit_my_years(self):
        self.assertEqual(self.ids("?experience=0"), {self.js.pk, self.intern.pk})
        self.assertEqual(self.ids("?experience=2"), {self.py.pk, self.js.pk, self.qa.pk})
        self.assertEqual(self.ids("?experience=4"), {self.java.pk, self.js.pk, self.qa.pk})
        self.assertEqual(self.client.get(reverse("job-list") + "?experience=-1").status_code, 400)
        self.assertEqual(self.client.get(reverse("job-list") + "?experience=99").status_code, 400)

    def test_experience_range_on_the_minimum_asked(self):
        self.assertEqual(self.ids("?experience_from=0&experience_to=1"), {self.js.pk, self.intern.pk, self.py.pk})
        r = self.client.get(reverse("job-list") + "?experience_from=5&experience_to=1")
        self.assertEqual(r.status_code, 400)

    def test_salary_range_uses_inr_unless_told_otherwise(self):
        self.assertEqual(self.ids("?salary_from=500000"), {self.py.pk, self.java.pk})
        self.assertEqual(self.ids("?salary_from=1000000"), {self.java.pk})
        self.assertEqual(self.ids("?salary_to=500000"), {self.py.pk})
        self.assertEqual(self.ids("?salary_from=500000&salary_to=1000000"), {self.py.pk, self.java.pk})
        self.assertNotIn(self.intern.pk, self.ids("?salary_from=1"))        # USD job: different currency

    def test_salary_in_another_currency(self):
        self.assertEqual(self.ids("?salary_currency=USD&salary_from=50000"), {self.intern.pk})
        self.assertEqual(self.ids("?salary_currency=USD"), {self.intern.pk})

    def test_jobs_without_salary_are_left_out_of_salary_filters(self):
        for qs in ("?salary_from=0", "?salary_to=99999999"):
            with self.subTest(qs=qs):
                got = self.ids(qs)
                self.assertNotIn(self.js.pk, got)
                self.assertNotIn(self.qa.pk, got)

    def test_salary_bad_input(self):
        for qs in ("?salary_from=900000&salary_to=100000", "?salary_from=-5", "?salary_from=abc",
                   "?salary_currency=XYZ"):
            with self.subTest(qs=qs):
                r = self.client.get(reverse("job-list") + qs)
                self.assertEqual(r.status_code, 400, r.content)

    def test_only_a_max_figure_counts_as_the_pay(self):
        job = self.make(salary_min=None, salary_max=700000)
        self.assertIn(job.pk, self.ids("?salary_from=600000"))
        self.assertNotIn(job.pk, self.ids("?salary_from=800000"))
        self.assertIn(job.pk, self.ids("?salary_to=800000"))

    def test_job_type_one_or_many(self):
        self.assertEqual(self.ids("?job_type=internship"), {self.intern.pk})
        self.assertEqual(self.ids("?job_type=internship,contract"), {self.intern.pk, self.java.pk})
        r = self.client.get(reverse("job-list") + "?job_type=internship,forever")
        self.assertEqual(r.status_code, 400)

    def test_location(self):
        self.assertEqual(self.ids("?location=kochi"), {self.py.pk, self.qa.pk})
        self.assertEqual(self.ids("?location=KOCHI&job_type=full_time"), {self.py.pk, self.qa.pk})

    def test_filters_combine(self):
        self.assertEqual(self.ids("?skills=python&location=kochi&experience=2&job_type=full_time"),
                         {self.py.pk, self.qa.pk})
        self.assertEqual(self.ids("?skills=python&location=kochi&experience=0"), set())
        self.assertEqual(self.ids("?skills=sql&salary_from=1000000&job_type=contract"), {self.java.pk})

    def test_filtered_count_is_right(self):
        d = self.data(reverse("job-list"), "?skills=python&page_size=1")
        self.assertEqual(d["count"], 3)               # python, intern, qa; the closed job is not counted


# ---------------------------------------------------------------------
# 4. search
# ---------------------------------------------------------------------
class SearchTests(Base):
    def setUp(self):
        super().setUp()
        # a word nobody else uses, in different places, so the scores are easy to read
        self.a = self.make(title="Zebra Engineer", skills_required="Excel")                  # title    5
        self.b = self.make(title="Backend Engineer", skills_required="Zebra, Python")        # skills   4
        self.e = self.make(title="Office Role", location="Zebra Town")                       # location 2
        self.c = self.make(title="Support Role", description="We feed the zebra every single day.")  # 0

    def test_best_match_first(self):
        self.assertEqual(self.ordered("?search=zebra"), [self.a.pk, self.b.pk, self.e.pk, self.c.pk])

    def test_company_name_is_searched_and_scored(self):
        got = self.ordered("?search=alpha")
        self.assertTrue(got)
        self.assertNotIn(self.qa.pk, got)                  # works for Beta Soft
        self.assertEqual(self.ids("?search=beta"), {self.qa.pk})

    def test_every_word_must_match(self):
        self.assertEqual(self.ids("?search=zebra engineer"), {self.a.pk, self.b.pk})

    def test_search_is_case_insensitive(self):
        self.assertEqual(self.ids("?search=ZEBRA"), self.ids("?search=zebra"))

    def test_equal_scores_are_newest_first(self):
        x = self.make(title="Quokka Role")
        y = self.make(title="Quokka Role")
        self.assertEqual(self.ordered("?search=quokka"), [y.pk, x.pk])

    def test_client_ordering_wins_over_relevance(self):
        got = self.ordered("?search=zebra&ordering=title")
        titles = [Job.objects.get(pk=i).title for i in got]
        self.assertEqual(titles, sorted(titles, key=str.lower))

    def test_ordering_by_relevance_without_a_search_is_harmless(self):
        r = self.client.get(reverse("job-list") + "?ordering=relevance")
        self.assertEqual(r.status_code, 200, r.content)
        r = self.client.get(reverse("job-list") + "?ordering=-relevance,title")
        self.assertEqual(r.status_code, 200, r.content)

    def test_unknown_ordering_field_is_ignored(self):
        self.assertEqual(self.client.get(reverse("job-list") + "?ordering=password").status_code, 200)

    def test_one_letter_and_special_characters_are_safe(self):
        for term in ("c", "%25", "_", "%27", "a%20b"):
            with self.subTest(term=term):
                self.assertEqual(self.client.get(reverse("job-list") + f"?search={term}").status_code, 200)

    def test_too_many_words_are_trimmed_not_failed(self):
        r = self.client.get(reverse("job-list") + "?search=" + "%20".join(["zebra"] * 12))
        self.assertEqual(r.status_code, 200)

    def test_search_with_no_match(self):
        d = self.data(reverse("job-list"), "?search=nosuchword")
        self.assertEqual((d["count"], d["results"]), (0, []))

    def test_search_never_shows_closed_or_hidden_jobs(self):
        Job.objects.filter(pk=self.a.pk).update(status="closed")
        self.assertNotIn(self.a.pk, self.ids("?search=zebra"))

    def test_search_combined_with_filters(self):
        self.assertEqual(self.ids("?search=zebra&skills=python"), {self.b.pk})
        self.assertEqual(self.ids("?search=python&job_type=internship"), {self.intern.pk})

    def test_pages_do_not_repeat_jobs_when_scores_tie(self):
        same = timezone.now() - timedelta(days=2)
        made = [self.make(title="Narwhal Role") for _ in range(25)]
        Job.objects.filter(pk__in=[j.pk for j in made]).update(posted_at=same)     # identical dates too
        seen, url = [], reverse("job-list") + "?search=narwhal&page_size=7"
        for _ in range(10):
            d = self.client.get(url).json()["data"]
            seen += [j["id"] for j in d["results"]]
            if not d["next"]:
                break
            url = d["next"].replace("http://testserver", "")
        self.assertEqual(len(seen), 25)
        self.assertEqual(len(set(seen)), 25)

    def test_pages_do_not_repeat_jobs_when_ordering_by_title(self):
        made = [self.make(title="Narwhal Role") for _ in range(25)]
        seen, url = [], reverse("job-list") + "?ordering=title&search=narwhal&page_size=7"
        for _ in range(10):
            d = self.client.get(url).json()["data"]
            seen += [j["id"] for j in d["results"]]
            if not d["next"]:
                break
            url = d["next"].replace("http://testserver", "")
        self.assertEqual(len(set(seen)), len(made))
        self.assertEqual(len(seen), len(made))

    def test_feed_search_works_without_ranking(self):
        got = self.ids("?search=zebra", reverse("job-feed"))
        self.assertEqual(got, {self.a.pk, self.b.pk, self.e.pk, self.c.pk})


# ---------------------------------------------------------------------
# 5. skill suggestions
# ---------------------------------------------------------------------
class SkillSuggestTests(Base):
    def get(self, qs=""):
        return self.data(reverse("job-skills"), qs)

    def test_most_wanted_first_with_counts(self):
        rows = self.get()
        self.assertEqual(rows[0], {"skill": "python", "jobs": 3})        # py, intern, qa (the closed job is hidden)
        counts = [r["jobs"] for r in rows]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_closed_and_hidden_jobs_are_not_counted(self):
        self.assertIn("selenium", {r["skill"] for r in self.get("?limit=50")})
        User.objects.filter(pk=self.emp2.pk).update(is_active=False)           # blocks the QA job
        rows = self.get("?limit=50")
        self.assertNotIn("selenium", {r["skill"] for r in rows})
        self.assertEqual(next(r for r in rows if r["skill"] == "python")["jobs"], 2)   # py, intern

    def test_prefix_and_limit(self):
        self.assertEqual({r["skill"] for r in self.get("?q=ja")}, {"java", "javascript"})
        self.assertEqual({r["skill"] for r in self.get("?q=JAVAS")}, {"javascript"})
        self.assertEqual(len(self.get("?limit=2")), 2)
        self.assertEqual(self.get("?q=zzz"), [])

    def test_bad_input(self):
        for qs in ("?limit=0", "?limit=51", "?limit=abc", "?q=" + "x" * 51):
            with self.subTest(qs=qs):
                self.assertEqual(self.client.get(reverse("job-skills") + qs).status_code, 400)


# ---------------------------------------------------------------------
# 6. admin: feature / unfeature
# ---------------------------------------------------------------------
class FeatureJobTests(Base):
    def url(self, job=None):
        return reverse("admin-job-featured", args=[(job or self.py).pk])

    def test_admin_features_a_job_for_30_days_by_default(self):
        self.login(self.admin)
        r = self.client.patch(self.url(), {"is_featured": True}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()["data"]
        self.assertTrue(d["is_featured"])
        until = Job.objects.get(pk=self.py.pk).featured_until
        self.assertAlmostEqual((until - timezone.now()).total_seconds(), 30 * 86400, delta=60)
        self.assertEqual(self.ids(url=reverse("job-featured")), {self.py.pk})

    def test_custom_days_and_unfeature(self):
        self.login(self.admin)
        self.client.patch(self.url(), {"is_featured": True, "days": 3}, format="json")
        until = Job.objects.get(pk=self.py.pk).featured_until
        self.assertAlmostEqual((until - timezone.now()).total_seconds(), 3 * 86400, delta=60)
        r = self.client.patch(self.url(), {"is_featured": False}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["data"]["is_featured"])
        self.assertIsNone(Job.objects.get(pk=self.py.pk).featured_until)

    def test_bad_body(self):
        self.login(self.admin)
        for body in ({}, {"days": 5}, {"is_featured": "banana"}, {"is_featured": True, "days": 0},
                     {"is_featured": True, "days": 366}, {"is_featured": True, "days": "x"}):
            with self.subTest(body=body):
                r = self.client.patch(self.url(), body, format="json")
                self.assertEqual(r.status_code, 400, r.content)
                self.assertEqual(r.json()["error_code"], "validation_error")
        self.assertIsNone(Job.objects.get(pk=self.py.pk).featured_until)

    def test_text_false_is_read_as_false(self):
        self.login(self.admin)
        self.client.patch(self.url(), {"is_featured": True}, format="json")
        self.client.patch(self.url(), {"is_featured": "false"}, format="json")
        self.assertIsNone(Job.objects.get(pk=self.py.pk).featured_until)

    def test_a_closed_job_cannot_be_featured_but_can_be_unfeatured(self):
        self.login(self.admin)
        r = self.client.patch(self.url(self.closed), {"is_featured": True}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error_code"], "bad_request")
        Job.objects.filter(pk=self.closed.pk).update(featured_until=timezone.now() + timedelta(days=2))
        r = self.client.patch(self.url(self.closed), {"is_featured": False}, format="json")
        self.assertEqual(r.status_code, 200)

    def test_unknown_job_is_404(self):
        self.login(self.admin)
        r = self.client.patch(reverse("admin-job-featured", args=[999999]), {"is_featured": True}, format="json")
        self.assertEqual(r.status_code, 404)

    def test_only_admin_may_feature(self):
        for who, code in ((self.cand, 403), (self.emp1, 403), (None, 401)):
            with self.subTest(who=who and who.role):
                self.anon() if who is None else self.login(who)
                r = self.client.patch(self.url(), {"is_featured": True}, format="json")
                self.assertEqual(r.status_code, code)
        self.assertIsNone(Job.objects.get(pk=self.py.pk).featured_until)

    def test_employer_cannot_feature_by_editing_the_job(self):
        self.login(self.emp1)
        until = (timezone.now() + timedelta(days=90)).isoformat()
        for url in (reverse("employer-job-detail", args=[self.py.pk]), reverse("job-detail", args=[self.py.pk])):
            self.client.patch(url, {"featured_until": until, "is_featured": True}, format="json")
        self.assertIsNone(Job.objects.get(pk=self.py.pk).featured_until)

    def test_featuring_is_logged(self):
        self.login(self.admin)
        with self.assertLogs("security", level="INFO") as cm:
            self.client.patch(self.url(), {"is_featured": True}, format="json")
            self.client.patch(self.url(), {"is_featured": False}, format="json")
        text = "\n".join(cm.output)
        self.assertIn("job featured", text)
        self.assertIn("job unfeatured", text)


# ---------------------------------------------------------------------
# 7. query counts: the number of SQL queries must not grow with the data
# ---------------------------------------------------------------------
class QueryCountTests(Base):
    def count(self, url, qs=""):
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get(url + qs)
        self.assertEqual(r.status_code, 200, r.content)
        return len(ctx)

    def test_list_feed_featured_latest_use_a_fixed_number_of_queries(self):
        cases = [
            (reverse("job-list"), "?page_size=100"),
            (reverse("job-list"), "?page_size=100&skills=python,django&job_type=full_time,contract&experience=2&salary_from=300000"),
            (reverse("job-list"), "?page_size=100&search=developer"),
            (reverse("job-feed"), "?page_size=100&skills=python"),
            (reverse("job-featured"), "?page_size=100"),
            (reverse("job-latest"), "?page_size=100&days=30"),
        ]
        Job.objects.update(featured_until=timezone.now() + timedelta(days=5))
        small = [self.count(u, q) for u, q in cases]
        for i in range(40):
            self.make(title=f"Developer Engineer {i}", skills_required="Python, Django")
        Job.objects.update(featured_until=timezone.now() + timedelta(days=5))
        big = [self.count(u, q) for u, q in cases]
        self.assertEqual(small, big)
        self.assertTrue(all(n <= 4 for n in big), big)          # auth + (count) + page, never one per row

    def test_skill_suggestions_use_one_query_after_login(self):
        a = self.count(reverse("job-skills"))
        for i in range(20):
            self.make(skills_required=f"Python, Skill{i}")
        self.assertEqual(a, self.count(reverse("job-skills")))
