"""Day 19 - ATS status system and workflow engine tests.

Run with:  python manage.py test apps.applications.tests_ats
"""
from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User

from . import services
from . import workflow as wf
from .models import Application, ApplicationEvent
from .tests_applications import ApplicationBase, future, body


class AtsBase(ApplicationBase):
    """Adds helpers to put an application into any stage through the real API."""

    def setUp(self):
        super().setUp()
        self.app = self.applied()                        # logged in as the candidate, stage 'applied'
        self.login(self.emp1)

    def url(self, name, app=None):
        return reverse(name, args=[(app or self.app).pk])

    def act(self, name, data=None, app=None, user=None):
        if user:
            self.login(user)
        return self.client.post(self.url(name, app), data or {}, format="json")

    def reload(self):
        self.app.refresh_from_db()
        return self.app

    def login(self, user):
        cache.clear()                    # the login throttle is not what these tests are about
        super().login(user)

    def to_stage(self, stage):
        """Walk the application to `stage` with the employer endpoints, skipping stages already passed."""
        self.login(self.emp1)
        order = ["applied", "shortlisted", "interview_scheduled", "selected"]
        if stage == "rejected":
            return self.assertEqual(self.act("application-reject", {"reason": "Not a fit"}).status_code, 200)
        steps = {"shortlisted": ("application-shortlist", {}),
                 "interview_scheduled": ("application-schedule-interview", {"interview_at": future(2)}),
                 "selected": ("application-select", {})}
        for step in order[order.index(self.reload().status) + 1: order.index(stage) + 1]:
            name, data = steps[step]
            self.assertEqual(self.act(name, data).status_code, 200, step)

    def force(self, stage):
        Application.objects.filter(pk=self.app.pk).update(status=stage)


# ------------------------------------------------------------ 1. status system

class StatusSystemTests(AtsBase):
    def test_the_five_stages_of_the_design_exist(self):
        values = {v for v, _ in Application.Status.choices}
        self.assertTrue({"applied", "shortlisted", "interview_scheduled", "rejected", "selected"} <= values)
        self.assertEqual(Application.Status.INTERVIEW_SCHEDULED.label, "Interview scheduled")

    def test_transition_table(self):
        self.assertEqual(wf.TRANSITIONS["applied"], ("shortlisted", "rejected", "withdrawn"))
        self.assertEqual(wf.TRANSITIONS["shortlisted"], ("interview_scheduled", "rejected", "withdrawn"))
        self.assertEqual(wf.TRANSITIONS["interview_scheduled"], ("selected", "rejected", "withdrawn"))
        self.assertEqual(set(wf.TRANSITIONS), {s for s, _ in Application.Status.choices})

    def test_locked_stages_are_the_ones_without_a_next_step(self):
        self.assertEqual(wf.LOCKED_STAGES, {"selected", "rejected", "withdrawn"})
        self.assertTrue(wf.is_locked("selected"))
        self.assertFalse(wf.is_locked("interview_scheduled"))

    def test_allowed_next_depends_on_who_asks(self):
        self.assertEqual(wf.allowed_next("shortlisted", "employer"), ["interview_scheduled", "rejected"])
        self.assertEqual(wf.allowed_next("shortlisted", "candidate"), ["withdrawn"])
        self.assertEqual(wf.allowed_next("selected", "employer"), [])

    def test_every_possible_move_is_checked_against_the_table(self):
        """All 6 x 6 combinations through the service: allowed ones work, all others answer 409/400."""
        stages = [s for s, _ in Application.Status.choices]
        for old in stages:
            for new in stages:
                self.force(old)
                Application.objects.filter(pk=self.app.pk).update(status=old)
                kwargs = {"interview_at": timezone.now() + timedelta(days=2), "reason": "Not a fit"}
                user = self.cand if new == "withdrawn" else self.emp1
                label = f"{old} -> {new}"
                if old in wf.LOCKED_STAGES or new == old or new not in wf.TRANSITIONS[old] or new == "applied":
                    with self.assertRaises(Exception, msg=label) as ctx:
                        services.change_status(self.app, new, user, **kwargs)
                    self.assertIn(getattr(ctx.exception, "status_code", None), (400, 409), label)
                    self.assertEqual(Application.objects.get(pk=self.app.pk).status, old, label)
                else:
                    services.change_status(self.app, new, user, **kwargs)
                    self.assertEqual(Application.objects.get(pk=self.app.pk).status, new, label)


