"""What else the bell tells you (notifications/sources.py): cards, the farm, tasks and study, goals, zakat — each said once,
and marked read by itself when it's put right."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .. import services as ns, sources
from ..models import Kind, Notification

User = get_user_model()
CALM = {"disk_pct": 40.0, "disk_high": False, "memory_pct": 40.0, "memory_high": False}


class Base(TestCase):
    def setUp(self):
        room = mock.patch("apps.core.server_status.room", return_value=CALM)
        room.start()
        self.addCleanup(room.stop)
        cache.clear()
        self.me = User.objects.create_superuser("rina", password="pw-12345-long")
        self.client.force_login(self.me)
        self.today = timezone.localdate()

    def told(self, prefix):
        return list(Notification.objects.filter(user=self.me, key__startswith=prefix, read_at__isnull=True))


class CardTests(Base):
    def test_a_lost_card_is_said_and_put_right(self):
        from apps.cards import care
        from apps.cards.models import Card

        c = Card.objects.create(user=self.me, name="City", limit=D("100000"), statement_day=5, due_day=20, opening_date=date(2026, 1, 1))
        care.block(c, self.today - timedelta(days=8))
        ns.scan(self.me)
        self.assertEqual(len(self.told("card:lost:")), 1)
        ns.scan(self.me)
        self.assertEqual(len(self.told("card:lost:")), 1)
        care.found(c)
        ns.scan(self.me)
        self.assertEqual(self.told("card:lost:"), [])


class CardMoneyTests(Base):
    def card(self, **kw):
        from apps.cards.models import Card

        return Card.objects.create(**{"user": self.me, "name": "City", "limit": D("100000"), "statement_day": 5, "due_day": 20, "opening_date": date(2026, 1, 1), **kw})

    def test_a_cap_is_said_only_once_its_passed(self):
        from apps.cards.models import CardCap, CardEntry
        from apps.expense.models import ExpenseCategory

        food = ExpenseCategory.objects.create(user=self.me, name="Eating out")
        CardCap.objects.create(user=self.me, category=food, month_cap=D("5000"))
        c = self.card()
        CardEntry.objects.create(card=c, kind="spend", amount=D("4600"), date=self.today, category=food)
        ns.scan(self.me)
        self.assertEqual(self.told("card:cap:"), [])
        e = CardEntry.objects.create(card=c, kind="spend", amount=D("900"), date=self.today, category=food)
        ns.scan(self.me)
        [n] = self.told("card:cap:")
        self.assertIn("Eating out", n.title)
        e.delete()
        ns.scan(self.me)
        self.assertEqual(self.told("card:cap:"), [])

    def test_dollars_waiting_at_the_bank(self):
        from types import SimpleNamespace as NS

        c = self.card()
        f = lambda days: NS(card=c, taka=D("3600"), usd=D("30"), due=self.today + timedelta(days=days), days=lambda t: days)  # noqa: E731
        for days, level, step in ((12, "WARN", "wait"), (6, "WARN", "d7"), (1, "CRITICAL", "d1"), (-1, "CRITICAL", "late")):
            with mock.patch("apps.cards.usdfix.fixes", return_value=[f(days)]):
                [x] = sources._dollar_moves(self.me, self.today)
            self.assertEqual((x[1].name, x[5].rsplit(":", 1)[1]), (level, step))
            self.assertIn("City", x[2])
        with mock.patch("apps.cards.usdfix.fixes", return_value=[f(1)]):
            ns.scan(self.me)
            self.assertEqual(len(self.told("card:usd:")), 1)
        ns.scan(self.me)                                              # ticked off
        self.assertEqual(self.told("card:usd:"), [])

    def test_debt_again(self):
        from apps.cards.alerts import Alert

        self.card()
        a = Alert("guard:2026-12-20", "warn", "Card debt is building up again", "x", "/", "", "", self.today)
        with mock.patch("apps.cards.alerts.guard_step", return_value=[a]):
            ns.scan(self.me)
        self.assertEqual(len(self.told("card:guard:")), 1)


class PlanTests(Base):
    def test_a_goal_past_its_day(self):
        from apps.productivity.models import Goal

        g = Goal.objects.create(owner=self.me, title="Learn Go", target_date=self.today - timedelta(days=2))
        Goal.objects.create(owner=self.me, title="Later", target_date=self.today)
        ns.scan(self.me)
        [n] = self.told("work:goal:")
        self.assertIn("Learn Go", n.title)
        self.assertEqual(self.client.get(n.url).status_code, 200)
        g.target_date = self.today + timedelta(days=30)
        g.save()
        ns.scan(self.me)
        self.assertEqual(self.told("work:goal:"), [])

    def test_a_sprint_ending_and_ended(self):
        from apps.productivity.models import Sprint

        s = Sprint.objects.create(owner=self.me, name="Sprint 4", start_date=self.today - timedelta(days=13), end_date=self.today)
        ns.scan(self.me)
        [n] = self.told("work:sprint:")
        self.assertIn("ends today", n.title)
        Sprint.objects.filter(pk=s.pk).update(end_date=self.today - timedelta(days=1))
        ns.scan(self.me)
        [n] = self.told("work:sprint:")
        self.assertIn("has ended", n.title)
        self.assertEqual(self.client.get(n.url).status_code, 200)
        Sprint.objects.filter(pk=s.pk).update(completed_at=timezone.now())
        ns.scan(self.me)
        self.assertEqual(self.told("work:sprint:"), [])

    def test_late_roadmap_items_are_one_line(self):
        from apps.productivity.models import Roadmap, RoadmapItem

        r = Roadmap.objects.create(owner=self.me, title="2027")
        a = RoadmapItem.objects.create(roadmap=r, title="Login", end_date=self.today - timedelta(days=5))
        ns.scan(self.me)
        [n] = self.told("work:roadmap:")
        self.assertIn("Login", n.title)
        RoadmapItem.objects.create(roadmap=r, title="Search", end_date=self.today - timedelta(days=1))
        ns.scan(self.me)
        [n] = self.told("work:roadmap:")
        self.assertIn("2 roadmap items are late", n.title)
        self.assertEqual(self.client.get(n.url).status_code, 200)
        a.status = "done"
        a.save()
        ns.scan(self.me)
        self.assertIn("Search", self.told("work:roadmap:")[0].title)

    def test_the_exam_prepared_for(self):
        from apps.productivity.models import WorkSettings

        WorkSettings.objects.update_or_create(owner=self.me, defaults={"prep_exam": "AWS SAA", "prep_exam_date": self.today + timedelta(days=1)})
        ns.scan(self.me)
        [n] = self.told("work:prep:")
        self.assertIn("AWS SAA", n.title)
        self.assertEqual(n.level, "critical")


class CertificateTests(Base):
    def cert(self, left, life=160):
        from apps.core.cert import Cert

        now = timezone.now()
        return mock.patch("apps.core.cert.current", return_value=Cert(now - timedelta(hours=life - left), now + timedelta(hours=left)))

    def test_not_renewing_then_run_out_then_renewed(self):
        with self.cert(80):
            ns.scan(self.me)
        self.assertEqual(self.told("cert:"), [])
        with self.cert(20):
            ns.scan(self.me)
        [n] = self.told("cert:")
        self.assertIn("isn't renewing", n.title)
        with self.cert(-2):
            ns.scan(self.me)
        [n] = self.told("cert:")
        self.assertIn("run out", n.title)
        with self.cert(150):
            ns.scan(self.me)
        self.assertEqual(self.told("cert:"), [])

    def test_admins_only_and_can_be_turned_off(self):
        from apps.accounts.models import ServerSettings

        s = ServerSettings.load()
        s.status_cert_warn = 0
        s.save()
        with self.cert(20):
            ns.scan(self.me)
        self.assertEqual(self.told("cert:"), [])


class WorkTests(Base):
    def task(self, title, days):
        from apps.productivity.models import Task

        return Task.objects.create(owner=self.me, title=title, due_date=self.today + timedelta(days=days))

    def test_late_tasks_are_one_line_and_a_newer_one_replaces_it(self):
        from apps.productivity.models import Status

        a = self.task("Tax form", -5)
        self.task("Later", 3)
        ns.scan(self.me)
        [n] = self.told("work:late:")
        self.assertIn("Tax form", n.title)
        b = self.task("Call Karim", -1)
        ns.scan(self.me)
        [n] = self.told("work:late:")
        self.assertIn("2 tasks are late", n.title)
        for t in (a, b):
            t.status = Status.DONE
            t.save()
        ns.scan(self.me)
        self.assertEqual(self.told("work:late:"), [])

    def test_interviews_offers_and_exams(self):
        from apps.productivity.models import ExamSubject, JobApplication, JobRound, JobStage

        app = JobApplication.objects.create(owner=self.me, company="Acme", role="Dev", next_step="Send CV", next_on=self.today)
        tomorrow = timezone.make_aware(datetime.combine(self.today + timedelta(days=1), datetime.min.time())) + timedelta(hours=10)
        JobRound.objects.create(application=app, at=tomorrow)
        JobApplication.objects.create(owner=self.me, company="Beta", role="Dev", stage=JobStage.OFFER, offer_deadline=self.today + timedelta(days=2))
        ExamSubject.objects.create(owner=self.me, name="AWS", exam_date=self.today + timedelta(days=5))
        titles = " | ".join(r[2] for r in sources.work(self.me, self.today))
        for text in ("Interview tomorrow at 10:00 — Acme", "Next step with Acme", "Answer Beta's offer in 2 days", "AWS exam in 5 days"):
            self.assertIn(text, titles)

    def test_nothing_without_the_dashboard(self):
        self.task("Tax form", -5)
        User.objects.filter(pk=self.me.pk).update(is_superuser=False)
        self.assertEqual(sources.work(User.objects.get(pk=self.me.pk), self.today), [])


class FarmTests(Base):
    def setUp(self):
        super().setUp()
        from apps.business.core.access import create_business

        self.farm = create_business(self.me, "Mach Khamar")

    def titles(self, user=None):
        return [r[2] for r in sources.farm(user or self.me, self.today, 7)]

    def test_papers_machines_and_a_night_without_oxygen(self):
        from apps.business.assets.models import Equipment, Service
        from apps.business.core.models import Business
        from apps.business.papers.models import FarmPaper
        from apps.business.ponds import weather
        from apps.business.ponds.models import CultureCycle, Pond

        p = FarmPaper.objects.create(business=self.farm, title="Trade licence", expires_on=self.today + timedelta(days=10))
        FarmPaper.objects.create(business=self.farm, title="Old deed", expires_on=self.today - timedelta(days=2))
        FarmPaper.objects.create(business=self.farm, title="Far off", expires_on=self.today + timedelta(days=200))
        e = Equipment.objects.create(business=self.farm, name="Aerator 1", service_every_days=30)
        Service.objects.create(business=self.farm, equipment=e, date=self.today - timedelta(days=32))
        got = self.titles()
        self.assertIn("Trade licence runs out soon", got)
        self.assertIn("Old deed has run out", got)
        self.assertIn("Service Aerator 1", got)
        self.assertNotIn("Far off", " ".join(got))
        ns.scan(self.me)
        self.assertEqual(len(self.told("farm:paper:")), 2)
        FarmPaper.objects.filter(pk=p.pk).update(expires_on=self.today + timedelta(days=375))
        ns.scan(self.me)
        self.assertEqual(len(self.told("farm:paper:")), 1)

        CultureCycle.objects.create(business=self.farm, pond=Pond.objects.create(business=self.farm, name="East"), start_date=self.today)
        Business.objects.filter(pk=self.farm.pk).update(latitude=D("23.17"), longitude=D("89.21"))
        night = weather.Night(starts=datetime.combine(self.today, datetime.min.time()), temp=29, cloud=90, wind=2, rain=0, level="high")
        with mock.patch.object(weather, "tonight", return_value=night):
            self.assertIn("Oxygen may run low in the ponds tonight", self.titles())
            night.level = "medium"
            self.assertNotIn("Oxygen may run low in the ponds tonight", self.titles())

    def test_money_only_for_those_who_may_see_it(self):
        from apps.business.calendar.services import Item
        from apps.business.core.models import Dashboard, Membership, Role, UserDashboardAccess

        staff = User.objects.create_user("staff", password="pw-12345-long")
        Membership.objects.create(business=self.farm, user=staff, role=Role.DATA_ENTRY)
        UserDashboardAccess.objects.get_or_create(user=staff, dashboard=Dashboard.objects.get(code="business"))
        bill = Item(self.today - timedelta(days=1), "due", "Loan instalment · Bank", "৳5,000", "/x/")
        with mock.patch("apps.business.calendar.services.due_items", return_value=[bill]):
            self.assertIn("Loan instalment · Bank", self.titles())
            self.assertNotIn("Loan instalment · Bank", self.titles(staff))

    def test_one_part_failing_leaves_the_rest(self):
        from apps.business.papers.models import FarmPaper

        FarmPaper.objects.create(business=self.farm, title="Trade licence", expires_on=self.today)
        with mock.patch("apps.business.assets.services.needs_attention", side_effect=RuntimeError("x")), self.assertLogs("apps.notifications.sources", "ERROR"):
            self.assertIn("Trade licence runs out soon", self.titles())


class GoalAndZakatTests(Base):
    def test_goals_behind_and_past_their_day(self):
        from apps.goals.models import GoalEntry, SavingsGoal

        late = SavingsGoal.objects.create(user=self.me, name="Umrah", target_amount=D("100000"), target_date=self.today - timedelta(days=1))
        behind = SavingsGoal.objects.create(user=self.me, name="Laptop", target_amount=D("100000"), target_date=self.today + timedelta(days=62))
        for g in (late, behind):
            GoalEntry.objects.create(goal=g, kind=GoalEntry.DEPOSIT, amount=D("100"), date=self.today - timedelta(days=40))
        keys = {r[5].split(":")[0]: r[2] for r in sources.goals(self.me, self.today)}
        self.assertEqual(keys, {"goal-late": "Umrah: its day has passed", "goal-behind": "Laptop is falling behind"})

    def test_the_zakat_day(self):
        from apps.zakat.models import ZakatSettings
        from apps.zakat.services import reminder

        z = ZakatSettings.objects.create(user=self.me, zakat_on=self.today + timedelta(days=20))
        self.assertEqual(reminder(self.me, self.today, "7, 1"), None)
        self.assertIn("in 20 days", reminder(self.me, self.today, "30, 7, 1")["title"])
        ns.scan(self.me)
        self.assertEqual(len(self.told("zakat:")), 1)
        page = self.client.get(reverse("zakat"))
        self.assertContains(page, "20 days to your zakat day")
        self.client.post(reverse("zakat"), {"action": "moved"})
        z.refresh_from_db()
        self.assertEqual(z.zakat_on, self.today + timedelta(days=374))
        ns.scan(self.me)
        self.assertEqual(self.told("zakat:"), [])

    def test_the_zakat_form_keeps_the_day_when_it_isnt_sent(self):
        from apps.zakat.models import ZakatSettings

        z = ZakatSettings.objects.create(user=self.me, zakat_on=self.today)
        self.client.post(reverse("zakat"), {"basis": "gold", "gold_price": "9000"})
        z.refresh_from_db()
        self.assertEqual((z.basis, z.zakat_on), ("gold", self.today))
        self.client.post(reverse("zakat"), {"basis": "gold", "zakat_on": ""})
        z.refresh_from_db()
        self.assertIsNone(z.zakat_on)


class PageTests(Base):
    def test_every_kind_is_explained_and_can_be_turned_off(self):
        page = self.client.get(reverse("notifications"))
        self.assertContains(page, "low-oxygen nights")
        self.assertContains(page, "Tasks that are late")
        self.client.post(reverse("notifications_settings"), {"kind": [k for k in Kind.values if k != Kind.WORK]})
        from apps.productivity.models import Task

        Task.objects.create(owner=self.me, title="Tax form", due_date=self.today - timedelta(days=2))
        ns.scan(self.me)
        self.assertEqual(self.told("work:"), [])
