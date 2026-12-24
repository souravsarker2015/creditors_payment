"""The monthly money email (overview/month_mail.py): once, early in the month, from the worker; off by the admin or the
person; nothing for a month without records. And the worker's other new jobs."""
from datetime import date, datetime
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, UserProfile
from apps.core import jobs
from apps.expense.models import Expense, ExpenseCategory

from .. import month_mail as mm

BROKER = override_settings(CELERY_BROKER_URL="memory://")


def at(y, m, d, h=9):
    return timezone.make_aware(datetime(y, m, d, h))


class MonthMailTests(TestCase):
    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", "x-long-pass-1", first_name="Rina")
        UserProfile.objects.get_or_create(user=self.me)
        self.food = ExpenseCategory.objects.create(user=self.me, name="Food")

    def spend(self, amount, day):
        return Expense.objects.create(user=self.me, category=self.food, amount=D(amount), date=day)

    def test_last_month_is_told_once(self):
        self.spend("4000", date(2026, 11, 10))
        self.spend("9000", date(2026, 12, 10))
        self.assertEqual(mm.run_due(at(2027, 1, 1)), 1)
        [m] = mail.outbox
        self.assertIn("December", m.subject)
        self.assertIn("৳9,000", m.body)
        self.assertIn("Food", m.body)
        html = m.alternatives[0][0]
        self.assertIn("You spent ৳5,000 more than the month before.", html)
        self.assertEqual(mm.run_due(at(2027, 1, 2)), 0)
        self.assertEqual(UserProfile.objects.get(user=self.me).month_email_sent, "2026-12")

    def test_nothing_written_down_sends_nothing(self):
        self.assertEqual(mm.run_due(at(2027, 1, 1)), 0)
        self.assertEqual(mail.outbox, [])

    def test_not_late_in_the_month_and_not_when_turned_off(self):
        self.spend("9000", date(2026, 12, 10))
        self.assertEqual(mm.run_due(at(2027, 1, 20)), 0)
        UserProfile.objects.filter(user=self.me).update(month_email=False)
        self.assertEqual(mm.run_due(at(2027, 1, 1)), 0)

    def test_a_mail_outage_is_tried_again(self):
        self.spend("9000", date(2026, 12, 10))
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")), self.assertLogs("apps.overview.month_mail", "ERROR"):
            self.assertEqual(mm.run_due(at(2027, 1, 1)), 0)
        self.assertEqual(mm.run_due(at(2027, 1, 1)), 1)

    def names(self, now):
        return [n for n, _run in jobs._due_jobs(ServerSettings.load(), now)]

    def test_the_worker_runs_it_in_the_morning(self):
        s = ServerSettings.load()
        self.assertNotIn("month emails", self.names(at(2027, 1, 1, max(s.remind_hour - 1, 0))))
        cache.clear()
        got = self.names(at(2027, 1, 1, 10))
        self.assertIn("month emails", got)
        self.assertIn("progress emails", got)
        cache.clear()
        ServerSettings.objects.filter(pk=1).update(month_email_on=False)
        ServerSettings.forget() if hasattr(ServerSettings, "forget") else cache.clear()
        self.assertNotIn("month emails", self.names(at(2027, 1, 1, 10)))

    @BROKER
    def test_each_person_can_turn_it_off(self):
        s = ServerSettings.load()
        s.use_celery = True
        s.save()
        ServerSettings.objects.filter(pk=1).update(worker_seen_at=timezone.now())
        cache.clear()
        self.client.force_login(self.me)
        self.assertContains(self.client.get(reverse("notifications")), "Email me how each month went")
        self.client.post(reverse("notifications_settings"), {"kind": ["due"], "month_shown": "1"})
        self.assertFalse(UserProfile.objects.get(user=self.me).month_email)


class ProgressTests(TestCase):
    def test_only_people_who_did_something(self):
        from datetime import timedelta

        from apps.productivity import emails
        from apps.productivity.models import Status, Task, WorkSettings

        me = User.objects.create_superuser("me", "me@example.com", "x-long-pass-1")
        WorkSettings.for_user(me)
        self.assertEqual(emails.run_progress(), 0)
        t = Task.objects.create(owner=me, title="Report")
        t.status = Status.DONE
        t.save()
        Task.objects.filter(pk=t.pk).update(completed_at=timezone.now() - timedelta(days=1))
        self.assertEqual(emails.run_progress(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(emails.run_progress(), 0)


class FarmInTheMailTests(TestCase):
    def setUp(self):
        from apps.business.core.testing import make_farm
        from apps.business.finance.models import Account, Category, Transaction
        from apps.business.sales.models import FishSale

        cache.clear()
        self.b, self.owner, self.staff = make_farm()
        for u in (self.owner, self.staff):
            User.objects.filter(pk=u.pk).update(email=f"{u.username}@example.com")
            UserProfile.objects.get_or_create(user=u)
            u.refresh_from_db()
        FishSale.objects.create(business=self.b, date=date(2026, 12, 10), gross=D("80000"), net=D("80000"))
        FishSale.objects.create(business=self.b, date=date(2026, 11, 10), gross=D("20000"), net=D("20000"))
        cat = Category.objects.filter(business=self.b, type="expense", scope="business").first()
        Transaction.objects.create(business=self.b, date=date(2026, 12, 12), category=cat, amount=D("30000"),
                                   account=Account.objects.filter(business=self.b).first())

    def test_sales_costs_and_profit_beside_the_month_before(self):
        self.assertEqual(mm.run_due(at(2027, 1, 1)), 1)              # the owner; the data-entry staff may not see money
        [m] = mail.outbox
        self.assertEqual(m.to, ["owner@example.com"])
        self.assertIn("Farm owner made ৳50,000", m.subject)          # nothing personal was written down
        html = m.alternatives[0][0]
        for bit in ("Your farm: Farm owner", "৳80,000", "৳30,000", "৳50,000", "৳30,000 better than the month before."):
            self.assertIn(bit, html)
        self.assertIn("Costs: ৳30,000", m.body)
        self.assertNotIn("Came in", m.body)

    def test_staff_who_may_not_see_money_get_none_of_it(self):
        self.assertEqual(mm.farms(self.staff, date(2026, 12, 1), date(2026, 12, 31)), [])

    def test_a_loss_and_an_empty_month(self):
        [f] = mm.farms(self.owner, date(2026, 12, 11), date(2026, 12, 31))
        self.assertEqual((f.profit, f.loss), (D("-30000"), D("30000")))
        self.assertEqual(mm.farms(self.owner, date(2026, 9, 1), date(2026, 9, 30)), [])
