"""A bill into EMI, or on through merchants: which costs less?

The pay plan is worked out twice from the same bills, rooms and own money: as it is, and with a part of one bill
turned into installments. What EMI costs is the bank's own interest and fee; what it saves is the merchants' cuts
(and the wallets' and cards' fees) the plan no longer needs. Nothing is saved: it only compares.

`with_emi` makes the same bills the app makes once the EMI is really recorded (test_emi_compare.py checks that).
"""
import copy
import dataclasses
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from . import plan as pl
from . import services as sv
from .models import EmiPlan

ZERO = Decimal(0)
MONTHS = (3, 6, 9, 12, 18, 24)
RATE_MOST = Decimal(60)          # the highest yearly % looked at for "worth it up to"


def plan_of(card, amount, months, rate, flat, fee, start):
    return EmiPlan(card=card, title="", amount=amount, months=months, rate=rate, flat=flat, fee=fee, start=start)


def fee_of(amount, pct, least):
    """The bank's one-time fee: a % of the amount, or its least."""
    return sv.q(max(amount * Decimal(pct or 0) / 100, Decimal(least or 0)))


def with_emi(setup, bill, emi):
    """The same setup as if `emi` (not saved) took its amount off `bill` today. (Pure: `setup` itself isn't changed.)"""
    card, today = bill.card, setup.today
    rows = sv.schedule(emi, card)
    interest = sum((r.interest for r in rows), ZERO)
    more = {}                                          # bill day → what comes on it
    if emi.fee:
        more[sv.bill_for(card, today)] = emi.fee
    for r in rows:
        more[r.date] = more.get(r.date, ZERO) + r.total
    end, beyond = pl._add_months(today, pl.HORIZON), setup.beyond
    bills = []
    for b in setup.bills:
        b = copy.copy(b)
        b.parts = []
        if (b.card.pk, b.date, b.current) == (card.pk, bill.date, bill.current):
            b.amount -= emi.amount
            if b.min_due is not None:
                b.min_due = min(b.min_due, max(b.amount, ZERO))
        if b.card.pk == card.pk and not b.current:
            b.amount += more.pop(b.date, ZERO)
        if b.amount > 0:
            bills.append(b)
    for s, amount in sorted(more.items()):
        if sv.due_for(card, s) > end:
            beyond = True
        else:
            bills.append(pl.PlanBill(card, s, sv.due_for(card, s), amount))
    rooms, emis = dict(setup.rooms), dict(setup.emis)
    if card.pk in rooms:
        rooms[card.pk] -= emi.fee + interest           # they take room on the limit too
    emis[card.pk] = [*emis.get(card.pk, ()), *((sv.cutoff(card, r.date), r.total) for r in rows)]
    last = sv.due_for(card, rows[-1].date)
    return dataclasses.replace(setup, bills=bills, rooms=rooms, emis=emis, beyond=beyond, total=sum((b.amount for b in bills), ZERO),
                               emi_due=max(setup.emi_due or date.min, last))


def choices(setup, plan):
    """The bills that could be turned into EMI — not late, due within about two months — the one that needs merchants
    the most first: [(bill, what of it the plan can't pay with your own money)]. What only the plan itself would put on
    a bill isn't there yet, so it isn't counted."""
    needs = {(b.card.pk, b.date): b.rolled + b.short for b in plan.bills}
    out = [(b, min(needs.get((b.card.pk, b.date), ZERO), b.amount)) for b in setup.bills
           if not b.late and b.amount > 0 and (b.due - setup.today).days <= 62]
    return sorted(out, key=lambda x: (-x[1], x[0].due))


@dataclass
class Option:
    """One length of EMI against going on as now."""
    months: int
    each: Decimal
    interest: Decimal
    fee: Decimal
    after: pl.Plan
    before: pl.Plan

    @property
    def bank(self):                       # what the bank takes
        return self.interest + self.fee

    @property
    def cost(self):                       # the bank's, and the cuts the plan still needs
        return self.bank + self.after.cost

    @property
    def saves(self):                      # below 0: EMI costs that much more
        return self.before.cost - self.cost

    @property
    def extra(self):
        return -self.saves

    @property
    def short(self):                      # a bill couldn't be paid in full, that could be as it is now
        return self.after.short > self.before.short


