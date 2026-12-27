"""The month of the security history in numbers: on its page and in the monthly email (safety_mail.py)."""
from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts import history, safety_mail
from apps.accounts.models import AlertKind, EventKind as K, SecurityAlert, SecurityEvent, ServerSettings, UserProfile
from apps.core import jobs


def at(text):
    return timezone.make_aware(datetime.fromisoformat(text))


@override_settings(SITE_URL="https://fin.example")
class SafetyMailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", "rina@example.com", "pass-12345-word")
        UserProfile.objects.filter(user=self.user).update(language="en")
        self.jan = at("2027-01-02 09:00")

    def event(self, kind, when="2026-12-10 10:00", user=None, count=1, **more):
        data = more.pop("data", {})
        return SecurityEvent.objects.create(user=user or self.user, kind=kind, data=data, count=count, first_at=at(when), at=at(when), **more)

    def busy(self):
        self.event(K.SIGN_IN)
        self.event(K.SIGN_IN, "2026-12-11 08:00", data={"new": True}, device="d1", ip="10.0.0.9", user_agent="Mozilla/5.0 (Windows NT 10.0) Chrome/140.0 Safari/537.36")
        self.event(K.WRONG_PASSWORD, count=3)
        self.event(K.WRONG_PIN)
        self.event(K.DATA_OUT, data={"what": "mine"})
        self.event(K.EMAIL, data={"to": "new@example.com"})
        self.event(K.WRONG_PASSWORD, "2026-11-30 23:59", count=9)          # another month
        self.event(K.WRONG_PASSWORD, "2027-01-01 00:01", count=9)
        self.event(K.WRONG_PASSWORD, user=User.objects.create_user("other", password="x"), count=9)

    def test_the_numbers_are_of_that_month_and_that_person(self):
        self.busy()
        m = history.month(self.user, at("2026-12-01 00:00").date())
        self.assertEqual((m.sign_ins, len(m.new), m.wrong, len(m.copies), len(m.changes)), (2, 1, 4, 1, 1))
        self.assertFalse(m.quiet)

    def test_the_email(self):
        self.busy()
        self.assertEqual(safety_mail.run_due(self.jan), 1)
        got = mail.outbox[0]
        self.assertEqual(got.to, ["rina@example.com"])
        self.assertEqual(got.subject, "Your account in December: 1 new device, 4 wrong tries, 1 copy of your data")
        for text in ("10.0.0.9", "Chrome on Windows", "Wrong password: 3", "Wrong PIN: 1", "your own records", "to new@example.com", "history/?month=2026-12"):
            self.assertIn(text, got.body)
        self.assertIn("was all of this you?", got.alternatives[0][0])
        self.assertEqual(safety_mail.run_due(self.jan + timedelta(hours=2)), 0)       # once
        self.assertEqual(safety_mail.run_due(at("2027-02-02 09:00")), 1)              # and next month again

    def test_a_device_they_said_was_theirs(self):
        self.event(K.SIGN_IN, data={"new": True}, device="d1")
        SecurityAlert.objects.create(user=self.user, kind=AlertKind.DEVICE, device="d1", answer="me")
        safety_mail.run_due(self.jan)
        self.assertIn("you said it was you", mail.outbox[0].body)
        self.assertNotIn("was all of this you?", mail.outbox[0].alternatives[0][0])

    def test_a_quiet_month_says_so_and_an_unused_account_gets_nothing(self):
        User.objects.create_user("away", "away@example.com", "x")
        self.event(K.SIGN_IN)
        self.assertEqual(safety_mail.run_due(self.jan), 1)
        self.assertEqual(mail.outbox[0].subject, "Your account in December: all quiet")
        self.assertIn("All quiet on your account", mail.outbox[0].alternatives[0][0])
        self.assertEqual(UserProfile.objects.get(user__username="away").safety_email_sent, "2026-12")

    def test_only_in_the_first_days_and_not_for_who_turned_it_off(self):
        self.event(K.SIGN_IN)
        self.assertEqual([safety_mail.run_due(at(f"2027-01-{d:02d} 09:00")) for d in (1, 9, 31)], [0, 0, 0])
        UserProfile.objects.filter(user=self.user).update(safety_email=False)
        self.assertEqual(safety_mail.run_due(self.jan), 0)

    def test_a_mail_outage_is_tried_again(self):
        self.event(K.SIGN_IN)
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError), self.assertLogs("apps.accounts.safety_mail", "ERROR"):
            self.assertEqual(safety_mail.run_due(self.jan), 0)
        self.assertEqual(safety_mail.run_due(self.jan), 1)

    def test_the_worker_sends_it_unless_the_admin_turned_it_off(self):
        s = ServerSettings.load()
        from django.core.cache import cache

        def names():
            cache.clear()
            return [name for name, _run in jobs._due_jobs(s, timezone.localtime(self.jan))]
        self.assertIn("security summaries", names())
        s.safety_email_on = False
        self.assertNotIn("security summaries", names())

    def test_the_page_shows_a_month_and_steps_between_them(self):
        self.busy()
        self.client.force_login(self.user)
        r = self.client.get(reverse("security_history") + "?month=2026-12")
        self.assertEqual((r.context["m"].wrong, r.context["before"].month), (4, 11))
        self.assertEqual({e.day.month for e in r.context["page_obj"]}, {12})
        r = self.client.get(reverse("security_history") + "?month=2026-12&show=wrong")
        self.assertEqual({e.kind for e in r.context["page_obj"]}, {K.WRONG_PASSWORD, K.WRONG_PIN})
        for bad in ("2026-13", "x", "2999-01", "2026-1", "9999999"):
            r = self.client.get(reverse("security_history"), {"month": bad})
            self.assertEqual((r.status_code, r.context["asked"]), (200, None))