# --------------------------------------------------------- 2. employer actions

class ShortlistTests(AtsBase):
    def test_shortlist(self):
        r = self.act("application-shortlist", {"note": "Strong CV"})
        self.assertEqual(r.status_code, 200, r.content)
        d = body(r)
        self.assertEqual(d["status"], "shortlisted")
        self.assertIsNotNone(d["shortlisted_at"])
        self.assertEqual(d["allowed_next"], ["interview_scheduled", "rejected"])
        self.assertEqual(d["history"][-1]["action"], "shortlist")
        self.assertEqual(d["history"][-1]["note"], "Strong CV")

    def test_shortlisting_twice_is_a_400(self):
        self.act("application-shortlist")
        self.assertEqual(self.act("application-shortlist").status_code, 400)

    def test_cannot_shortlist_after_the_interview_stage(self):
        self.to_stage("interview_scheduled")
        self.assertEqual(self.act("application-shortlist").status_code, 409)


class RejectTests(AtsBase):
    def test_reject_needs_a_reason(self):
        for payload in ({}, {"reason": ""}, {"reason": "  "}, {"reason": "ab"}):
            self.assertEqual(self.act("application-reject", payload).status_code, 400, payload)
        self.assertEqual(self.reload().status, "applied")

    def test_reject_from_each_open_stage(self):
        for stage in ("applied", "shortlisted", "interview_scheduled"):
            Application.objects.filter(pk=self.app.pk).update(status=stage)
            r = self.act("application-reject", {"reason": "Position filled", "note": "internal"})
            self.assertEqual(r.status_code, 200, (stage, r.content))
            self.assertEqual(self.reload().status, "rejected")
            self.assertEqual(self.app.rejection_reason, "Position filled")
            self.assertIsNotNone(self.app.rejected_at)
            Application.objects.filter(pk=self.app.pk).update(status="applied", rejection_reason="")

    def test_rejection_reason_is_in_the_audit_log_but_hidden_from_the_candidate(self):
        self.act("application-reject", {"reason": "Salary expectation too high", "note": "call him later"})
        self.login(self.cand)
        detail = body(self.client.get(self.url("my-application-detail")))
        self.assertEqual(detail["status"], "rejected")
        self.assertNotIn("rejection_reason", detail)
        self.assertNotIn("Salary", str(detail))
        self.assertNotIn("call him later", str(detail))
        self.assertNotIn("Salary", str(body(self.client.get(self.url("my-application-history")))))
        self.login(self.emp1)
        d = body(self.client.get(self.url("application-detail")))
        self.assertEqual(d["rejection_reason"], "Salary expectation too high")
        self.assertEqual(d["history"][-1]["metadata"]["reason"], "Salary expectation too high")


