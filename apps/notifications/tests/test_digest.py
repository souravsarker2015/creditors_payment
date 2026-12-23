"""The morning email (notifications/digest.py): what in the bell needs someone who hasn't opened the app today —
at most once a day, only news, never what another email already said; each person's own switch."""
from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, SignIn, UserProfile
from apps.core import jobs

from .. import digest
from ..models import Kind, Level, Notification

User = get_user_model()


def at(hour, minute=0, days=0):
    d = timezone.localdate() + timedelta(days=days)
    return timezone.make_aware(datetime(d.year, d.month, d.day, hour, minute))


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rahim", "rahim@example.com", "x-long-pass-1", first_name="Rahim")
        UserProfile.objects.filter(user=self.me).update(money_reminders=False, card_alerts=False)

    def bell(self, title, kind=Kind.BUDGET, level=Level.WARN, when=None, **kw):
        return Notification.objects.create(user=self.me, kind=kind, level=level, title=title, body="Details here",
                                           url="/budgets/", created_at=when or at(6), **kw)


class SendTests(Base):
    def test_whats_waiting_goes_with_a_link_each(self):
        self.bell("Groceries budget is over", level=Level.CRITICAL)
        self.bell("Fuel budget near its limit")
        self.bell("Regular income entered", kind=Kind.ENTERED, level=Level.INFO)       # not urgent: left out
        self.assertEqual(digest.send(self.me, at(8)), "sent")
        m = mail.outbox[0]
        self.assertEqual(m.to, ["rahim@example.com"])
        self.assertEqual(m.subject, "FinTrack: 2 things need you")
        self.assertIn("Groceries budget is over", m.body)
        self.assertNotIn("Regular income", m.body)
        html = m.alternatives[0][0]
        self.assertIn(reverse("notification_open", args=[Notification.objects.get(title__startswith="Groceries").pk]), html)
        self.assertIsNotNone(UserProfile.objects.get(user=self.me).digest_sent_at)

    def test_once_a_day_and_only_news(self):
        self.bell("Fuel budget near its limit")
        self.assertEqual(digest.send(self.me, at(8)), "sent")
        self.assertEqual(digest.send(self.me, at(9)), "nothing")                     # today's went
        with mock.patch("django.utils.timezone.now", return_value=at(8, days=1)):
            self.assertEqual(digest.send(self.me, at(8, days=1)), "nothing")        # the same one, still unread: not again
            self.bell("Groceries budget is over", when=at(7, days=1))
            self.assertEqual(digest.send(self.me, at(8, days=1)), "sent")
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("Fuel budget", mail.outbox[1].body)                            # the older one comes along

    def test_not_on_a_day_the_app_was_opened(self):
        self.bell("Fuel budget near its limit")
        SignIn.objects.create(user=self.me, session_key="s1", last_seen=at(7, 30))
        self.assertEqual(digest.send(self.me, at(8)), "seen")
        self.assertEqual(mail.outbox, [])

    def test_read_ones_and_other_peoples_dont_count(self):
        self.bell("Fuel budget near its limit", read_at=at(7))
        other = User.objects.create_user("karim", "k@example.com", "x-long-pass-1")
        Notification.objects.create(user=other, kind=Kind.BUDGET, level=Level.WARN, title="Karim's", created_at=at(6))
        self.assertEqual(digest.send(self.me, at(8)), "nothing")

    def test_what_another_email_brings_isnt_repeated(self):
        UserProfile.objects.filter(user=self.me).update(money_reminders=True, card_alerts=True)
        self.bell("Loan due tomorrow", kind=Kind.DUE)
        self.bell("Wallets short this week", kind=Kind.SHORT)
        self.bell("Card bill due", kind=Kind.CARD)
        self.assertEqual(digest.send(self.me, at(8)), "nothing")
        UserProfile.objects.filter(user=self.me).update(money_reminders=False)
        self.assertEqual(digest.send(self.me, at(8)), "sent")
        self.assertIn("Loan due tomorrow", mail.outbox[0].body)
        self.assertNotIn("Card bill due", mail.outbox[0].body)

    def test_in_bangla_for_a_bangla_person(self):
        UserProfile.objects.filter(user=self.me).update(language="bn")
        self.bell("Fuel budget near its limit")
        digest.send(self.me, at(8))
        self.assertIn("শুভ সকাল", mail.outbox[0].alternatives[0][0])

    def test_their_own_switch_and_no_email(self):
        self.bell("Fuel budget near its limit")
        UserProfile.objects.filter(user=self.me).update(notify_email=False)
        self.assertEqual(digest.send(self.me, at(8)), "off")
        UserProfile.objects.filter(user=self.me).update(notify_email=True)
        self.me.email = ""
        self.me.save()
        self.assertEqual(digest.send(self.me, at(8)), "off")


class RunTests(Base):
    def test_at_the_admins_hour_for_everyone_due(self):
        s = ServerSettings.load()
        s.digest_hour = 9
        s.save()
        self.bell("Fuel budget near its limit")
        self.assertEqual(digest.run_due(at(8, 59)), 0)
        self.assertEqual(digest.run_due(at(9)), 1)
        self.assertEqual(digest.run_due(at(10)), 0)
        s.digest_on = False
        s.save()
        with mock.patch("django.utils.timezone.now", return_value=at(9, days=1)):
            self.bell("Another", when=at(8, days=1))
            self.assertEqual(digest.run_due(at(9, days=1)), 0)

    @override_settings(CELERY_BROKER_URL="memory://")
    def test_the_worker_runs_it(self):
        s = ServerSettings.load()
        s.use_celery, s.quiet_hours, s.digest_hour = True, False, 8
        s.save()
        self.bell("Fuel budget near its limit")
        names = [n for n, _run in jobs._due_jobs(ServerSettings.current(), at(8, 5))]
        self.assertIn("morning summary", names)
        self.assertNotIn("morning summary", [n for n, _run in jobs._due_jobs(ServerSettings.current(), at(7, 5))])


class PageTests(Base):
    def test_each_person_turns_it_off_on_the_notifications_page(self):
        self.client.force_login(self.me)
        with mock.patch("apps.core.jobs.background", return_value=True):
            page = self.client.get(reverse("notifications"))
            self.assertContains(page, "Email me in the morning when something needs me")
            self.client.post(reverse("notifications_settings"), {"kind": [k for k in Kind.values], "digest_shown": "1"})
        self.assertFalse(UserProfile.objects.get(user=self.me).notify_email)
        self.client.post(reverse("notifications_settings"), {"kind": [k for k in Kind.values]})   # not on the page: kept
        self.assertFalse(UserProfile.objects.get(user=self.me).notify_email)

    def test_not_offered_without_a_worker(self):
        self.client.force_login(self.me)
        self.assertNotContains(self.client.get(reverse("notifications")), "Email me in the morning")
