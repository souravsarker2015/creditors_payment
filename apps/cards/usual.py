"""Everyday card shopping in the pay plan: groceries, bills, petrol… bought on the cards month after month.

Without it the plan pays back what's on the cards today as if no card were ever used again, so "cards clear by" comes out too
early for anyone who shops with them. Counted only when you say so (card_plan["usual"]["amount"], taka a month): the plan page
offers what you've really been spending (habit), and shows what it changes first.

In the plan (plan.simulate) each month's shopping lands on its card's bill (bills) and is paid like any other. The room it
takes on the card is kept free from the start (the second thing `bills` returns), so no step through another card can use it: with
the shopping, the card still never passes its limit. "Clear" then means: everything but that month's shopping is paid.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from statistics import median

from . import services as sv
from .models import EntryKind

ZERO = Decimal(0)
LEAST_DAYS = 21          # shorter than this says too little about a month
LEAST_COUNT = 4          # …and so do fewer purchases
BIG = Decimal(5000)      # a purchase over this and BIG_TIMES the usual one is a one-off (a phone, a fridge): not everyday
BIG_TIMES = 10
QUIET_DAYS = 90          # "No thanks": not offered again for this long
MONTH = Decimal(30)
SHORTEST = Decimal(28)   # …and February's, for the room to keep free


def amount_from(data):
    """What you said to count a month (0: nothing)."""
    x = (data or {}).get("usual")
    try:
        return max(Decimal(str((x if isinstance(x, dict) else {}).get("amount") or 0)), ZERO)
    except ArithmeticError:
        return ZERO


def quiet(data, today):
    """You said "No thanks" lately."""
    x = (data or {}).get("usual")
    until = (x if isinstance(x, dict) else {}).get("no")
    return isinstance(until, str) and until > (today - timedelta(days=QUIET_DAYS)).isoformat()


def look_days():
    from apps.accounts.models import ServerSettings

    return max(ServerSettings.current().usual_days, LEAST_DAYS)


@dataclass
class Habit:
    """What you've put on the cards lately, as a month's worth."""
    month: Decimal               # taka a month, in whole hundreds
    days: int                    # worked out from this many days
    count: int                   # purchases
    cards: dict = field(default_factory=dict)      # card pk → what was bought on it in those days
    left_out: list = field(default_factory=list)   # one-off big purchases not counted: [CardEntry], the biggest first


def _bought(states, first, last):
    """[(Card, Event)] — purchases (with their foreign fee) and refunds in those days, without what was turned into EMI."""
    out = []
    for st in states:
        emi = {e.plan.amount for e in st.events if e.kind == "emi_move"}        # the plan has its installments already
        out += [(st.card, e) for e in st.events if e.entry is not None and first <= e.date <= last and e.owed not in emi
                and e.kind in (EntryKind.SPEND, EntryKind.REFUND)]
    return out


def big_from(amounts):
    """Above this, a purchase is a one-off. `amounts`: of the purchases it's one of."""
    return max(median(amounts) * BIG_TIMES, BIG) if amounts else BIG


def habit(states, today, days=None):
    """Habit — or None: too little bought, or too few days, to say anything about a month."""
    days = days or look_days()
    rows = _bought(states, today - timedelta(days=days - 1), today)
    buys = [e for _c, e in rows if e.owed > 0]
    if len(buys) < LEAST_COUNT:
        return None
    seen = (today - min(e.date for st in states for e in st.events if e.entry is not None and e.date <= today)).days + 1
    span = min(days, seen)                         # records that begin later than that: only the days there are
    if span < LEAST_DAYS:
        return None
    big = big_from([e.owed for e in buys])
    out = Habit(ZERO, span, 0)
    for c, e in rows:
        if abs(e.owed) > big:
            if e.owed > 0:
                out.left_out.append(e.entry)
            continue
        out.cards[c.pk] = out.cards.get(c.pk, ZERO) + e.owed
        out.count += e.owed > 0
    out.cards = {pk: a for pk, a in out.cards.items() if a > 0}
    out.month = (sum(out.cards.values(), ZERO) * MONTH / span / 100).quantize(Decimal(1)) * 100
    out.left_out.sort(key=lambda e: -e.amount)
    return out if out.month >= 100 and out.count >= LEAST_COUNT else None


def shares(states, today, amount):
    """{card pk: taka a month} — `amount` on the cards as you've been using them; with no record of that, on the card with
    the most room. Only cards something new can go on."""
    use = {st.card.pk: st for st in states if st.card.usable}
    if not use or amount <= 0:
        return {}
    h = habit(states, today)
    got = {pk: a for pk, a in (h.cards if h else {}).items() if pk in use}
    if not got:
        best = max(use.values(), key=lambda st: (st.available is not None, st.available or ZERO))
        return {best.card.pk: amount}
    total, left, out = sum(got.values(), ZERO), amount, {}
    order = sorted(got, key=lambda pk: -got[pk])
    for pk in order[1:]:
        out[pk] = (amount * got[pk] / total).quantize(Decimal(1))
        left -= out[pk]
    out[order[0]] = left                           # the paisa of the division with the most used card: they add up to `amount`
    return {pk: a for pk, a in out.items() if a > 0}


def bills(states, today, end, per_card):
    """([PlanBill] the shopping still to come on each bill due before `end`, by pay-by date; {card pk: the room to keep free}).

    The next bill gets what's left of the month: no more than the days left are worth, nor than what's not been spent yet.
    Kept free: the most of it that can be owed at one time — from a bill day until the pay-by date of the bill after it."""
    from .plan import PlanBill

    out, keep = [], {}
    for st in states:
        a = per_card.get(st.card.pk)
        if not a:
            continue
        c, s = st.card, st.next_bill
        last = sv.cutoff(c, s)
        since = sv.cutoff(c, sv.bill_before(c, s))
        spent = sum((e.owed for _c, e in _bought([st], since + timedelta(days=1), today) if e.owed <= a), ZERO)     # a one-off bigger than that isn't part of it
        now = min(max(a - spent, ZERO), a * max((last - today).days, 0) / MONTH).quantize(Decimal(1))
        gap = 0
        while sv.due_for(c, s) < end:
            if now > 0:
                out.append(PlanBill(c, s, sv.due_for(c, s), now, usual=now))
            gap = max(gap, (sv.due_for(c, s) - s).days)
            now, s = a, sv.bill_after(c, s)
        keep[c.pk] = (a + a * gap / SHORTEST).quantize(Decimal(1), rounding="ROUND_CEILING")
    return sorted(out, key=lambda b: (b.due, b.date)), keep