class InterviewTests(AtsBase):
    def setUp(self):
        super().setUp()
        self.act("application-shortlist")

    def test_schedule_interview(self):
        at = future(5)
        r = self.act("application-schedule-interview", {
            "interview_at": at, "interview_mode": "online", "interview_details": "https://meet.example/abc",
            "note": "Panel of two"})
        self.assertEqual(r.status_code, 200, r.content)
        d = body(r)
        self.assertEqual(d["status"], "interview_scheduled")
        self.assertEqual(d["interview_mode"], "online")
        self.assertEqual(d["interview_details"], "https://meet.example/abc")
        self.assertIsNotNone(d["interview_scheduled_at"])
        self.assertEqual(d["history"][-1]["action"], "schedule_interview")
        self.assertEqual(d["history"][-1]["metadata"]["mode"], "online")

    def test_candidate_sees_the_interview_details(self):
        self.act("application-schedule-interview", {"interview_at": future(5), "interview_mode": "onsite",
                                                    "interview_details": "Kochi office, 3rd floor"})
        self.login(self.cand)
        d = body(self.client.get(self.url("my-application-detail")))
        self.assertEqual(d["status"], "interview_scheduled")
        self.assertEqual(d["interview_mode"], "onsite")
        self.assertEqual(d["interview_details"], "Kochi office, 3rd floor")
        self.assertIsNotNone(d["interview_at"])

    def test_interview_time_is_required_and_must_be_sensible(self):
        self.assertEqual(self.act("application-schedule-interview", {}).status_code, 400)
        self.assertEqual(self.act("application-schedule-interview", {"interview_at": "not a date"}).status_code, 400)
        past = self.act("application-schedule-interview", {"interview_at": future(-1)})
        self.assertEqual(past.status_code, 400)
        self.assertEqual(past.data["error_code"], "interview_in_past")
        far = self.act("application-schedule-interview", {"interview_at": future(400)})
        self.assertEqual(far.status_code, 400)
        self.assertEqual(far.data["error_code"], "interview_too_far")
        bad_mode = self.act("application-schedule-interview", {"interview_at": future(2), "interview_mode": "carrier pigeon"})
        self.assertEqual(bad_mode.status_code, 400)
        self.assertEqual(self.reload().status, "shortlisted")
        self.assertEqual(self.app.history.count(), 2)          # applied + shortlisted only

    def test_cannot_schedule_before_shortlisting(self):
        self.force("applied")
        r = self.act("application-schedule-interview", {"interview_at": future(2)})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error_code"], "invalid_transition")

    def test_reschedule_keeps_the_stage_and_is_logged(self):
        first = future(3)
        self.act("application-schedule-interview", {"interview_at": first})
        r = self.act("application-schedule-interview", {"interview_at": future(6), "interview_details": "New link"})
        self.assertEqual(r.status_code, 200, r.content)
        app = self.reload()
        self.assertEqual(app.status, "interview_scheduled")
        self.assertEqual(app.interview_details, "New link")
        last = app.history.last()
        self.assertEqual(last.action, "reschedule_interview")
        self.assertEqual((last.from_status, last.to_status), ("interview_scheduled", "interview_scheduled"))
        self.assertIn("previous_interview_at", last.metadata)
        self.assertEqual(app.history.filter(action="schedule_interview").count(), 1)

    def test_reschedule_still_validates_the_time(self):
        self.act("application-schedule-interview", {"interview_at": future(3)})
        r = self.act("application-schedule-interview", {"interview_at": future(-2)})
        self.assertEqual(r.status_code, 400)

    def test_cannot_reschedule_after_selection(self):
        self.act("application-schedule-interview", {"interview_at": future(3)})
        self.act("application-select")
        r = self.act("application-schedule-interview", {"interview_at": future(6)})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error_code"], "stage_locked")


class SelectTests(AtsBase):
    def test_select_after_interview(self):
        self.to_stage("interview_scheduled")
        r = self.act("application-select", {"note": "Offer sent"})
        self.assertEqual(r.status_code, 200, r.content)
        d = body(r)
        self.assertEqual(d["status"], "selected")
        self.assertTrue(d["is_locked"])
        self.assertEqual(d["allowed_next"], [])
        self.assertIsNotNone(d["selected_at"])

    def test_cannot_select_before_the_interview(self):
        for stage in ("applied", "shortlisted"):
            self.force(stage)
            r = self.act("application-select")
            self.assertEqual(r.status_code, 409, stage)
            self.assertEqual(r.data["error_code"], "invalid_transition")
        self.assertEqual(self.reload().status, "shortlisted")


