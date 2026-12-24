"""Limits against misuse (core/ratelimit.py): the admin's numbers for signing in, new accounts, password resets,
pages, the shut-out for scanners and emails sent with a button."""
import time
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import ServerSettings

from .. import ratelimit

User = get_user_model()
OUTSIDE = "203.0.113.7"          # a visitor through nginx
EMAIL = "django.core.mail.backends.locmem.EmailBackend"


def limits(**values):
    s = ServerSettings.load()
    for k, v in values.items():
        setattr(s, k, v)
    s.save()
    ratelimit.forget()
    return s


class PagesTests(TestCase):
    def setUp(self):
        """Pages are counted by the clock's minute: the limiter's clock stands still, so a slow machine can't start a
        new minute halfway through a test."""
        now = time.time()
        still = mock.patch.object(ratelimit, "time", SimpleNamespace(time=lambda: now))
        still.start()
        self.addCleanup(still.stop)

    def get(self, path="/accounts/login/", ip=OUTSIDE, **extra):
        return self.client.get(path, HTTP_X_REAL_IP=ip, **extra)

    def test_a_visitor_may_open_so_many_pages_a_minute(self):
        limits(limit_visitor=30)
        codes = [self.get().status_code for _ in range(31)]
        self.assertEqual(codes[:30], [200] * 30)
        r = self.get()
        self.assertEqual(r.status_code, 429)
        self.assertTrue(r["Retry-After"].isdigit())
        self.assertContains(r, "Please wait a moment", status_code=429)
        self.assertEqual(self.get(ip="198.51.100.9").status_code, 200)        # another place isn't counted
        self.assertEqual(ratelimit.events()[0]["kind"], "visitor")

    def test_no_limit_means_none(self):
        limits(limit_visitor=0)
        self.assertTrue(all(self.get().status_code == 200 for _ in range(40)))

    def test_the_server_itself_and_the_admins_addresses_are_never_limited(self):
        limits(limit_visitor=30, limit_skip_ips="198.51.100.0/24")
        for _ in range(35):
            self.client.get("/accounts/login/")                              # 127.0.0.1, no X-Real-IP: the server
        self.assertEqual(self.client.get("/accounts/login/").status_code, 200)
        for _ in range(35):
            self.get(ip="198.51.100.20")
        self.assertEqual(self.get(ip="198.51.100.20").status_code, 200)
        self.assertEqual(self.client.get("/accounts/login/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP=OUTSIDE).status_code, 200)

    def test_a_signed_in_person_isnt_counted_as_a_visitor(self):
        limits(limit_visitor=30, limit_person=0)
        user = User.objects.create_user("rahim", "r@example.com", "x-long-pass-1")
        self.client.force_login(user)
        self.assertTrue(all(self.get("/help/").status_code == 200 for _ in range(35)))

    def test_a_signed_in_person_has_their_own_limit_but_never_an_admin(self):
        limits(limit_person=120)
        user = User.objects.create_user("rahim", "r@example.com", "x-long-pass-1")
        self.client.force_login(user)
        codes = [self.get("/notifications/count/").status_code for _ in range(121)]
        self.assertEqual(codes[-1], 429)
        admin = User.objects.create_superuser("boss", "b@example.com", "x-long-pass-1")
        self.client.force_login(admin)
        self.assertTrue(all(self.get("/notifications/count/").status_code == 200 for _ in range(125)))

    def test_a_scanner_asking_for_missing_pages_is_shut_out(self):
        limits(limit_missing=10, limit_shut_minutes=30, limit_visitor=0)
        for n in range(11):
            self.get(f"/wp-admin/{n}.php")
        r = self.get("/accounts/login/")
        self.assertEqual(r.status_code, 429)
        self.assertContains(r, "paused for a while", status_code=429)
        self.assertGreater(int(r["Retry-After"]), 25 * 60)
        self.assertEqual([ip for ip, _until in ratelimit.shut_out()], [OUTSIDE])
        self.assertEqual(self.get(ip="198.51.100.9").status_code, 200)

    def test_the_admin_can_let_a_place_back_in(self):
        limits(limit_missing=10, limit_visitor=0)
        for n in range(11):
            self.get(f"/.env{n}")
        admin = User.objects.create_superuser("boss", "b@example.com", "x-long-pass-1")
        self.client.force_login(admin)
        page = self.client.get(reverse("server_settings"))
        self.assertContains(page, "Shut out now")
        self.assertContains(page, OUTSIDE)
        self.client.post(reverse("server_settings"), {"action": "let_in", "ip": OUTSIDE})
        self.client.logout()
        self.assertEqual(self.get().status_code, 200)

    def test_signed_in_people_never_count_missing_pages(self):
        limits(limit_missing=10, limit_visitor=0)
        user = User.objects.create_user("rahim", "r@example.com", "x-long-pass-1")
        self.client.force_login(user)
        for n in range(15):
            self.get(f"/nothing-{n}/")
        self.assertEqual(self.get("/help/").status_code, 200)

    def test_the_browsers_own_asks_are_not_missing_pages(self):
        self.assertEqual(self.get("/favicon.ico").status_code, 301)
        r = self.get("/robots.txt")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Disallow: /", r.content)


class SignInLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("karim", "k@example.com", "the-right-pass-1")

    def wrong(self, ip=OUTSIDE, name="karim"):
        return self.client.post(reverse("login"), {"username": name, "password": "nope"}, HTTP_X_REAL_IP=ip)

    def test_the_admins_number_of_wrong_passwords_and_pause(self):
        limits(limit_login_pair=3, limit_login_minutes=30)
        for _ in range(3):
            self.wrong()
        r = self.client.post(reverse("login"), {"username": "karim", "password": "the-right-pass-1"}, HTTP_X_REAL_IP=OUTSIDE)
        self.assertContains(r, "paused for 30 minutes")
        self.assertEqual(ratelimit.events()[0]["kind"], "login")
        r = self.client.post(reverse("login"), {"username": "karim", "password": "the-right-pass-1"}, HTTP_X_REAL_IP="198.51.100.9")
        self.assertEqual(r.status_code, 302)                                   # from another place it still works

    def test_reset_emails_from_one_place_are_limited_too(self):
        limits(limit_reset_place=5, limit_reset=3)
        with self.settings(EMAIL_BACKEND=EMAIL):
            for n in range(8):
                User.objects.create_user(f"p{n}", f"p{n}@example.com", "x-long-pass-1")
                self.client.post(reverse("password_reset"), {"email": f"p{n}@example.com"}, HTTP_X_REAL_IP=OUTSIDE)
            self.assertEqual(len(mail.outbox), 5)
            self.client.post(reverse("password_reset"), {"email": "p7@example.com"}, HTTP_X_REAL_IP="198.51.100.9")
            self.assertEqual(len(mail.outbox), 6)
        self.assertEqual(ratelimit.events()[0]["kind"], "reset")

    def test_signups_follow_the_admins_number(self):
        from apps.accounts.models import SecuritySettings

        sec = SecuritySettings.load()
        sec.open_signup = True
        sec.save()
        limits(limit_signup=1)
        for n in range(3):
            self.client.logout()
            self.client.post(reverse("signup"), {"username": f"new{n}", "email": f"new{n}@example.com",
                                                 "password1": "Tr1cky-pass-77", "password2": "Tr1cky-pass-77"}, HTTP_X_REAL_IP=OUTSIDE)
        self.assertEqual(User.objects.filter(username__startswith="new").count(), 1)


class TwoStepRoundsTests(TestCase):
    def setUp(self):
        from apps.accounts import totp
        from apps.accounts.models import TwoFactor

        self.user = User.objects.create_user("karim", "k@example.com", "the-right-pass-1")
        TwoFactor.objects.create(user=self.user, secret=totp.new_secret(), enabled=True)

    def round_of_wrong_codes(self, tries):
        self.client.post(reverse("login"), {"username": "karim", "password": "the-right-pass-1"}, HTTP_X_REAL_IP=OUTSIDE)
        r = None
        for _ in range(tries):
            r = self.client.post(reverse("two_factor_verify"), {"code": "000000"}, HTTP_X_REAL_IP=OUTSIDE, follow=True)
        return r

    def test_wrong_codes_follow_the_admins_number_and_three_rounds_pause_the_account(self):
        limits(limit_two_step=3, limit_login_minutes=15)
        r = self.round_of_wrong_codes(3)
        self.assertContains(r, "Too many wrong codes. Sign in again.")
        self.round_of_wrong_codes(3)
        r = self.round_of_wrong_codes(3)
        self.assertContains(r, "Signing in is paused for 15 minutes")
        self.client.post(reverse("login"), {"username": "karim", "password": "the-right-pass-1"}, HTTP_X_REAL_IP=OUTSIDE)
        r = self.client.get(reverse("two_factor_verify"), HTTP_X_REAL_IP=OUTSIDE, follow=True)
        self.assertContains(r, "Signing in is paused")


@override_settings(EMAIL_BACKEND=EMAIL)
class MailByButtonTests(TestCase):
    def setUp(self):
        from apps.cards.models import Card, CardEntry, Merchant

        self.user = User.objects.create_user("rahim", "me@example.com", "x-long-pass-1")
        self.client.force_login(self.user)
        today = date.today()
        card = Card.objects.create(user=self.user, name="City Visa", limit=D("500000"), statement_day=6, due_day=20,
                                   opening_date=today - timedelta(days=200))
        self.m = Merchant.objects.create(user=self.user, name="Rahim Store", email="store@example.com")
        CardEntry.objects.create(card=card, kind="merchant", amount=D("10000"), merchant=self.m, date=today - timedelta(days=3))

    def test_emails_with_a_button_stop_at_the_admins_number_an_hour(self):
        limits(limit_mail=5)
        url = reverse("card_merchant_statement_mail", args=[self.m.pk])
        def to_store():           # the person's own card emails (the year-end summary near 31 Dec…) don't count here
            return len([m for m in mail.outbox if m.to == ["store@example.com"]])

        for _ in range(5):
            self.client.post(url)
        self.assertEqual(to_store(), 5)
        r = self.client.post(url, follow=True)
        self.assertEqual(to_store(), 5)
        self.assertContains(r, "a lot of emails this hour")
        self.assertEqual(ratelimit.events()[0]["kind"], "mail")


class AdminPageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("boss", "b@example.com", "x-long-pass-1")
        self.client.force_login(self.admin)

    def test_the_admin_sets_every_limit(self):
        page = self.client.get(reverse("server_settings"))
        self.assertContains(page, "Limits against misuse")
        data = {"action": "limits", "limits-limit_login_pair": 10, "limits-limit_login_account": 50, "limits-limit_login_place": 100,
                "limits-limit_login_minutes": 60, "limits-limit_two_step": 3, "limits-limit_signup": 1, "limits-limit_reset": 1,
                "limits-limit_reset_place": 5, "limits-limit_visitor": 60, "limits-limit_person": 300, "limits-limit_missing": 50,
                "limits-limit_shut_minutes": 1440, "limits-limit_mail": 5, "limits-limit_skip_ips": "198.51.100.7,  10.0.0.0/8"}
        self.client.post(reverse("server_settings"), data)
        s = ServerSettings.current()
        self.assertEqual((s.limit_login_pair, s.limit_login_minutes, s.limit_visitor, s.limit_mail, s.limit_skip_ips),
                         (10, 60, 60, 5, "198.51.100.7, 10.0.0.0/8"))
        self.assertEqual(ratelimit.conf()["limit_visitor"], 60)                # forgotten copy: the new number at once

    def test_a_bad_address_is_said(self):
        r = self.client.post(reverse("server_settings"), {"action": "limits", "limits-limit_skip_ips": "my house"})
        self.assertContains(r, "a list of IP addresses. Write them like")
        self.assertEqual(ServerSettings.current().limit_skip_ips, "")

    def test_a_choice_left_out_keeps_its_value(self):
        limits(limit_visitor=300)
        self.client.post(reverse("server_settings"), {"action": "limits", "limits-limit_mail": 50})
        s = ServerSettings.current()
        self.assertEqual((s.limit_visitor, s.limit_mail), (300, 50))
