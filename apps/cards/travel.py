"""Before you travel: what your cards need before you leave (cards/travel.html).

Two dates are all it asks. Nothing is saved: the dates stay in the page's address, the ticks of the list on the phone. Bills to
pay while you're away come from services.states; the next bill's amount is what's on it so far, so the page says "so far".
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from . import care
from . import services as sv
from .models import AutoPay

ZERO = Decimal(0)
BACK = 3                     # days after coming home: a bill due then is easily forgotten too
LONGEST = 180                # days: a longer stay isn't a trip
SOON = 60                    # days after coming home: a card that ends by then is worth a word


def read_dates(data, today):
    """(from, to, what's wrong with them: "" | "order" | "long" | "past"). (None, None, "") until both are there."""
    def one(name):
        try:
            return date.fromisoformat((data.get(name) or "").strip())
        except ValueError:
            return None

    first, last = one("from"), one("to")
    if first is None or last is None:
        return first, last, ""
    if last < first:
        return first, last, "order"
    if last < today:
        return first, last, "past"
    return first, last, "long" if (last - first).days > LONGEST else ""


@dataclass
class Bill:
    """One bill whose last day comes before you're settled at home again."""
    card: object
    due: date
    amount: Decimal              # left to pay, or on it so far
    made: date = None            # not made yet: the day it will be
    when: str = "away"           # late · before · away · after (within BACK days of coming home)

    @property
    def auto(self):
        """The bank takes it all by itself."""
        return self.card.auto_pay == AutoPay.FULL

    @property
    def auto_min(self):
        return self.card.auto_pay == AutoPay.MIN


@dataclass
class Take:
    """One card in your pocket."""
    card: object
    ends: date = None
    ends_when: str = ""          # before (you're home) · soon after · ""
    usd: object = None           # services.UsdState
    lounge: object = None
    free: Decimal = None         # taka free on it now
    best: bool = False           # the one to pay with abroad

    @property
    def tone(self):
        return "critical" if self.ends_when == "before" else "warn" if self.ends_when else "good"


@dataclass
class Trip:
    first: date
    last: date
    abroad: bool
    bills: list = field(default_factory=list)
    later: list = field(default_factory=list)      # cards with one more bill due that isn't counted yet
    merchants: list = field(default_factory=list)  # services.MerchantRow with your money
    cards: list = field(default_factory=list)
    quota: object = None
    new_year: bool = False                         # the trip goes on into another year: the dollar quota starts again

    @property
    def days(self):
        return (self.last - self.first).days + 1

    @property
    def to_pay(self):
        """What to put aside or pay before leaving: not what the bank takes by itself."""
        return sum((b.amount for b in self.bills if not b.auto), ZERO)

    @property
    def held(self):
        return sum((m.owed for m in self.merchants), ZERO)

    @property
    def short_numbers(self):
        """Banks saved with a short number (16221), which doesn't work from another country."""
        return sorted({t.card.bank.name for t in self.cards if t.card.bank and 0 < len(t.card.bank.tel.lstrip("+")) <= 6})

    @property
    def no_number(self):
        return sorted({t.card.bank.name for t in self.cards if t.card.bank and not t.card.bank.tel})


def _when(due, today, first, last):
    return "late" if due < today else "before" if due < first else "away" if due <= last else "after"


def _bills(st, today, first, last):
    """(the bills due until just after the trip, is there one more that nothing is known of yet?)"""
    out, end = [], last + timedelta(days=BACK)
    b = st.to_pay
    if b and b.due <= end:
        out.append(Bill(st.card, b.due, b.left, None, _when(b.due, today, first, last)))
    new = st.next_new + st.coming_sum                    # with the repeating purchases it still gets
    if st.next_due <= end and new > 0:
        out.append(Bill(st.card, st.next_due, new, st.next_bill, _when(st.next_due, today, first, last)))
    after = sv.due_for(st.card, sv.bill_after(st.card, st.next_bill))
    return out, after <= end or (st.next_due <= end and new <= 0)          # nothing on the next one yet: it can still get something


def plan(user, today, first, last, abroad):
    t = Trip(first, last, abroad, new_year=first.year != last.year or today.year != last.year)
    for st in sv.states(user, today):
        rows, more = _bills(st, today, first, last)
        t.bills += rows
        if more and st.card.usable:
            t.later.append(st.card)
        if not st.card.usable:
            continue
        ends = sv.last_day(st.card)
        t.cards.append(Take(st.card, ends, "" if ends is None or ends > last + timedelta(days=SOON) else "before" if ends < last else "soon",
                            st.usd, care.lounge(st.card, today), st.available))
    t.bills.sort(key=lambda b: (b.due, b.card.pk))
    t.merchants = [m for m in sv.merchant_rows(user, today) if m.owed >= 1]
    if abroad:
        t.cards.sort(key=lambda c: (c.ends_when == "before", not c.card.has_usd, c.card.usd_fee_rate if c.card.usd_fee_rate is not None else 99,
                                    -((c.usd.free if c.usd else None) or ZERO)))
        good = [c for c in t.cards if c.card.has_usd and c.ends_when != "before" and c.usd and (c.usd.free is None or c.usd.free > 0)]
        if good:
            good[0].best = True
        t.quota = sv.quota_state(user, today)
    return t
