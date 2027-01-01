"""Everything about a card worked out from what was recorded: what you owe,
each bill (statement) with its due date, minimum and whether it was paid in
full, the EMIs, every fee, and the cheapest way to pay.

How a bill is made (the usual way banks in Bangladesh do it):

    Everything from the day after the last bill day up to this bill day lands
    on this bill. Some banks make the bill on the morning of the bill day and
    count only up to the day before (Card.bill_covers): then something bought
    on the bill day goes on next month's bill. cutoff() is that last day; every
    "which bill is it on?" goes through it. You pay by the pay-by day: in the same month when it comes
    after the bill day (bill on the 5th, pay by the 25th), otherwise in the
    next month (bill on the 20th, pay by the 10th).

    The bill = what was left from the bill before + everything new − payments,
    refunds and anything turned into EMI. Paid in full by the due date: no
    interest. Less than that: interest, and below the minimum a late fee too —
    the app warns, and you record what the bank actually charged.

    An EMI takes its amount off the bill it was made on — or, for something
    bought since that bill (EmiPlan.new_buy), off the next one, where the
    purchase itself is: the bill already made stays as it is. Then one installment
    (its share of the amount + that month's interest) lands on each bill after.
    What you owe on the card in total doesn't change by turning it into EMI,
    only when you have to pay it.

The dollar part (a dual-currency card, Card.usd_rate / usd_limit):

    Something bought in dollars is saved in taka too, at the card's rate that
    day (CardEntry.amount = usd × usd_rate): $30 at ৳120 takes ৳3,600 off the
    card's limit and goes on the bill as ৳3,600. The dollars are also counted
    on their own (usd_state) against the dollar limit. Paying (or a refund of)
    dollars at another rate than they were spent at leaves a difference — it
    is added as its own line ("fx", usd_walk), so once the dollars are paid,
    nothing is left over in taka either.

    Some cards have no fixed dollar limit (Card.usd_convert): you convert part
    of the taka limit to dollars yourself, and back (UsdMove). Then the dollar
    part holds just what you converted, the taka part is the limit less the
    taka it took, and nothing is bought in dollars beyond it. $50 at ৳120 to
    dollars: ৳6,000 off the taka part, $50 on the dollar part. What is spent in
    dollars comes out of those ৳6,000, so the taka part doesn't move; only the
    unused part of it is "held" (CardState.held) — set aside, not free.
"""
import calendar
import copy
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from functools import lru_cache

from django.db import models
from django.db.models import F, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.formats import date_format
from django.utils.translation import get_language, gettext as _, ngettext

from apps.core import serials
from apps.core.once import once, rows_of, share_out
from apps.core.templatetags.ui import dollars, money

from .models import (DEFAULT_NETWORKS, AddonCard, AddonSettle, BillCheck, BillCovers, Card, CardBank, CardEntry, CardRepeat, CardNetwork, ChargeType, EmiPlan, EntryKind, Merchant, MerchantReturn,
                     MfsFees, PayRoute, PointsMove, UsdMove, UsdQuota, WaiveWindow)

ZERO = Decimal(0)
CENT = Decimal("0.01")
SOON_DAYS = 7
USE_DEFAULT = 30           # healthy use of a limit, when the admin hasn't set one (ServerSettings.card_use_target)
USE_GREAT = 10             # owing under this much of the limit on the bill day: excellent
USE_HIGH = 70              # over this (or the card's own level, if higher): very high


def q(x):
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


# ── Bill days ────────────────────────────────────────────────────────────────

@lru_cache(maxsize=8192)
def _day(y, m, d):
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def _step(y, m, n=1):
    i = y * 12 + (m - 1) + n
    return i // 12, i % 12 + 1


def bill_on(card, y, m):
    """The bill day in a month (the 31st is the last day in a short month)."""
    return _day(y, m, card.statement_day)


def cutoff(card, s):
    """The last day that lands on the bill made on day s: s itself, or the day before for a bank whose bill counts
    only up to the day before its bill day."""
    return s - timedelta(days=1) if card.bill_covers == BillCovers.DAY_BEFORE else s


def bill_for(card, d):
    """The bill that something done on day d lands on."""
    s = bill_on(card, d.year, d.month)
    return s if d <= cutoff(card, s) else bill_on(card, *_step(d.year, d.month))


def bill_after(card, s):
    return bill_on(card, *_step(s.year, s.month))


def bill_before(card, s):
    return bill_on(card, *_step(s.year, s.month, -1))


def covers(card, s):
    """(first day, last day) of what lands on the bill made on day s."""
    return cutoff(card, bill_before(card, s)) + timedelta(days=1), cutoff(card, s)


def last_bill(card, d):
    """The last bill made on or before day d."""
    s = bill_on(card, d.year, d.month)
    return s if s <= d else bill_on(card, *_step(d.year, d.month, -1))


def due_for(card, s):
    """The pay-by date of the bill made on day s."""
    if card.due_day > card.statement_day:
        return _day(s.year, s.month, card.due_day)
    return _day(*_step(s.year, s.month), card.due_day)


# ── EMI ──────────────────────────────────────────────────────────────────────

@dataclass
class Installment:
    n: int
    date: date
    principal: Decimal
    interest: Decimal

    @property
    def total(self):
        return self.principal + self.interest


def emi_amount(amount, months, rate):
    """Each month's installment: equal payments, interest on what's left (the bank's usual way)."""
    amount, rate = Decimal(amount), Decimal(rate or 0)
    if months <= 0:
        return amount
    i = rate / Decimal(1200)
    if not i:
        return q(amount / months)
    return q(amount * i / (1 - (1 + i) ** -months))


def flat_interest(amount, months, rate):
    """A "flat" rate: interest on the whole amount every month until the end, whatever's paid back already."""
    return q(Decimal(amount) * Decimal(rate or 0) * months / Decimal(1200))


def real_rate(amount, months, flat):
    """A flat yearly % as the yearly % on what's still owed that makes the same installments: 12% flat is about 21%."""
    each = (Decimal(amount) + flat_interest(amount, months, flat)) / months
    lo, hi = ZERO, Decimal(200)
    for _i in range(24):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if emi_amount(amount, months, mid) < each else (lo, mid)
    return hi.quantize(Decimal("0.1"))


def emi_each(plan):
    """A plan's monthly installment, by the way its bank counts the interest."""
    if plan.flat:
        return q((plan.amount + flat_interest(plan.amount, plan.months, plan.rate)) / plan.months)
    return emi_amount(plan.amount, plan.months, plan.rate)


def schedule(plan, card=None):
    card = card or plan.card
    each = emi_each(plan)
    i = Decimal(plan.rate or 0) / Decimal(1200)
    flat = flat_interest(plan.amount, plan.months, plan.rate) if plan.flat else None
    left, rows = Decimal(plan.amount), []
    s = bill_for(card, plan.start)
    if plan.start == cutoff(card, s):         # turned into EMI on a bill's last day: the first installment is on the next bill
        s = bill_after(card, s)
    for n in range(1, plan.months + 1):
        if flat is None:
            interest = q(left * i)
        else:                                 # the same interest every month; the last one takes the paisa left over
            interest = flat - q(flat / plan.months) * (n - 1) if n == plan.months else q(flat / plan.months)
        principal = left if n == plan.months else min(left, each - interest)
        rows.append(Installment(n, s, principal, interest))
        left -= principal
        s = bill_after(card, s)
    return rows


@dataclass
class EmiState:
    plan: EmiPlan
    rows: list
    each: Decimal
    billed: list
    left: Decimal              # of the amount, not yet on a bill
    next: Installment = None
    closed: bool = False

    @property
    def done(self):
        return self.closed or self.left <= 0

    @property
    def count(self):
        return len(self.billed)

    @property
    def pct(self):
        return int(self.count * 100 / self.plan.months) if self.plan.months else 100

    @property
    def interest_total(self):
        return sum((r.interest for r in self.rows), ZERO)

    @property
    def months_left(self):
        return 0 if self.done else self.plan.months - self.count


def emi_state(plan, today, card=None):
    rows = schedule(plan, card)
    end = min(today, plan.closed_on) if plan.closed_on else today
    billed = [r for r in rows if cutoff(card or plan.card, r.date) <= end]     # r.date: the bill it is on
    closed = bool(plan.closed_on and plan.closed_on <= today)
    left = ZERO if closed else plan.amount - sum((r.principal for r in billed), ZERO)
    nxt = None if closed else next((r for r in rows if cutoff(card or plan.card, r.date) > end), None)
    return EmiState(plan, rows, emi_each(plan), billed, left, nxt, closed)


# ── What happened on a card, in order ────────────────────────────────────────

@dataclass
class Event:
    date: date
    owed: Decimal              # change in what you owe on the card
    billable: Decimal          # change in what goes on the bills
    kind: str
    title: str
    detail: str = ""
    entry: CardEntry = None
    plan: EmiPlan = None
    order: int = 0
    balance: Decimal = ZERO    # what you owe after it (filled in by ledger())
    usd: Decimal = ZERO        # change in the dollars owed on the card's dollar part
    ref: CardEntry = None      # a dollar rate difference: the payment (or refund) it comes from
    booked: Decimal = ZERO     # change in the taka the dollars owed stand for (at the rates they were spent at)
    fresh: bool = False        # an EMI of something bought since the last bill: takes nothing off that bill

    @property
    def lowers(self):
        """Brings a bill already made down: a payment, a refund, or a part of that bill turned into EMI."""
        return self.billable < 0 and not self.fresh


ENTRY_WITH = ("wallet", "merchant", "from_card", "holder", "category")


def _entries(card):
    return rows_of(card, "entries", lambda: card.entries.select_related(*ENTRY_WITH))


def _paid_for(card):
    """Other cards' bills paid with this card: each one adds to what this card owes (with its fee)."""
    return rows_of(card, "paid_for", lambda: card.paid_for.select_related("card"))


def usd_text(e):
    """“$30 at ৳120” — a record in dollars, the rate it was counted at."""
    return _("%(usd)s at %(rate)s") % {"usd": dollars(e.usd), "rate": money(e.usd_rate)}


def _usd_order(x):
    return x.date, 2 if x.usd_debt < 0 else 1, x.pk or 0          # as events() orders them: spending before paying


def usd_walk(card, entries, upto=None):
    """The card's dollar part, record by record: (dollars owed, what they took off the limit in taka, {entry pk:
    (rate difference in taka, the rate the dollars were spent at)}). Dollars paid back come off at the rate they
    were spent at (on average); paid at a higher rate, the extra is a cost — at a lower one, a gain."""
    owed, booked, fx = card.usd_opening or ZERO, card.usd_opening_taka, {}
    for x in sorted((x for x in entries if x.in_usd and (upto is None or x.date <= upto)), key=_usd_order):
        if x.usd_debt > 0:
            owed, booked = owed + x.usd, booked + x.amount
            continue
        cleared = min(x.usd, max(owed, ZERO))
        was = booked / owed if cleared > 0 else x.usd_rate
        off = q(booked * cleared / owed) if cleared > 0 else ZERO
        off += q((x.usd - cleared) * x.usd_rate)                 # more than was owed: a credit, at today's rate
        if x.amount != off:
            fx[x.pk] = (x.amount - off, q(was))
        owed, booked = owed - x.usd, booked - off
    return owed, booked, fx


