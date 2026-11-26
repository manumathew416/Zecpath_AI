"""Day 15 - security review tests.

Each test below belongs to one finding in the review report (F-01 ... F-10),
or to a token / access rule that was checked and must stay true.

Run with:  python manage.py test apps.accounts.tests_security
"""
import base64
import json
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from apps.accounts import services
from apps.accounts.models import Role, User
from apps.jobs.models import Job


class SecurityBase(APITestCase):
    def setUp(self):
        cache.clear()
        self.client.raise_request_exception = False
        self.pw = "Str0ng#Pass99"
        self.admin = User.objects.create_superuser(email="admin@z.com", password=self.pw)
        self.emp = User.objects.create_user(email="e1@z.com", password=self.pw, role=Role.EMPLOYER)
        self.emp2 = User.objects.create_user(email="e2@z.com", password=self.pw, role=Role.EMPLOYER)
        self.cand = User.objects.create_user(email="c1@z.com", password=self.pw, role=Role.CANDIDATE)
        for user, name in ((self.emp, "Zecpath"), (self.emp2, "Other")):
            profile = user.employer_profile
            profile.company_name = name
            profile.save()
        self.open_job = self.make_job(self.emp, "Open job", "open")
        self.closed_job = self.make_job(self.emp, "Closed job", "closed")

    @staticmethod
    def make_job(employer_user, title, status):
        return Job.objects.create(
            employer=employer_user.employer_profile, title=title, description="d",
            location="Kochi", skills_required="python", min_experience=0, status=status)

    def login(self, user):
        r = self.client.post(reverse("login"), {"email": user.email, "password": self.pw}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()["data"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {data['access']}")
        return data

    def bearer(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")


# ---------------------------------------------------------------------
# F-01  block / unblock must understand "false"
# ---------------------------------------------------------------------
class BlockUnblockTests(SecurityBase):
    def block(self, value, fmt="json"):
        return self.client.patch(reverse("admin-user-active", args=[self.cand.pk]),
                                 {"is_active": value}, format=fmt)

    def test_false_in_every_form_really_blocks(self):
        self.login(self.admin)
        for value, fmt in ((False, "json"), ("false", "json"), ("false", "multipart"), ("0", "multipart")):
            User.objects.filter(pk=self.cand.pk).update(is_active=True)
            self.assertEqual(self.block(value, fmt).status_code, 200, (value, fmt))
            self.cand.refresh_from_db()
            self.assertFalse(self.cand.is_active, (value, fmt))

    def test_true_unblocks(self):
        self.login(self.admin)
        User.objects.filter(pk=self.cand.pk).update(is_active=False)
        self.assertEqual(self.block("true", "multipart").status_code, 200)
        self.cand.refresh_from_db()
        self.assertTrue(self.cand.is_active)

    def test_missing_or_nonsense_value_is_400_and_changes_nothing(self):
        self.login(self.admin)
        User.objects.filter(pk=self.cand.pk).update(is_active=False)
        r = self.client.patch(reverse("admin-user-active", args=[self.cand.pk]), {}, format="json")
        self.assertEqual((r.status_code, r.json()["error_code"]), (400, "validation_error"))
        self.assertEqual(self.block("banana").status_code, 400)
        self.cand.refresh_from_db()
        self.assertFalse(self.cand.is_active)        # a missing value used to UNBLOCK

    def test_admin_cannot_block_self_and_others_are_refused(self):
        self.login(self.admin)
        r = self.client.patch(reverse("admin-user-active", args=[self.admin.pk]), {"is_active": False}, format="json")
        self.assertEqual((r.status_code, r.json()["error_code"]), (400, "bad_request"))
        self.login(self.cand)
        self.assertEqual(self.block(False).status_code, 403)


# ---------------------------------------------------------------------
# F-02  a blocked user must lose every token, for good
# ---------------------------------------------------------------------
class BlockedUserTokenTests(SecurityBase):
    def test_blocking_stops_access_and_refresh_tokens(self):
        tokens = self.login(self.cand)
        services.set_user_active(self.admin, self.cand, False)
        self.bearer(tokens["access"])
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)
        self.client.credentials()
        r = self.client.post(reverse("token-refresh"), {"refresh": tokens["refresh"]}, format="json")
        self.assertEqual(r.status_code, 401)

    def test_old_refresh_token_stays_dead_after_unblock(self):
        tokens = self.login(self.cand)
        services.set_user_active(self.admin, self.cand, False)
        services.set_user_active(self.admin, self.cand, True)
        self.client.credentials()
        r = self.client.post(reverse("token-refresh"), {"refresh": tokens["refresh"]}, format="json")
        self.assertEqual(r.status_code, 401)             # was valid again before the fix
        self.login(self.cand)                            # a fresh login works

    def test_blocked_login_gives_the_same_message_as_a_wrong_password(self):
        services.set_user_active(self.admin, self.cand, False)
        a = self.client.post(reverse("login"), {"email": "c1@z.com", "password": self.pw}, format="json").json()
        cache.clear()
        b = self.client.post(reverse("login"), {"email": "nobody@z.com", "password": "x"}, format="json").json()
        self.assertEqual(a["message"], b["message"])    # no hint whether the account exists


# ---------------------------------------------------------------------
# F-03  login limit must not be bypassed with a fake X-Forwarded-For
# ---------------------------------------------------------------------
class LoginLimitTests(SecurityBase):
    def attempt(self, **extra):
        return self.client.post(reverse("login"), {"email": "c1@z.com", "password": "wrong"},
                                format="json", **extra).status_code

    def test_fake_forwarded_header_does_not_reset_the_limit(self):
        codes = [self.attempt(HTTP_X_FORWARDED_FOR=f"10.0.0.{i}") for i in range(8)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[5:], [429] * 3)

    def test_proxy_setting_is_off_by_default(self):
        self.assertEqual(settings.REST_FRAMEWORK["NUM_PROXIES"], 0)

    def test_register_limit_also_holds(self):
        codes = []
        for i in range(12):
            r = self.client.post(reverse("register"), {"email": f"n{i}@z.com", "password": self.pw,
                                                      "role": "candidate"}, format="json",
                                 HTTP_X_FORWARDED_FOR=f"10.1.0.{i}")
            codes.append(r.status_code)
        self.assertEqual(codes[:10], [201] * 10)
        self.assertEqual(codes[10:], [429, 429])


# ---------------------------------------------------------------------
# F-04  blocked employers and closed jobs must not leak
# ---------------------------------------------------------------------
class JobVisibilityTests(SecurityBase):
    def titles(self):
        r = self.client.get(reverse("job-list"))
        return [j["title"] for j in r.json()["data"]["results"]]

    def test_jobs_of_a_blocked_employer_disappear_and_cannot_be_applied_to(self):
        self.login(self.cand)
        self.assertIn("Open job", self.titles())
        services.set_user_active(self.admin, self.emp, False)
        self.assertNotIn("Open job", self.titles())
        self.assertEqual(self.client.get(reverse("job-detail", args=[self.open_job.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("apply", args=[self.open_job.pk])).status_code, 404)
        services.set_user_active(self.admin, self.emp, True)
        self.assertIn("Open job", self.titles())

    def test_closed_job_cannot_be_opened_by_id_or_applied_to(self):
        self.login(self.cand)
        url = reverse("job-detail", args=[self.closed_job.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(reverse("apply", args=[self.closed_job.pk])).status_code, 404)
        self.login(self.emp2)                                   # another employer
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_owner_and_admin_still_see_their_closed_job(self):
        url = reverse("job-detail", args=[self.closed_job.pk])
        self.login(self.emp)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_other_employer_cannot_edit_or_delete(self):
        self.login(self.emp2)
        url = reverse("job-detail", args=[self.open_job.pk])
        self.assertEqual(self.client.patch(url, {"title": "x"}, format="json").status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)


# ---------------------------------------------------------------------
# F-05  password may not be close to the email
# ---------------------------------------------------------------------
class PasswordRuleTests(SecurityBase):
    def register(self, email, password):
        return self.client.post(reverse("register"), {"email": email, "password": password,
                                                      "role": "candidate"}, format="json")

    def test_password_similar_to_email_is_refused(self):
        r = self.register("manumathew@z.com", "manumathew1")
        self.assertEqual(r.status_code, 400)
        self.assertIn("password", r.json()["errors"])

    def test_weak_passwords_are_refused_and_a_strong_one_passes(self):
        self.assertEqual(self.register("a1@z.com", "12345678").status_code, 400)
        self.assertEqual(self.register("a2@z.com", "short").status_code, 400)
        self.assertEqual(self.register("a3@z.com", "password").status_code, 400)
        self.assertEqual(self.register("a4@z.com", "Tr1cky#Horse-Battery").status_code, 201)

    def test_password_is_never_returned(self):
        r = self.register("a5@z.com", "Tr1cky#Horse-Battery")
        self.assertNotIn("password", r.json()["data"])


# ---------------------------------------------------------------------
# Token rules (reviewed, must stay true)
# ---------------------------------------------------------------------
class TokenRuleTests(SecurityBase):
    def test_token_lifetimes_are_short(self):
        jwt = settings.SIMPLE_JWT
        self.assertLessEqual(jwt["ACCESS_TOKEN_LIFETIME"], timedelta(minutes=60))
        self.assertLessEqual(jwt["REFRESH_TOKEN_LIFETIME"], timedelta(days=30))
        self.assertTrue(jwt["ROTATE_REFRESH_TOKENS"] and jwt["BLACKLIST_AFTER_ROTATION"])

    def test_expired_access_token_is_401_in_every_area(self):
        token = AccessToken.for_user(self.cand)
        token.set_exp(lifetime=-timedelta(minutes=1))
        self.bearer(str(token))
        for url in (reverse("me"), "/api/candidate/profile/", reverse("job-list")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 401, url)
        self.assertEqual(self.client.get(reverse("me")).json()["error_code"], "token_not_valid")

    def test_expired_refresh_token_cannot_refresh(self):
        token = RefreshToken.for_user(self.cand)
        token.set_exp(lifetime=-timedelta(minutes=1))
        r = self.client.post(reverse("token-refresh"), {"refresh": str(token)}, format="json")
        self.assertEqual(r.status_code, 401)

    def test_rotated_refresh_token_cannot_be_used_twice(self):
        old = self.login(self.cand)["refresh"]
        first = self.client.post(reverse("token-refresh"), {"refresh": old}, format="json")
        self.assertEqual(first.status_code, 200)
        self.assertNotEqual(first.json()["data"]["refresh"], old)
        again = self.client.post(reverse("token-refresh"), {"refresh": old}, format="json")
        self.assertEqual(again.status_code, 401)

    def test_logout_kills_the_refresh_token_and_only_your_own(self):
        mine = self.login(self.cand)
        other = RefreshToken.for_user(self.emp)
        r = self.client.post(reverse("logout"), {"refresh": str(other)}, format="json")
        self.assertEqual(r.status_code, 403)
        r = self.client.post(reverse("logout"), {"refresh": mine["refresh"]}, format="json")
        self.assertEqual(r.status_code, 205)
        r = self.client.post(reverse("token-refresh"), {"refresh": mine["refresh"]}, format="json")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.client.post(reverse("logout"), {}, format="json").status_code, 400)

    def test_tampered_and_foreign_tokens_are_refused(self):
        good = str(AccessToken.for_user(self.cand))
        head, body, sig = good.split(".")
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        payload["user_id"] = str(self.admin.pk)
        forged_body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
        none_head = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
        for bad in (f"{head}.{forged_body}.{sig}",           # changed payload, old signature
                    f"{none_head}.{forged_body}.",            # "alg: none"
                    good[:-3] + "abc",                        # damaged signature
                    "not-a-token"):
            self.bearer(bad)
            self.assertEqual(self.client.get(reverse("me")).status_code, 401, bad[:30])

    def test_role_in_the_token_is_never_trusted(self):
        token = AccessToken.for_user(self.cand)
        token["role"] = "admin"                                # a candidate claims to be admin
        self.bearer(str(token))
        self.assertEqual(self.client.get(reverse("admin-users")).status_code, 403)
        self.assertEqual(self.client.get("/api/employer/jobs/").status_code, 403)

    def test_token_of_a_deleted_user_is_refused(self):
        token = str(AccessToken.for_user(self.cand))
        self.cand.delete()
        self.bearer(token)
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)

    def test_requests_without_a_token_are_401_everywhere(self):
        for name in ("me", "job-list", "job-feed", "my-applications", "admin-users"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 401, name)


# ---------------------------------------------------------------------
# Files (Day 12 rules re-checked in the review)
# ---------------------------------------------------------------------
class FileExposureTests(SecurityBase):
    def test_media_folder_is_not_served(self):
        self.assertEqual(self.client.get("/media/resumes/candidate_1/x.pdf").status_code, 404)

    def test_download_needs_a_login(self):
        self.assertEqual(self.client.get(reverse("candidate-resume-download")).status_code, 401)
        self.assertEqual(self.client.get("/api/admin/candidates/1/resume/").status_code, 401)

    def test_leftover_test_endpoint_is_gone(self):
        self.assertEqual(self.client.get("/api/users/test/").status_code, 404)


# ---------------------------------------------------------------------
# Service layer works without HTTP
# ---------------------------------------------------------------------
class ServiceTests(SecurityBase):
    def test_resolve_login_email_ignores_case(self):
        self.assertEqual(services.resolve_login_email("  C1@Z.COM "), "c1@z.com")
        self.assertEqual(services.resolve_login_email("unknown@z.com"), "unknown@z.com")

    def test_register_user_creates_account_and_profile(self):
        user = services.register_user({"email": "n@z.com", "password": self.pw, "role": Role.CANDIDATE})
        self.assertTrue(user.check_password(self.pw))
        self.assertTrue(hasattr(user, "candidate_profile"))

    def test_blacklist_all_tokens_cancels_every_device(self):
        tokens = [str(RefreshToken.for_user(self.cand)) for _ in range(3)]
        services.blacklist_all_tokens(self.cand)
        for refresh in tokens:
            r = self.client.post(reverse("token-refresh"), {"refresh": refresh}, format="json")
            self.assertEqual(r.status_code, 401)
