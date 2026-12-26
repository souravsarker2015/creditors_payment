"""How long each merchant takes to give the money back (turnaround.py): learned from the records, and what the pay plan does with
it — their money isn't counted for a bill due before it comes, and a step through them is planned earlier."""
import dataclasses
import random
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from .. import turnaround as tr
from ..models import Merchant, MerchantReturn
from .test_plan_cycle import CycleBase
from .test_plan_fuzz import PlanRulesTests, _setup

ZERO = D(0)


def row(*moves):
    """A MerchantRow's moves from (day of December, "card" | "back" | "bill", amount), oldest first."""
    out = [{"date": date(2026, 12, d), "kind": k, "amount": D(a if k == "card" else -a)} for d, k, a in moves]
    return SimpleNamespace(moves=out[::-1])


class TakenTests(SimpleTestCase):
    """Matching what came back with what was paid, the oldest first."""

    def days(self, *moves, **kw):
        return [(p.day, n) for p, n in tr.taken(row(*moves), **kw)]

    def test_one_by_one(self):
        self.assertEqual(self.days((1, "card", 1000), (2, "back", 1000), (5, "card", 500), (9, "back", 500)), [(1, 1), (5, 4)])

    def test_in_parts_counts_when_all_of_it_is_back(self):
        self.assertEqual(self.days((1, "card", 1000), (3, "back", 400), (8, "back", 600)), [(1, 7)])

    def test_two_payments_one_return(self):
        self.assertEqual(self.days((1, "card", 1000), (4, "card", 700), (5, "back", 1700)), [(1, 4), (4, 1)])

    def test_the_paisa_they_keep_dont_leave_it_open(self):
        self.assertEqual(self.days((1, "card", D("1000.03")), (2, "back", 1000)), [(1, 1)])

    def test_a_bill_they_paid_settles_it_but_says_nothing_about_their_days(self):
        self.assertEqual(self.days((1, "card", 1000), (20, "bill", 1000), (21, "card", 300), (22, "back", 300)), [(21, 1)])

    def test_money_given_before_the_payment(self):
        self.assertEqual(self.days((1, "back", 1000), (3, "card", 1000), (4, "card", 200), (6, "back", 200)), [(4, 2)])

    def test_still_open_and_let_them_hold_it(self):
        self.assertEqual(self.days((1, "card", 1000), (2, "back", 300)), [])
        self.assertEqual(self.days((1, "card", 1000), (25, "back", 1000), spans=[(date(2026, 12, 1), date(2026, 12, 1))]), [])

    def test_usual_safe_and_longest(self):
        t = tr.Turn([1, 1, 2, 1, 30])                      # one slow time among five isn't the rule
        self.assertEqual((t.usual, t.safe, t.longest, t.lead), (1, 2, 30, 3))
        t = tr.Turn([1, 6])                                # with only two, the slower one is planned for
        self.assertEqual((t.usual, t.safe, t.lead), (6, 6, 7))
        self.assertEqual(tr.Turn([40, 40]).lead, tr.MOST_LEAD)
        self.assertEqual((tr.Turn([0, 0]).text, tr.Turn([1, 1]).text, tr.Turn([4, 4]).text),
                         ("Usually gives the money back the same day", "Usually gives the money back the next day", "Usually gives the money back in 4 days"))


