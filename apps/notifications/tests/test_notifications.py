"""The bell: what makes a notification, said once, put right by itself; the pages; who runs the check
(the first page each hour, or the worker); and the worker entering what fell due, with a word about it."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, UserProfile
from apps.core import jobs

from .. import services as ns
from ..models import Kind, Level, Notification

User = get_user_model()
BROKER = override_settings(CELERY_BROKER_URL="memory://")


def save(**kw):
    s = ServerSettings.load()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()
    return s


def worker_on():
    save(use_celery=True)
    ServerSettings.objects.filter(pk=1).update(worker_seen_at=timezone.now())


# The server's disk and memory, as admins are told in the bell: fixed, so no test depends on this machine's disk.
CALM = {"disk_pct": 40.0, "disk_high": False, "memory_pct": 40.0, "memory_high": False}


class Base(TestCase):
    def setUp(self):
        room = mock.patch("apps.core.server_status.room", return_value=CALM)
        room.start()
        self.addCleanup(room.stop)
        cache.clear()
        self.me = User.objects.create_user("rina", password="pw-12345-long")
        self.client.force_login(self.me)
        self.today = timezone.localdate()

    def creditor(self, name="Karim", amount="5000", due=None, paid="0"):
        from apps.creditors.models import Creditor, Transaction

        c = Creditor.objects.create(user=self.me, name=name, due_date=due)
        Transaction.objects.create(creditor=c, transaction_type=Transaction.BORROW, amount=D(amount), date=self.today - timedelta(days=30))
        if D(paid):
            Transaction.objects.create(creditor=c, transaction_type=Transaction.REPAY, amount=D(paid), date=self.today)
        return c


class AddTests(Base):
    def test_said_once_per_key(self):
        self.assertTrue(ns.add(self.me, Kind.DUE, "Pay Karim", key="due:x"))
        self.assertFalse(ns.add(self.me, Kind.DUE, "Pay Karim", key="due:x"))
        self.assertTrue(ns.add(self.me, Kind.DUE, "No key, every time"))
        self.assertTrue(ns.add(self.me, Kind.DUE, "No key, every time"))
        self.assertEqual(Notification.objects.filter(user=self.me).count(), 3)

    def test_a_kind_turned_off_or_all_off_makes_nothing(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"notify_off": [Kind.BUDGET]})
        self.assertFalse(ns.add(self.me, Kind.BUDGET, "Food over"))
        self.assertTrue(ns.add(self.me, Kind.DUE, "Pay"))
        save(notify_on=False)
        self.assertFalse(ns.add(self.me, Kind.DUE, "Pay again"))
        self.assertEqual(Notification.objects.count(), 1)

    def test_prune_lets_old_ones_go(self):
        save(notify_keep_days=30)
        ns.add(self.me, Kind.DUE, "Old")
        ns.add(self.me, Kind.DUE, "New")
        Notification.objects.filter(title="Old").update(created_at=timezone.now() - timedelta(days=31))
        self.assertEqual(ns.prune(), 1)
        self.assertEqual(list(Notification.objects.values_list("title", flat=True)), ["New"])


class ScanTests(Base):
    def test_money_due_soon_then_late_then_paid(self):
        c = self.creditor(due=self.today + timedelta(days=2))
        self.assertEqual(ns.scan(self.me), 1)
        n = Notification.objects.get(user=self.me)
        self.assertEqual((n.kind, n.level), (Kind.DUE, Level.INFO))
        self.assertIn("Karim", n.title)
        self.assertIn("5,000", n.title)
        self.assertIn("in 2 days", n.body)
        self.assertEqual(n.url, reverse("creditor_detail", args=[c.pk]))
        self.assertEqual(ns.scan(self.me), 0)                         # said once

        c.due_date = self.today - timedelta(days=1)                   # now it's late: a new one, the old one put right
        c.save()
        self.assertEqual(ns.scan(self.me), 1)
        late = Notification.objects.get(user=self.me, read_at__isnull=True)
        self.assertEqual(late.level, Level.CRITICAL)
        self.assertTrue(late.body.startswith("Late since"))
        self.assertIsNotNone(Notification.objects.get(pk=n.pk).read_at)

        from apps.creditors.models import Transaction
        Transaction.objects.create(creditor=c, transaction_type=Transaction.REPAY, amount=D("5000"), date=self.today)
        ns.scan(self.me)                                              # paid back: nothing unread is left
        self.assertFalse(Notification.objects.filter(user=self.me, read_at__isnull=True).exists())

    def test_far_off_or_settled_says_nothing(self):
        self.creditor(due=self.today + timedelta(days=20))
        self.creditor("Rahim", due=self.today, paid="5000")
        self.assertEqual(ns.scan(self.me), 0)

    def test_admins_days_ahead(self):
        self.creditor(due=self.today + timedelta(days=5))
        self.assertEqual(ns.scan(self.me), 0)
        save(notify_due_days=7)
        self.assertEqual(ns.scan(self.me), 1)

    def test_budget_over_its_limit(self):
        from apps.budgets.models import Budget
        from apps.expense.models import Expense, ExpenseCategory

        food = ExpenseCategory.objects.create(user=self.me, name="Food")
        Budget.objects.create(user=self.me, category=food, amount=1000)
        Expense.objects.create(user=self.me, category=food, amount=D("1500"), date=self.today)
        ns.scan(self.me)
        n = Notification.objects.get(user=self.me, kind=Kind.BUDGET)
        self.assertEqual(n.level, Level.CRITICAL)
        self.assertIn("Food", n.title)

    def test_a_kind_turned_off_isnt_made_by_the_check(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"notify_off": [Kind.DUE]})
        self.creditor(due=self.today)
        self.assertEqual(ns.scan(self.me), 0)

    def test_one_part_failing_leaves_the_others(self):
        self.creditor(due=self.today)
        with mock.patch.object(ns, "_budgets", side_effect=RuntimeError("boom")):
            self.assertEqual(ns.scan(self.me), 1)

    def test_admins_hear_when_emails_couldnt_be_sent_and_it_clears_by_itself(self):
        from django.core.mail import EmailMessage

        from apps.core import mailer

        self.me.is_superuser = True
        self.me.save()
        mailer.note([EmailMessage("Reminder: ৳5,000 needed by 20 Jan", "x", None, ["rahim@example.com"])], "failed", "worker",
                    "SMTPServerDisconnected: gone")
        ns.scan(self.me)
        n = Notification.objects.get(kind=Kind.APP)
        self.assertEqual(n.title, "1 email couldn't be sent today")
        self.assertIn("rahim@example.com", n.body)
        self.assertIn("SMTPServerDisconnected", n.body)
        self.assertTrue(n.url.endswith("#recent"))
        ns.scan(self.me)
        self.assertEqual(Notification.objects.filter(kind=Kind.APP).count(), 1)             # said once
        cache.delete(mailer.RECENT_KEY)                                                       # a day later: nothing failed
        ns.scan(self.me)
        self.assertIsNotNone(Notification.objects.get(kind=Kind.APP).read_at)                 # put right by itself

    def test_only_admins_hear_about_emails(self):
        from django.core.mail import EmailMessage

        from apps.core import mailer

        mailer.note([EmailMessage("x", "x", None, ["a@example.com"])], "failed", "app", "boom")
        ns.scan(self.me)
        self.assertFalse(Notification.objects.filter(kind=Kind.APP).exists())

    def test_check_in_bangla(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn"})
        self.creditor(due=self.today)
        ns.scan(self.me)
        self.assertNotIn("Due today", Notification.objects.get().body)


class PageTests(Base):
    def make(self, title="Pay Karim", url="/creditors/", **kw):
        return Notification.objects.create(user=self.me, kind=Kind.DUE, title=title, url=url, **kw)

    def test_bell_shows_the_unread_number(self):
        self.make()
        self.make(read_at=timezone.now())
        r = self.client.get(reverse("notifications"))
        self.assertContains(r, 'class="bell-count" data-bell-count data-calm>1<')          # (nothing that needs you: not red)
        self.assertContains(r, 'id="ntf"')

    def test_bell_hidden_when_switched_off(self):
        save(notify_on=False)
        r = self.client.get(reverse("notifications"))
        self.assertNotContains(r, "data-bell-count")
        self.assertContains(r, "Notifications are turned off for this site")

    def test_panel_count_and_open(self):
        n = self.make()
        r = self.client.get(reverse("notifications_panel"))
        self.assertContains(r, "Pay Karim")
        self.assertContains(r, 'data-bell-unread="1"')
        data = self.client.get(reverse("notifications_count") + "?after=0").json()
        self.assertEqual(data["unread"], 1)
        self.assertEqual(data["latest"], n.pk)
        self.assertEqual([x["id"] for x in data["new"]], [n.pk])
        self.assertEqual(self.client.get(reverse("notifications_count") + f"?after={n.pk}").json()["new"], [])
        r = self.client.get(reverse("notification_open", args=[n.pk]))
        self.assertRedirects(r, "/creditors/", fetch_redirect_response=False)
        self.assertIsNotNone(Notification.objects.get(pk=n.pk).read_at)

    def test_open_never_leaves_the_site(self):
        n = self.make(url="https://evil.example/")
        r = self.client.get(reverse("notification_open", args=[n.pk]))
        self.assertRedirects(r, reverse("notifications"), fetch_redirect_response=False)

    def test_someone_elses_is_not_found(self):
        other = User.objects.create_user("other", password="pw-12345-long")
        n = Notification.objects.create(user=other, kind=Kind.DUE, title="Theirs")
        self.assertEqual(self.client.get(reverse("notification_open", args=[n.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("notification_read", args=[n.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("notifications")), "Theirs")

    def test_read_unread_all_and_clear(self):
        a, b = self.make("A"), self.make("B")
        self.client.post(reverse("notification_read", args=[a.pk]))
        self.assertIsNotNone(Notification.objects.get(pk=a.pk).read_at)
        self.client.post(reverse("notification_read", args=[a.pk]))
        self.assertIsNone(Notification.objects.get(pk=a.pk).read_at)
        r = self.client.post(reverse("notifications_read_all"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.json(), {"unread": 0})
        self.make("C")
        self.client.post(reverse("notifications_clear"))
        self.assertEqual(list(Notification.objects.values_list("title", flat=True)), ["C"])
        self.assertTrue(b.pk)

    def test_filters(self):
        self.make("Due one")
        Notification.objects.create(user=self.me, kind=Kind.BUDGET, title="Budget one", read_at=timezone.now())
        r = self.client.get(reverse("notifications") + "?show=unread")
        self.assertContains(r, "Due one")
        self.assertNotContains(r, "Budget one")
        r = self.client.get(reverse("notifications") + "?kind=budget")
        self.assertContains(r, "Budget one")
        self.assertNotContains(r, "Due one")
        self.assertEqual(self.client.get(reverse("notifications") + "?kind=nope&show=x").status_code, 200)

    def test_choosing_kinds(self):
        self.make()
        self.client.post(reverse("notifications_settings"), {"kind": [Kind.BUDGET, Kind.CARD]})
        off = UserProfile.objects.get(user=self.me).notify_off
        self.assertIn(Kind.DUE, off)
        self.assertNotIn(Kind.APP, off)                  # not an admin: theirs to keep as it is
        self.assertNotIn(Kind.CARD, off)
        self.assertFalse(Notification.objects.filter(read_at__isnull=True).exists())   # turned off: cleared


class WhoChecksTests(Base):
    def test_first_page_each_hour_checks_after_it_is_sent(self):
        self.creditor(due=self.today)
        self.client.get(reverse("budget_list"))
        self.assertEqual(Notification.objects.filter(user=self.me).count(), 1)
        with mock.patch.object(ns, "scan") as scan:
            self.client.get(reverse("budget_list"))      # the same hour: not again
        scan.assert_not_called()

    def test_page_check_lets_old_ones_go_without_the_worker(self):
        old = Notification.objects.create(user=self.me, kind="app", title="Old", created_at=timezone.now() - timedelta(days=61))
        other = User.objects.create_user("tuli", password="pw-12345-long")
        theirs = Notification.objects.create(user=other, kind="app", title="Old", created_at=timezone.now() - timedelta(days=61))
        self.client.get(reverse("budget_list"))
        self.assertFalse(Notification.objects.filter(pk=old.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=theirs.pk).exists())     # only the one who opened a page

    @BROKER
    def test_with_the_worker_on_pages_leave_it(self):
        worker_on()
        self.creditor(due=self.today)
        self.client.get(reverse("budget_list"))
        self.assertFalse(Notification.objects.exists())
        jobs.tick()                                     # the worker's hourly check
        self.assertEqual(Notification.objects.filter(user=self.me).count(), 1)

    @BROKER
    def test_worker_check_is_hourly_and_has_its_switch(self):
        worker_on()
        self.creditor(due=self.today)
        with mock.patch("apps.notifications.services.scan_all", return_value=0) as run:
            jobs.tick()
            jobs.tick()
        self.assertEqual(run.call_count, 1)
        cache.clear()
        save(notify_on=False)
        with mock.patch("apps.notifications.services.scan_all", return_value=0) as run:
            jobs.tick()
        run.assert_not_called()


class RecordsTests(Base):
    """Regular income and spending, card repeats and auto-saves: the worker enters them (pages stand aside)."""

    def schedule(self, when=None, amount="50000"):
        from apps.income.models import IncomeSource, RecurringIncome

        src = IncomeSource.objects.create(user=self.me, name="Salary")
        return RecurringIncome.objects.create(source=src, amount=D(amount), frequency="MONTHLY", next_run_date=when or self.today)

    @BROKER
    def test_worker_enters_regular_income_and_says_so(self):
        from apps.income.models import IncomeTransaction

        worker_on()
        self.schedule()
        self.client.get(reverse("income_dashboard"))
        self.assertFalse(IncomeTransaction.objects.exists())             # the page leaves it to the worker
        self.assertEqual(jobs.keep_records(self.today), 1)
        self.assertEqual(IncomeTransaction.objects.count(), 1)
        n = Notification.objects.get(user=self.me, kind=Kind.ENTERED)
        self.assertIn("Salary", n.title)
        self.assertIn("50,000", n.title)
        self.assertEqual(jobs.keep_records(self.today), 0)                # never twice

    def test_without_the_worker_the_page_enters_it_as_before(self):
        from apps.income.models import IncomeTransaction

        self.schedule()
        r = self.client.get(reverse("income_dashboard"), follow=True)
        self.assertEqual(IncomeTransaction.objects.count(), 1)
        self.assertContains(r, "generated automatically")
        self.assertFalse(Notification.objects.filter(kind=Kind.ENTERED).exists())   # the page said it

    @BROKER
    def test_a_new_schedule_starting_today_is_entered_at_once(self):
        from apps.income.models import IncomeSource, IncomeTransaction

        worker_on()
        src = IncomeSource.objects.create(user=self.me, name="Rent")
        self.client.post(reverse("recurring_income_create"), {
            "source": src.pk, "amount": "12000", "frequency": "MONTHLY", "next_run_date": self.today.isoformat()})
        self.assertEqual(IncomeTransaction.objects.filter(source=src).count(), 1)

    @BROKER
    def test_several_at_once_make_one_notification(self):
        from apps.expense.models import ExpenseCategory, RecurringExpense

        worker_on()
        food = ExpenseCategory.objects.create(user=self.me, name="Food")
        RecurringExpense.objects.create(user=self.me, category=food, amount=D("100"), frequency="WEEKLY",
                                        next_run_date=self.today - timedelta(days=14))
        self.assertEqual(jobs.keep_records(self.today), 3)
        n = Notification.objects.get(user=self.me, kind=Kind.ENTERED)
        self.assertIn("3", n.title)
        self.assertIn("300", n.title)

    def test_upkeep_lets_old_things_go(self):
        from django.contrib.sessions.models import Session

        save(notify_keep_days=14)
        Notification.objects.create(user=self.me, kind=Kind.DUE, title="old", created_at=timezone.now() - timedelta(days=20))
        Session.objects.create(session_key="x" * 32, session_data="", expire_date=timezone.now() - timedelta(days=1))
        self.assertGreaterEqual(jobs.upkeep(timezone.now()), 2)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(Session.objects.filter(session_key="x" * 32).exists())