@dataclass
class Compare:
    bill: pl.PlanBill
    amount: Decimal
    months: int
    rate: Decimal                         # None: not known yet
    flat: bool
    fee: Decimal
    before: pl.Plan
    options: list                         # one for each length ([] while the rate isn't known)
    upto: Decimal = None                  # over `months`, EMI is cheaper up to this % a year (None: at no rate)
    upto_flat: Decimal = None             # …when the bank's rate is a flat one

    @property
    def pick(self):                       # the length asked for
        return next((o for o in self.options if o.months == self.months), None)

    @property
    def best(self):
        good = [o for o in self.options if not o.short]
        return max(good, key=lambda o: (o.saves, -o.months), default=None)

    @property
    def worth(self):
        return self.best is not None and self.best.saves >= 1

    @property
    def rescues(self):
        """As it is a bill can't be paid in full, and with this EMI they all can."""
        return self.before.short > 0 and any(o.after.short == 0 for o in self.options)

    @property
    def real_rate(self):
        """A flat rate as the yearly rate on what's still owed, to set beside a card's own interest."""
        return sv.real_rate(self.amount, self.months, self.rate) if self.flat and self.rate else None


def option(setup, saved, before, bill, amount, months, rate, flat, fee):
    emi = plan_of(bill.card, amount, months, rate, flat, fee, setup.today)
    rows = sv.schedule(emi, bill.card)
    after = pl.simulate(with_emi(setup, bill, emi), *saved)
    return Option(months, rows[0].total, sum((r.interest for r in rows), ZERO), fee, after, before)


def upto(setup, saved, before, bill, amount, months, fee):
    """(the highest yearly %, the highest flat %) — each to the half — at which this EMI still costs less than going on
    as now. None: not even at 0%."""
    def try_at(half, flat):
        return option(setup, saved, before, bill, amount, months, Decimal(half) / 2, flat, fee)

    def worth(o):
        return o.saves >= 1 and not o.short

    free = try_at(0, False)
    if not worth(free):
        return None, None
    most = int(RATE_MOST * 2)
    return tuple(Decimal(_highest(lambda h, flat=flat: worth(try_at(h, flat)), _guess(bill.card, amount, months, flat, free.saves, setup.today, most), most)) / 2
                 for flat in (False, True))


def _guess(card, amount, months, flat, saves, today, most):
    """The rate (in halves) whose interest eats up what a 0% EMI would save: about where it stops being worth it."""
    lo, hi = 0, most
    while hi - lo > 1:
        mid = (lo + hi) // 2
        interest = sum((r.interest for r in sv.schedule(plan_of(card, amount, months, Decimal(mid) / 2, flat, ZERO, today), card)), ZERO)
        lo, hi = (mid, hi) if interest < saves else (lo, mid)
    return lo


def _highest(worth, guess, most):
    """The highest whole number up to `most` that's worth it (0 is), looked for from a guess that's close: each look is a
    whole plan worked out, so as few as can be."""
    lo, hi, step = 0, most + 1, 1
    at = min(max(guess, 1), most)
    while hi - lo > 1:
        if worth(at):
            lo = at
            at = min(at + step, hi - 1) if hi > most else (lo + hi) // 2
        else:
            hi = at
            at = max(at - step, lo + 1) if lo == 0 else (lo + hi) // 2
        step *= 2
    return lo


def compare(setup, saved, before, bill, amount, rate, flat, fee, months):
    """`saved`: (monthly, overrides). `before`: the plan as it is, already worked out. `rate` None: only up to which rate."""
    options = [] if rate is None else [option(setup, saved, before, bill, amount, n, rate, flat, fee) for n in MONTHS]
    return Compare(bill, amount, months, rate, flat, fee, before, options, *upto(setup, saved, before, bill, amount, months, fee))
