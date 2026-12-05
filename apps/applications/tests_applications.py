"""Day 18 - job application system tests.

Run with:  python manage.py test apps.applications
Uploaded files go to a temporary folder that is deleted afterwards.
"""
import os
import shutil
from datetime import timedelta
import tempfile
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models.query import QuerySet
from django.test import override_settings
from django.utils import timezone
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tests_resume import make_pdf
from apps.jobs.models import Job

from .models import Application, ApplicationEvent

TEMP_MEDIA = tempfile.mkdtemp(prefix="zecpath_app_media_")


def future(days=3):
    return (timezone.now() + timedelta(days=days)).isoformat()


def pdf_upload(marker=b"A", name="My CV.pdf"):
    return SimpleUploadedFile(name, make_pdf(extra=marker), content_type="application/pdf")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ApplicationBase(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)
        os.makedirs(TEMP_MEDIA, exist_ok=True)
        self.pw = "Str0ng#Pass99"
        self.admin = User.objects.create_superuser(email="admin@z.com", password=self.pw)
        self.emp1 = User.objects.create_user(email="e1@z.com", password=self.pw, role=Role.EMPLOYER)
        self.emp2 = User.objects.create_user(email="e2@z.com", password=self.pw, role=Role.EMPLOYER)
        self.cand = User.objects.create_user(email="c1@z.com", password=self.pw, role=Role.CANDIDATE, phone="9000000001")
        self.cand2 = User.objects.create_user(email="c2@z.com", password=self.pw, role=Role.CANDIDATE, phone="9000000002")
        for u in (self.emp1, self.emp2):
            u.employer_profile.company_name = f"Company {u.pk}"
            u.employer_profile.save()
        profile = self.cand.candidate_profile
        profile.skills, profile.location, profile.experience_years = "Python, Django", "Kochi", 3
        profile.save()
        self.job = Job.objects.create(employer=self.emp1.employer_profile, title="Django Dev",
                                      description="Build APIs", location="Kochi")
        self.job2 = Job.objects.create(employer=self.emp1.employer_profile, title="QA Engineer",
                                       description="Test things", location="Pune")

    # helpers
    def login(self, user):
        r = self.client.post(reverse("login"), {"email": user.email, "password": self.pw})
        self.assertEqual(r.status_code, 200, r.content)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")

    def upload_resume(self, user, marker=b"A"):
        self.login(user)
        r = self.client.post(reverse("candidate-resume"), {"resume": pdf_upload(marker)}, format="multipart")
        self.assertIn(r.status_code, (200, 201), r.content)

    def apply(self, job=None, **body):
        return self.client.post(reverse("apply", args=[(job or self.job).pk]), body, format="json")

    def ready_candidate(self, user=None, marker=b"A"):
        """Candidate with a resume, logged in."""
        self.upload_resume(user or self.cand, marker)

    def applied(self, job=None):
        self.ready_candidate()
        r = self.apply(job)
        self.assertEqual(r.status_code, 201, r.content)
        return Application.objects.get(pk=r.data["data"]["id"] if "data" in r.data else r.data["id"])


def body(r):
    """Response body without the standard envelope."""
    return r.data["data"] if isinstance(r.data, dict) and "data" in r.data and "success" in r.data else r.data