class MoveBetweenStagesTests(AtsBase):
    def move(self, **data):
        return self.client.patch(self.url("application-status"), data, format="json")

    def test_generic_endpoint_follows_the_same_rules(self):
        self.assertEqual(self.move(status="shortlisted").status_code, 200)
        r = self.move(status="interview_scheduled")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["error_code"], "interview_at_required")
        self.assertEqual(self.move(status="interview_scheduled", interview_at=future(2)).status_code, 200)
        self.assertEqual(self.move(status="selected").status_code, 200)
        self.assertEqual(self.move(status="rejected", reason="late change").status_code, 409)

    def test_generic_reject_needs_a_reason(self):
        r = self.move(status="rejected")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["error_code"], "reason_required")

    def test_employer_cannot_set_applied_withdrawn_or_unknown_stages(self):
        for status in ("applied", "withdrawn", "hired", "interview", "nonsense"):
            self.assertEqual(self.move(status=status).status_code, 400, status)
        self.assertEqual(self.reload().status, "applied")

    def test_generic_url_is_patch_only(self):
        self.assertEqual(self.client.post(self.url("application-status"), {"status": "shortlisted"}, format="json").status_code, 405)

    def test_transitions_endpoint_explains_the_next_steps(self):
        self.act("application-shortlist")
        d = body(self.client.get(self.url("application-transitions")))
        self.assertEqual(d["status"], "shortlisted")
        self.assertFalse(d["is_locked"])
        self.assertEqual(d["allowed_next"], ["interview_scheduled", "rejected"])
        self.assertEqual(d["requires"], {"interview_scheduled": ["interview_at"], "rejected": ["reason"]})
        self.to_stage("interview_scheduled")
        self.assertTrue(body(self.client.get(self.url("application-transitions")))["can_reschedule_interview"])
        self.act("application-select")
        d = body(self.client.get(self.url("application-transitions")))
        self.assertTrue(d["is_locked"])
        self.assertEqual(d["allowed_next"], [])

    def test_job_pipeline_counts(self):
        other = Application.objects.create(job=self.job, candidate=self.cand2.candidate_profile)
        self.act("application-shortlist")
        d = body(self.client.get(reverse("job-pipeline", args=[self.job.pk])))
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["by_status"]["applied"], 1)
        self.assertEqual(d["by_status"]["shortlisted"], 1)
        self.assertEqual(d["by_status"]["selected"], 0)
        self.login(self.emp2)
        self.assertEqual(self.client.get(reverse("job-pipeline", args=[self.job.pk])).status_code, 404)
        other.delete()


# ----------------------------------------------------------------- 3. audit

