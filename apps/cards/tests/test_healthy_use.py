"""Healthy card use (services.CardState.target …, alerts.use_alert, the bell's card-use notice): how much of a limit
is owed on the bill day — what the bank reports — against the card's own level, and what to pay before that day."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.notifications.models import Notification
from apps.notifications import services as ns
from apps.wallets.models import Wallet

from .. import alerts as al
from .. import services as sv
from .. import watch as wt
from ..models import Card, CardEntry

PW = "Str0ng-pass-123"


class Base(TestCase):
    """UCB: ৳1,00,000 limit, bill on the 5th, pay by the 25th. ৳42,000 bought on 10 Feb: on the bill of 5 Mar."""

    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("100000"), statement_day=5, due_day=25,
                                       opening_date=date(2026, 1, 1))
        self.cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=date(2026, 1, 1),
                                          opening_balance=D("500000"))

    def spend(self, amount, day=date(2026, 2, 10), card=None):
        return CardEntry.objects.create(card=card or self.ucb, kind="spend", amount=D(amount), date=day)

    def pay(self, amount, day, card=None):
        return CardEntry.objects.create(card=card or self.ucb, kind="pay", route="direct", wallet=self.cash, amount=D(amount), date=day)

    def st(self, day=date(2026, 2, 12), card=None):
        c = Card.objects.get(pk=(card or self.ucb).pk)
        return sv.card_state(c, day)

    def use_alerts(self, day):
        return [a for a in al.build(self.me, day) if a.key.startswith("use:")]


class NumbersTests(Base):
    def test_over_the_level(self):
        self.spend("42000")
        s = self.st()
        self.assertEqual((s.target, s.target_amount, s.use_pct), (30, D("30000.00"), 42))
        self.assertEqual((s.to_healthy, s.healthy_after, s.use_room), (D("12000"), 30, D("0")))
        self.assertEqual((s.use_level, s.use_tone), ("high", "warn"))
        self.assertEqual(s.next_bill, date(2026, 3, 5))
        self.assertEqual(s.bill_in, 21)

    def test_a_little_over_reads_over_and_is_rounded_up_to_100(self):
        self.spend("30400")
        s = self.st()
        self.assertEqual((s.use_pct, s.used_pct), (31, 30))       # not a "30%" that looks fine
        self.assertEqual(s.to_healthy, D("400"))
        self.assertEqual(s.healthy_after, 30)
        CardEntry.objects.all().delete()
        self.spend("30450")
        self.assertEqual(self.st().to_healthy, D("500"))           # ৳450 over: up to the next ৳100

    def test_the_levels(self):
        for amount, level, tone in (("8000", "great", "good"), ("25000", "healthy", "good"), ("30000", "healthy", "good"),
                                    ("50000", "high", "warn"), ("75000", "very_high", "critical")):
            CardEntry.objects.all().delete()
            self.spend(amount)
            s = self.st()
            self.assertEqual((amount, s.use_level, s.use_tone), (amount, level, tone))
        CardEntry.objects.all().delete()
        self.spend("25000")
        self.assertEqual(self.st().use_room, D("5000.00"))

    def test_the_card_sets_its_own_and_the_admin_the_usual(self):
        self.spend("42000")
        Card.objects.filter(pk=self.ucb.pk).update(use_target=50)
        s = self.st()
        self.assertEqual((s.target, s.to_healthy, s.use_level), (50, D("0"), "healthy"))
        Card.objects.filter(pk=self.ucb.pk).update(use_target=None)
        s = ServerSettings.load()
        s.card_use_target = 20
        s.save()
        st = self.st()
        self.assertEqual((st.target, st.to_healthy), (20, D("22000")))
        self.assertEqual(sv.states(self.me, date(2026, 2, 12))[0].target, 20)

    def test_never_more_than_is_owed(self):
        Card.objects.filter(pk=self.ucb.pk).update(limit=D("1000"), use_target=1)
        self.spend("50")
        self.assertEqual(self.st().to_healthy, D("50.00"))        # ৳40 over: up to ৳100 — but only ৳50 is owed

    def test_no_limit_no_numbers(self):
        Card.objects.filter(pk=self.ucb.pk).update(limit=None)
        self.spend("42000")
        s = self.st()
        self.assertEqual((s.use_pct, s.use_level, s.target_amount, s.to_healthy, s.use_nudge), (None, None, None, D("0"), False))


class NudgeTests(Base):
    def test_when_its_worth_a_reminder(self):
        self.spend("42000")
        self.assertTrue(self.st().use_nudge)
        Card.objects.filter(pk=self.ucb.pk).update(use_alerts=False)
        self.assertFalse(self.st().use_nudge)
        Card.objects.filter(pk=self.ucb.pk).update(use_alerts=True, is_active=False)
        self.assertFalse(self.st().use_nudge)

    def test_not_over_the_limit_itself(self):
        self.spend("42000")
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="late", amount=D("60000"), date=date(2026, 2, 11))
        s = self.st()
        self.assertTrue(s.over)
        self.assertEqual(s.use_level, "very_high")
        self.assertFalse(s.use_nudge)                             # the over-limit warning says it

    def test_not_when_paying_the_open_bill_fixes_it(self):
        self.spend("42000")
        s = self.st(date(2026, 3, 6))
        self.assertTrue(s.to_pay)
        self.assertEqual(s.to_healthy, D("12000"))
        self.assertFalse(s.use_nudge)                             # "pay the bill by 25 Mar" already asks for it
        self.spend("40000", date(2026, 3, 7))                     # bought after the bill: the bill alone isn't enough now
        self.assertTrue(self.st(date(2026, 3, 8)).use_nudge)


class AlertTests(Base):
    def test_far_off_only_on_the_dashboard(self):
        self.spend("42000")
        [a] = self.use_alerts(date(2026, 2, 12))
        self.assertEqual((a.key, a.level, a.email), (f"use:{self.ucb.pk}:2026-03-05:early", "info", False))
        self.assertEqual(a.title, "UCB is 42% used — over your 30%")
        self.assertIn("Pay ৳12,000 before its bill day, Thu, 5 Mar (in 21 days)", a.text)
        self.assertEqual(a.action_url, reverse("card_entry_add", args=[self.ucb.pk, "pay"]) + "?amount=12000")

    def test_near_the_bill_day_emailed_twice(self):
        self.spend("42000")
        self.assertEqual(self.use_alerts(date(2026, 2, 27))[0].key.endswith(":early"), True)     # 6 days: not yet
        [a] = self.use_alerts(date(2026, 2, 28))
        self.assertEqual((a.key, a.level, a.email), (f"use:{self.ucb.pk}:2026-03-05:soon", "warn", True))
        self.assertEqual(a.title, "UCB: pay ৳12,000 before Thu, 5 Mar to keep the bill under 30%")
        self.assertIn("It's 42% used now (৳42,000 of ৳1,00,000)", a.text)
        self.assertIn("it shows about 30%", a.text)
        [a] = self.use_alerts(date(2026, 3, 4))
        self.assertEqual((a.key, a.title), (f"use:{self.ucb.pk}:2026-03-05:last", "UCB: pay ৳12,000 by tomorrow to keep the bill under 30%"))

    def test_the_admin_sets_how_early(self):
        self.spend("42000")
        s = ServerSettings.load()
        s.card_use_days = 14
        s.save()
        self.assertTrue(self.use_alerts(date(2026, 2, 20))[0].key.endswith(":soon"))

    def test_paid_down_no_more(self):
        self.spend("42000")
        self.pay("12000", date(2026, 3, 1))
        self.assertEqual(self.use_alerts(date(2026, 3, 2)), [])

    def test_the_old_70_percent_note_is_gone(self):
        self.spend("80000")
        self.assertFalse([a for a in al.build(self.me, date(2026, 2, 12)) if a.key.startswith("used:")])


class BellTests(Base):
    def test_near_the_bill_day_and_read_by_itself_once_paid(self):
        self.spend("42000")
        self.assertEqual(ns.scan(self.me, date(2026, 2, 12)), 0)                 # weeks away: the dashboard says it
        ns.scan(self.me, date(2026, 3, 1))
        n = Notification.objects.get(user=self.me, key=f"card-use:{self.ucb.pk}:2026-03-05")
        self.assertEqual((n.kind, n.level, n.title), ("card", "warn", "UCB: pay ৳12,000 before Thu, 5 Mar to keep the bill under 30%"))
        self.assertTrue(n.url.endswith("#use"))
        self.pay("12000", date(2026, 3, 1))
        ns.scan(self.me, date(2026, 3, 2))
        n.refresh_from_db()
        self.assertIsNotNone(n.read_at)


class HistoryAndTotalTests(Base):
    def test_last_bills_and_the_streak(self):
        for m, amount in ((1, "50000"), (2, "20000"), (3, "10000")):          # bills of 5 Feb, 5 Mar, 5 Apr
            self.spend(amount, date(2026, m, 10))
            self.pay(amount, date(2026, m + 1, 20))
        h = sv.use_history(self.st(date(2026, 4, 30)))
        rows = [(b.date, b.pct, b.ok) for b in h.bills if b.closing > 0]
        self.assertEqual(rows, [(date(2026, 2, 5), 50, False), (date(2026, 3, 5), 20, True), (date(2026, 4, 5), 10, True)])
        self.assertEqual(h.streak, 2)

    def test_all_cards_together(self):
        ebl = Card.objects.create(user=self.me, name="EBL", limit=D("300000"), statement_day=20, due_day=10,
                                  opening_date=date(2026, 1, 1), use_target=10)
        self.spend("42000")
        self.spend("15000", card=ebl)
        t = sv.use_total(sv.states(self.me, date(2026, 2, 12)))
        self.assertEqual((t.limit, t.used, t.healthy), (D("400000"), D("57000"), D("60000.00")))
        self.assertEqual((t.pct, t.target, t.tone), (14, 15, "good"))
        self.assertEqual([s.card.name for s in t.over], ["UCB"])
        self.assertEqual(t.to_healthy, D("12000"))
        self.assertEqual([s.card.name for s in t.cards], ["UCB", "EBL"])

    def test_limit_nudge_follows_the_cards_level(self):
        for m in range(1, 8):                                               # 6+ bills paid in full on time, each 20%
            self.spend("20000", date(2026, m, 10))
            self.pay("20000", date(2026, m + 1, 20))
        st = self.st(date(2026, 8, 30))
        self.assertIsNone(wt.limit_nudge(st, date(2026, 8, 30)))           # 20% < 30%: no need for more
        Card.objects.filter(pk=self.ucb.pk).update(use_target=15)
        self.assertIsNotNone(wt.limit_nudge(self.st(date(2026, 8, 30)), date(2026, 8, 30)))


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.me)

    def test_card_page_dashboard_and_list(self):
        self.spend("42000", date.today())
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, 'id="use"')
        self.assertContains(r, "How much of the limit you're using")
        self.assertContains(r, "Above your 30%")
        self.assertContains(r, "Why does this matter?")
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Healthy card use")
        self.assertContains(r, "1 card over")
        r = self.client.get(reverse("card_list"))
        self.assertContains(r, "over your 30%")

    def test_card_form_saves_the_level(self):
        r = self.client.get(reverse("card_edit", args=[self.ucb.pk]))
        self.assertContains(r, 'name="use_target"')
        self.assertContains(r, 'placeholder="30"')
        data = {"name": "UCB", "limit": "100000", "statement_day": "5", "due_day": "25", "bill_covers": "before",
                "opening_balance": "0", "opening_date": "2026-01-01", "color": "blue", "use_target": "20"}
        r = self.client.post(reverse("card_edit", args=[self.ucb.pk]), data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.ucb.refresh_from_db()
        self.assertEqual((self.ucb.use_target, self.ucb.use_alerts), (20, False))     # an unticked box: reminders off
        data.update(use_target="", use_alerts="on")
        self.client.post(reverse("card_edit", args=[self.ucb.pk]), data)
        self.ucb.refresh_from_db()
        self.assertEqual((self.ucb.use_target, self.ucb.use_alerts), (None, True))

    def test_purchase_form_knows_each_cards_level(self):
        self.spend("42000")
        r = self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "spend"]))
        self.assertContains(r, '"health"')
        self.assertContains(r, '"target": 30')

    def test_admin_sets_the_usual_level(self):
        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        r = self.client.get(reverse("server_settings"))
        self.assertContains(r, 'id="carduse"')
        r = self.client.post(reverse("server_settings"), {"action": "carduse", "carduse-card_use_target": "25", "carduse-card_use_days": "7"})
        self.assertRedirects(r, reverse("server_settings") + "#carduse", fetch_redirect_response=False)
        s = ServerSettings.current()
        self.assertEqual((s.card_use_target, s.card_use_days), (25, 7))
        self.client.post(reverse("server_settings"), {"action": "carduse"})                 # nothing sent: kept
        s = ServerSettings.current()
        self.assertEqual((s.card_use_target, s.card_use_days), (25, 7))


class BanglaTests(Base):
    """Every new page and part opens in Bangla — a translation with a stray % would break it."""

    def test_pages_open_in_bangla(self):
        from django.utils import translation

        from apps.accounts.models import UserProfile

        self.addCleanup(translation.activate, "en")          # a page in Bangla leaves it on: not for the next test

        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn"})
        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        self.client.force_login(self.me)
        self.client.cookies["django_language"] = "bn"
        self.spend("42000", date.today())
        for url in (reverse("card_detail", args=[self.ucb.pk]), reverse("card_dashboard"), reverse("card_list"),
                    reverse("card_edit", args=[self.ucb.pk]), reverse("card_entry_add", args=[self.ucb.pk, "spend"]),
                    reverse("card_entry_add", args=[self.ucb.pk, "pay"]), reverse("server_settings")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, "লিমিটের কতটা ব্যবহার করছেন")
        self.assertContains(r, "এটা কেন জরুরি?")
        r = self.client.get(reverse("card_edit", args=[self.ucb.pk]))
        self.assertContains(r, "১০% খুব ভালো")
