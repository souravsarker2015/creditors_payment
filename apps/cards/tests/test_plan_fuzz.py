"""The pay plan, checked against many random setups: whatever the cards, limits, bill days, merchants' cuts and
monthly amounts, the plan must hold to its rules —

  * each bill's parts add up to the bill, to the paisa;
  * what goes on another card is exactly the bill's part plus the cut / fee (and a merchant's payback covers it);
  * no card is ever planned past its limit — not on the day the plan says, and not on any day of the window it
    gives ("Do it between 6 Dec and 23 Dec");
  * a card never pays its own bill, and only one whose bill comes after (so there's time to pay it back);
  * what lands on a card shows up on that card's bill, and nothing is lost or made up on the way;
  * your own money used by any month is never more than what you put in up to that month.
"""
import random
from datetime import date, timedelta
from decimal import Decimal as D

from django.test import SimpleTestCase

from .. import plan as pl
from .. import services as sv
from ..models import BillCovers, Card, Merchant

ZERO = D(0)


def _card(pk, rnd):
    stmt = rnd.choice([1, 3, 5, 10, 12, 15, 18, 20, 25, 28, 30, 31])
    due = rnd.choice([d for d in (2, 5, 8, 10, 12, 15, 18, 20, 22, 25, 27, 28) if d != stmt])
    return Card(pk=pk, name=f"C{pk}", limit=D(rnd.choice([100000, 150000, 200000, 300000, 500000])), statement_day=stmt, due_day=due,
                bill_covers=rnd.choice([BillCovers.DAY_BEFORE, BillCovers.BILL_DAY]),
                min_due_rate=D("5"), min_due_floor=D("500"), interest_rate=D(rnd.choice([0, 20, 25])), late_fee=D(rnd.choice([0, 500, 1000])),
                is_active=True, opening_date=date(2025, 1, 1))


def _setup(rnd, today):
    n = rnd.randint(2, 4)
    cards = {pk: _card(pk, rnd) for pk in range(1, n + 1)}
    rate = D(rnd.choice(["0", "1", "1.5", "1.75", "2"]))
    way = pl.Way("merchant", rate, None)
    bills, rooms, ways = [], {}, {}
    for pk, c in cards.items():
        used = ZERO
        s = sv.last_bill(c, today)
        if rnd.random() < 0.8:                                 # a bill waiting
            amt = D(rnd.randint(1000, int(c.limit * D("0.9")))) + D(rnd.choice(["0", "0.5", "0.37"]))
            bills.append(pl.PlanBill(c, s, sv.due_for(c, s), amt, min_due=sv._min_due(c, amt), late=sv.due_for(c, s) < today, current=True))
            used += amt
        nxt = sv.bill_after(c, s)
        if rnd.random() < 0.7:                                 # what's on the next bill so far
            amt = D(rnd.randint(0, int(max(c.limit - used, 0) * D("0.7"))))
            if amt > 0:
                bills.append(pl.PlanBill(c, nxt, sv.due_for(c, nxt), amt))
                used += amt
        rooms[pk] = c.limit - used
        ways[pk] = [way] + ([pl.Way("card", D("1.5"))] if rnd.random() < 0.3 else [])
    total = sum((b.amount for b in bills), ZERO)
    owed = []                                                  # money merchants still owe you (for a card's bill, or not)
    for i in range(rnd.choice([0, 0, 1, 2])):
        owed.append((Merchant(pk=i + 1, name=f"M{i + 1}", fee_rate=rate), D(rnd.randint(1000, 150000)), rnd.choice([None, *cards])))
    return pl.Setup(today, cards, bills, rooms, ways, owed, total, False, [], way)