class ArrivalRulesTests(SimpleTestCase):
    """Random setups where merchants' money comes on different days: every rule of the plan holds, and none of it is used too early."""

    def test_random(self):
        used = waited = 0
        for seed in range(150):
            rnd = random.Random(seed)
            today = date(2026, rnd.randint(1, 12), rnd.randint(1, 28))
            s = _setup(rnd, today)
            if not s.merchants:
                s.merchants = [(Merchant(pk=9, name="M9"), D(rnd.randint(5000, 90000)), None)]
            for m, a, pk in s.merchants:
                part = D(rnd.randint(1, int(a)))
                s.arrivals[m.pk] = [(today + timedelta(days=rnd.randint(1, 40)), part, pk)] + ([(today + timedelta(days=rnd.randint(1, 60)), a - part, pk)] if rnd.random() < 0.5 and a > part else [])
            s.lead = lead = rnd.choice([2, 5, 9])
            with mock.patch.object(pl, "LEAD", lead):
                PlanRulesTests.check(self, s, D(rnd.choice([0, 10000, 40000])))
            p = pl.simulate(s, D(10000))
            got = {}
            for b in p.bills:
                for x in b.parts:
                    if x.kind == "merchant":
                        used += 1
                        got.setdefault(x.merchant.pk, []).append((b.due, x.amount))
                        if x.comes:
                            self.assertLess(x.comes, b.due, seed)
            for m, a, _pk in s.merchants:
                rows = got.get(m.pk, [])
                self.assertLessEqual(sum((x for _d, x in rows), ZERO), a, seed)
                # by any day, no more is used than has come before it
                for day, _x in rows:
                    here = a - sum((x for ready, x, _c in s.arrivals[m.pk] if ready >= day), ZERO)
                    self.assertLessEqual(sum((x for d, x in rows if d <= day), ZERO), here, seed)
            waited += len(p.waits)
        self.assertGreater(used, 100)
        self.assertGreater(waited, 30)

    def test_a_merchant_there_twice_is_waited_for_once(self):
        m, day = Merchant(pk=1, name="A"), date(2026, 12, 30)
        rows = tr.lots([(m, D(500), None), (m, D(300), None)], {1: [(day, D(200), 7)]})
        self.assertEqual([(a, pk, r) for _m, a, pk, r in rows], [(D(300), None, None), (D(200), 7, day), (D(300), None, None)])


class SlowBase(CycleBase):
    """Rahim gave the money back after 3 days in October and 4 in November (৳10,000 each, no cut)."""

    def setUp(self):
        super().setUp()
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=0)
        for paid, back in ((date(2026, 10, 7), date(2026, 10, 10)), (date(2026, 11, 7), date(2026, 11, 11))):
            self.set_today(paid)
            self.add("merchant", self.ucb, merchant=self.rahim.pk, amount="10000", fee_rate="0")
            MerchantReturn.objects.create(merchant=self.rahim, wallet=self.bank, amount=D(10000), date=back)
        self.set_today(date(2026, 11, 12))
        self.add("pay", self.ucb, amount="20000", source="wallet", wallet=self.bank.pk, route="direct", fee="0")
        self.set_today(date(2026, 12, 1))
        self.add("spend", self.city, amount="40000")                     # on the 5 Dec bill, by the 25th
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "0"})

    def pay(self, day, today=None):
        self.set_today(day)
        self.add("merchant", self.ebl, merchant=self.rahim.pk, amount="50000", fee_rate="0")
        self.set_today(today or day)


