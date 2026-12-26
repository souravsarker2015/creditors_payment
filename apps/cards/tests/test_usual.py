"""Everyday card shopping counted in the pay plan (usual.py), and what "the cards are clear" means with it — and with a
yearly fee still to come."""
import dataclasses
import random
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import plan as pl
from .. import services as sv
from .. import usual as us
from ..models import Card, CardEntry
from .test_plan_cycle import CycleBase
from .test_plan_fuzz import _setup

ZERO = D(0)


def with_shopping(rnd, setup, amount):
    """The random setup with `amount` a month bought on its cards, the way plan.prepare adds it."""
    pks = rnd.sample(sorted(setup.cards), rnd.randint(1, len(setup.cards)))
    each = {pk: (amount / len(pks)).quantize(D(1)) for pk in pks}
    states = [SimpleNamespace(card=c, next_bill=sv.bill_after(c, sv.last_bill(c, setup.today)), events=[]) for c in setup.cards.values()]
    rows, keep = us.bills(states, setup.today, pl._add_months(setup.today, pl.HORIZON), each)
    return dataclasses.replace(setup, usual=each, usual_bills=rows, rooms={pk: v - keep.get(pk, ZERO) for pk, v in setup.rooms.items()}), keep


class LimitWithShoppingTests(SimpleTestCase):
    """A ledger of its own, day by day: what's owed on each card with the plan's steps done and the shopping bought a bit
    every day. No card is ever past its limit, every bill adds up, and nothing is lost."""

    def ledger(self, setup, plan, keep, seed):
        today, last = setup.today, max((b.pay_on for b in plan.bills), default=setup.today)
        moves = {pk: {} for pk in setup.cards}

        def move(pk, day, a):
            moves[pk][day] = moves[pk].get(day, ZERO) + a

        for r in setup.usual_bills:                      # bought evenly over the bill's days
            c, end = r.card, sv.cutoff(r.card, r.date)
            begin = max(sv.cutoff(c, sv.bill_before(c, r.date)) + timedelta(days=1), today + timedelta(days=1))
            n = (end - begin).days + 1
            for i in range(n):
                move(c.pk, begin + timedelta(days=i), r.amount / n)
        short, windows = set(), []
        for b in plan.bills:
            move(b.card.pk, b.pay_on, -(b.amount - b.short))
            if b.short:
                short.add(b.card.pk)
            for x in b.parts:
                if x.kind == "roll":
                    move(x.card.pk, x.on, x.charge)
                    windows.append(x)
        for pk, c in setup.cards.items():
            room = setup.rooms[pk] + keep.get(pk, ZERO)
            if pk in short or setup.rooms[pk] < 0:       # too full already for the shopping, or a bill nobody can pay: warned about
                continue
            owed, day = c.limit - room, today
            by_day = {}
            while day <= last:
                owed += moves[pk].get(day, ZERO)
                by_day[day] = owed
                self.assertLessEqual(owed, c.limit + D("0.01"), f"seed {seed}: {c.name} on {day}")
                day += timedelta(days=1)
            for x in windows:                            # …nor when a step is done on the first of the days it gives
                if x.card.pk == pk:
                    day = x.start
                    while day < x.on:
                        self.assertLessEqual(by_day[day] + x.charge, c.limit + D("0.01"), f"seed {seed}: {c.name}, early on {day}")
                        day += timedelta(days=1)

    def test_no_card_passes_its_limit(self):
        for seed in range(160):
            rnd = random.Random(seed)
            today = date(2026, rnd.randint(1, 12), rnd.randint(1, 28))
            setup, keep = with_shopping(rnd, _setup(rnd, today), D(rnd.choice([2000, 9000, 25000])))
            p = pl.simulate(setup, D(rnd.choice([0, 12000, 40000, 90000])))
            for b in p.bills:
                self.assertEqual(sum((x.amount for x in b.parts), ZERO), b.amount, seed)
                self.assertLessEqual(b.usual, b.amount, seed)
            self.ledger(setup, p, keep, seed)

    def test_clear_means_only_the_shopping_is_left(self):
        found = 0
        for seed in range(80):
            rnd = random.Random(1000 + seed)
            setup, _keep = with_shopping(rnd, _setup(rnd, date(2026, 5, 9)), D(8000))
            p = pl.simulate(setup, D(60000))
            if p.free_by is None:
                continue
            found += 1
            for b in p.bills:
                if b.due > p.free_by:
                    self.assertLess(b.amount - b.usual - b.annual, 1, seed)
        self.assertGreater(found, 40)


