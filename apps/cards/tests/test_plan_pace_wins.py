"""The pay plan's round after "Your progress" (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim
1.5%; ৳30,000 of salary; ৳2,13,198 paid to Rahim on 1 Dec, the City bill of 5 Dec — due 25 Dec — waiting):

  a merchant who paid a bill late (their record, and the plan asks them earlier) · this month's pace (own money in so
  far against the plan, a word in the last week) · your wins (each step reached, with its day) · "Card step today".
"""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.core import launcher

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import CardEntry, EntryKind, PayRoute
from .test_plan_cycle import PW, CycleBase


class LateMerchantTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="30000")

    def rahim_pays_city(self, then_date=""):
        """23 Dec: ৳1,85,988 to Rahim by UCB; he pays the City bill ৳1,83,198 — on `then_date` (the same day if empty)."""
        return self.add("merchant", self.ucb, merchant=self.rahim.pk, amount="185988", fee_rate="1.5", then="bill",
                        then_card=self.city.pk, then_amount="183198", date="2026-12-23", then_date=then_date)

    def record(self):
        return pl.merchant_record(sv.states(self.me, self.now), self.now).get(self.rahim.pk)

    def test_two_days_late(self):
        self.set_today(date(2026, 12, 28))
        self.rahim_pays_city("2026-12-27")
        paid = CardEntry.objects.get(card=self.city, kind=EntryKind.PAY, route=PayRoute.MERCHANT)
        self.assertEqual(paid.date, date(2026, 12, 27))                       # the day he really paid it
        r = self.record()
        self.assertEqual((r.on_time, r.late, r.worst, r.lead), (0, [(self.city, date(2026, 12, 25), 2)], 2, 4))
        # the plan asks him 4 days before each pay-by date from now on
        p = self.plan()
        self.assertEqual((p.lead, p.way_late.worst), (4, 2))
        rolls = [(b, x) for b in p.bills for x in b.parts if x.kind == "roll" and b.due - timedelta(days=4) >= self.now]
        self.assertTrue(rolls)
        for b, x in rolls:
            self.assertEqual((x.on, x.lead), (b.due - timedelta(days=4), 4))
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("Rahim paid the City Amex bill of 25 Dec late, so the plan asks them 4 days before each pay-by date instead of 2.", page)
        page = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])).content.decode()
        self.assertIn("City Amex bill due 25 Dec 2026 — 2 days late", page)
        self.assertIn("So the pay plan asks Rahim 4 days before a bill's pay-by date, not 2.", page)

    def test_on_time(self):
        self.set_today(date(2026, 12, 28))
        self.rahim_pays_city()
        r = self.record()
        self.assertEqual((r.on_time, r.late, r.lead), (1, [], 2))
        self.assertEqual(self.plan().lead, 2)
        self.assertIsNone(self.plan().way_late)
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), "Always on time.")

    def test_a_late_bill_long_ago_counts_no_more(self):
        self.set_today(date(2026, 12, 28))
        self.rahim_pays_city("2026-12-27")
        self.set_today(date(2027, 7, 1))                                      # more than LATE_DAYS later
        r = self.record()
        self.assertEqual((len(r.late), r.worst, r.lead), (1, 0, 2))

    def test_the_day_they_did_it_is_checked(self):
        self.set_today(date(2026, 12, 28))
        r = self.client.post(reverse("card_entry_add", args=[self.ucb.pk, "merchant"]), {
            "card": self.ucb.pk, "merchant": self.rahim.pk, "amount": "185988", "fee_rate": "1.5", "then": "bill",
            "then_card": self.city.pk, "then_amount": "183198", "date": "2026-12-23", "then_date": "2026-12-22"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "That&#x27;s before you paid them")


class PaceTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def pace(self):
        return pl.pace(self.plan(), self.now)

    def test_this_month_so_far(self):
        pc = self.pace()
        self.assertEqual((pc.meant, pc.so_far, pc.left, pc.days_left, pc.behind), (D("30000"), 0, D("30000"), 15, False))
        self.assertEqual(pc.bills, [(self.city, D("30000"), date(2026, 12, 25))])
        self.assertEqual(al.pace_step(self.now, self.plan()), [])             # not the last week yet
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("December so far", page)
        self.assertIn("Still to put in: ৳30,000", page)

    def test_the_last_week(self):
        self.set_today(date(2026, 12, 25))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="18000")
        pc = self.pace()
        self.assertEqual((pc.so_far, pc.left, pc.pct, pc.days_left, pc.behind), (D("18000"), D("12000"), 60, 6, True))
        a, = al.pace_step(self.now, self.plan())
        self.assertEqual((a.key, a.level, a.title, a.action), ("plan:pace:2026-12", "warn",
                                                               "December: ৳12,000 of your own money still to put in", "Pay ৳12,000"))
        self.assertIn("You planned ৳30,000 this month; ৳18,000 is in so far. City Amex ৳12,000 by 25 Dec.", a.text)
        self.assertIn(a.key, [x.key for x in al.build(self.me, self.now) if x.dashboard])
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("<strong>৳18,000</strong> of ৳30,000", page)
        self.assertIn("Pay ৳12,000 on City Amex", page)
        # paid: all in
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="12000")
        pc = self.pace()
        self.assertTrue(pc.done)
        self.assertEqual(al.pace_step(self.now, self.plan()), [])
        self.assertContains(self.client.get(reverse("card_plan")), "This month's share is in. Well done.")

    def test_no_plan_no_pace(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.assertNotContains(self.client.get(reverse("card_plan")), "December so far")


class WinsTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "since": "2026-12-02"})

    def pay(self, d, amount):
        self.set_today(d)
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount=amount)

    def wins(self):
        states = sv.states(self.me, self.now)
        return pl.wins(states, pl.progress(self.me, self.now, states, date(2026, 12, 2)), self.now)

    def test_each_step_with_its_day(self):
        self.pay(date(2026, 12, 16), "60000")                                 # 28%
        self.assertEqual(self.wins(), [(date(2026, 12, 16), "pct", 25)])
        self.pay(date(2026, 12, 20), "50000")                                 # 51%
        self.pay(date(2026, 12, 22), "103198")                                # all of it
        self.assertEqual(self.wins(), [(date(2026, 12, 22), "pct", 100), (date(2026, 12, 22), "pct", 75), (date(2026, 12, 22), "card", self.city),
                                       (date(2026, 12, 20), "pct", 50), (date(2026, 12, 16), "pct", 25)])
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("Your wins · 5", page)
        self.assertIn("City Amex cleared", page)
        self.assertIn("Every card clear", page)

    def test_a_step_stays_won(self):
        self.pay(date(2026, 12, 16), "60000")
        self.set_today(date(2026, 12, 18))
        self.add("spend", self.ebl, amount="80000")                           # new spending takes it back below 25%
        self.assertEqual(self.wins(), [(date(2026, 12, 16), "pct", 25)])


class TodayTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def test_the_step_to_do(self):
        page = self.client.get(reverse("card_today")).content.decode()
        now = page.split('id="td-now-h"')[1].split("</section>")[0]
        self.assertIn("This month", now)
        self.assertIn("from your own money", now)
        self.assertIn(reverse("card_entry_add", args=[self.city.pk, "pay"]) + "?amount=30000", now)      # Mark as done
        nxt = page.split('id="td-next-h"')[1].split("</section>")[0]
        self.assertIn("UCB: pay Rahim ৳1,85,988 by card", nxt)
        self.assertIn("<b>20</b>", nxt)
        self.assertIn("December so far", page)

    def test_a_missed_step_comes_first(self):
        self.set_today(date(2026, 12, 24))
        now = self.client.get(reverse("card_today")).content.decode().split('id="td-now-h"')[1].split("</section>")[0]
        self.assertIn("Do this today", now)
        self.assertIn("Due 25 Dec — do it today", now)

    def test_no_card(self):
        User.objects.create_user("new", "n@example.com", PW)
        self.client.login(username="new", password=PW)
        self.assertContains(self.client.get(reverse("card_today")), "Add your cards first")

    def test_a_shortcut_for_the_home_screen(self):
        self.assertIn("card_today", launcher.SHORTCUTS)
        self.assertEqual(launcher._url("card_today"), reverse("card_today"))
