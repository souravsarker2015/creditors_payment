"""A late bill: told once, with no "by" a day that is gone, and what can't be paid counted once (Plan.unpaid)."""
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS

from django.urls import reverse

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import Card, CardEntry
from .test_plan_cycle import CycleBase


class LateTests(CycleBase):
    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.city, kind="spend", amount=D(20000), date=date(2026, 11, 20))       # the 5 Dec bill, by the 25th
        Card.objects.filter(pk=self.city.pk).update(late_fee=D(575), interest_rate=D(25), min_due_rate=D(5))
        self.set_today(date(2026, 12, 30))

    def overview(self):
        return self.client.get(reverse("card_dashboard"))

    def pay(self, amount, wallet=True):
        CardEntry.objects.create(card=self.city, kind="pay", amount=D(amount), date=date(2026, 12, 24), wallet=self.bank)

    def test_told_once_with_what_it_costs(self):
        r = self.overview()
        self.assertContains(r, "Pay this now")
        self.assertContains(r, "Not even the minimum was paid: a late fee of ৳575 is likely")
        self.assertFalse([a for a in r.context["urgent"] if a.key.startswith("bill:")])
        self.assertTrue([a for a in al.build(self.me, self.now) if a.key.startswith("bill:")])          # the bell and the email still have it
        self.assertContains(r, "৳20,000 was due 25 Dec")

    def test_the_minimum_paid(self):
        self.pay(5000)
        r = self.overview()
        self.assertContains(r, "Interest is about ৳312.50 a month until all of it is paid.")
        self.assertNotContains(r, "a late fee of")

    def test_no_by_a_day_that_is_gone(self):
        ready = al.ready(self.me, self.now, sv.states(self.me, self.now), [])
        self.assertTrue(ready.late)
        self.assertNotContains(self.overview(), "due by 25 Dec")
        said = " ".join(a.title + a.text for a in al.build(self.me, self.now))
        self.assertNotIn("Bills due by 25 Dec", said)
        r = self.client.get(reverse("card_plan"), {"tour": 1})
        self.assertContains(r, "It was due on 25 Dec, so pay it today.")
        self.assertNotContains(r, "has to reach the bank by 25 Dec")

    def test_a_coming_bill_keeps_its_day(self):
        self.set_today(date(2026, 12, 20))
        self.assertFalse(al.ready(self.me, self.now, sv.states(self.me, self.now), []).late)
        r = self.overview()
        self.assertContains(r, "due by 25 Dec")
        self.assertNotContains(r, "nb-late")


class UnpaidTests(CycleBase):
    def bill(self, card, short, carried=0):
        return NS(card=card, short=D(short), carried=D(carried))

    def test_each_taka_once(self):
        a, b = self.city, self.ebl
        self.assertEqual(pl.unpaid([]), D(0))
        self.assertEqual(pl.unpaid([self.bill(a, 100), self.bill(a, 100, 100), self.bill(a, 130, 100)]), D(130))      # the same ৳100 every month, ৳30 more
        self.assertEqual(pl.unpaid([self.bill(a, 100), self.bill(b, 50), self.bill(a, 0, 100), self.bill(b, 50, 50)]), D(150))
        self.assertEqual(pl.unpaid([self.bill(a, 100), self.bill(a, 0, 100), self.bill(a, 80)]), D(100))       # never more than at one time

    def test_never_more_than_is_owed(self):
        for card, amount in ((self.city, 290000), (self.ebl, 195000), (self.ucb, 199000)):
            CardEntry.objects.create(card=card, kind="spend", amount=D(amount), date=date(2026, 12, 1))
        plan = pl.simulate(pl.prepare(self.me, self.now), D(1000), {})
        self.assertGreater(plan.unpaid, 0)
        self.assertLessEqual(plan.unpaid, plan.total)
        self.assertGreater(plan.short, plan.unpaid)          # the inner figure counts it again every month