class PlanRulesTests(SimpleTestCase):
    def check_day(self, b, setup, where):
        self.assertEqual(b.pay_on, max(setup.today, b.due - timedelta(days=pl.LEAD)), where)

    def check(self, setup, monthly, overrides=None):
        p = pl.simulate(setup, monthly, overrides)
        today = setup.today
        self._rolls = {}
        rooms = dict(setup.rooms)
        events = {pk: [] for pk in rooms}                    # (day, +/- amount, what) — the card's room over time
        seq = iter(range(10 ** 9))                           # the order the plan works things out in (same day: in this order)
        for pk, r in rooms.items():
            events[pk].append((date.min, r, "start", next(seq)))
        landed, seen = {}, {}
        for b in setup.bills:
            seen[(b.card.pk, b.date)] = seen.get((b.card.pk, b.date), ZERO) + b.amount
        used_by_month = {}
        for m_i, m in enumerate(p.months):
            for b in m.bills:
                where = f"{b.card.name} bill {b.date} due {b.due} ({b.amount})"
                self.assertEqual(sum((x.amount for x in b.parts), ZERO), b.amount, where)
                self.check_day(b, setup, where)
                for x in b.parts:
                    self.assertGreater(x.amount, 0, where)
                    if x.kind == "own":
                        used_by_month[m_i] = used_by_month.get(m_i, ZERO) + x.amount
                    if x.kind != "roll":
                        continue
                    pk = x.card.pk
                    self.assertNotEqual(pk, b.card.pk, where)
                    if x.route == "wallet":
                        self.assertEqual((x.charge, x.cut), (x.sent + x.fee_in, x.charge - x.amount), where)
                        self.assertGreaterEqual(x.sent, x.amount + x.fee_out, where)          # it covers the bill and the wallet's charge
                        self.assertLess(x.sent - x.amount - x.fee_out, 2, where)              # …and hardly more
                    else:
                        # (put together from two goes, under the healthy level and past it: a taka of rounding at most)
                        self.assertAlmostEqual(x.charge, pl.gross(x.amount, pl.Way(x.route, x.rate)), delta=2 if setup.healthy else 0, msg=where)
                    if x.route == "wallet":
                        pass
                    elif x.route == "merchant":
                        self.assertGreaterEqual(x.charge - sv.q(x.charge * x.rate / 100), x.amount, where)   # their payback covers it
                        self.assertEqual(x.cut, x.charge - x.amount, where)            # what's lost: the cut and the paisa kept
                    else:
                        self.assertEqual(x.charge, x.amount + x.cut, where)
                    s = sv.bill_for(x.card, x.on)
                    self.assertEqual(x.back_by, sv.due_for(x.card, s), where)
                    self.assertGreater(x.back_by, b.due, where)
                    self.assertGreaterEqual(rooms[pk], x.charge, f"{where}: {x.card.name} room {rooms[pk]} < {x.charge}")
                    rooms[pk] -= x.charge
                    self.assertLessEqual(x.start, x.on, where)
                    if x.after is not None:                            # waits for that card's own bill to be paid
                        self.assertEqual(x.after.card.pk, pk, where)
                        self.assertLessEqual(x.after.pay_on, x.start, where)
                        self.assertGreater(x.start, max(today, sv.covers(x.card, s)[0]) - timedelta(days=1), where)
                    self.assertGreaterEqual(x.start, max(today, sv.covers(x.card, s)[0]), where)
                    x._seq = next(seq)
                    events[pk].append((x.on, -x.charge, ("roll", id(x)), x._seq))
                    landed[(pk, s)] = landed.get((pk, s), ZERO) + x.charge
                    x._window = (pk, x.start, x.on)
                    self._rolls[id(x)] = x
                for x in b.parts:
                    if x.kind == "roll":
                        self.assertEqual(x.free_after, rooms[x.card.pk], where)
                if b.short and b.card.pk in rooms:
                    c = b.card
                    extra = sv.q(b.short * c.interest_rate / 1200) if c.interest_rate else ZERO
                    if c.late_fee and b.amount - b.short < b.min_due:
                        extra += c.late_fee
                    rooms[b.card.pk] -= extra
                    events[b.card.pk].append((b.pay_on, -extra, "interest", next(seq)))
                    nxt = sv.bill_after(c, b.date)
                    landed[(c.pk, nxt)] = landed.get((c.pk, nxt), ZERO) + b.short + extra
                if b.card.pk in rooms:
                    rooms[b.card.pk] += b.amount - b.short
                    events[b.card.pk].append((b.pay_on, b.amount - b.short, "paid", next(seq)))
        # the month in short adds up to the month's bills, and a step put together from several can be done in one go
        for m in p.months:
            gl = m.glance
            self.assertEqual(sum((g.amount for g in gl), ZERO), m.total, m.start)
            self.assertEqual(sum((g.charge for g in gl), ZERO), sum((x.charge for b in m.bills for x in b.parts), ZERO), m.start)
            self.assertEqual(sum((g.cut for g in gl), ZERO), m.cut, m.start)
            for g in gl:
                self.assertEqual(sum((a for _c, a in g.bills), ZERO), g.amount, m.start)
                if g.kind == "roll":
                    self.assertLessEqual(g.start, g.on, m.start)
        # what merchants owe you: never used past what each owes
        for mer, owed, _pk in setup.merchants:
            took = sum((x.amount for b in p.bills for x in b.parts if x.kind == "merchant" and x.merchant.pk == mer.pk), ZERO)
            self.assertLessEqual(took, owed, mer.name)
        # own money: never more by any month than was put in up to it
        cum_budget, cum_used = p.months[0].kept_before if p.months else ZERO, ZERO
        for i, m in enumerate(p.months):
            cum_budget += m.budget
            cum_used += used_by_month.get(i, ZERO)
            self.assertLessEqual(cum_used, cum_budget, f"month {m.start}")
        # nothing lost or made up: every bill the plan pays is what was there plus what landed on it
        for m in p.months:
            for b in m.bills:
                key = (b.card.pk, b.date)
                self.assertEqual(b.amount, seen.get(key, ZERO) + landed.get(key, ZERO), f"{b.card.name} {b.date}")
        # never over the limit on any day of the window the plan gives for a step through another card
        for m in p.months:
            for b in m.bills:
                for x in b.parts:
                    if x.kind != "roll":
                        continue
                    pk, start, on = x._window
                    # the room on each day of [start, on], with this step's charge already made from `start`
                    others = sorted(((d, n, a) for d, a, what, n in events[pk] if what != ("roll", id(x))))
                    day = start
                    while day <= on:
                        # this step done on `day` (after what the plan has before it that day): the card's room after
                        # each event from then until the plan's own day must stay within the limit
                        bal = ZERO
                        placed = False
                        for d, n, a in others:
                            if not placed and (d > day or (d == day and n > x._seq)):
                                bal -= x.charge
                                placed = True
                                self.assertGreaterEqual(bal, 0, f"{x.card.name}: paying the merchant on {day} (window {start}–{on}) "
                                                                f"for the {b.card.name} bill due {b.due} goes {-bal} over the limit")
                            if d > on or (d == on and n > x._seq):
                                break
                            bal += a
                            if placed:
                                self.assertGreaterEqual(bal, 0, f"{x.card.name}: paying the merchant on {day} (window {start}–{on}) "
                                                                f"for the {b.card.name} bill due {b.due}: {-bal} over the limit on {d}")
                        if not placed:
                            self.assertGreaterEqual(bal - x.charge, 0, f"{x.card.name}: paying the merchant on {day} goes over")
                        day += timedelta(days=1)
        # the worst case: every step through a card done on the first day its window allows, all at once
        for pk, evs in events.items():
            steps = [(m_x._window[1], -a) for d, a, what, n in evs if isinstance(what, tuple)
                     for m_x in [self._rolls[what[1]]]]
            # (the bank's interest and late fee on a bill that can't be paid aren't steps: left out here)
            pays = [(d, a) for d, a, what, n in evs if what == "paid"]
            start_room = next(a for d, a, what, n in evs if d == date.min)
            days = sorted({d for d, _a in steps} | {d for d, _a in pays})
            for day in days:
                room = start_room + sum((a for d, a in pays if d <= day), ZERO) - sum((c for d, c in steps if d <= day), ZERO)
                self.assertGreaterEqual(room, 0, f"card {pk}: every step done as early as allowed — {-room} over the limit on {day}")
        return p

    def test_many_random_setups(self):
        for seed in range(1000):
            rnd = random.Random(seed)
            today = date(2026, rnd.randint(1, 12), rnd.randint(1, 28))
            setup = _setup(rnd, today)
            monthly = D(rnd.choice([0, 5000, 20000, 30000, 50000, 100000]))
            overrides = {}
            if rnd.random() < 0.5:
                k = pl.month_key(pl._add_months(today, rnd.randint(0, 3)))
                overrides[k] = D(rnd.choice([0, 10000, 45000]))
            more = random.Random(seed + 5000)                       # some of it kept from before, some paid already this month
            if more.random() < 0.5:
                setup.pot, setup.paid_now = D(more.choice([0, 7000, 60000])), D(more.choice([0, 12000, 40000]))
            with self.subTest(seed=seed, today=today, monthly=monthly, pot=setup.pot, paid=setup.paid_now):
                p = self.check(setup, monthly, overrides)
                # own money: never more than there was — kept + every month's so far − what's paid; and none of it lost
                there = p.months[0].kept_before
                self.assertEqual(there + p.months[0].budget, max(setup.pot + pl.budget_for(p.months[0].key, monthly, overrides)[0] - setup.paid_now, 0))
                for m in p.months:
                    there += m.budget - m.own
                    self.assertGreaterEqual(there, 0, m.start)
                    self.assertEqual(m.kept, there, m.start)