class AuditTests(AtsBase):
    def test_each_action_writes_one_log_row_with_action_actor_ip_and_time(self):
        self.act("application-shortlist")
        self.act("application-schedule-interview", {"interview_at": future(3)})
        self.act("application-select")
        rows = list(self.app.history.all())
        self.assertEqual([r.action for r in rows], ["apply", "shortlist", "schedule_interview", "select"])
        self.assertEqual([(r.from_status, r.to_status) for r in rows],
                         [("", "applied"), ("applied", "shortlisted"),
                          ("shortlisted", "interview_scheduled"), ("interview_scheduled", "selected")])
        self.assertEqual(rows[0].changed_by, self.cand)
        self.assertTrue(all(r.changed_by == self.emp1 for r in rows[1:]))
        self.assertTrue(all(r.ip_address == "127.0.0.1" for r in rows))
        stamps = [r.created_at for r in rows]
        self.assertEqual(stamps, sorted(stamps))

    def test_stage_timestamps_are_set_when_each_stage_is_entered(self):
        app = self.reload()
        self.assertIsNone(app.shortlisted_at)
        self.assertIsNone(app.status_updated_at)
        self.act("application-shortlist")
        app = self.reload()
        self.assertIsNotNone(app.shortlisted_at)
        self.assertEqual(app.shortlisted_at, app.status_updated_at)
        self.assertIsNone(app.selected_at)
        self.to_stage("interview_scheduled")
        self.act("application-select")
        app = self.reload()
        self.assertIsNotNone(app.interview_scheduled_at)
        self.assertGreaterEqual(app.selected_at, app.interview_scheduled_at)
        self.assertGreaterEqual(app.interview_scheduled_at, app.shortlisted_at)

    def test_failed_actions_leave_no_trace(self):
        before = ApplicationEvent.objects.count()
        self.act("application-select")                                   # not allowed yet
        self.act("application-reject", {})                               # no reason
        self.act("application-schedule-interview", {"interview_at": future(-1)})
        self.assertEqual(ApplicationEvent.objects.count(), before)
        app = self.reload()
        self.assertEqual(app.status, "applied")
        self.assertIsNone(app.status_updated_at)

    def test_candidate_withdraw_is_logged_with_the_candidate_as_actor(self):
        self.login(self.cand)
        self.client.post(self.url("my-application-withdraw"), {"note": "Changed plans"}, format="json")
        last = self.app.history.last()
        self.assertEqual((last.action, last.changed_by, last.note), ("withdraw", self.cand, "Changed plans"))
        self.assertIsNotNone(self.reload().withdrawn_at)

    def test_candidate_history_shows_actions_but_not_employer_notes(self):
        self.act("application-shortlist", {"note": "internal remark"})
        self.login(self.cand)
        rows = body(self.client.get(self.url("my-application-history")))
        self.assertEqual([r["action"] for r in rows], ["apply", "shortlist"])
        self.assertEqual(rows[1]["note"], "")
        self.assertNotIn("metadata", rows[1])
        self.assertNotIn("ip_address", rows[1])

    def test_admin_audit_log(self):
        self.act("application-shortlist")
        self.act("application-reject", {"reason": "Not a fit"})
        self.login(self.admin)
        url = reverse("admin-application-events")
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["count"], 3)
        row = r.data["results"][0]                                       # newest first
        self.assertEqual(row["action"], "reject")
        self.assertEqual(row["ip_address"], "127.0.0.1")
        self.assertEqual(row["metadata"]["reason"], "Not a fit")
        self.assertEqual(row["job"], self.job.pk)
        self.assertEqual(self.client.get(url, {"action": "shortlist"}).data["count"], 1)
        self.assertEqual(self.client.get(url, {"application": self.app.pk}).data["count"], 3)
        self.assertEqual(self.client.get(url, {"application": 99999}).data["count"], 0)
        self.assertEqual(self.client.get(url, {"changed_by": self.emp1.pk}).data["count"], 2)
        self.assertEqual(self.client.get(url, {"to_status": "rejected"}).data["count"], 1)
        self.assertEqual(self.client.get(url, {"action": "bogus"}).status_code, 400)
        today = timezone.now().date().isoformat()
        self.assertEqual(self.client.get(url, {"from_date": today, "to_date": today}).data["count"], 3)
        self.assertEqual(self.client.get(url, {"from_date": "2030-01-01", "to_date": "2029-01-01"}).status_code, 400)

    def test_admin_audit_log_is_admin_only(self):
        url = reverse("admin-application-events")
        self.client.credentials()
        self.assertEqual(self.client.get(url).status_code, 401)
        for user in (self.emp1, self.cand):
            self.login(user)
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_log_rows_survive_when_the_actor_is_deleted(self):
        self.act("application-shortlist")
        User.objects.filter(pk=self.emp2.pk).delete()
        self.assertEqual(self.app.history.count(), 2)


# ------------------------------------------------------------- 4. business rules

class LockedStageTests(AtsBase):
    def test_nothing_can_change_in_a_locked_stage(self):
        for stage in ("selected", "rejected", "withdrawn"):
            self.force(stage)
            Application.objects.filter(pk=self.app.pk).update(interview_at=None)
            before = self.app.history.count()
            self.login(self.emp1)
            attempts = [
                self.act("application-shortlist"),
                self.act("application-reject", {"reason": "again"}),
                self.act("application-select"),
                self.act("application-schedule-interview", {"interview_at": future(3)}),
                self.client.patch(self.url("application-status"), {"status": "shortlisted"}, format="json"),
            ]
            for r in attempts:
                self.assertEqual(r.status_code, 409, (stage, r.content))
                self.assertEqual(r.data["error_code"], "stage_locked")
            self.login(self.cand)
            r = self.client.post(self.url("my-application-withdraw"))
            self.assertEqual(r.status_code, 409, stage)
            self.assertEqual(self.reload().status, stage)
            self.assertEqual(self.app.history.count(), before)

    def test_locked_message_names_the_stage(self):
        self.to_stage("rejected")
        r = self.act("application-select")
        self.assertIn("rejected", r.data["message"])