def events(card, entries=None, plans=None, others=None):
    entries = _entries(card) if entries is None else entries
    plans = rows_of(card, "emis", card.emis.all) if plans is None else plans
    others = _paid_for(card) if others is None else others
    out = []
    opening = card.opening_balance + card.usd_opening_taka
    if opening:
        detail = _("incl. %(usd)s at %(rate)s") % {"usd": dollars(card.usd_opening), "rate": money(card.usd_rate)} if card.usd_opening_taka else ""
        out.append(Event(card.opening_date, opening, opening, "open", _("Already owed when you started"), detail, order=0, usd=card.usd_opening or ZERO,
                         booked=card.usd_opening_taka))
    for e in entries:
        detail = [usd_text(e)] if e.in_usd else []
        if e.wallet_id:
            detail.append((_("to %(wallet)s") if e.kind == EntryKind.CASH else _("from %(wallet)s")) % {"wallet": e.wallet})
        if e.from_other_card and e.from_card_id:
            detail.append(_("from %(card)s") % {"card": e.from_card})
        if e.merchant_id:
            detail.append((_("via %(merchant)s") if e.kind == EntryKind.MERCHANT else _("paid by %(merchant)s")) % {"merchant": e.merchant})
        if e.category_id:                            # what it was for
            detail.append(e.category.label)
        if e.holder_id:                              # a family member's add-on card
            detail.append(_("used by %(name)s") % {"name": e.holder.name})
        if e.fee and not e.from_other_card:          # paid from another card: the fee is on that card
            detail.append((_("%(fee)s their cut") if e.kind == EntryKind.MERCHANT else _("%(fee)s fee")) % {"fee": money(e.fee)})
        if e.note:
            detail.append(e.note)
        out.append(Event(e.date, e.debt, e.debt, e.kind, e.title, " · ".join(detail), entry=e, order=2 if e.debt < 0 else 1, usd=e.usd_debt))
    fx = usd_walk(card, entries)[2] if any(x.in_usd for x in entries) else {}
    for ev in out:
        e = ev.entry
        if e is not None and e.in_usd:          # paid back: off at the rate they were spent at (the rest is the fx line)
            ev.booked = e.amount if e.usd_debt > 0 else -(e.amount - fx[e.pk][0] if e.pk in fx else e.amount)
    for e in entries:
        if e.pk in fx:
            diff, was = fx[e.pk]
            text = _("%(usd)s at %(rate)s — spent at %(was)s") % {"usd": dollars(e.usd), "rate": money(e.usd_rate), "was": money(was)}
            out.append(Event(e.date, diff, diff, "fx", _("Dollar rate difference"), text, order=3, ref=e))
    for e in others:
        owed = e.amount + e.fee
        detail = [_("%(fee)s fee") % {"fee": money(e.fee)}] if e.fee else []
        if e.note:
            detail.append(e.note)
        out.append(Event(e.date, owed, owed, "pay_other", _("Paid the %(card)s bill") % {"card": e.card}, " · ".join(detail), entry=e, order=1))
    for p in plans:
        rows = schedule(p, card)
        if p.fee:
            out.append(Event(p.start, p.fee, p.fee, "emi_fee", _("EMI processing fee"), p.title, plan=p, order=1))
        out.append(Event(p.start, ZERO, -p.amount, "emi_move", _("Turned into EMI"), _("%(title)s · %(n)s months") % {"title": p.title, "n": p.months}, plan=p, order=2, fresh=p.new_buy))
        for r in rows:
            day = cutoff(card, r.date)                # on its bill: dated the bill's last day
            if p.closed_on and day > p.closed_on:
                break
            out.append(Event(day, r.interest, r.total, "emi_inst", _("EMI installment %(n)s of %(of)s") % {"n": r.n, "of": p.months}, p.title, plan=p, order=1))
        if p.closed_on:
            done = [r for r in rows if cutoff(card, r.date) <= p.closed_on]
            rest = p.amount - sum((r.principal for r in done), ZERO)
            if rest > 0:
                out.append(Event(p.closed_on, ZERO, rest, "emi_close", _("EMI paid off early"), p.title, plan=p, order=1))
                if p.close_fee:
                    out.append(Event(p.closed_on, p.close_fee, p.close_fee, "emi_fee", _("Fee for paying the EMI off early"), p.title, plan=p, order=1))
    last = float("inf")                       # a record not saved yet (checked before saving): after the others that day
    out.sort(key=lambda e: (e.date, e.order, (e.entry.pk or last) if e.entry else (e.ref.pk or last) if e.ref else 0))
    return out


def _upto(evs, d, attr="billable"):
    return sum((getattr(e, attr) for e in evs if e.date <= d), ZERO)


# ── Bills ────────────────────────────────────────────────────────────────────

PAID, OPEN, LATE, PARTIAL, MISSED, NONE = "paid", "open", "late", "partial", "missed", "none"