class ApplyTests(ApplicationBase):
    def test_apply_creates_record_snapshot_and_history(self):
        self.ready_candidate()
        r = self.apply(cover_note="  I love Django  ")
        self.assertEqual(r.status_code, 201, r.content)
        app = Application.objects.get()
        self.assertEqual(app.status, "applied")
        self.assertEqual(app.cover_note, "I love Django")
        self.assertEqual(app.candidate, self.cand.candidate_profile)
        self.assertEqual(app.resume_original_name, "My CV.pdf")
        self.assertEqual(app.resume_size, len(make_pdf(extra=b"A")))
        self.assertEqual(len(app.resume_hash), 64)
        self.assertEqual(app.profile_snapshot["skills"], "Python, Django")
        self.assertEqual(app.profile_snapshot["experience_years"], 3)
        self.assertEqual(app.history.count(), 1)
        first = app.history.get()
        self.assertEqual((first.from_status, first.to_status), ("", "applied"))
        self.assertEqual(first.changed_by, self.cand)

    def test_snapshot_file_has_a_server_made_name(self):
        app = self.applied()
        self.assertRegex(app.resume_snapshot.name,
                         rf"^application_resumes/job_{self.job.pk}/candidate_{app.candidate_id}_\d{{8}}-\d{{6}}_[0-9a-f]{{8}}\.pdf$")
        self.assertNotIn("CV", app.resume_snapshot.name)
        self.assertNotEqual(app.resume_snapshot.name, app.candidate.resume.name)

    def test_resume_is_required(self):
        self.login(self.cand)
        r = self.apply()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["error_code"], "resume_required")
        self.assertEqual(Application.objects.count(), 0)

    def test_duplicate_application_is_refused(self):
        self.ready_candidate()
        self.assertEqual(self.apply().status_code, 201)
        r = self.apply()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Application.objects.count(), 1)
        self.assertEqual(self.apply(self.job2).status_code, 201)       # another job is fine

    def test_duplicate_is_also_blocked_by_the_database(self):
        app = self.applied()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Application.objects.create(job=app.job, candidate=app.candidate)

    def test_double_click_race_creates_one_record_and_no_orphan_file(self):
        self.ready_candidate()
        self.assertEqual(self.apply().status_code, 201)
        with mock.patch.object(QuerySet, "exists", return_value=False):      # the pre-check "misses"
            r = self.apply()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Application.objects.count(), 1)
        folder = os.path.join(TEMP_MEDIA, "application_resumes", f"job_{self.job.pk}")
        self.assertEqual(len(os.listdir(folder)), 1)

    def test_closed_job_cannot_be_applied_to(self):
        self.ready_candidate()
        Job.objects.filter(pk=self.job.pk).update(status="closed")
        self.assertEqual(self.apply().status_code, 404)
        self.assertEqual(Application.objects.count(), 0)

    def test_unknown_job_is_404(self):
        self.ready_candidate()
        r = self.client.post(reverse("apply", args=[99999]))
        self.assertEqual(r.status_code, 404)

    def test_job_of_a_blocked_employer_is_404(self):
        self.ready_candidate()
        User.objects.filter(pk=self.emp1.pk).update(is_active=False)
        self.assertEqual(self.apply().status_code, 404)

    def test_deactivated_candidate_cannot_apply(self):
        self.ready_candidate()
        profile = self.cand.candidate_profile
        profile.is_deleted = True
        profile.save()
        self.assertEqual(self.apply().status_code, 403)

    def test_only_candidates_can_apply(self):
        for user in (self.emp1, self.admin):
            self.login(user)
            self.assertEqual(self.apply().status_code, 403)
        self.client.credentials()
        self.assertEqual(self.apply().status_code, 401)

    def test_client_cannot_set_status_score_or_resume_details(self):
        self.ready_candidate()
        r = self.apply(status="selected", ats_score=99, resume_original_name="evil.exe",
                       resume_hash="x" * 64, candidate=self.cand2.candidate_profile.pk)
        self.assertEqual(r.status_code, 201)
        app = Application.objects.get()
        self.assertEqual(app.status, "applied")
        self.assertIsNone(app.ats_score)
        self.assertEqual(app.resume_original_name, "My CV.pdf")
        self.assertNotEqual(app.resume_hash, "x" * 64)
        self.assertEqual(app.candidate, self.cand.candidate_profile)

    def test_cover_note_is_limited_to_1000_characters(self):
        self.ready_candidate()
        self.assertEqual(self.apply(cover_note="x" * 1001).status_code, 400)
        self.assertEqual(Application.objects.count(), 0)

    def test_missing_resume_file_on_disk_is_a_clean_400(self):
        self.ready_candidate()
        profile = type(self.cand.candidate_profile).objects.get(user=self.cand)
        os.remove(profile.resume.path)
        r = self.apply()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Application.objects.count(), 0)