class StaleScreenTests(AtsBase):
    def test_expected_status_protects_against_a_stale_screen(self):
        self.act("application-shortlist")
        r = self.act("application-reject", {"reason": "Not a fit", "expected_status": "applied"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error_code"], "stale_status")
        self.assertEqual(self.reload().status, "shortlisted")
        ok = self.act("application-reject", {"reason": "Not a fit", "expected_status": "shortlisted"})
        self.assertEqual(ok.status_code, 200)

    def test_second_click_on_the_same_action_does_not_repeat_it(self):
        self.to_stage("interview_scheduled")
        self.assertEqual(self.act("application-select").status_code, 200)
        self.assertEqual(self.act("application-select").status_code, 409)
        self.assertEqual(self.app.history.filter(action="select").count(), 1)


class AccessTests(AtsBase):
    ACTIONS = ("application-shortlist", "application-reject", "application-select",
               "application-schedule-interview")

    def test_other_employer_gets_404_and_nothing_changes(self):
        before = self.app.history.count()
        for name in self.ACTIONS:
            r = self.act(name, {"reason": "x" * 5, "interview_at": future(2)}, user=self.emp2)
            self.assertEqual(r.status_code, 404, name)
        self.assertEqual(self.client.patch(self.url("application-status"), {"status": "shortlisted"}, format="json").status_code, 404)
        self.assertEqual(self.client.get(self.url("application-transitions")).status_code, 404)
        self.assertEqual(self.app.history.count(), before)

    def test_candidate_and_admin_get_403(self):
        for user in (self.cand, self.admin):
            for name in self.ACTIONS:
                self.assertEqual(self.act(name, {"reason": "xxxxx", "interview_at": future(2)}, user=user).status_code, 403, name)
            self.assertEqual(self.client.get(self.url("application-transitions")).status_code, 403)
        self.assertEqual(self.reload().status, "applied")

    def test_no_token_gets_401(self):
        self.client.credentials()
        for name in self.ACTIONS:
            self.assertEqual(self.act(name).status_code, 401, name)

    def test_deactivated_candidate_cannot_be_acted_on(self):
        profile = self.cand.candidate_profile
        profile.is_deleted = True
        profile.save()
        self.assertEqual(self.act("application-shortlist").status_code, 404)

    def test_client_cannot_inject_timestamps_or_status_through_the_body(self):
        r = self.act("application-shortlist", {"status": "selected", "selected_at": "2020-01-01T00:00:00Z",
                                               "rejection_reason": "x", "changed_by": self.cand.pk})
        self.assertEqual(r.status_code, 200)
        app = self.reload()
        self.assertEqual(app.status, "shortlisted")
        self.assertIsNone(app.selected_at)
        self.assertEqual(app.rejection_reason, "")
        self.assertEqual(self.app.history.last().changed_by, self.emp1)


class UpgradeCommandTests(AtsBase):
    def test_command_renames_day_18_stage_names(self):
        Application.objects.filter(pk=self.app.pk).update(status="interview")
        ApplicationEvent.objects.create(application=self.app, from_status="interview", to_status="hired", changed_by=self.emp1)
        ApplicationEvent.objects.filter(application=self.app).update(action="")
        out = StringIO()
        call_command("migrate_ats_statuses", stdout=out)
        self.assertEqual(self.reload().status, "interview_scheduled")
        event = self.app.history.last()
        self.assertEqual((event.from_status, event.to_status), ("interview_scheduled", "selected"))
        self.assertEqual(event.action, "select")
        self.assertEqual(self.app.history.first().action, "apply")
        call_command("migrate_ats_statuses", stdout=out)              # second run changes nothing
        self.assertEqual(self.reload().status, "interview_scheduled")
