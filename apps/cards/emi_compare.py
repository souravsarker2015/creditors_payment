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
from urllib.parse import urlencode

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
    """The same setup as if `emi` (not saved) took its amount off `bill` today. (Pure: `setup` itself isn't changed.)
    `bill` None: something bought on EMI today, on no bill yet — its price takes room on the limit from now."""
    card, today = emi.card, setup.today
    rows = sv.schedule(emi, card)
    interest = sum((r.interest for r in rows), ZERO)
    more = {}                                          # bill day → what comes on it
    if emi.fee:
        more[sv.bill_for(card, today)] = emi.fee
    for r in rows:
        more[r.date] = more.get(r.date, ZERO) + r.total
    # the fee and the interest take room on the limit too
    return _changed(setup, card, more, emi.fee + interest + (ZERO if bill else emi.amount), bill, emi.amount if bill else ZERO,
                    [*setup.emis.get(card.pk, ()), *((sv.cutoff(card, r.date), r.total) for r in rows)])


def _changed(setup, card, more, room, bill, less, emis):
    """`setup` with `more` ({bill day: amount, below 0 to take off}) on the card's bills to come, `less` off `bill`,
    `room` taken on its limit, and `emis` as the card's installments still to come."""
    more, beyond, end = dict(more), setup.beyond, pl._add_months(setup.today, pl.HORIZON)
    bills = []
    for b in setup.bills:
        b = copy.copy(b)
        b.parts = []
        if bill is not None and (b.card.pk, b.date, b.current) == (card.pk, bill.date, bill.current):
            b.amount -= less
            if b.min_due is not None:
                b.min_due = min(b.min_due, max(b.amount, ZERO))
        if b.card.pk == card.pk and not b.current:
            b.amount += more.pop(b.date, ZERO)
        if b.amount > 0:
            bills.append(b)
    for s, amount in sorted(more.items()):
        if amount <= 0:
            continue
        if sv.due_for(card, s) > end:
            beyond = True
        else:
            bills.append(pl.PlanBill(card, s, sv.due_for(card, s), amount))
    rooms, left = dict(setup.rooms), {**setup.emis, card.pk: emis}
    if card.pk in rooms:
        rooms[card.pk] -= room
    last = max((sv.due_for(setup.cards[pk], sv.bill_for(setup.cards[pk], d)) for pk, xs in left.items() for d, _a in xs), default=None)
    return dataclasses.replace(setup, bills=bills, rooms=rooms, emis={pk: xs for pk, xs in left.items() if xs}, beyond=beyond,
                               total=sum((b.amount for b in bills), ZERO), emi_due=last)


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
    rows = sv.schedule(emi)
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


# ── The bank's terms ─────────────────────────────────────────────────────────

@dataclass
class Terms:
    """What a bank asks for an EMI: its yearly rate, and a one-time fee (a % of the amount, with a least)."""
    rate: Decimal
    flat: bool = False
    fee: Decimal = ZERO
    least: Decimal = ZERO
    bank: object = None                   # the CardBank they're kept with (None: the usual ones an admin set)

    def on(self, amount):
        return fee_of(amount, self.fee, self.least)


def terms_of(card):
    """The terms kept with the card's bank, or None."""
    b = card.bank
    return Terms(b.emi_rate, b.emi_flat, b.emi_fee, b.emi_fee_least, b) if b is not None and b.emi_rate is not None else None


# ── A word before the pay-by date ────────────────────────────────────────────

TIP_MONTHS = (12, 6)                      # the lengths looked at for the word: the page itself shows them all


@dataclass
class Tip:
    """One bill EMI would clearly be cheaper for."""
    bill: pl.PlanBill
    amount: Decimal
    option: Option
    terms: Terms

    @property
    def saves(self):
        return self.option.saves

    @property
    def known(self):
        return self.terms.bank is not None

    @property
    def key(self):                        # as emi_compare_view reads it
        return f"{self.bill.card.pk}-{self.bill.date:%Y%m%d}"


def tip(plan, today, days=None):
    """The bill due within `days` (the admin's "EMI: say so…", 0 turns it off) that EMI would save the most on, by its bank's kept
    terms — else by the admin's usual ones, on the dear side on purpose. None when nothing saves the admin's least."""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    days = s.emi_tell_days if days is None else days
    if not days or plan is None or plan.setup is None or not plan.monthly or plan.cost < max(s.emi_tell_least, 1):
        return None
    saved, least, best = (plan.monthly, plan.overrides), max(Decimal(s.emi_tell_least), Decimal(1)), None
    for bill, need in choices(plan.setup, plan):
        if need < 1 or not 0 <= (bill.due - today).days <= days:
            continue
        amount = need.quantize(Decimal(1), rounding="ROUND_CEILING") if need < bill.amount - 1 else bill.amount
        t = terms_of(bill.card) or Terms(s.emi_usual_rate, False, s.emi_usual_fee)
        fee = t.on(amount)
        for n in TIP_MONTHS:
            interest = sum((r.interest for r in sv.schedule(plan_of(bill.card, amount, n, t.rate, t.flat, fee, today))), ZERO)
            if interest + fee + least > plan.cost:          # the bank alone takes more than all the plan's cuts
                continue
            o = option(plan.setup, saved, plan, bill, amount, n, t.rate, t.flat, fee)
            if not o.short and o.saves >= least and (best is None or o.saves > best.saves):
                best = Tip(bill, amount, o, t)
    return best