class KeptBackTests(SimpleTestCase):
    """Your own money goes to the bill due first — unless a later bill then can't be paid while the first had room elsewhere."""

    def setup(self, own_first=True):
        """A ৳60,000 due 10 Jan, B ৳60,000 due 20 Jan. C has ৳70,000 free, A and B are full (B's room can't pay B; A's frees 55,000 less…)."""
        cards = {k: Card(pk=k, name=n, limit=D(60000), statement_day=25, due_day=d, opening_date=date(2025, 1, 1)) for k, n, d in ((1, "A", 10), (2, "B", 12))}
        cards[3] = Card(pk=3, name="C", limit=D(200000), statement_day=3, due_day=23, opening_date=date(2025, 1, 1))
        bills = [pl.PlanBill(cards[1], date(2026, 12, 25), date(2027, 1, 10), D(60000), min_due=D(3000), current=True),
                 pl.PlanBill(cards[2], date(2026, 12, 25), date(2027, 1, 12), D(60000), min_due=D(3000), current=True)]
        m = Merchant(pk=9, name="M")
        way = pl.Way("merchant", D(0), m)
        # C may pay A's bill, not B's: there it's this bill or nothing
        return pl.Setup(date(2027, 1, 2), cards, bills, {1: ZERO, 2: ZERO, 3: D(60000)}, {1: [], 2: [], 3: [way]}, [], D(120000), False, [], way)

    def test_kept_back_for_the_one_with_no_other_way(self):
        from unittest import mock

        real = pl._candidates

        def only_a(setup, rooms, bill, *a, **k):
            return real(setup, rooms, bill, *a, **k) if bill.card.pk == 1 else []

        with mock.patch.object(pl, "_candidates", only_a):
            s = self.setup()
            once = pl._run(s, D(60000), {}, pl.HORIZON)
            a, b = [x for x in once.bills if x.due.month == 1 and x.card.pk in (1, 2)]
            self.assertEqual((a.own, a.rolled, b.own, b.short), (D(60000), ZERO, ZERO, D(60000)))
            p = pl.simulate(s, D(60000))
            a, b = [x for x in p.bills if x.due.month == 1 and x.card.pk in (1, 2)]
            self.assertEqual((a.own, a.rolled, a.short, b.own, b.short), (ZERO, D(60000), ZERO, D(60000), ZERO))
            # ৳40,000 a month: B gets it, A goes through C — ৳20,000 of B is still short, not ৳60,000 less
            p = pl.simulate(s, D(40000))
            a, b = [x for x in p.bills if x.due.month == 1 and x.card.pk in (1, 2)]
            self.assertEqual((a.short, b.own, b.short), (ZERO, D(40000), D(20000)))

    def left(self, p, s):
        """What's still owed when the plan ends: what was owed, and the cuts, less all that was paid with real money."""
        return s.total + p.cost - sum((b.own + b.from_merchants for b in p.bills), ZERO)

    def test_never_more_unpaid_and_nothing_changes_when_all_is_paid(self):
        better = cheaper = 0
        for seed in range(150):
            rnd = random.Random(seed)
            s = _setup(rnd, date(2026, rnd.randint(1, 12), rnd.randint(1, 28)))
            m = D(rnd.choice([0, 10000, 30000, 60000]))
            with self.subTest(seed=seed):
                once, p = pl._run(s, m, {}, pl.HORIZON), pl.simulate(s, m)
                self.assertLessEqual(p.short, once.short)
                if once.short < 1:
                    kept = pl._settled(s, m, {}, pl.HORIZON)
                    self.assertEqual((kept.cost, kept.free_by, len(kept.bills)), (once.cost, once.free_by, len(once.bills)))
                    # the plan itself may be another one (simulate: two orders) — only when it's the better one
                    self.assertLessEqual(p.weighed, once.weighed)
                    self.assertLessEqual(self.left(p, s), self.left(once, s) + 1)
                    if once.free_by:
                        self.assertIsNotNone(p.free_by)
                    if p.cost != once.cost:
                        self.assertTrue(p.by_day)
                        cheaper += 1
                better += p.short < once.short
        self.assertGreater(better, 3)
        self.assertGreater(cheaper, 2)