class ResumeSnapshotTests(ApplicationBase):
    def test_replacing_the_resume_does_not_change_the_snapshot(self):
        app = self.applied()
        old_bytes = make_pdf(extra=b"A")
        self.client.post(reverse("candidate-resume"), {"resume": pdf_upload(b"B", "New.pdf")}, format="multipart")
        r = self.client.get(reverse("my-application-resume", args=[app.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), old_bytes)
        self.assertIn("My CV.pdf", r["Content-Disposition"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")

    def test_deleting_the_resume_keeps_the_snapshot(self):
        app = self.applied()
        self.assertEqual(self.client.delete(reverse("candidate-resume")).status_code, 204)
        r = self.client.get(reverse("my-application-resume", args=[app.pk]))
        self.assertEqual(r.status_code, 200)

    def test_employer_gets_the_resume_that_was_sent_with_the_application(self):
        app = self.applied()
        self.client.post(reverse("candidate-resume"), {"resume": pdf_upload(b"B", "New.pdf")}, format="multipart")
        self.login(self.emp1)
        r = self.client.get(reverse("application-resume", args=[app.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), make_pdf(extra=b"A"))

    def test_other_employer_and_candidate_cannot_download(self):
        app = self.applied()
        self.login(self.emp2)
        self.assertEqual(self.client.get(reverse("application-resume", args=[app.pk])).status_code, 404)
        self.upload_resume(self.cand2)
        self.assertEqual(self.client.get(reverse("my-application-resume", args=[app.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("application-resume", args=[app.pk])).status_code, 403)

    def test_old_application_without_snapshot_falls_back_to_the_current_resume(self):
        self.upload_resume(self.cand, b"A")
        app = Application.objects.create(job=self.job, candidate=self.cand.candidate_profile)   # made before Day 18
        r = self.client.get(reverse("my-application-resume", args=[app.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), make_pdf(extra=b"A"))

    def test_old_application_and_no_resume_at_all_is_404(self):
        app = Application.objects.create(job=self.job, candidate=self.cand.candidate_profile)
        self.login(self.cand)
        self.assertEqual(self.client.get(reverse("my-application-resume", args=[app.pk])).status_code, 404)

    def test_snapshot_file_is_removed_with_the_application(self):
        app = self.applied()
        path = app.resume_snapshot.path
        self.assertTrue(os.path.exists(path))
        app.delete()
        self.assertFalse(os.path.exists(path))


class TrackingTests(ApplicationBase):
    def test_applied_job_list_shows_only_own_applications(self):
        self.ready_candidate()
        self.apply(self.job)
        self.apply(self.job2)
        r = self.client.get(reverse("my-applications"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["count"], 2)
        row = r.data["results"][0]
        self.assertEqual(row["job_title"], "QA Engineer")          # newest first
        self.assertEqual(row["company_name"], f"Company {self.emp1.pk}")
        self.assertTrue(row["can_withdraw"])
        self.assertNotIn("profile_snapshot", row)
        self.login(self.cand2)
        self.assertEqual(self.client.get(reverse("my-applications")).data["count"], 0)

    def test_list_filters_search_and_ordering(self):
        self.ready_candidate()
        self.apply(self.job)
        self.apply(self.job2)
        first = Application.objects.get(job=self.job)
        Application.objects.filter(pk=first.pk).update(status="shortlisted")
        url = reverse("my-applications")
        self.assertEqual(self.client.get(url, {"status": "shortlisted"}).data["count"], 1)
        self.assertEqual(self.client.get(url, {"job": self.job2.pk}).data["count"], 1)
        self.assertEqual(self.client.get(url, {"search": "django"}).data["count"], 1)
        self.assertEqual(self.client.get(url, {"ordering": "applied_at"}).data["results"][0]["job"], self.job.pk)
        self.assertEqual(self.client.get(url, {"status": "bogus"}).status_code, 400)

    def test_list_uses_a_fixed_number_of_queries(self):
        self.ready_candidate()
        self.apply(self.job)
        with CaptureQueriesContext(connection) as small:
            self.client.get(reverse("my-applications"))
        for i in range(6):
            job = Job.objects.create(employer=self.emp2.employer_profile, title=f"J{i}",
                                     description="d", location="Goa")
            self.apply(job)
        with CaptureQueriesContext(connection) as large:
            self.client.get(reverse("my-applications"))
        self.assertEqual(len(small), len(large))

    def test_detail_contains_history_and_snapshot_data(self):
        app = self.applied()
        r = self.client.get(reverse("my-application-detail", args=[app.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["profile_snapshot"]["location"], "Kochi")
        self.assertEqual(r.data["resume_name"], "My CV.pdf")
        self.assertEqual([h["to_status"] for h in r.data["history"]], ["applied"])

    def test_history_endpoint_lists_changes_oldest_first(self):
        app = self.applied()
        self.login(self.emp1)
        self.client.patch(reverse("application-status", args=[app.pk]), {"status": "shortlisted", "note": "Good CV"}, format="json")
        self.login(self.cand)
        r = self.client.get(reverse("my-application-history", args=[app.pk]))
        self.assertEqual(r.status_code, 200)
        rows = body(r)
        self.assertEqual([(h["from_status"], h["to_status"]) for h in rows], [("", "applied"), ("applied", "shortlisted")])
        self.assertEqual(rows[1]["changed_by_role"], "employer")
        self.assertEqual(rows[1]["note"], "")            # an employer's note is internal
        self.assertEqual(rows[1]["action"], "shortlist")

    def test_summary_counts_per_status(self):
        self.ready_candidate()
        self.apply(self.job)
        self.apply(self.job2)
        Application.objects.filter(job=self.job).update(status="rejected")
        r = self.client.get(reverse("my-applications-summary"))
        self.assertEqual(r.status_code, 200)
        data = body(r)
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["by_status"]["applied"], 1)
        self.assertEqual(data["by_status"]["rejected"], 1)
        self.assertEqual(data["by_status"]["selected"], 0)

    def test_ownership_other_candidates_cannot_see_or_withdraw(self):
        app = self.applied()
        self.upload_resume(self.cand2)
        for name in ("my-application-detail", "my-application-history", "my-application-resume"):
            self.assertEqual(self.client.get(reverse(name, args=[app.pk])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse("my-application-withdraw", args=[app.pk])).status_code, 404)
        app.refresh_from_db()
        self.assertEqual(app.status, "applied")

    def test_tracking_urls_are_candidate_only(self):
        app = self.applied()
        self.client.credentials()
        for name, args in (("my-applications", []), ("my-applications-summary", []),
                           ("my-application-detail", [app.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 401, name)
        for user in (self.emp1, self.admin):
            self.login(user)
            for name, args in (("my-applications", []), ("my-application-detail", [app.pk])):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403, name)


class WithdrawTests(ApplicationBase):
    def test_candidate_can_withdraw_and_it_is_recorded(self):
        app = self.applied()
        r = self.client.post(reverse("my-application-withdraw", args=[app.pk]), {"note": "Found another job"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        app.refresh_from_db()
        self.assertEqual(app.status, "withdrawn")
        self.assertIsNotNone(app.status_updated_at)
        last = app.history.last()
        self.assertEqual((last.from_status, last.to_status, last.note), ("applied", "withdrawn", "Found another job"))
        self.assertEqual(last.changed_by, self.cand)

    def test_withdrawn_application_cannot_be_withdrawn_again_or_reapplied(self):
        app = self.applied()
        url = reverse("my-application-withdraw", args=[app.pk])
        self.client.post(url)
        self.assertEqual(self.client.post(url).status_code, 409)       # locked stage
        self.assertEqual(self.apply().status_code, 400)               # still a duplicate
        self.assertEqual(Application.objects.count(), 1)

    def test_selected_application_cannot_be_withdrawn(self):
        app = self.applied()
        Application.objects.filter(pk=app.pk).update(status="selected")
        r = self.client.post(reverse("my-application-withdraw", args=[app.pk]))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(Application.objects.get().status, "selected")

    def test_employer_cannot_move_a_withdrawn_application(self):
        app = self.applied()
        self.client.post(reverse("my-application-withdraw", args=[app.pk]))
        self.login(self.emp1)
        r = self.client.patch(reverse("application-status", args=[app.pk]), {"status": "shortlisted"}, format="json")
        self.assertEqual(r.status_code, 409)


class EmployerPipelineTests(ApplicationBase):
    def setUp(self):
        super().setUp()
        self.app = self.applied()
        self.login(self.emp1)
        self.url = reverse("application-status", args=[self.app.pk])

    def move(self, status, **extra):
        if status == "interview_scheduled":
            extra.setdefault("interview_at", future(3))
        if status == "rejected":
            extra.setdefault("reason", "Not enough experience")
        return self.client.patch(self.url, {"status": status, **extra}, format="json")

    def test_full_pipeline_writes_one_history_row_per_step(self):
        for step in ("shortlisted", "interview_scheduled", "selected"):
            r = self.move(step)
            self.assertEqual(r.status_code, 200, r.content)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "selected")
        self.assertEqual([h.to_status for h in self.app.history.all()],
                         ["applied", "shortlisted", "interview_scheduled", "selected"])
        self.assertTrue(all(h.changed_by == self.emp1 for h in self.app.history.all()[1:]))

    def test_steps_cannot_be_skipped(self):
        self.assertEqual(self.move("selected").status_code, 409)
        self.assertEqual(self.move("interview_scheduled").status_code, 409)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "applied")
        self.assertEqual(self.app.history.count(), 1)

    def test_final_states_cannot_change(self):
        self.move("rejected")
        for step in ("shortlisted", "selected"):
            self.assertEqual(self.move(step).status_code, 409)

    def test_same_status_is_a_400(self):
        self.move("shortlisted")
        self.assertEqual(self.move("shortlisted").status_code, 400)

    def test_employer_cannot_set_applied_or_withdrawn(self):
        self.assertEqual(self.move("withdrawn").status_code, 400)
        self.assertEqual(self.move("applied").status_code, 400)
        self.assertEqual(self.move("nonsense").status_code, 400)
        self.assertEqual(self.client.patch(self.url, {}, format="json").status_code, 400)

    def test_failed_change_leaves_no_history(self):
        self.move("selected")
        self.assertEqual(self.app.history.count(), 1)

    def test_other_employer_gets_404(self):
        self.login(self.emp2)
        self.assertEqual(self.move("shortlisted").status_code, 404)
        self.assertEqual(self.client.get(reverse("application-detail", args=[self.app.pk])).status_code, 404)

    def test_candidate_and_admin_cannot_use_employer_urls(self):
        for user in (self.cand, self.admin):
            self.login(user)
            self.assertEqual(self.move("shortlisted").status_code, 403)
            self.assertEqual(self.client.get(reverse("application-detail", args=[self.app.pk])).status_code, 403)

    def test_employer_detail_shows_snapshot_and_history(self):
        self.move("shortlisted", note="Strong profile")
        r = self.client.get(reverse("application-detail", args=[self.app.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["candidate_email"], "c1@z.com")
        self.assertEqual(r.data["profile_snapshot"]["skills"], "Python, Django")
        self.assertEqual(r.data["history"][-1]["note"], "Strong profile")
        self.assertEqual(r.data["job_title"], "Django Dev")

    def test_applicants_list_still_works_and_hides_deactivated_candidates(self):
        url = reverse("job-applicants", args=[self.job.pk])
        self.assertEqual(self.client.get(url).data["count"], 1)
        profile = self.cand.candidate_profile
        profile.is_deleted = True
        profile.save()
        self.assertEqual(self.client.get(url).data["count"], 0)
        self.assertEqual(self.client.get(reverse("application-detail", args=[self.app.pk])).status_code, 404)

    def test_status_change_does_not_touch_the_snapshot(self):
        before = (self.app.resume_snapshot.name, self.app.resume_hash)
        self.move("shortlisted")
        self.app.refresh_from_db()
        self.assertEqual((self.app.resume_snapshot.name, self.app.resume_hash), before)

    def test_events_survive_when_the_changing_user_is_deleted(self):
        self.move("shortlisted")
        event = self.app.history.last()
        ApplicationEvent.objects.filter(pk=event.pk).update(changed_by=None)
        self.assertIsNone(ApplicationEvent.objects.get(pk=event.pk).changed_by)
