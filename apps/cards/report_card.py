"""A merchant's report card for a year: how often they gave the money by the day they said, how long they take, and what they cost.

Every payment to them made in that year counts, whenever its money came back:
  · kept:   all of it back by the day they said (promise.py). The day, not the hour: money is written down by day
  · missed: back after that day, or that day is over and it isn't back; and each earlier time they gave and missed before
            giving a new one (CardEntry.back_missed)
  · a time still to come counts neither way
What came back — money, or a bill they paid — settles the oldest payment first, like services.merchant_open.

Cost: their cut, also for every ৳100 that reached you (a cut of ৳1.50 on ৳100 leaves ৳98.50: ৳1.52), so merchants compare fairly;
and what the same money would have cost with the cheapest of the others — one used that year, or their saved cut.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from . import services as sv
from . import turnaround as tr
from .models import CardEntry, EntryKind

ZERO = Decimal(0)
ONE = Decimal(1)
GOOD, FAIR = 90, 60      # % of the times kept


def tone_of(pct):
    return "muted" if pct is None else "good" if pct >= GOOD else "warn" if pct >= FAIR else "critical"


def word_of(tone):
    from django.utils.translation import gettext as _

    return {"muted": _("No times given yet"), "good": _("Keeps their word"), "warn": _("Mostly on time"), "critical": _("Often late")}[tone]


def settled(row):
    """[(CardEntry, the day all its money was back or None)], the oldest first (the order of services.merchant_open).
    `row`: services.MerchantRow."""
    cards = sorted((m["obj"] for m in row.moves if m["kind"] == "card"), key=lambda e: (e.date, e.pk))
    backs = [(m["date"], -m["amount"]) for m in reversed(row.moves) if m["kind"] != "card"]        # oldest first
    out, need, got, day = [], ZERO, ZERO, None
    for e in cards:
        need += e.amount - e.fee
        enough = need - tr.crumb(e.amount - e.fee)         # a rounded or forgotten bit doesn't make them late
        while backs and got <= enough:
            day, amount = backs.pop(0)
            got += amount
        out.append((e, (max(day, e.date) if day else e.date) if got > enough else None))
    return out


@dataclass
class ReportCard:
    merchant: object
    year: int
    count: int = 0               # payments to them
    given: Decimal = ZERO        # …paid by card
    cut: Decimal = ZERO
    kept: int = 0
    missed: int = 0
    coming: int = 0              # times still to come
    late: list = field(default_factory=list)       # [(CardEntry, the day said, the day it came or None, days late)], newest first
    turn: object = None          # turnaround.Turn: how long they usually take
    bills: object = None         # plan.MerchantRecord: bills of yours they paid, on time or late (the last year)
    than: object = None          # the cheapest other merchant…
    more: Decimal = ZERO         # …and what this one cost over them, for the same money
    pays: list = field(default_factory=list)       # [(amount, cut)] of each payment (lower_cut.py)

    @property
    def reached(self):
        return self.given - self.cut

    @property
    def per(self):
        """Their cut for every ৳100 that reached you, or None."""
        return sv.q(self.cut * 100 / self.reached) if self.reached > 0 else None

    @property
    def times(self):
        return self.kept + self.missed

    @property
    def pct(self):
        return self.kept * 100 // self.times if self.times else None

    @property
    def tone(self):
        return tone_of(self.pct)

    @property
    def word(self):
        return word_of(self.tone)


def _rate(card, m):
    """What this merchant takes for every ৳100 that reaches you: that year's own figures, else their saved cut."""
    if card is not None and card.per is not None:
        return card.cut / card.reached
    return m.fee_rate / (100 - m.fee_rate) if m.fee_rate < 100 else None


def year(user, y, now, rows=None, records=None, data=None):
    """[ReportCard] of the merchants paid that year, the one who keeps their word best first. `rows`: services.merchant_rows;
    `records`: plan.merchant_record. `now`: a time still to come isn't missed."""
    from django.utils import timezone

    today = timezone.localtime(now).date()
    rows = sv.merchant_rows(user, today) if rows is None else rows
    turned, cards = tr.turns(rows, today, data), {}
    for r in rows:
        c = ReportCard(r.merchant, y, turn=turned.get(r.merchant.pk), bills=(records or {}).get(r.merchant.pk))
        for e, done in settled(r):
            if e.date.year != y:
                continue
            c.count += 1
            c.given += e.amount
            c.cut += e.fee
            c.pays.append((e.amount, e.fee))
            c.missed += e.back_missed
            if e.back_at is None:
                continue
            day = tr.said(e)
            if done is not None and done <= day:
                c.kept += 1
            elif done is not None or e.back_at <= now:
                c.missed += 1
                c.late.append((e, day, done, ((done or today) - day).days))
            else:
                c.coming += 1
        c.late.sort(key=lambda x: (x[1], x[0].pk), reverse=True)
        if c.count:
            cards[r.merchant.pk] = c
    for pk, c in cards.items():
        others = [(rate, r.merchant.name.lower(), r.merchant) for r in rows if r.merchant.pk != pk and r.merchant.is_active
                  and (rate := _rate(cards.get(r.merchant.pk), r.merchant)) is not None]
        if others and c.reached > 0:
            rate, _name, m = min(others, key=lambda x: x[:2])
            more = (c.cut - c.reached * rate).quantize(ONE)
            if more >= 1:
                c.than, c.more = m, more
    return sorted(cards.values(), key=lambda c: (c.pct is None, -(c.pct or 0), -c.kept, c.per or ZERO, c.merchant.name.lower()))


def years(user, today):
    """The years with a payment to a merchant, newest first (this one always)."""
    got = CardEntry.objects.filter(card__user=user, kind=EntryKind.MERCHANT, merchant__isnull=False, date__lte=today).dates("date", "year")
    return sorted({d.year for d in got} | {today.year}, reverse=True)