@dataclass
class Bill:
    date: date
    due: date
    opening: Decimal
    charges: Decimal
    payments: Decimal
    credits: Decimal
    closing: Decimal
    min_due: Decimal
    paid: Decimal             # paid towards it by the due date (or so far, while it's open)
    left: Decimal
    status: str
    events: list = field(default_factory=list)
    interest: Decimal = ZERO  # a month's interest if what's left stays unpaid (an estimate)
    days: int = 0             # days to the due date (− when past it)
    usd: Decimal = ZERO       # the dollar part: dollars owed when the bill was made (already in the taka figures)
    usd_new: Decimal = ZERO   # dollars spent in this bill's days
    until: date = None        # paid after its date, on the next working day: that day (the date was a day banks are closed)

    @cached_property
    def last_day(self):
        """The date is a Friday, a Saturday or a holiday: the next working day, when the bank has to take it as on time still
        (bankdays.py). None on an ordinary day."""
        from .bankdays import Days

        d = Days().last_day(self.due)
        return d if d != self.due else None

    @property
    def ring(self):
        """The days left as a share of a month (%), for the countdown ring."""
        return max(4, min(100, self.days * 100 // 30))

    @property
    def overdue(self):
        return self.status in (PARTIAL, MISSED)

    @property
    def to_pay(self):
        return self.status in (OPEN, PARTIAL, MISSED) and self.left > 0


def _min_due(card, closing):
    if closing <= 0:
        return ZERO
    return min(closing, max(q(closing * card.min_due_rate / 100), card.min_due_floor))


def bills(card, evs, today):
    if not evs:
        return []
    s, last = bill_for(card, evs[0].date), last_bill(card, today)
    dates = []
    while s <= last:
        dates.append(s)
        s = bill_after(card, s)
    from .bankdays import LONGEST, Days

    closed = Days()
    out, opening, prev, usd = [], ZERO, date.min, ZERO
    for i, s in enumerate(dates):
        cut = cutoff(card, s)
        cyc = [e for e in evs if prev < e.date <= cut]
        usd += sum((e.usd for e in cyc), ZERO)
        charges = sum((e.billable for e in cyc if e.billable > 0), ZERO)
        payments = -sum((e.billable for e in cyc if e.billable < 0 and e.kind == EntryKind.PAY), ZERO)
        credits = -sum((e.billable for e in cyc if e.billable < 0 and e.kind != EntryKind.PAY), ZERO)
        closing = opening + charges - payments - credits
        due = due_for(card, s)
        until = min(cutoff(card, dates[i + 1]), today) if i + 1 < len(dates) else today
        # what brings the bill down after it's made: payments, and refunds or an EMI made before it's paid
        after = [e for e in evs if cut < e.date <= until and e.lowers]
        # a pay-by date on a day banks are closed: paid on the next working day is on time too
        last = closed.last_day(due) if any(due < e.date <= due + timedelta(days=LONGEST) for e in after) else due
        by_due = -sum((e.billable for e in after if e.date <= last), ZERO)
        since = -sum((e.billable for e in after), ZERO)
        min_due = _min_due(card, closing)
        pay_by_due = -sum((e.billable for e in after if e.date <= last and e.kind == EntryKind.PAY), ZERO)
        pay_since = -sum((e.billable for e in after if e.kind == EntryKind.PAY), ZERO)
        if closing <= 0:
            status, left, paid = NONE, ZERO, ZERO
        elif today <= due:
            paid, left = pay_since, max(closing - since, ZERO)
            status = PAID if left == 0 else OPEN
        else:
            paid, left = pay_by_due, max(closing - by_due, ZERO)
            if left == 0:
                status = PAID
            elif since >= closing:
                status, left, paid = LATE, ZERO, pay_since
            else:
                status = PARTIAL if by_due >= min_due else MISSED
                left = max(closing - since, ZERO)      # paid some more after the due date: less is left now
        b = Bill(s, due, opening, charges, payments, credits, closing, min_due, paid, left, status, cyc, days=(due - today).days,
                 usd=usd, usd_new=sum((e.usd for e in cyc if e.usd > 0), ZERO),
                 until=last if any(due < e.date <= last for e in after) else None)
        if card.interest_rate and status in (OPEN, PARTIAL, MISSED) and left > 0:
            b.interest = q(left * card.interest_rate / 1200)
        out.append(b)
        opening, prev = closing, cut
    return out


# ── One card, all worked out ─────────────────────────────────────────────────

@dataclass
class Costs:
    card_fee: Decimal = ZERO       # the card's fee for sending money to bKash/Nagad
    wallet_fee: Decimal = ZERO     # the wallet's fee for paying a bill
    interest: Decimal = ZERO
    late: Decimal = ZERO
    annual: Decimal = ZERO
    vat: Decimal = ZERO
    foreign: Decimal = ZERO        # the bank's fee on dollar purchases (Card.usd_fee_rate)
    other: Decimal = ZERO
    emi_interest: Decimal = ZERO
    emi_fee: Decimal = ZERO
    merchant_fee: Decimal = ZERO   # what merchants keep for giving cash for a card payment
    card_pay_fee: Decimal = ZERO   # the fee for paying another card's bill with this one
    fx: Decimal = ZERO             # dollars paid at a higher rate than they were spent at (− at a lower one)

    @property
    def total(self):
        return sum((getattr(self, k) for k in self.__dataclass_fields__), ZERO)

    def add(self, other):
        for k in self.__dataclass_fields__:
            setattr(self, k, getattr(self, k) + getattr(other, k))
        return self

    def rows(self):
        labels = {
            "card_fee": _("Card fee for sending to mobile banking"),
            "wallet_fee": _("Mobile banking fee for paying bills"),
            "interest": _("Interest"), "late": _("Late fees"), "annual": _("Annual fees"), "vat": _("VAT / tax"), "foreign": _("Foreign purchase fees"),
            "other": _("Other charges"), "emi_interest": _("EMI interest"), "emi_fee": _("EMI processing fees"),
            "merchant_fee": _("Merchants' cut for cash"), "card_pay_fee": _("Fee for paying a card from another card"),
            "fx": _("Dollar rate difference"),
        }
        return [(labels[k], getattr(self, k)) for k in self.__dataclass_fields__ if getattr(self, k)]


def costs(evs, start=None, end=None):
    c = Costs()
    for e in evs:
        if (start and e.date < start) or (end and e.date > end):
            continue
        if e.kind == "pay_other":
            c.card_pay_fee += e.entry.fee
        elif e.kind == "fx":
            c.fx += e.owed
        elif e.entry is not None:
            x = e.entry
            if x.kind == EntryKind.CASH:
                c.card_fee += x.fee
            elif x.kind == EntryKind.MERCHANT:
                c.merchant_fee += x.fee
            elif x.kind == EntryKind.PAY:
                if not x.from_other_card:
                    c.wallet_fee += x.fee
            elif x.kind == EntryKind.CHARGE:
                key = x.charge_type if x.charge_type in ChargeType.values else "other"
                setattr(c, key, getattr(c, key) + x.amount)
        elif e.kind == "emi_inst":
            c.emi_interest += e.owed
        elif e.kind == "emi_fee":
            c.emi_fee += e.owed
    return c


@dataclass
class CardState:
    card: Card
    events: list
    bills: list
    owed: Decimal
    billable: Decimal
    emis: list
    next_bill: date
    next_due: date
    so_far: Decimal            # new on the card since the last bill
    projected: Decimal         # the next bill, if nothing else is paid or spent
    costs: Costs
    taken: Decimal = ZERO      # money taken out to wallets, all time
    spent: Decimal = ZERO
    paid: Decimal = ZERO
    usd: "UsdState" = None     # the dollar part, on a dual-currency card
    held: Decimal = ZERO       # a card you convert on: taka set aside for dollars converted and not spent yet
    target: int = USE_DEFAULT  # healthy use, % of the limit (the card's own, or the site's default)
    day: date = None           # the day it was worked out for
    reps: list = None          # the card's repeating purchases, when read already (states()); None: read when needed
    _coming: list = None

    @property
    def bill(self):
        return self.bills[-1] if self.bills else None

    @property
    def emi_left(self):
        return max(self.owed - self.billable, ZERO)

    @property
    def used(self):
        """What takes room on the limit: what you owe, and the taka set aside for unspent converted dollars."""
        return max(self.owed + self.held, ZERO)

    @property
    def available(self):
        return None if self.card.limit is None else self.card.limit - self.used

    @property
    def over(self):
        """How far over its limit the card is (a bank charge or correction can put it there); 0 when it isn't."""
        a = self.available
        return -a if a is not None and a < 0 else ZERO

    @property
    def used_pct(self):
        if not self.card.limit:
            return None
        return max(0, min(100, int(self.used * 100 / self.card.limit)))

    @property
    def late(self):
        """A bill not paid in full by its date: the one to pay, or the last one already past its date (a newer bill being open
        doesn't make up for it — the bank charges interest on what's carried, and on new purchases too)."""
        b, past = self.to_pay, next((x for x in reversed(self.bills) if x.days < 0 and x.status != NONE), None)
        return bool(b and b.overdue) or bool(past and past.overdue)

    # ── Healthy use: how much of the limit is owed on the bill day — the figure the bank reports ──
    @property
    def target_amount(self):
        """The most that can be owed and stay at the healthy level. None: the card has no limit."""
        return q(self.card.limit * self.target / 100) if self.card.limit else None

    @property
    def coming(self):
        """Repeating purchases (Netflix, a mobile package…) the bank still charges before the next bill closes — they're
        on that bill too, so the bill day's figure counts them: [Coming], soonest first."""
        if self._coming is None:
            from . import repeats as rp

            self._coming = rp.before_bill(self.card, self.day, cutoff(self.card, self.next_bill), self.reps) if self.day else []
        return self._coming

    @property
    def coming_sum(self):
        return sum((x.amount for x in self.coming), ZERO)

    @property
    def bill_day_used(self):
        """What the bill day will show if nothing else is spent or paid: what's used now and the repeating purchases still
        to come before it closes."""
        return self.used + self.coming_sum

    @property
    def bill_day_pct(self):
        """bill_day_used as a share of the limit (rounded up when over the healthy level, like use_pct)."""
        lim = self.card.limit
        if not lim:
            return None
        x = max(self.bill_day_used, ZERO) * 100 / lim
        return max(0, min(100, math.ceil(x) if self.bill_day_used > self.target_amount else int(x)))

    @property
    def coming_pushes(self):
        """Under the healthy level now, but the repeating purchases still to come take the bill over it."""
        t = self.target_amount
        return t is not None and self.used <= t < self.bill_day_used

    @property
    def use_room(self):
        """What can still go on the card and keep its next bill at the healthy level (0 when it's over it) — the
        repeating purchases still to come before the bill day take their share first."""
        t = self.target_amount
        return None if t is None else max(t - self.bill_day_used, ZERO)

    @property
    def to_healthy(self):
        """What to pay before the bill day to bring it back to the healthy level — the repeating purchases still to come
        before it counted in — rounded up to the next ৳100, never more than is owed now. 0 when it's there already."""
        t = self.target_amount
        if t is None or self.bill_day_used <= t:
            return ZERO
        return min(Decimal(math.ceil((self.bill_day_used - t) / 100) * 100), q(max(self.used, ZERO)))

    @property
    def use_pct(self):
        """The share of the limit used, for showing next to the healthy level: rounded up when it's over that level
        (30.4% reads "31%", not a "30%" that looks fine), down otherwise."""
        lim = self.card.limit
        if not lim:
            return None
        x = max(self.used, ZERO) * 100 / lim
        return max(0, min(100, math.ceil(x) if self.used > self.target_amount else int(x)))

    def pct_after(self, paid):
        """The share of the limit used after paying `paid` (spending, when negative)."""
        if not self.card.limit:
            return None
        return max(0, min(100, int(max(self.used - paid, ZERO) * 100 / self.card.limit)))

    @property
    def healthy_after(self):
        """The share of the limit the bill shows after paying to_healthy (the repeating purchases to come counted in)."""
        if not self.card.limit:
            return None
        return max(0, min(100, int(max(self.bill_day_used - self.to_healthy, ZERO) * 100 / self.card.limit)))

    @property
    def use_level(self):
        """great · healthy · high · very_high — None when the card has no limit."""
        lim = self.card.limit
        if not lim:
            return None
        if self.used <= self.target_amount:
            return "great" if self.target > USE_GREAT and self.used * 100 <= lim * USE_GREAT else "healthy"
        return "very_high" if self.over or self.used * 100 > lim * max(USE_HIGH, self.target) else "high"

    @property
    def use_tone(self):
        return {"great": "good", "healthy": "good", "high": "warn", "very_high": "critical"}.get(self.use_level)

    @property
    def use_nudge(self):
        """Worth a reminder to pay some before the bill day: over its healthy level, in use, reminders on — and not
        over the limit itself (that has its own, sharper warning), nor with an open bill whose payment fixes it (the
        bill's own reminders already ask for that, and it's due before the next bill day)."""
        c, b = self.card, self.to_pay
        if not (c.is_active and c.use_alerts and c.limit) or self.over or self.to_healthy <= 0:
            return False
        return not (b and b.left >= self.to_healthy)

    @property
    def bill_in(self):
        """Days to the next bill day (when what's owed is reported)."""
        return (self.next_bill - self.day).days if self.day else None

    @property
    def to_pay(self):
        """The bill to pay now, if there is one."""
        b = self.bill
        return b if b and b.to_pay else None

    @property
    def next_new(self):
        """What's new on the next bill (not counting what's still unpaid from this one)."""
        b = self.to_pay
        return max(self.projected - (b.left if b else ZERO), ZERO)

    @property
    def tone(self):
        b = self.to_pay
        if (b and b.overdue) or self.over:
            return "critical"
        if b and b.days <= SOON_DAYS:
            return "warn"
        if self.used_pct is not None and self.used_pct >= 70:
            return "warn"
        return "good"


def use_default():
    """The site's healthy use, for cards that don't set their own (the admin's choice)."""
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().card_use_target or USE_DEFAULT


def card_state(card, today, exclude=None, target=None):
    """`exclude`: the pk of an entry being edited — the card as it would be without it.
    `target`: the site's healthy use, when the caller has read it already (states())."""
    entries = [x for x in _entries(card) if x.pk != exclude]
    plans = rows_of(card, "emis", card.emis.all)
    others = [x for x in _paid_for(card) if x.pk != exclude]
    evs = events(card, entries, plans, others)
    past = [e for e in evs if e.date <= today]
    bl = bills(card, past, today)
    nb = bill_for(card, today)
    if nb == today and bl and bl[-1].date == today:
        nb = bill_after(card, nb)
    billable_now = _upto(evs, today)
    last = cutoff(card, bl[-1].date) if bl else date.min
    so_far = sum((e.billable for e in past if e.date > last and e.billable > 0), ZERO)
    coming = sum((e.billable for e in evs if today < e.date <= cutoff(card, nb) and e.kind in ("emi_inst", "emi_close")), ZERO)
    u = usd_state(card, today, entries, exclude) if card.has_usd or any(x.in_usd for x in entries) else None
    return CardState(
        card=card, events=evs, bills=bl, owed=_upto(evs, today, "owed"), billable=billable_now,
        emis=[emi_state(p, today, card) for p in plans], next_bill=nb, next_due=due_for(card, nb),
        so_far=so_far, projected=max(billable_now + coming, ZERO), costs=costs(past),
        taken=sum((x.amount for x in entries if x.kind in (EntryKind.CASH, EntryKind.MERCHANT) and x.date <= today), ZERO)
        + sum((x.amount for x in others if x.date <= today), ZERO),
        spent=sum((x.amount for x in entries if x.kind == EntryKind.SPEND and x.date <= today), ZERO),
        paid=sum((x.amount for x in entries if x.kind == EntryKind.PAY and x.date <= today), ZERO),
        usd=u, held=held_now(card, today, u) if u else ZERO,
        target=card.use_target or target or use_default(), day=today,
    )


# ── The dollar part ──────────────────────────────────────────────────────────

@dataclass
class UsdState:
    card: Card
    owed: Decimal              # dollars owed now
    booked: Decimal            # what they take off the card's limit, in taka (at the rates they were spent at)
    free: Decimal = None       # dollars that still fit (None: no dollar limit and no card limit)
    spent: Decimal = ZERO      # dollars spent, all time
    have: Decimal = ZERO       # a card you convert on yourself: the dollars converted to the dollar part, now
    held: Decimal = ZERO       # …and the taka they took off the taka part
    moves: list = field(default_factory=list)   # …the conversions, newest first

    @property
    def convert(self):
        return self.card.usd_convert

    @property
    def limit(self):
        return self.have if self.convert else self.card.usd_limit

    @property
    def rate(self):
        return self.card.usd_rate

    @property
    def used_pct(self):
        if not self.limit:
            return None
        return max(0, min(100, int(max(self.owed, ZERO) * 100 / self.limit)))

    @property
    def squeezed(self):
        """Less is free than the dollar limit allows: the card's taka limit is what holds it back."""
        return not self.convert and self.free is not None and self.limit is not None and self.free < self.limit - max(self.owed, ZERO) - CENT

    @property
    def free_taka(self):
        return q(self.free * self.rate) if self.free is not None and self.rate else None

    @property
    def held_rate(self):
        """The taka each converted dollar took, on average."""
        return q(self.held / self.have) if self.have > 0 else self.rate

    @property
    def taka_limit(self):
        """A card you convert on: the taka part — the card's limit less what the dollar part took (or owes, if more)."""
        if not self.convert or self.card.limit is None:
            return None
        return self.card.limit - max(self.held, self.booked, ZERO)

    @property
    def cap_left(self):
        """Dollars you may still convert, when the bank caps it (Card.usd_limit). None: no cap."""
        if not self.convert or self.card.usd_limit is None:
            return None
        return max(self.card.usd_limit - self.have, ZERO)

    @property
    def tone(self):
        if self.free is not None and self.free <= 0 and self.limit:
            return "critical"
        return "warn" if (self.used_pct or 0) >= 70 else "good"


def _moves(card, skip=None, extra=None):
    """The card's conversions, oldest first. `skip`: one being edited or deleted; `extra`: one not saved yet."""
    out = [m for m in rows_of(card, "usd_moves", card.usd_moves.all) if m.pk != skip] if card.pk and card.usd_convert else []
    if extra is not None:
        out.append(extra)
    return sorted(out, key=lambda m: (m.date, 0 if m.to_usd else 1, m.pk or 0))


def _move(have, held, m):
    """One conversion: (dollars on the dollar part, the taka they took) after it. Back to taka, the dollars come off at
    the rate they were converted at (on average) — never more than there are."""
    if m.to_usd:
        # the form always fills a rate in; a row brought in without one counts at the card's
        return have + m.usd, held + q(m.usd * (m.rate or m.card.usd_rate or ZERO))
    back = min(m.usd, max(have, ZERO))
    if back <= 0:
        return have, held
    return have - back, held - q(held * back / have) if back < have else ZERO


def move_walk(moves, upto=None):
    """(dollars on the dollar part, the taka they took off the taka part) after `moves` (oldest first) up to `upto`.
    Each conversion gets `.taka`: the taka it moved (to dollars at its rate; back at the rate they were converted at)."""
    have = held = ZERO
    for m in moves:
        if upto is not None and m.date > upto:
            break
        before = held
        have, held = _move(have, held, m)
        m.taka = abs(held - before)
    return have, held


def move_taka(card, m):
    """The taka conversion `m` (saved) moved."""
    moves = _moves(card)
    move_walk(moves)
    return next((x.taka for x in moves if x.pk == m.pk), ZERO)


IDLE_USD_DAYS = 14          # converted dollars untouched this long: the reminder to convert them back


def idle_usd(card, today, u=None):
    """A card you convert on with dollars converted but not spent, and nothing done in dollars for IDLE_USD_DAYS:
    {usd: the dollars, taka: what they hold off the limit, since: the last dollar activity, days: how long ago}. None otherwise."""
    if not (card.usd_convert and card.has_usd and card.is_active):
        return None
    u = u or usd_state(card, today)
    if not u.free or u.free <= 0:
        return None
    days = [m.date for m in u.moves if m.date <= today]
    days += [x.date for x in _entries(card) if x.in_usd and x.date <= today]
    last = max(days) if days else None
    if last is None or (today - last).days < IDLE_USD_DAYS:
        return None
    return {"usd": u.free, "taka": q(u.free * u.held_rate) if u.held_rate else ZERO, "since": last, "days": (today - last).days}


@dataclass
class QuotaState:
    """This calendar year's dollars against the yearly dollar quota on the passport (UsdQuota), all cards together."""
    year: int
    limit: Decimal = None      # None: no quota set
    spent: Decimal = ZERO      # bought in dollars this year (bank fees in dollars too), less dollar refunds
    cards: list = field(default_factory=list)   # (card, dollars) — where it went, most first

    @property
    def left(self):
        return None if self.limit is None else self.limit - self.spent

    @property
    def over(self):
        return max(-self.left, ZERO) if self.left is not None else ZERO

    @property
    def used_pct(self):
        if not self.limit:
            return None
        return max(0, min(100, int(max(self.spent, ZERO) * 100 / self.limit)))

    @property
    def tone(self):
        if self.left is not None and self.left <= 0:
            return "critical"
        return "warn" if (self.used_pct or 0) >= 80 else "good"


def quota_state(user, today, exclude=None):
    """The yearly dollar quota: what's been bought in dollars on every card since 1 January. `exclude`: a record
    being edited, left out."""
    quota = UsdQuota.objects.filter(user=user).first()
    rows = (CardEntry.objects.filter(card__user=user, usd__isnull=False, usd_rate__isnull=False, date__year=today.year, date__lte=today,
                                     kind__in=(EntryKind.SPEND, EntryKind.CHARGE, EntryKind.REFUND))
            .exclude(pk=exclude).select_related("card"))
    per = {}
    for x in rows:
        per.setdefault(x.card, ZERO)
        per[x.card] += -x.usd if x.kind == EntryKind.REFUND else x.usd
    spent = max(sum(per.values(), ZERO), ZERO)
    return QuotaState(today.year, quota.usd if quota else None, spent,
                      sorted(((c, v) for c, v in per.items() if v > 0), key=lambda t: -t[1]))


def rate_hint(user, card=None):
    """The taka for $1 to fill in: the card's own rate, else the last one used on any of the user's cards."""
    if card is not None and card.usd_rate:
        return card.usd_rate
    m = UsdMove.objects.filter(card__user=user, rate__isnull=False).order_by("-date", "-id").values_list("rate", flat=True).first()
    if m:
        return m
    return Card.objects.filter(user=user, usd_rate__isnull=False).order_by("-id").values_list("usd_rate", flat=True).first()


def usd_state(card, today, entries=None, exclude=None):
    entries = [x for x in _entries(card) if x.pk != exclude] if entries is None else entries
    owed, booked, _fx = usd_walk(card, entries, today)
    spent = sum((x.usd for x in entries if x.in_usd and x.kind == EntryKind.SPEND and x.date <= today), ZERO)
    moves = _moves(card)
    have, held = move_walk(moves, today)
    return UsdState(card, owed, booked, free_usd(card, today, exclude) if card.has_usd else None, spent, have, held,
                    list(reversed([m for m in moves if m.date <= today])))


def held_now(card, today, u=None):
    """A card you convert on: the taka set aside for dollars converted but not spent yet — not free to use in taka."""
    if not card.usd_convert:
        return ZERO
    u = u or usd_state(card, today)
    return max(u.held - max(u.booked, ZERO), ZERO)


# ── The limit: never over it ─────────────────────────────────────────────────

def _points(card, on, exclude=None, today=None, extra=None, skip_move=None, extra_move=None):
    """The card at the end of day `on` and at the end of each day after it, up to today: (owed in taka, dollars owed,
    the taka those dollars stand for, dollars converted to the dollar part, the taka that took). `extra` /
    `extra_move`: a record / conversion not saved yet, counted as if it were; `exclude` / `skip_move`: one left out.
    Days are looked at by their end: which came first on one day, the payment or the purchase, isn't recorded, so a
    payment and a purchase that fit together are never refused for the order they happen to be listed in."""
    end = max(on, today or timezone.localdate())
    entries = [x for x in _entries(card) if x.pk != exclude] + ([extra] if extra is not None else [])
    others = [x for x in _paid_for(card) if x.pk != exclude]
    steps = [((e.date, e.order, i), e) for i, e in enumerate(events(card, entries, None, others))]
    steps += [((m.date, -1 if m.to_usd else 9, i), m) for i, m in enumerate(_moves(card, skip_move, extra_move))]
    steps.sort(key=lambda s: s[0])
    owed = usd = booked = have = held = ZERO
    out, started, last = [], False, None
    for (d, _o, _i), x in steps:
        if d > end:
            break                                      # a projection (an EMI installment still to come)
        if d > on and not started:
            out.append((owed, usd, booked, have, held))
            started = True
        if isinstance(x, UsdMove):
            have, held = _move(have, held, x)
        else:
            owed, usd, booked = owed + x.owed, usd + x.usd, booked + x.booked
        if started:
            if last == d:
                out.pop()                              # the same day goes on: only how it ended counts
            out.append((owed, usd, booked, have, held))
            last = d
    if not started:
        out.append((owed, usd, booked, have, held))
    return out


def _taka_used(card, p):
    """What takes room on the card's limit: what's owed — and on a card you convert on, the taka still set aside
    for dollars converted but not spent."""
    owed, _usd, booked, _have, held = p
    return owed + max(held - max(booked, ZERO), ZERO) if card.usd_convert else owed


def _usd_used(card, p):
    """Dollars over what the dollar part holds (a card you convert on) — or simply the dollars owed."""
    return p[1] - p[3] if card.usd_convert else p[1]


def free_limit(card, on, exclude=None, today=None, extra=None, skip_move=None, extra_move=None):
    """How much more the card can take on day `on` without going over its limit at the end of that day or any day
    after it up to today (later spending, other bills it paid, EMI interest already billed). For today it is exactly
    "Available" (limit − what you owe − what's set aside for dollars): EMI interest still to come isn't on the card
    yet, so it doesn't count. None when the card has no limit. `exclude`: the pk of an entry being edited (its old
    amount doesn't count)."""
    if card.limit is None:
        return None
    pts = _points(card, on, exclude, today, extra, skip_move, extra_move)
    return card.limit - max(max(_taka_used(card, p) for p in pts), ZERO)


def _peak(card, on, exclude, today, attr):
    """The most owed (`attr`: "owed" in taka, "usd" in dollars) on day `on` or any day after it up to today."""
    i = 0 if attr == "owed" else 1
    return max(p[i] for p in _points(card, on, exclude, today))


def usd_room(card, on, exclude=None, today=None, extra=None, skip_move=None, extra_move=None):
    """Dollars that fit on the dollar part from day `on` (as free_limit, for the dollar part): under the dollar limit,
    or — on a card you convert on — what was converted and not spent yet. None: no dollar limit."""
    if not card.has_usd:
        return None
    if card.usd_convert:
        return -max(_usd_used(card, p) for p in _points(card, on, exclude, today, extra, skip_move, extra_move))
    if card.usd_limit is None:
        return None
    return card.usd_limit - max(_peak(card, on, exclude, today, "usd"), ZERO)


def free_usd(card, on, exclude=None, today=None):
    """Dollars you can still spend from day `on`: under the dollar limit and — at the card's rate — under the card's
    limit too (the dollar part is part of it). On a card you convert on, just what's converted and not spent: its
    taka is already set aside. None when neither is set."""
    if not card.has_usd:
        return None
    if card.usd_convert:
        return max(usd_room(card, on, exclude, today), ZERO)
    out = [x for x in (usd_room(card, on, exclude, today),) if x is not None]
    taka = free_limit(card, on, exclude, today)
    if taka is not None:
        out.append((max(taka, ZERO) / card.usd_rate).quantize(CENT, rounding=ROUND_DOWN))
    return max(min(out), ZERO) if out else None


def convert_error(card, m, skip=None):
    """Why conversion `m` (not saved yet; `skip`: the one it replaces) can't be done — None when it can.
    To dollars: the taka part needs the room, and the bank's cap (Card.usd_limit) mustn't be passed. Back to taka:
    only dollars converted and not spent can go back."""
    from apps.core.templatetags.ui import usd as fmt_usd

    if m.to_usd:
        if card.usd_limit is not None:
            have_max = max(p[3] for p in _points(card, m.date, skip_move=skip, extra_move=m))
            if have_max > card.usd_limit:
                left = max(card.usd_limit - (have_max - m.usd), ZERO)
                return _("%(card)s lets you convert up to %(cap)s to dollars — %(left)s more fits.") % {
                    "card": card, "cap": fmt_usd(card.usd_limit), "left": fmt_usd(left)}
        before = free_limit(card, m.date, skip_move=skip)
        after = free_limit(card, m.date, skip_move=skip, extra_move=m)
        if before is not None and after < 0:
            need = before - after
            if before <= 0:
                return _("Nothing is free on the taka part of %(card)s — pay the card down first.") % {"card": card}
            return _("Only %(free)s is free on the taka part of %(card)s, and this needs %(need)s. Convert less, or pay the card down first.") % {
                "free": money(before), "card": card, "need": money(need)}
    else:
        if move_walk(_moves(card, skip), m.date)[0] <= 0:
            return _("There are no dollars on %(card)s yet — convert taka to dollars first (BDT → USD).") % {"card": card}
        room = usd_room(card, m.date, skip_move=skip)
        if room is not None and m.usd > room:
            if room <= 0:
                return _("No dollars are free on %(card)s's dollar part to convert back — what's there is spent. Pay the dollar part first.") % {"card": card}
            return _("Only %(free)s on the dollar part of %(card)s is unspent — that much can go back to taka.") % {"free": fmt_usd(room), "card": card}
    old = card.usd_moves.filter(pk=skip).first() if skip else None
    if old is not None:                         # an edit: from its old day too (less, or later, than what was spent from it)
        on = min(old.date, m.date)
        room = usd_room(card, on, skip_move=skip, extra_move=m)
        if room is not None and room < 0:
            return _("%(usd)s of these dollars is already spent. Record a payment of the dollar part first, or convert other dollars in.") % {
                "usd": fmt_usd(-room)}
        after = free_limit(card, on, skip_move=skip, extra_move=m)
        if after is not None and after < 0:
            return _("The taka from it is already used — without it %(card)s would be %(over)s over its limit.") % {"card": card, "over": money(-after)}
    return None


def unconvert_error(card, m):
    """Why removing conversion `m` would break the card (dollars already spent from it, or the taka part over) — None if it's fine."""
    from apps.core.templatetags.ui import usd as fmt_usd

    if m.to_usd:
        room = usd_room(card, m.date, skip_move=m.pk)
        if room is not None and room < 0:
            return _("%(usd)s of these dollars is already spent. Record a payment of the dollar part first, or convert other dollars in.") % {
                "usd": fmt_usd(min(-room, m.usd))}
        return None
    after = free_limit(card, m.date, skip_move=m.pk)
    if after is not None and after < 0:
        return _("The taka from it is already used — without it %(card)s would be %(over)s over its limit.") % {"card": card, "over": money(-after)}
    return None


def cash_used(card, today, exclude=None, st=None):
    """Cash / transfer limit: (used, left) since the card's last bill — money sent to bKash / Nagad with its fee.
    (None, None) when the card has no cash limit. `exclude`: the pk of an entry being edited."""
    if not card.cash_limit:
        return None, None
    st = st or card_state(card, today, exclude=exclude)
    since = st.bill.date if st.bill else card.opening_date
    qs = card.entries.filter(kind=EntryKind.CASH, date__gt=since)
    if exclude:
        qs = qs.exclude(pk=exclude)
    used = sum((x.amount + x.fee for x in qs), ZERO)
    return used, card.cash_limit - used


def free_limits(user, today):
    """{card id: free now (None: no limit)} for the cards in use — for the dropdowns."""
    return {c.pk: free_limit(c, today) for c in user_cards(user, include_stopped=False)}


def ledger(st, today):
    """The card's history, newest first, each with what you owed after it."""
    rows, running = [], ZERO
    for e in st.events:
        if e.date > today:
            break
        if e.kind == "emi_inst" and not e.owed:
            continue                                   # an interest-free installment: shown on its bill, not here
        running += e.owed
        e.balance = running
        rows.append(e)
    return list(reversed(rows))


def ensure_networks(user):
    """Visa, Mastercard… are there the first time someone adds a card; after that the list is theirs."""
    if not CardNetwork.objects.filter(user=user).exists():
        CardNetwork.objects.bulk_create([CardNetwork(user=user, name=n) for n in DEFAULT_NETWORKS])


LISTS = {"bank": CardBank, "network": CardNetwork}


# ── Every card ───────────────────────────────────────────────────────────────

def user_cards(user, include_stopped=True):
    qs = Card.objects.filter(user=user)
    return qs if include_stopped else qs.filter(is_active=True)


def states(user, today):
    """Every card as it stands (stopped ones too, while something is owed). Once per page, whoever asks: a list of your own each
    time, the states and their cards shared — so don't change them."""
    return list(once(("card states", user.pk, today, get_language()), lambda: _states(user, today)))


def _states(user, today):
    target = use_default()
    cards = list(user_cards(user))
    for c in cards:
        c.user = user                                # known already: not asked again for each
    _read_together(cards)
    reps = {}
    for r in CardRepeat.objects.filter(card__in=cards, is_active=True):       # one query for every card's coming ones
        reps.setdefault(r.card_id, []).append(r)
    out = []
    for c in cards:
        st = card_state(c, today, target=target)
        st.reps = reps.get(c.pk, [])
        out.append(st)
    return [s for s in out if s.card.is_active or s.owed or s.to_pay]


def _read_together(cards):
    """What every card is asked for on the overview, today's and the plan's pages: one question for all of them, not one for each."""
    share_out(cards, "entries", "card", lambda: CardEntry.objects.filter(card__in=cards).select_related(*ENTRY_WITH))
    share_out(cards, "paid_for", "from_card", lambda: CardEntry.objects.filter(from_card__in=cards).select_related("card"))
    share_out(cards, "emis", "card", lambda: EmiPlan.objects.filter(card__in=cards))
    share_out(cards, "addons", "card", lambda: AddonCard.objects.filter(card__in=cards))
    share_out(cards, "bill_checks", "card", lambda: BillCheck.objects.filter(card__in=cards))
    turned = [c for c in cards if c.usd_convert]
    share_out(turned, "usd_moves", "card", lambda: UsdMove.objects.filter(card__in=turned))


# ── Healthy use, across the cards ────────────────────────────────────────────

@dataclass
class UseBill:
    """One bill: what it showed against the limit — what the bank reported that day."""
    date: date
    closing: Decimal
    pct: int
    ok: bool                  # at or under the healthy level
    height: int = 0           # its bar, % of the chart's height (UseHistory.scale)


@dataclass
class UseHistory:
    bills: list               # UseBill, oldest first
    streak: int               # the latest bills in a row at or under the healthy level
    target: int
    scale: int = 100          # the % of the limit the chart's top stands for: room above the highest bar and the level

    @property
    def ok_count(self):
        return sum(1 for b in self.bills if b.ok)

    @property
    def line(self):
        """Where the healthy level's line is, % of the chart's height."""
        return round(self.target * 100 / self.scale, 1)


def use_history(st, n=6):
    """The card's last `n` bills against its healthy level — None without a limit or a bill yet."""
    c = st.card
    if not c.limit or not st.bills:
        return None
    t = st.target_amount
    rows = [UseBill(b.date, b.closing, max(0, int(max(b.closing, ZERO) * 100 / c.limit)), b.closing <= t) for b in st.bills[-n:]]
    scale = min(100, math.ceil(max([st.target + 10, 40] + [r.pct for r in rows]) * 1.15 / 10) * 10)
    for r in rows:
        r.height = max(2, min(100, round(r.pct * 100 / scale)))
    streak = 0
    for b in reversed(st.bills):
        if b.closing > t:
            break
        streak += 1
    return UseHistory(rows, streak, st.target, scale)


@dataclass
class UseTotal:
    """All cards in use that have a limit, together: lenders look at the total too."""
    limit: Decimal = ZERO
    used: Decimal = ZERO
    healthy: Decimal = ZERO   # the sum of each card's healthy amount
    cards: list = field(default_factory=list)     # CardStates, the most used first

    @property
    def pct(self):
        return max(0, min(100, int(self.used * 100 / self.limit))) if self.limit else None

    @property
    def target(self):
        """The healthy level of all of them together (each card's weighed by its limit)."""
        return int(self.healthy * 100 / self.limit) if self.limit else USE_DEFAULT

    @property
    def tone(self):
        if not self.limit:
            return None
        if self.used <= self.healthy:
            return "good"
        return "critical" if self.used * 100 > self.limit * max(USE_HIGH, self.target) else "warn"

    @property
    def room(self):
        return max(self.healthy - self.used, ZERO)

    @property
    def over(self):
        """The cards over their healthy level."""
        return [s for s in self.cards if s.to_healthy > 0]

    @property
    def to_healthy(self):
        return sum((s.to_healthy for s in self.over), ZERO)


def use_total(sts):
    t = UseTotal()
    for s in sts:
        if s.card.is_active and s.card.limit:
            t.limit += s.card.limit
            t.used += s.used
            t.healthy += s.target_amount
            t.cards.append(s)
    t.cards.sort(key=lambda s: (-(s.to_healthy > 0), -(s.used / s.card.limit), s.card.name.lower()))
    return t


def use_due(sts, today, days):
    """Cards over their healthy level whose bill day is within `days` days — time to pay some of it first
    (CardState.use_nudge says which are worth it)."""
    out = [s for s in sts if s.use_nudge and (s.next_bill - today).days <= days]
    return sorted(out, key=lambda s: (s.next_bill, -s.to_healthy))


@dataclass
class UseToday:
    """A card you could use today: when what you spend on it now must be paid back, and the room it has."""
    state: "CardState"
    bill: date          # the bill it lands on
    due: date           # pay it back by
    days: int           # days from today to `due`
    free: Decimal = None
    wait: dict = None   # its bill day is near: buy a few days later and pay a month later — {"on", "due", "days", "more"}

    @property
    def late(self):
        return self.state.late

    def js(self):
        """For the pages that weigh a purchase by its price (the dashboard, the purchase form)."""
        w = self.wait
        st = self.state
        return {"id": st.card.pk, "name": st.card.name, "days": self.days, "due": date_format(self.due, "j M"),
                "free": float(self.free) if self.free is not None else None, "late": self.late,
                # healthy use: the limit, what's used, and what can still go on it and stay at the card's level
                "limit": float(st.card.limit) if st.card.limit else None, "used": float(st.used), "target": st.target,
                "room": float(st.use_room) if st.use_room is not None else None, "bill": date_format(st.next_bill, "j M"),
                "wait": {"days": w["days"], "on": date_format(w["on"], "j M"), "due": date_format(w["due"], "j M"),
                         "more": w["more"]} if w else None}


WAIT_DAYS = 7         # "wait a few days and pay a month later": only when the card's bill day is this close


def wait_tip(card, today):
    """Buying right after the bill's last day lands on the next bill, about a month later to pay. Worth saying when
    that day is close: {"on": that day, "due": its pay-by date, "days": days to wait, "more": days more to pay}."""
    b = bill_for(card, today)
    on = cutoff(card, b) + timedelta(days=1)
    if (on - today).days > WAIT_DAYS:
        return None
    due, later = due_for(card, b), due_for(card, bill_for(card, on))
    return {"on": on, "due": later, "days": (on - today).days, "more": (later - due).days}


def use_today(states, today):
    """Your cards in use that have room, the one giving the longest time to pay back first — spend right after a
    card's bill day and you have the most days before paying it. A card with a late bill goes last."""
    out = []
    for s in states:
        c = s.card
        if not c.usable or (s.available is not None and s.available <= 0):
            continue
        b = bill_for(c, today)
        due = due_for(c, b)
        out.append(UseToday(s, b, due, (due - today).days, s.available, wait_tip(c, today)))
    out.sort(key=lambda u: (u.late, -u.days, -(u.free if u.free is not None else Decimal("1e12"))))
    return out


def last_day(card):
    """The last day the card works (its expiry, MM/YY), or None when it isn't written down."""
    try:
        mm, yy = (int(x) for x in (card.expiry or "").split("/"))
        return _month_end(2000 + yy, mm)
    except ValueError:
        return None


# ── Your record: bills paid in full on time ──────────────────────────────────

@dataclass
class PayRecord:
    """How the bills of the last year were paid: in full by the date, in full but late, only the minimum, or not even that."""
    on_time: int = 0
    late: int = 0
    partial: int = 0
    missed: int = 0
    streak: int = 0           # the latest bills in a row paid in full on time

    @property
    def total(self):
        return self.on_time + self.late + self.partial + self.missed

    @property
    def not_on_time(self):
        return self.total - self.on_time

    @property
    def tone(self):
        if self.missed:
            return "critical"
        return "warn" if self.not_on_time else "good"


def pay_record(sts, today, days=365):
    """The bills of all the given cards (CardStates) that came due in the last `days` days, or are already paid in full.
    A bill still open and not yet due doesn't count either way."""
    since = today - timedelta(days=days)
    done = []
    for st in sts:
        for b in st.bills:
            if b.status in (PAID, LATE, PARTIAL, MISSED) and b.due > since and (b.status == PAID or b.due < today):
                done.append(b)
    r = PayRecord()
    for b in done:
        if b.status == PAID:
            r.on_time += 1
        elif b.status == LATE:
            r.late += 1
        elif b.status == PARTIAL:
            r.partial += 1
        else:
            r.missed += 1
    for b in sorted(done, key=lambda b: (b.due, b.date), reverse=True):
        if b.status != PAID:
            break
        r.streak += 1
    return r


# ── The next few weeks, day by day ───────────────────────────────────────────

DATE_ORDER = {"late": 0, "due": 1, "merchant": 2, "paid": 3, "bill": 4, "best": 5, "annual": 6, "expiry": 7}
DATE_GROUP = {"late": "pay", "due": "pay", "paid": "pay", "bill": "pay", "annual": "pay", "expiry": "pay", "best": "use", "merchant": "money"}


@dataclass
class DateItem:
    """One thing on one day: a bill to pay (late / due / paid), a bill made, the best day to start using a card,
    merchant money needed, an annual fee, a card running out."""
    day: date
    kind: str
    card: Card = None
    amount: Decimal = None    # what's to pay (or on the bill); None when it isn't known yet
    known: bool = True        # False: only what's on it so far
    min_due: Decimal = None
    bill: date = None         # the bill (statement) it is about
    due: date = None          # bill / best: the pay-by date
    days: int = None          # best: days to pay back
    merchant: Merchant = None
    late: bool = False        # merchant money: the bill it was for is already past its date
    gap: int = 0              # days from today
    cut: date = None          # bill: the last day that goes on it

    @property
    def group(self):
        return DATE_GROUP[self.kind]

    @property
    def color(self):
        return self.card.color if self.card else ""


def _month_end(y, m):
    return date(y, m, calendar.monthrange(y, m)[1])


def coming_dates(sts, today, merchants=(), days=56):
    """Everything coming on your cards from today up to `days` days ahead, by day (a late bill shows on today)."""
    end = today + timedelta(days=days)
    out = []
    for st in sts:
        c = st.card
        if not c.is_active:
            continue
        b = st.to_pay
        if b:
            if b.overdue or b.due < today:
                out.append(DateItem(today, "late", c, b.left, True, b.min_due, bill=b.date, due=b.due))
            elif b.due <= end:
                out.append(DateItem(b.due, "due", c, b.left, True, b.min_due, bill=b.date))
        s = last_bill(c, today - timedelta(days=1))          # from the last bill made: it may be paid, and today can be the best day
        while s <= end:
            due = due_for(c, s)
            made = st.bill if st.bill and st.bill.date == s else None
            if s >= today:
                if made:
                    out.append(DateItem(s, "bill", c, made.closing, True, bill=s, due=due, cut=cutoff(c, s)))
                else:
                    out.append(DateItem(s, "bill", c, st.next_new if s == st.next_bill else None, False, bill=s, due=due,
                                        cut=cutoff(c, s)))
            if made:
                if made.status == PAID and made.closing > 0 and today <= due <= end:
                    out.append(DateItem(due, "paid", c, made.closing, bill=s))
            elif s >= today and today <= due <= end and not (s == st.next_bill and st.next_new <= 0):
                # a bill not made yet: what's on it so far (the next one), or not known yet (a later one)
                out.append(DateItem(due, "due", c, st.next_new if s == st.next_bill else None, False, bill=s))
            start = cutoff(c, s) + timedelta(days=1)          # the first day that goes on the next bill
            if today <= start <= end and c.usable:            # (nothing new goes on a blocked card, or one being closed)
                nb = bill_for(c, start)
                nd = due_for(c, nb)
                out.append(DateItem(start, "best", c, bill=nb, due=nd, days=(nd - start).days))
            s = bill_after(c, s)
        for f in fee_cards(c):                              # its yearly fee, and its add-on cards'
            y = today.year + (1 if f.annual_fee_month < today.month else 0)
            day = max(date(y, f.annual_fee_month, 1), today)
            if day <= end and not fee_free(f, day):
                out.append(DateItem(day, "annual", f, f.annual_due))
        last = last_day(c)
        if last and today <= last <= end and c.usable:         # blocked: another is on its way
            out.append(DateItem(last, "expiry", c))
    for m in merchants:
        if m.owed > 0 and m.needed_by:
            day = max(m.needed_by, today)
            if day <= end:
                out.append(DateItem(day, "merchant", m.needed_card, m.owed, bill=None, due=m.needed_by, merchant=m.merchant,
                                    late=m.needed_by < today))
    out.sort(key=lambda x: (x.day, DATE_ORDER[x.kind], x.card.name if x.card else ""))
    for x in out:
        x.gap = (x.day - today).days
    return out


# ── Skipping the annual fee ──────────────────────────────────────────────────

WAIVER_KINDS = (EntryKind.SPEND, EntryKind.MERCHANT)   # what banks count as card use: purchases, QR / POS payments


@dataclass
class Waiver:
    """How far a card is towards the bank's target for skipping its next annual fee: the purchases and spending
    from the day after last year's fee bill up to the bill the next fee goes on. With both a count and a spending
    target, the card says whether either one is enough (most banks) or both are needed."""
    card: Card
    start: date             # the first day that counts
    end: date               # the last day that counts: the day of the bill the fee goes on (or the day before it)
    today: date
    count: int = 0
    spent: Decimal = ZERO
    bill: date = None       # the bill the fee goes on
    coming: list = field(default_factory=list)   # repeats.Coming: regular charges still to come before `end` — they count too

    @property
    def need_count(self):
        return self.card.waive_count

    @property
    def need_spend(self):
        return self.card.waive_spend

    @property
    def either(self):
        """Both targets set, and reaching one is enough."""
        return bool(self.need_count and self.need_spend and self.card.waive_rule == "any")

    @property
    def count_left(self):
        return max(self.need_count - self.count, 0) if self.need_count else 0

    @property
    def spend_left(self):
        return max(self.need_spend - self.spent, ZERO) if self.need_spend else ZERO

    def _reached(self, count, spent):
        c = bool(self.need_count) and count >= self.need_count
        s = bool(self.need_spend) and spent >= self.need_spend
        if self.either:
            return c or s
        return (c or not self.need_count) and (s or not self.need_spend)

    @property
    def done(self):
        return self._reached(self.count, self.spent)

    @property
    def coming_count(self):
        return len(self.coming)

    @property
    def coming_sum(self):
        return sum((c.amount for c in self.coming), ZERO)

    @property
    def coming_names(self):
        """The regular charges still to come, each name once: "Netflix, Robi"."""
        return ", ".join(dict.fromkeys(c.name for c in self.coming))

    @property
    def will_do(self):
        """Not reached yet, but the regular charges still to come reach it by themselves."""
        return not self.done and bool(self.coming) and self._reached(self.count + self.coming_count, self.spent + self.coming_sum)

    @property
    def self_left(self):
        """The purchases still to make yourself: what's left, less the regular charges that come anyway."""
        return max(self.count_left - self.coming_count, 0)

    @property
    def self_spend_left(self):
        return max(self.spend_left - self.coming_sum, ZERO)

    @property
    def count_pct(self):
        return min(100, self.count * 100 // self.need_count) if self.need_count else None

    @property
    def spend_pct(self):
        return min(100, int(self.spent * 100 / self.need_spend)) if self.need_spend else None

    @property
    def coming_pct(self):
        """The striped part after the bar: what the regular charges still to come add (by the same measure as `pct`)."""
        if not self.coming or self.done:
            return 0
        parts = [p for p in ((min(100, (self.count + self.coming_count) * 100 // self.need_count) if self.need_count else None),
                             (min(100, int((self.spent + self.coming_sum) * 100 / self.need_spend)) if self.need_spend else None))
                 if p is not None]
        return max(0, (max(parts) if self.either else min(parts)) - self.pct)

    @property
    def pct(self):
        """The bar: with "both are needed", the part that's furthest behind (it fills only when everything is reached);
        with "either one", the part that's furthest ahead."""
        parts = [p for p in (self.count_pct, self.spend_pct) if p is not None]
        return max(parts) if self.either else min(parts)

    @property
    def days_total(self):
        return max((self.end - self.start).days + 1, 1)

    @property
    def time_pct(self):
        """How much of the year has gone by: where the bar would be at an even pace (the mark on it)."""
        gone = (min(self.today, self.end) - self.start).days + 1
        return max(0, min(100, gone * 100 // self.days_total))

    @property
    def pace(self):
        """done · will (the regular charges reach it) · ahead · on · behind (well behind an even pace)."""
        if self.done:
            return "done"
        if self.will_do:
            return "will"
        if self.pct + self.coming_pct >= self.time_pct + 10:
            return "ahead"
        return "behind" if self.pct + self.coming_pct + 10 < self.time_pct else "on"

    @property
    def dots(self):
        """For a purchase-count target up to 36: one dot each — "done", "soon" (a regular charge to come) or "" —
        so the target reads at a glance. [] for bigger targets or spending only (the bar is used)."""
        n = self.need_count
        if not n or n > 36 or (self.either and self.spend_pct is not None and self.spend_pct > (self.count_pct or 0)):
            return []
        made = min(self.count, n)
        soon = 0 if self.done else min(self.coming_count, n - made)
        return ["done"] * made + ["soon"] * soon + [""] * (n - made - soon)

    @property
    def days_left(self):
        return (self.end - self.today).days

    @property
    def months_left(self):
        return max(1, -(-self.days_left // 30))

    @property
    def per_month(self):
        """About how many purchases a month (of your own, besides the regular charges) still reach the target in time."""
        return -(-self.self_left // self.months_left) if self.self_left else 0

    @property
    def spend_per_month(self):
        return q(self.self_spend_left / self.months_left) if self.self_spend_left else ZERO

    @property
    def fee_text(self):
        return money(self.card.annual_due)

    @property
    def left_text(self):
        """"5 more purchases or ৳20,000 more spending" — what's still to go."""
        left = []
        if self.count_left:
            left.append(ngettext("%(n)s more purchase", "%(n)s more purchases", self.count_left) % {"n": self.count_left})
        if self.spend_left:
            left.append(_("%(a)s more spending") % {"a": money(self.spend_left)})
        return (_(" or ") if self.either else _(" and ")).join(left)

    @property
    def text(self):
        """Where it stands, in a sentence (the card page and the annual-fee warning)."""
        fee = self.fee_text
        if self.done:
            return _("You've reached the bank's target, so it should skip the %(fee)s fee. If it's charged anyway, call the bank "
                     "and ask for it back.") % {"fee": fee}
        out = _("%(left)s on it by %(date)s and the bank skips the %(fee)s fee.") % {
            "left": self.left_text, "date": date_format(self.end, "j M"), "fee": fee}
        if self.will_do:
            return out + " " + _("Your regular charges (%(names)s) get it there by themselves.") % {"names": self.coming_names}
        if self.coming and self.count_left:
            out += " " + ngettext("Your regular charges (%(names)s) add %(n)s of them by then.",
                                  "Your regular charges (%(names)s) add %(n)s of them by then.", self.coming_count) % {
                "names": self.coming_names, "n": self.coming_count}
        if self.self_left and self.per_month < self.self_left:      # spread over the months left
            out += " " + _("That's about %(n)s a month.") % {"n": self.per_month}
        return out

    @property
    def pace_text(self):
        """A friendly word on the pace, for the badge's title and the reminders."""
        return {
            "done": _("Target reached — well done."),
            "will": _("Your regular charges reach it by themselves."),
            "ahead": _("Ahead of an even pace."),
            "on": _("On pace."),
            "behind": _("Behind an even pace — a few more purchases a month catch up."),
        }[self.pace]

    @property
    def tone(self):
        if self.done or self.will_do:
            return "good"
        return "warn" if self.days_left <= 60 or self.pace == "behind" else "info"


def _counts(w):
    """Fill in a Waiver's purchases and spending so far (purchases and merchant payments, each at least the card's
    smallest amount that counts), and the regular charges still to come in it."""
    c = w.card
    entries = c.entries.filter(kind__in=WAIVER_KINDS, amount__gt=0, date__gte=w.start, date__lte=min(w.end, w.today))
    addon, others = fee_for(c), []
    if addon is not None and addon.own_target:         # an add-on card the bank counts by itself: only what they bought
        entries = entries.filter(holder=addon)
    else:
        others = [a.pk for a in rows_of(c, "addons", c.addons.all) if a.own_target]        # …and that isn't counted for the main card too
        if others:
            entries = entries.exclude(holder__in=others)
    if c.waive_min:
        entries = entries.filter(amount__gte=c.waive_min)
    agg = entries.aggregate(n=models.Count("id"), s=Sum("amount"))
    w.count, w.spent = agg["n"] or 0, agg["s"] or ZERO
    if c.is_active and w.today <= w.end:
        from . import repeats as rp

        w.coming = [x for x in rp.before_bill(c, w.today, w.end, n=60) if (not c.waive_min or x.amount >= c.waive_min)
                    and (x.rep.holder_id == addon.pk if addon is not None and addon.own_target else x.rep.holder_id not in others)]
    return w


def fee_for(card):
    """The family member's add-on card this stands for (one of fee_cards), or None for the card itself."""
    return getattr(card, "addon", None)


def fee_key(card):
    """The card, or the add-on card, in the key of a reminder about its fee."""
    a = fee_for(card)
    return f"{card.pk}-{a.pk}" if a else str(card.pk)


def addon_fee_card(addon, card=None):
    """An add-on card's own yearly fee, as if it were a card: a copy of the main card (the same bills) with the fee, its
    month and its target in place of the main card's. Never saved. Everything about annual fees works on it as it is."""
    c = copy.copy(card or addon.card)
    c.addon, c.name = addon, f"{c.name} · {addon.name}"
    c.annual_fee, c.fee_vat, c.annual_fee_month = addon.annual_fee, addon.fee_vat, addon.fee_month
    c.opened_on, c.first_year_free = addon.opened_on, addon.first_year_free
    if not addon.waive_with_card:                       # else the main card's own target decides
        c.waive_count, c.waive_spend, c.waive_rule = addon.waive_count, addon.waive_spend, addon.waive_rule
    return c


def fee_cards(card):
    """Every yearly fee that comes on this card's bills: its own, and each add-on card's in use (addon_fee_card)."""
    out = [card] if card.annual_fee and card.annual_fee_month else []
    if fee_for(card) is None:
        out += [addon_fee_card(a, card) for a in rows_of(card, "addons", card.addons.all) if a.is_active and a.annual_fee and a.fee_month]
    return out


def fee_owners(cards, charges):
    """{charge pk: the fee card it's for} for annual fees recorded on a card: whose it says it is, else the one whose fee
    (with its VAT or without) it is, else the main card's. Two of the same amount: one each, a year."""
    out, taken = {}, set()
    for e in sorted(charges, key=lambda x: (x.date, x.pk)):
        mine = next((c for c in cards if fee_for(c) and fee_for(c).pk == e.holder_id), None) if e.holder_id else None
        if mine is None and e.holder_id is None:
            same = [c for c in cards if abs(e.amount - c.annual_due) <= 1 or abs(e.amount - c.annual_fee) <= 1]
            mine = next((c for c in same if (fee_key(c), e.date.year) not in taken), same[0] if same else None)
            mine = mine or next((c for c in cards if fee_for(c) is None), None)
        if mine is not None:
            out[e.pk] = mine
            taken.add((fee_key(mine), e.date.year))
    return out


def fee_free(card, day):
    """No annual fee on a fee bill around this day: it's in the card's free first year (less than 12 months, counted in
    months, after the card was opened)."""
    o = card.opened_on
    return bool(card.first_year_free and o and (day.year - o.year) * 12 + day.month - o.month < 12)


def waive_days(card, bill):
    """The days that count towards skipping the fee on this bill: (first, last). The 12 months up to it — or, for a bank
    that counts January to December, the last whole year before it (a December bill: that same year)."""
    if card.waive_window == WaiveWindow.CALENDAR:
        if bill.month == 12:
            return date(bill.year, 1, 1), cutoff(card, bill)
        return date(bill.year - 1, 1, 1), date(bill.year - 1, 12, 31)
    return cutoff(card, bill_on(card, bill.year - 1, card.annual_fee_month)) + timedelta(days=1), cutoff(card, bill)


def waiver_for(card, bill, today):
    """How the card did (so far) for skipping the fee on this bill. None: it has no target, or the days haven't begun."""
    if not (card.annual_fee and card.annual_fee_month and (card.waive_count or card.waive_spend)):
        return None
    start, end = waive_days(card, bill)
    return _counts(Waiver(card, start, end, today, bill=bill)) if start <= today else None


def fee_bill(card, today):
    """The fee bill that what you buy today counts towards."""
    for y in (today.year, today.year + 1, today.year + 2):
        bill = bill_on(card, y, card.annual_fee_month)
        start, end = waive_days(card, bill)
        if start <= today <= end:
            return bill
    return bill_on(card, today.year + 1, card.annual_fee_month)


def waiver(card, today):
    """The target you're working towards now. None when the card has no target (or no annual fee and month to count
    towards), or the coming fee is free anyway (the first year)."""
    if not (card.annual_fee and card.annual_fee_month and (card.waive_count or card.waive_spend)):
        return None
    bill = fee_bill(card, today)
    return None if fee_free(card, bill) else waiver_for(card, bill, today)


def card_waivers(card, today):
    """The card's own target, and those of its add-on cards the bank counts by themselves."""
    rows = [waiver(card, today)] + [waiver(c, today) for c in fee_cards(card) if fee_for(c) and fee_for(c).own_target]
    return [w for w in rows if w]


def waivers(user, today):
    """Every card in use with a target, the ones closest to their fee and still short first."""
    out = [w for c in user_cards(user, include_stopped=False) for w in card_waivers(c, today)]
    out.sort(key=lambda w: (w.done, w.end))
    return out


def waive_totals(ws):
    """(the fees skipped this year — targets reached, the fees still to win) for the dashboard's heading."""
    won = sum((w.card.annual_due for w in ws if w.done), ZERO)
    return won, sum((w.card.annual_due for w in ws if not w.done), ZERO)


def total_owed(user, today):
    """What you owe on all your cards right now (for Home)."""
    return sum((max(s.owed, ZERO) for s in states(user, today)), ZERO)


def month_starts(n, today):
    y, m = today.year, today.month
    return [date(*_step(y, m, -k), 1) for k in range(n - 1, -1, -1)]


def series(all_states, today, n=12):
    months = month_starts(n, today)
    idx = {(d.year, d.month): i for i, d in enumerate(months)}
    taken, spent, paid, fees = ([0.0] * n for _ in range(4))
    for st in all_states:
        for e in st.events:
            i = idx.get((e.date.year, e.date.month))
            if i is None or e.date > today:
                continue
            x = e.entry
            if e.kind == "pay_other":                  # one card paid another's bill: the debt only moved — just its fee is new
                fees[i] += float(x.fee)
            elif x is not None:
                if x.kind in (EntryKind.CASH, EntryKind.MERCHANT):
                    taken[i] += float(x.amount)
                    fees[i] += float(x.fee)
                elif x.kind == EntryKind.SPEND:
                    spent[i] += float(x.amount)
                elif x.kind == EntryKind.PAY:
                    if not x.from_other_card:          # (paid with another card: not money paid back, the debt moved)
                        paid[i] += float(x.amount)
                        fees[i] += float(x.fee)
                elif x.kind == EntryKind.CHARGE:
                    fees[i] += float(x.amount)
            elif e.kind in ("emi_inst", "emi_fee"):
                fees[i] += float(e.owed)
    return {"months": months, "taken": taken, "spent": spent, "paid": paid, "fees": fees}


def borrowing_cost(all_states, today):
    """The fee for taking cash out of a card (to mobile banking, or a merchant's cut), as a yearly rate:
    1.5% for a ~35-day loan ≈ 15.6% a year."""
    since = today - timedelta(days=365)
    amount = fee = weighted = ZERO
    for st in all_states:
        for e in st.events:
            x = e.entry
            if x is None or e.kind not in (EntryKind.CASH, EntryKind.MERCHANT) or not (since <= x.date <= today):
                continue
            days = (due_for(st.card, bill_for(st.card, x.date)) - x.date).days
            amount += x.amount
            fee += x.fee
            weighted += x.amount * days
    if not amount:
        return None
    days = int(weighted / amount) or 1
    rate = fee * 100 / amount
    return {"amount": amount, "fee": fee, "rate": q(rate), "days": days, "yearly": q(rate * 365 / days)}


# ── Mobile banking ───────────────────────────────────────────────────────────

def fees_for(wallet):
    try:
        return wallet.card_fees
    except MfsFees.DoesNotExist:
        return MfsFees(wallet=wallet)


def mfs_wallets(user):
    """bKash, Nagad, Rocket… — every mobile-banking wallet, and any other wallet a card has used."""
    from django.db.models import Q

    from apps.wallets.models import Wallet, WalletKind

    used = set(CardEntry.objects.filter(card__user=user, wallet__isnull=False).values_list("wallet_id", flat=True))
    return list(Wallet.objects.filter(user=user).filter(Q(kind=WalletKind.MOBILE) | Q(pk__in=used))
                .select_related("card_fees").order_by("-is_active", *serials.first("name")))


@dataclass
class MfsRow:
    wallet: object
    fees: MfsFees
    balance: Decimal = ZERO
    received: Decimal = ZERO      # from cards
    card_fee: Decimal = ZERO      # the cards' fees for sending it
    paid: Decimal = ZERO          # card bills paid from it
    pay_fee: Decimal = ZERO       # its fees for paying them
    times_in: int = 0
    times_out: int = 0
    by_card: dict = field(default_factory=dict)
    entries: list = field(default_factory=list)

    @property
    def fees_total(self):
        return self.card_fee + self.pay_fee

    def set_charges(self, book, day, limits=None):
        """Its charges in words, for the pages: what the banks take to send here, and what it takes to send on."""
        from . import charges as ch
        from .models import MoveWay

        self.limits = limits
        self.charges, self.taken = [], []
        if self.wallet.kind != "mobile":
            return
        for way in (MoveWay.BILL, MoveWay.DEBIT, MoveWay.BANK):
            c = book.charge(self.wallet, way)
            self.charges.append({"label": way.label, "text": c.text(day), "known": c.known, "url": ch.edit_url(self.wallet, way), "way": way.value})
        banks = {c.bank_id: c.bank for c in Card.objects.filter(user=self.wallet.user, is_active=True).select_related("bank")}
        for pk, bank in sorted(banks.items(), key=lambda b: (b[1] is None, str(b[1]).lower())):
            c = book.charge(self.wallet, MoveWay.IN, bank_id=pk)
            self.taken.append({"label": bank.name if bank else _("Cards with no bank"), "text": c.text(day), "known": c.known,
                               "url": ch.edit_url(self.wallet, MoveWay.IN, pk)})


def mfs_rows(user, today, only=None):
    from apps.wallets.services import balances

    held = balances(user)
    wallets = mfs_wallets(user)
    if only is not None:
        wallets = [w for w in wallets if w.pk == only.pk] or [only]
    rows = {w.pk: MfsRow(w, fees_for(w), held.get(w.pk, w.opening_balance)) for w in wallets}
    qs = CardEntry.objects.filter(card__user=user, wallet_id__in=list(rows), date__lte=today).select_related("card")
    for x in qs:
        r = rows[x.wallet_id]
        r.entries.append(x)
        c = r.by_card.setdefault(x.card_id, {"card": x.card, "received": ZERO, "paid": ZERO, "fees": ZERO})
        if x.kind == EntryKind.CASH:
            r.received += x.amount
            r.card_fee += x.fee
            r.times_in += 1
            c["received"] += x.amount
            c["fees"] += x.fee
        elif x.kind == EntryKind.PAY:
            r.paid += x.amount
            r.pay_fee += x.fee
            r.times_out += 1
            c["paid"] += x.amount
            c["fees"] += x.fee
    return list(rows.values())


# ── Merchants: card → merchant (QR) → money back ─────────────────────────────

@dataclass
class MerchantRow:
    merchant: Merchant
    given: Decimal = ZERO       # paid to them by card, all time
    cut: Decimal = ZERO         # what they kept
    returned: Decimal = ZERO    # handed back into a wallet
    bills: Decimal = ZERO       # card bills they paid for you
    needed_by: date = None      # the pay-by date of the bill the oldest money still with them is on
    needed_card: Card = None
    last: date = None
    days: int = None            # to needed_by (− once it's past)
    moves: list = field(default_factory=list)   # (date, ±amount, kind, object) newest first, with .balance

    @property
    def owed(self):
        return self.given - self.cut - self.returned - self.bills

    @property
    def back(self):
        return self.returned + self.bills

    @property
    def took(self):
        """The cut they took last, in %, when it isn't the one saved with them (as last_merchant_rate, from what is here already)."""
        since = self.merchant.agreed()[1]
        rate = next((x.fee_rate for m in self.moves if m["kind"] == "card" and (x := m["obj"]).fee_rate is not None
                     and (not since or (x.created_at >= since and x.date >= timezone.localdate(since)))), None)
        return rate if rate is not None and Decimal(rate) != self.merchant.cut_now else None

    @property
    def owed_abs(self):
        return abs(self.owed)


def merchant_rows(user, today, only=None, exclude=None):
    """Each merchant: what they still owe you (paid by card − their cut − what came back), and by when you need it
    (the pay-by date of the card bill the oldest unreturned money is on). Owed most first.
    `exclude`: the pk of a card entry being edited — as if it weren't there."""
    ms = Merchant.objects.filter(user=user)
    if only is not None:
        ms = ms.filter(pk=only.pk)
    rows = {m.pk: MerchantRow(m) for m in ms}
    if not rows:
        return []
    entries = CardEntry.objects.filter(card__user=user, merchant_id__in=list(rows), date__lte=today).exclude(pk=exclude) \
        .select_related("card", "merchant")
    outs = {pk: [] for pk in rows}
    for x in entries:
        r = rows[x.merchant_id]
        if x.kind == EntryKind.MERCHANT:
            r.given += x.amount
            r.cut += x.fee
            outs[x.merchant_id].append(x)
            r.moves.append((x.date, x.created_at, x.amount - x.fee, "card", x))
        elif x.kind == EntryKind.PAY:
            r.bills += x.amount
            r.moves.append((x.date, x.created_at, -x.amount, "bill", x))
        r.last = max(r.last or x.date, x.date)
    for b in MerchantReturn.objects.filter(merchant_id__in=list(rows), date__lte=today).select_related("wallet", "for_card"):
        r = rows[b.merchant_id]
        r.returned += b.amount
        r.moves.append((b.date, b.created_at, -b.amount, "back", b))
        r.last = max(r.last or b.date, b.date)
    for pk, r in rows.items():
        left = r.back                                  # what came back pays off the oldest money first
        for x in sorted(outs[pk], key=lambda x: (x.date, x.pk)):
            due = x.amount - x.fee
            if left >= due:
                left -= due
                continue
            r.needed_by, r.needed_card = due_for(x.card, bill_for(x.card, x.date)), x.card
            r.days = (r.needed_by - today).days
            break
        r.moves.sort(key=lambda m: (m[0], m[1]))      # by date, then in the order they were recorded
        bal, moves = ZERO, []
        for when, _at, amount, kind, obj in r.moves:
            bal += amount
            moves.append({"date": when, "amount": amount, "kind": kind, "obj": obj, "balance": bal, "balance_abs": abs(bal)})
        r.moves = list(reversed(moves))
    return sorted(rows.values(), key=lambda r: (not r.merchant.is_active and r.owed <= 0, -r.owed, r.merchant.name.lower()))


@dataclass
class OpenMoney:
    """Money paid to a merchant by card that hasn't come back yet: what's left of one payment, and by when you need it."""
    entry: CardEntry
    left: Decimal           # what's still with them of it (after their cut, and after what came back — oldest first)
    needed_by: date         # the pay-by date of the card bill it's on
    bill: date              # that bill

    @property
    def card(self):
        return self.entry.card

    @property
    def days(self):
        """From the day they got it to the day it's needed (the card's interest-free time for it)."""
        return (self.needed_by - self.entry.date).days


def merchant_open(row):
    """The payments a merchant still holds money of, oldest first ([OpenMoney]). `row`: a MerchantRow."""
    left = row.back
    out = []
    for when, _at, _amount, kind, x in sorted(((m["date"], m["obj"].created_at, m["amount"], m["kind"], m["obj"]) for m in row.moves
                                                if m["kind"] == "card"), key=lambda t: (t[0], t[4].pk)):
        due = x.amount - x.fee
        if left >= due:
            left -= due
            continue
        bill = bill_for(x.card, x.date)
        out.append(OpenMoney(x, due - left, due_for(x.card, bill), bill))
        left = ZERO
    return out


def merchants_owed(user, today):
    """What merchants still owe you back (for Home and Zakat)."""
    return sum((max(r.owed, ZERO) for r in merchant_rows(user, today)), ZERO)


def merchant_owed(merchant, today):
    rows = merchant_rows(merchant.user, today, only=merchant)
    return rows[0].owed if rows else ZERO


def keep_paisa(merchant, today):
    """When all a merchant still owes is under ৳1 — the paisa they keep when they hand back a round amount — it's part
    of their cut: added to the cut on their latest card payment, so no "they owe you ৳0.03" is left. Only the cut moves
    (what the card owes is the amount paid by card). Returns what was moved, or 0."""
    left = merchant_owed(merchant, today)
    if not ZERO < left < 1:
        return ZERO
    e = CardEntry.objects.filter(merchant=merchant, kind=EntryKind.MERCHANT, date__lte=today).order_by("-date", "-id").first()
    if e is None:
        return ZERO
    CardEntry.objects.filter(pk=e.pk).update(fee=e.fee + left)
    return left


def last_merchant_rate(merchant):
    """The cut they took last — since the one agreed with them began (Merchant.agreed); None: none since."""
    rows = CardEntry.objects.filter(merchant=merchant, kind=EntryKind.MERCHANT, fee_rate__isnull=False)
    if (since := merchant.agreed()[1]):                      # (one from before it, written down later, isn't their new cut)
        rows = rows.filter(created_at__gte=since, date__gte=timezone.localdate(since))
    return rows.order_by("-date", "-id").values_list("fee_rate", flat=True).first()


def merchant_rate(merchant):
    """What they take now, in %: the last cut, else the one saved with them."""
    rate = last_merchant_rate(merchant)
    return Decimal(merchant.cut_now if rate is None else rate)


# ── Paying: which way costs least ────────────────────────────────────────────

@dataclass
class Route:
    wallet: object
    route: str
    rate: Decimal
    fee: Decimal
    balance: Decimal
    known: bool = True        # the charge has been set, or was charged before
    text: str = ""            # the charge in words

    @property
    def enough(self):
        return self.balance >= 0

    @property
    def short(self):
        """How much more the wallet needs for this (balance here is what would be left after paying)."""
        return max(-self.balance, ZERO)

    @property
    def label(self):
        return dict(PayRoute.choices)[self.route]


def pay_routes(user, amount, limit=4, card=None, book=None, held=None):
    """Every way you could pay `amount` of `card`'s bill, cheapest first (ties: the wallet that has the money). A way
    whose charge isn't known comes after the ones that are: it isn't free just because nobody typed it in."""
    from apps.wallets.models import Wallet, WalletKind
    from apps.wallets.services import balances

    from .charges import ROUTE_OF, WAY_OF, Book

    held, book = balances(user) if held is None else held, book or Book(user)
    out = []
    for w in Wallet.objects.filter(user=user, is_active=True):
        bal = held.get(w.pk, w.opening_balance)
        if w.kind != WalletKind.MOBILE:
            out.append(Route(w, PayRoute.DIRECT, ZERO, ZERO, bal - amount))
            continue
        for way in WAY_OF.values():
            charge = book.charge(w, way, card)
            if not charge.allowed or (way == "debit" and charge.source != "rule"):      # a debit card: only once it has its own charge
                continue
            fee = book.fee(w, way, amount, card=card)
            out.append(Route(w, ROUTE_OF[way], charge.rate_on(timezone.localdate()), fee, bal - amount - fee, charge.known, charge.text()))
    out.sort(key=lambda r: (not r.enough, not r.known, r.fee, -r.balance))
    return out[:limit]


@dataclass
class CardRoute:
    """Paying a bill with another card: its fee, and whether it has the room."""
    card: Card
    rate: Decimal
    fee: Decimal
    free: Decimal = None       # free on it now (None: no limit set)
    amount: Decimal = ZERO

    @property
    def enough(self):
        return self.free is None or self.free >= self.amount + self.fee

    @property
    def free_after(self):
        return None if self.free is None else self.free - self.amount - self.fee


def card_rate(card):
    """The fee to pay a bill with `card`: what was used last time, else the card's fee for sending money out."""
    last = CardEntry.objects.filter(from_card=card, route=PayRoute.CARD, fee_rate__isnull=False).order_by("-date", "-id") \
        .values_list("fee_rate", flat=True).first()
    return card.transfer_fee_rate if last is None else last


def card_routes(user, card, amount, today):
    """Your other cards that could pay `amount` of this card's bill — ones with the room first, then the cheapest."""
    out = []
    for c in user_cards(user, include_stopped=False).filter(lost_on__isnull=True, close_asked__isnull=True).exclude(pk=card.pk):
        rate = card_rate(c)
        out.append(CardRoute(c, rate, q(amount * rate / 100), free_limit(c, today), amount))
    out.sort(key=lambda r: (not r.enough, r.fee, -(r.free if r.free is not None else Decimal("1e12"))))
    return out


def rate_guide(card, user, book=None, held=None):
    """For the entry forms: each wallet's charges with this card (charges.Charge.js), by what's done with it."""
    from apps.wallets.models import Wallet, WalletKind

    from .charges import ROUTE_OF, WAY_OF, Book

    book, held, out = book or Book(user), held or {}, {}
    for w in Wallet.objects.filter(user=user):
        mobile = w.kind == WalletKind.MOBILE
        one = {"mobile": mobile, "cash": book.js(w, "in", card), "active": w.is_active}
        if w.pk in held:
            one["bal"] = float(held[w.pk])
        if mobile:
            for way in WAY_OF.values():
                one[ROUTE_OF[way]] = book.js(w, way, card)
            one["pays"] = one[PayRoute.MFS_BILL]["ok"]
        else:
            one["cash"].pop("url", None)
        out[str(w.pk)] = one
    return out


# ── For the rest of the app: wallets, Home, Upcoming, the money report ─────

def wallet_moves(user, only=None):
    """(date, wallet id, amount ±, title, detail, url) for card money that went through a wallet."""
    qs = CardEntry.objects.filter(card__user=user, wallet__isnull=False, kind__in=[EntryKind.CASH, EntryKind.PAY]).select_related("card")
    if only is not None:
        qs = qs.filter(wallet_id=only)
    for x in qs:
        url = reverse("card_entry_detail", args=[x.pk])
        if x.kind == EntryKind.CASH:
            yield x.date, x.wallet_id, x.amount, _("From card %(card)s") % {"card": x.card}, x.note, url
        else:
            detail = " · ".join(t for t in (_("incl. %(fee)s fee") % {"fee": money(x.fee)} if x.fee else "", x.note) if t)
            yield x.date, x.wallet_id, -(x.amount + x.fee), _("Card bill: %(card)s") % {"card": x.card}, detail, url
    backs = MerchantReturn.objects.filter(merchant__user=user, wallet__isnull=False).select_related("merchant")
    if only is not None:
        backs = backs.filter(wallet_id=only)
    for b in backs:
        yield b.date, b.wallet_id, b.amount, _("Back from %(merchant)s") % {"merchant": b.merchant}, b.note, reverse("card_merchant_detail", args=[b.merchant_id])
    settles = AddonSettle.objects.filter(addon__card__user=user, wallet__isnull=False).select_related("addon")
    if only is not None:
        settles = settles.filter(wallet_id=only)
    for x in settles:                            # a family member paid back what they spent on their add-on card
        yield (x.date, x.wallet_id, x.amount, _("Paid back by %(name)s") % {"name": x.addon.name}, x.note,
               reverse("card_addon_statement", args=[x.addon_id]) + f"?month={x.month:%Y-%m}")


def wallet_querysets(user):
    """(queryset, amount expression, sign) — summed by the database for wallet balances."""
    base = CardEntry.objects.filter(card__user=user)
    return [
        (base.filter(kind=EntryKind.CASH), "amount", 1),
        (base.filter(kind=EntryKind.PAY), F("amount") + F("fee"), -1),
        (MerchantReturn.objects.filter(merchant__user=user), "amount", 1),
        (AddonSettle.objects.filter(addon__card__user=user), "amount", 1),
    ]


def due_items(user, today):
    """Card bills to pay, for Home's "needs attention" and Upcoming money."""
    out = []
    for st in states(user, today):
        b = st.to_pay
        if b:
            out.append({"state": st, "bill": b})
    out.sort(key=lambda r: r["bill"].due)
    return out


def money_out_querysets(user):
    """What counts as money spent: things bought on a card, bank charges (amount) and every fee (fee). A purchase
    written down as bazar or as an expense and paid by card (paid_by_card.py) is spent there — counted once, not here too."""
    base = CardEntry.objects.filter(card__user=user)
    return (base.filter(kind__in=[EntryKind.SPEND, EntryKind.CHARGE], bazar__isnull=True, expense__isnull=True),
            base.filter(fee__gt=0))


def money_in_querysets(user):
    """What counts as money in from the cards: family members paying you back for their add-on card (AddonSettle)."""
    return AddonSettle.objects.filter(addon__card__user=user)


def totals_between(user, start, end):
    spend, fees = money_out_querysets(user)

    def s(qs, f):
        return qs.filter(date__gte=start, date__lte=end).aggregate(t=Sum(f))["t"] or ZERO

    return s(spend.filter(kind=EntryKind.SPEND), "amount"), s(spend.filter(kind=EntryKind.CHARGE), "amount") + s(fees, "fee")


# ── Reward points ────────────────────────────────────────────────────────────

def earns_points(card, x, credits=()):
    """The points record `x` earns (+) or takes back (−): each purchase — and merchant (QR / POS) payment, if the bank
    counts them — at the card's rate for each ৳100, rounded down per purchase as banks do. A refund takes its share back."""
    if not card.points_per:
        return 0
    kinds = (EntryKind.SPEND, EntryKind.MERCHANT) if card.points_on_qr else (EntryKind.SPEND,)
    if x.kind in kinds:
        return int(x.amount * card.points_per / 100)
    if x.kind == EntryKind.REFUND and x.pk not in credits:      # (a bill credit paid with points takes none back)
        return -int(x.amount * card.points_per / 100)
    return 0


POINTS_SOON_DAYS = 90          # points going within this many days are shown (and warned about from 30 days)


def points_expiry(card, earned_on):
    """The last day points earned on `earned_on` can be used (None: they never go) — the end of the month,
    points_expire_months after the month earned in (36: earned in Jan 2024, the last day is 31 Dec 2026)."""
    n = card.points_expire_months
    if not n:
        return None
    m = earned_on.month - 1 + n - 1
    return _month_end(earned_on.year + m // 12, m % 12 + 1)


@dataclass
class PointsState:
    """A card's reward points now."""
    card: Card
    balance: int = 0
    earned: int = 0           # from purchases, all time (since the card was added)
    year: int = 0             # …of it, this calendar year
    used: int = 0             # used for credits, vouchers, miles
    expired: int = 0          # gone unused, past their last day (only if the card says points expire)
    moves: list = field(default_factory=list)    # PointsMove, newest first
    lots: list = field(default_factory=list)     # [last day, points] still there, oldest first (last day None: no end)
    gone: list = field(default_factory=list)     # (last day, points) of each lot that went unused
    today: date = None

    @property
    def worth(self):
        """What the points are worth in taka, if the card says what a point is worth."""
        return self.taka(max(self.balance, 0))

    def taka(self, n):
        v = self.card.points_value
        return q(Decimal(n) * v) if v else None

    @property
    def next_expiry(self):
        """(last day, points) of the next points to go, or None."""
        for last, n in self.lots:
            if last and n > 0:
                return last, n
        return None

    @property
    def soon(self):
        """The next points to go, if within POINTS_SOON_DAYS: {"date", "points", "days", "worth"}."""
        nx = self.next_expiry
        if not nx or (nx[0] - self.today).days > POINTS_SOON_DAYS:
            return None
        return {"date": nx[0], "points": nx[1], "days": (nx[0] - self.today).days, "worth": self.taka(nx[1])}


def points_state(card, today):
    """Walk the points as the bank does: each lot earned lasts until its last day (points_expiry), and points used —
    or taken back by a refund, or a correction down — come off the oldest lot first."""
    moves = rows_of(card, "points_moves", card.points_moves.all)
    st = PointsState(card, moves=[m for m in moves if m.date <= today], today=today)
    entries = [x for x in _entries(card) if x.date <= today]
    credits = {m.credit_id for m in moves if m.credit_id}
    events = [(card.opening_date, card.points_opening)] if card.points_opening else []
    for x in entries:
        n = earns_points(card, x, credits)
        if n:
            events.append((x.date, n))
            st.earned += n
            if x.date.year == today.year:
                st.year += n
    events += [(m.date, m.change) for m in st.moves if m.change]
    st.used = sum(m.points for m in st.moves if m.kind == PointsMove.USE)
    lots, short = [], 0               # short: points taken before there were any to take (the next ones earned make it up)

    def expire(before):
        while lots and lots[0][0] and lots[0][0] < before:
            last, n = lots.pop(0)
            st.expired += n
            st.gone.append((last, n))

    for d, n in sorted(events, key=lambda t: (t[0], t[1] < 0)):      # on a day: what's earned, then what's used
        expire(d)
        if n > 0:
            paid = min(n, short)
            short, n = short - paid, n - paid
            if n:
                last = points_expiry(card, d)
                if lots and lots[-1][0] == last:
                    lots[-1][1] += n
                else:
                    lots.append([last, n])
        else:
            n = -n
            while n and lots:
                take = min(n, lots[0][1])
                lots[0][1] -= take
                n -= take
                if not lots[0][1]:
                    lots.pop(0)
            short += n
    expire(today)
    st.lots = lots
    st.balance = sum(n for _l, n in lots) - short
    return st


def points_states(user, today):
    """Every card of this person that counts reward points, most points first."""
    out = [points_state(c, today) for c in Card.objects.filter(user=user, points_per__isnull=False).prefetch_related("points_moves")]
    return sorted(out, key=lambda p: (not p.card.is_active, -p.balance))


# ── A bill against the bank's statement ──────────────────────────────────────

@dataclass
class CheckRow:
    key: str                  # total · min_due · due · usd
    label: str
    app: object               # what the app worked out
    bank: object              # what the statement says (None: not typed)
    diff: object = None       # bank − app (a number), or the days between the dates

    @property
    def ok(self):
        return self.bank is None or not self.diff


def check_bill(card, b, chk):
    """The app's bill `b` against the bank's figures `chk` (a BillCheck, saved or not): a row for each figure typed."""
    rows = [CheckRow("total", _("Total amount due"), b.closing, chk.total, q(chk.total - b.closing))]
    if chk.min_due is not None:
        rows.append(CheckRow("min_due", _("Minimum amount due"), b.min_due, chk.min_due, q(chk.min_due - b.min_due)))
    if chk.due is not None:
        rows.append(CheckRow("due", _("Payment due date"), b.due, chk.due, (chk.due - b.due).days))
    if chk.usd is not None and card.has_usd:
        rows.append(CheckRow("usd", _("Dollar part (USD)"), b.usd, chk.usd, q(chk.usd - b.usd)))
    for r in rows:                             # within a taka (or 5 cents): rounding, not a difference
        if r.key != "due" and r.diff is not None and abs(r.diff) < (Decimal("0.05") if r.key == "usd" else 1):
            r.diff = ZERO
    return rows


CHECK_WITHIN_DAYS = 20        # a bill is offered for checking against the bank's statement this long after it's made
STATEMENT_WAIT_DAYS = 3       # …and reminded of once the statement has had time to come (most banks email it in 1–3 days)


def bill_to_check(st, today, checks=None, wait=0):
    """The newest bill of CardState `st` if it's not checked against the bank's statement yet: made `wait` to
    CHECK_WITHIN_DAYS days ago, and not zero. None otherwise."""
    b = st.bills[-1] if st.bills else None
    if not b or b.closing == 0 or not wait <= (today - b.date).days <= CHECK_WITHIN_DAYS:
        return None
    checks = last_checks(st.card) if checks is None else checks
    return None if b.date in checks else b


def last_checks(card):
    """{bill date: its latest BillCheck}."""
    out = {}
    for c in rows_of(card, "bill_checks", card.bill_checks.all):          # newest first
        out.setdefault(c.bill_date, c)
    return out


# ── An expense category merged into another ──────────────────────────────────

def move_category(user, source, into):
    """Expense categories are the cards' "What for?" too: when `source` is merged into `into` (None: General), the card
    records, their split parts and repeating purchases move with it, and so do the caps on it — yours (CardCap) and each
    family member's (AddonCap) — unless `into` already has its own, which is kept (the same rule as budgets)."""
    from collections import defaultdict

    from .models import AddonCap, CardCap, CardRepeat, CardSplit

    CardEntry.objects.filter(card__user=user, category=source).update(category=into)
    CardRepeat.objects.filter(card__user=user, category=source).update(category=into)
    CardSplit.objects.filter(entry__card__user=user, category=source).update(category=into)
    parts = defaultdict(list)                  # a split with both categories in it: one part now, their amounts added
    for s in CardSplit.objects.filter(entry__card__user=user, category=into).order_by("id"):
        parts[s.entry_id].append(s)
    for rows in parts.values():
        if len(rows) > 1:
            rows[0].amount = sum((r.amount for r in rows), ZERO)
            rows[0].save(update_fields=["amount"])
            CardSplit.objects.filter(pk__in=[r.pk for r in rows[1:]]).delete()
    if into is None:
        return                                 # General has no caps: theirs go with the category
    if not CardCap.objects.filter(user=user, category=into).exists():
        CardCap.objects.filter(user=user, category=source).update(category=into)
    for cap in AddonCap.objects.filter(addon__card__user=user, category=source):
        if not AddonCap.objects.filter(addon=cap.addon_id, category=into).exists():
            cap.category = into
            cap.save(update_fields=["category"])