class CountedTests(CycleBase):
    """City Amex, bill on the 5th, pay by the 25th; no merchant used. On the 5 Dec bill: ৳20,000. ৳9,000 a month of shopping counted.

    16 Dec → the 5 Jan bill covers up to 4 Jan, 19 days: 9,000 × 19 / 30 = ৳5,700 still to come.
    """

    def setUp(self):
        super().setUp()
        self.ebl.delete()
        self.ucb.delete()
        self.set_today(date(2026, 12, 1))
        self.add("spend", self.city, amount="20000")
        self.set_today(self.today)
        self.save(monthly="14000")

    def save(self, **data):
        UserProfile.objects.filter(user=self.me).update(card_plan=data)

    def test_the_bills_by_hand(self):
        self.save(monthly="22000", usual={"amount": "9000"})
        p = self.plan()
        self.assertEqual([(b.due, b.amount, b.usual) for b in p.bills[:3]],
                         [(date(2026, 12, 25), D(20000), ZERO), (date(2027, 1, 25), D(5700), D(5700)), (date(2027, 2, 25), D(9000), D(9000))])
        self.assertEqual((p.free_by, p.usual, p.total), (date(2026, 12, 25), D(9000), D(20000)))
        self.assertEqual(p.months[0].left_after, D(5700))                    # only the shopping still to come

    def test_the_room_it_takes_is_kept_free(self):
        self.save(monthly="22000", usual={"amount": "9000"})
        got = pl.prepare(self.me, self.now)
        # a bill (৳9,000) waits 20 days for its pay-by date, and up to 20/28 of the next month is bought meanwhile: ৳6,428.57
        self.assertEqual(got.rooms[self.city.pk], D(300000) - D(20000) - D(9000) - D(6429))

    def test_not_counted_unless_you_say_so(self):
        self.save(monthly="22000")
        self.assertEqual((self.plan().usual, len(self.plan().bills)), (ZERO, 1))

    def test_more_shopping_than_money_never_clears(self):
        self.save(monthly="8000", usual={"amount": "9000"})
        self.assertIsNone(self.plan().free_by)

    def buy(self, *rows):
        for day, amount in rows:
            CardEntry.objects.create(card=self.city, kind="spend", amount=D(amount), date=day)

    def test_the_habit(self):
        self.assertIsNone(us.habit(sv.states(self.me, self.now), self.now))        # one purchase says nothing
        self.buy(*[(date(2026, 9, 18) + timedelta(days=7 * i), "1500") for i in range(12)])
        h = us.habit(sv.states(self.me, self.now), self.now)
        # 90 days (18 Sep – 16 Dec): 12 × ৳1,500 = ৳18,000 → ৳6,000 a month. The ৳20,000 one is a one-off
        self.assertEqual((h.month, h.days, h.count, [e.amount for e in h.left_out]), (D(6000), 90, 12, [D(20000)]))

    def test_the_plan_page_offers_it_counts_it_and_stops(self):
        self.buy(*[(date(2026, 9, 18) + timedelta(days=7 * i), "1500") for i in range(12)])
        url = reverse("card_plan")
        r = self.client.get(url)
        self.assertContains(r, "You buy about ৳6,000 a month with your cards")
        self.assertEqual(r.context["usual"]["after"].usual, D(6000))
        r = self.client.post(url, {"action": "usual", "on": "1", "amount": "6000"}, follow=True)
        self.assertContains(r, "৳6,000 a month is counted")
        self.assertEqual(self.plan().usual, D(6000))
        self.client.post(url, {"action": "usual", "on": "1", "amount": "abc"})
        self.assertEqual(self.plan().usual, D(6000))
        self.client.post(url, {"action": "usual", "on": "0"})
        self.assertEqual(self.plan().usual, ZERO)
        self.assertTrue(self.client.get(url).context["usual"]["quiet"])

    def test_the_ai_is_told(self):
        from .. import ai

        self.save(monthly="22000", usual={"amount": "9000"})
        text = ai.facts(ai.context(self.me, self.now))
        self.assertIn("Everyday shopping on the cards is counted in the plan: ৳9,000 a month", text)
        self.assertIn("(the everyday shopping included)", text)


class YearlyFeeTests(CycleBase):
    def test_a_fee_two_years_on_is_not_a_debt(self):
        """The 5 Dec bill is paid on the 25th; City Amex's ৳5,000 a year after that isn't what's owed today."""
        Card.objects.filter(pk=self.city.pk).update(annual_fee=D("5000"), annual_fee_month=9)
        self.ebl.delete()
        self.ucb.delete()
        self.set_today(date(2026, 12, 1))
        self.add("spend", self.city, amount="20000")
        self.set_today(self.today)
        p = self.plan()
        self.assertEqual((p.free_by, p.total, p.months[0].left_after), (date(2026, 12, 25), D(20000), ZERO))
        self.assertTrue(p.fees)