class PlanTests(SlowBase):
    def bill(self, due):
        return next(b for b in self.plan().bills if b.due == due)

    def test_learned(self):
        s = pl.prepare(self.me, self.now)
        self.assertEqual(s.turns[self.rahim.pk].days, [4, 3])
        self.assertEqual((s.lead, s.way_slow.safe, s.way_late), (5, 4, None))
        # the City bill (by the 25th) goes through a card five days before, so the cash is back on the 24th
        (x,) = self.bill(date(2026, 12, 25)).parts
        self.assertEqual((x.kind, x.on), ("roll", date(2026, 12, 20)))

    def test_money_that_comes_too_late_isnt_counted_for_that_bill(self):
        self.pay(date(2026, 12, 21))                                     # 21 + 4 = the 25th: the pay-by date itself
        p = self.plan()
        b = next(b for b in p.bills if b.due == date(2026, 12, 25))
        self.assertEqual((b.from_merchants, b.rolled), (0, D(40000)))
        (w,) = [w for w in p.waits if w.bill is b]
        self.assertEqual((w.merchant, w.amount, w.ready, w.days), (self.rahim, D(40000), date(2026, 12, 25), 4))
        later = [(x.amount, x.comes) for b in p.bills for x in b.parts if x.kind == "merchant"]
        self.assertEqual((sum(a for a, _d in later), {d for _a, d in later}), (D(50000), {date(2026, 12, 25)}))     # the next bills have it
        r = self.client.get(reverse("card_plan"))
        self.assertContains(r, "Rahim's money may come too late for the City Amex bill")

    def test_money_that_makes_it_is_counted(self):
        self.pay(date(2026, 12, 20))                                     # here on the 24th
        b = self.bill(date(2026, 12, 25))
        self.assertEqual([(x.kind, x.amount, x.comes) for x in b.parts], [("merchant", D(40000), date(2026, 12, 24))])
        self.assertContains(self.client.get(reverse("card_plan")), "should be back by 24 Dec")

    def test_past_their_day_it_can_come_any_time(self):
        self.pay(date(2026, 12, 10), date(2026, 12, 18))
        b = self.bill(date(2026, 12, 25))
        self.assertEqual([(x.kind, x.amount, x.comes) for x in b.parts], [("merchant", D(40000), None)])

    def test_the_weeks_money_leaves_it_out(self):
        self.pay(date(2026, 12, 21))
        states, rows, p = sv.states(self.me, self.now), sv.merchant_rows(self.me, self.now), self.plan()
        self.assertEqual(al.ready(self.me, self.now, states, rows, p).merchants, 0)
        self.assertEqual(al.ready(self.me, self.now, states, rows).merchants, D(50000))

    def test_asked_once_their_days_are_over(self):
        self.pay(date(2026, 12, 13), date(2026, 12, 15))
        asked = lambda: (self.client.get(reverse("card_plan")).context["money_back"] or {}).get("rows", [])      # noqa: E731
        self.assertEqual(asked(), [])
        self.set_today(date(2026, 12, 17))
        (b,) = asked()
        self.assertFalse(b.slow)
        self.set_today(date(2026, 12, 20))
        r = self.client.get(reverse("card_plan"))
        self.assertContains(r, "Usually gives the money back in 4 days. This time it's been 7 days.", html=False)

    def test_kept_for_the_bill_isnt_their_usual_time(self):
        self.pay(date(2026, 12, 13), date(2026, 12, 18))
        self.client.post(reverse("card_money_back", args=[self.rahim.pk]), {"answer": "hold"})
        data = UserProfile.objects.get(user=self.me).card_plan
        self.assertEqual(data["back_held"], [["Rahim", "2026-12-13", "2026-12-13"]])
        self.set_today(date(2027, 1, 20))
        MerchantReturn.objects.create(merchant=self.rahim, wallet=self.bank, amount=D(50000), date=self.now)
        t = tr.turns(sv.merchant_rows(self.me, self.now), self.now, data)[self.rahim.pk]
        self.assertEqual(t.days, [4, 3])
        self.assertEqual(tr.turns(sv.merchant_rows(self.me, self.now), self.now, {"back_held": "x"})[self.rahim.pk].days, [38, 4, 3])

    def test_the_quicker_of_two_as_cheap(self):
        new = Merchant.objects.create(user=self.me, name="Zahid", fee_rate=0)
        self.assertEqual(pl.prepare(self.me, self.now).way.merchant, new)

    def test_said_on_the_pages(self):
        words = "Usually gives the money back in 4 days"
        for url in (reverse("card_merchants"), reverse("card_merchant_detail", args=[self.rahim.pk]), reverse("card_plan"),
                    reverse("card_entry_add", args=[self.ucb.pk, "merchant"])):
            self.assertContains(self.client.get(url), words, msg_prefix=url)
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), "It pays Rahim 5 days before a bill")

    def test_one_payment_says_nothing(self):
        MerchantReturn.objects.filter(date=date(2026, 11, 11)).delete()
        s = pl.prepare(self.me, date(2026, 11, 7))
        self.assertEqual((s.turns, s.lead, s.arrivals), ({}, pl.LEAD, {}))


class EffectTests(SlowBase):
    """With the answers of open_money: what happens without the money, when some of it is still to come."""

    def test_replace_keeps_the_newest_waiting(self):
        self.pay(date(2026, 12, 21))
        s = pl.prepare(self.me, self.now)
        less = dataclasses.replace(s, merchants=[(m, a - 20000, c) for m, a, c in s.merchants])
        self.assertEqual([(a, r) for _m, a, _c, r in tr.lots(less.merchants, less.arrivals)], [(D(30000), date(2026, 12, 25))])