# ── Buying something on EMI ──────────────────────────────────────────────────

@dataclass
class Buy(pl.WhatIf):
    """plan.WhatIf for something bought on the shop's EMI, with buying it at once (`once`) beside it."""
    months: int = 0
    each: Decimal = ZERO
    interest: Decimal = ZERO
    fee: Decimal = ZERO
    rate: Decimal = ZERO
    flat: bool = False
    once: pl.WhatIf = None

    @property
    def fits(self):                       # the whole price takes room on the limit from the first day, and the fee with it
        return self.free is None or self.amount + self.fee <= self.free

    @property
    def free_after(self):
        return None if self.free is None else self.free - self.amount - self.fee

    @property
    def bank(self):
        return self.interest + self.fee

    @property
    def cuts(self):
        return self.after.cost - self.before.cost

    @property
    def extra_cost(self):
        return self.cuts + self.bank

    @property
    def saves(self):                      # against buying it at once: below 0, EMI costs that much more
        return self.once.extra_cost - self.extra_cost

    @property
    def extra(self):
        return -self.saves

    @property
    def emi_query(self):                  # the EMI's own form, filled in (views.emi_form_view)
        return urlencode({"amount": f"{self.amount:f}", "months": self.months, "rate": f"{self.rate:f}", "fee": f"{self.fee:f}", "flat": "1" if self.flat else "", "new": "1"})


def buy(setup, saved, card, amount, free, months, rate, flat, fee):
    """Buying `amount` on `card` today in `months` installments. The same as recording the purchase and its EMI."""
    once = pl.what_if(setup, *saved, card, amount, free)
    emi = plan_of(card, amount, months, rate, flat, fee, setup.today)
    rows = sv.schedule(emi)
    after = pl.simulate(with_emi(setup, None, emi), *saved) if card.pk in setup.cards else once.before
    return Buy(card, Decimal(amount), free, once.before, after, rows[0].date, sv.due_for(card, rows[0].date), months=months, each=rows[0].total,
               interest=sum((r.interest for r in rows), ZERO), fee=fee, rate=rate, flat=flat, once=once)


# ── Paying an EMI off early ──────────────────────────────────────────────────

@dataclass
class PayOff:
    """An EMI paid off today, against letting it run."""
    rest: Decimal                         # of the amount, still to come: goes on the next bill at once
    interest: Decimal                     # …and the interest that then never comes
    fee: Decimal
    bill: date
    due: date
    before: pl.Plan
    after: pl.Plan

    @property
    def cuts(self):                       # what bringing it forward adds in merchants' cuts
        return self.after.cost - self.before.cost

    @property
    def saves(self):
        return self.interest - self.fee - self.cuts

    @property
    def extra(self):
        return -self.saves

    @property
    def short(self):
        return self.after.short > self.before.short

    @property
    def worth(self):
        return self.saves >= 1 and not self.short


def pay_off(setup, saved, state, fee):
    """`state`: services.EmiState of an EMI still running. None when nothing of it is left to bring forward."""
    emi, card, today = state.plan, state.plan.card, setup.today
    coming = [r for r in state.rows if sv.cutoff(card, r.date) > today]
    rest = sum((r.principal for r in coming), ZERO)
    if state.done or not coming or rest <= 0:
        return None
    interest = sum((r.interest for r in coming), ZERO)
    more, end = {}, pl._add_months(today, pl.HORIZON)
    for r in coming:
        if sv.due_for(card, r.date) <= end:            # one past the plan's end isn't on its bills
            more[r.date] = more.get(r.date, ZERO) - r.total
    s = sv.bill_for(card, today)
    more[s] = more.get(s, ZERO) + rest + fee
    left = list(setup.emis.get(card.pk, ()))
    for r in coming:
        x = (sv.cutoff(card, r.date), r.total)
        if x in left:
            left.remove(x)
    before = pl.simulate(setup, *saved)
    after = pl.simulate(_changed(setup, card, more, fee - interest, None, ZERO, left), *saved)
    return PayOff(rest, interest, fee, s, sv.due_for(card, s), before, after)
