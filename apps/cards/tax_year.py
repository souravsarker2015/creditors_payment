"""The cards for an income tax return (cards/tax_year.html): what each one owed on 30 June, and what was bought with it in that income year.

An income year is 1 July to 30 June. What's owed on a card on the last day is a debt in the statement of assets and liabilities; what was
bought is part of what the family lived on. The page gives the figures from the records here, and says to hold them beside the bank's own
statement: it doesn't work out any tax.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from . import services as sv
from .models import Card, EntryKind

ZERO = Decimal(0)
YEARS = 6                        # as far back as it's offered


@dataclass
class Row:
    card: Card
    owed: Decimal = None         # in taka on the last day, its dollars too; None: the card wasn't in the app yet
    usd: Decimal = ZERO          # …the dollars in it
    bought: Decimal = ZERO       # less what was refunded
    bank: Decimal = ZERO         # interest, fees and VAT the bank took


@dataclass
class Year:
    end: int                     # the year of its 30 June
    rows: list = field(default_factory=list)

    @property
    def first(self):
        return date(self.end - 1, 7, 1)

    @property
    def last(self):
        return date(self.end, 6, 30)

    @property
    def owed(self):
        return sum((max(r.owed, ZERO) for r in self.rows if r.owed is not None), ZERO)

    @property
    def bought(self):
        return sum((r.bought for r in self.rows), ZERO)

    @property
    def bank(self):
        return sum((r.bank for r in self.rows), ZERO)

    @property
    def unknown(self):
        """Cards whose records here begin after the last day."""
        return [r for r in self.rows if r.owed is None]


def years(user, today):
    """The income years that are over and that the cards were here for, the latest first."""
    first = min((c.opening_date for c in Card.objects.filter(user=user).only("opening_date")), default=None)
    if first is None:
        return []
    last = today.year if today >= date(today.year, 7, 1) else today.year - 1
    return [y for y in range(last, last - YEARS, -1) if date(y, 6, 30) >= first]


BANK = ("interest", "late", "annual", "vat", "foreign", "other", "emi_interest", "emi_fee", "card_fee", "card_pay_fee")


def look(user, end):
    out = Year(end)
    for c in Card.objects.filter(user=user).select_related("bank"):
        if c.opening_date > out.last:
            if c.opened_on is None or c.opened_on <= out.last:          # it may have been yours already: only the bank's statement knows
                out.rows.append(Row(c))
            continue
        st = sv.card_state(c, out.last)
        r = Row(c, st.owed, st.usd.owed if st.usd else ZERO)
        for e in st.events:
            if e.entry is not None and out.first <= e.date <= out.last and e.kind in ("spend", "refund"):
                r.bought += e.entry.amount if e.entry.kind == EntryKind.SPEND else -e.entry.amount
        cost = sv.costs(st.events, out.first, out.last)
        r.bank = sum((getattr(cost, k) for k in BANK), ZERO)
        if r.owed or r.bought or r.bank or (c.is_active and not c.closed_on):
            out.rows.append(r)
    return out
