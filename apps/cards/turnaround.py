"""How many days each merchant takes to give your money back — learned from what's recorded, and used in the pay plan.

Paid Rahim by card on the 8th, got the cash on the 9th: one day. Each payment is matched with the money that came back after it,
the oldest first (like services.merchant_open). From LEAST payments on, two figures:
  · usual: the middle one — for words ("usually the next day"),
  · safe: at least 8 of 10 times it was back by then — for the plan. A single slow time among five or more doesn't count.

The plan uses `safe` in two places:
  · money they hold now isn't counted for a bill due before it's expected (arrivals): that bill is paid another way,
    A day they said themselves (promise.py) counts instead of the learned one,
  · a step through them is planned that many days earlier (lead), so the cash is in your hand by the day before the pay-by date.

Not counted: money that settled by their paying your bill (that's on the bill's day, not when they were able to:
plan.merchant_record keeps it), and payments you let them keep for a bill (card_plan["back_held"]).
"""
import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median_high

from django.utils import timezone

from . import services as sv

ZERO = Decimal(0)
ONE = Decimal(1)
LEAST = 2                # payments it takes to say anything
LAST = 10                # …and only this many, the newest
YEAR = 365               # …of the last year
CRUMB = Decimal("0.02")  # a payment is back once all but this share of it is: ৳200 forgotten from ৳20,000 doesn't make them months late
MOST_LEAD = 14           # days before a pay-by date, at most: a slower merchant is no use for a bill
HELD_KEEP = 40           # "they keep it for the bill": how many of these are remembered


@dataclass
class Turn:
    """How long one merchant takes."""
    days: list                   # days of each payment, newest first

    @property
    def count(self):
        return len(self.days)

    @property
    def usual(self):
        return median_high(self.days)

    @property
    def safe(self):
        return sorted(self.days)[math.ceil(len(self.days) * 0.8) - 1]

    @property
    def longest(self):
        return max(self.days)

    @property
    def lead(self):
        """Days before a pay-by date to pay them, for the cash to be back the day before it."""
        return min(self.safe + 1, MOST_LEAD)

    @property
    def text(self):
        """ "Usually gives the money back the next day" """
        from django.utils.translation import gettext as _

        if self.usual <= 0:
            return _("Usually gives the money back the same day")
        if self.usual == 1:
            return _("Usually gives the money back the next day")
        return _("Usually gives the money back in %(n)s days") % {"n": self.usual}

    @property
    def full(self):
        """…with the longest, when it's another."""
        from django.utils.translation import gettext as _, ngettext

        if self.longest <= self.usual:
            return self.text
        return self.text + " · " + ngettext("the longest was %(n)s day", "the longest was %(n)s days", self.longest) % {"n": self.longest}


def held(data):
    """{merchant's name: [(first day, last day)]} — payments you let them keep for a bill."""
    out = {}
    raw = (data or {}).get("back_held")
    for row in raw if isinstance(raw, list) else []:
        try:
            out.setdefault(row[0], []).append((date.fromisoformat(row[1]), date.fromisoformat(row[2])))
        except (TypeError, ValueError, IndexError, KeyError):
            continue
    return out


def let_hold(data, back):
    """card_plan with the payments of this question (open_money.Back) kept as "they keep it for the bill"."""
    rows = [x for x in (data or {}).get("back_held") or [] if isinstance(x, list)]
    row = [back.merchant.name, back.first.isoformat(), back.last.isoformat()]
    return {**(data or {}), "back_held": ([x for x in rows if x != row] + [row])[-HELD_KEEP:]}


def crumb(amount):
    """What may be missing from a payment that's given back, all the same: a rounded or forgotten bit."""
    return max(ONE, amount * CRUMB)


def taken(row, spans=()):
    """[(the day they were paid, days until all of it was back)] for a merchant (services.MerchantRow), oldest first."""
    waiting, credit, out = [], ZERO, []                    # credit: given before it was owed (below 0: a crumb still to come)
    for m in reversed(row.moves):                          # oldest first
        if m["kind"] == "card":
            left = m["amount"] - credit
            credit = max(-left, ZERO)
            if left >= ONE:
                waiting.append([m["date"], left, crumb(m["amount"])])
            continue
        back = -m["amount"]
        while waiting and back > 0:
            paid, left, least = waiting[0]
            if back <= left - least:                       # not all of it yet
                waiting[0][1] = left - back
                back = ZERO
                break
            back -= left                                   # (below 0: a crumb short — it's owed with the next one)
            waiting.pop(0)
            if back < 0 and waiting:
                waiting[0][1] -= back
                back = ZERO
            if m["kind"] == "back" and not any(a <= paid <= b for a, b in spans):
                out.append((paid, max((m["date"] - paid).days, 0)))
        credit += back
    return out


def turns(rows, today, data=None):
    """{merchant pk: Turn} — those with enough on record. `rows`: services.merchant_rows."""
    out, kept = {}, held(data)
    for r in rows:
        days = [n for paid, n in taken(r, kept.get(r.merchant.name, ())) if (today - paid).days <= YEAR][-LAST:]
        if len(days) >= LEAST:
            out[r.merchant.pk] = Turn(days[::-1])
    return out


def said(entry):
    """The day they said they'd give this payment's money back (promise.py), or None."""
    return timezone.localtime(entry.back_at).date() if entry.back_at else None


def arrivals(rows, turned, today):
    """{merchant pk: [(the day it should be here, amount, card pk)]} — money they hold that isn't expected yet: on the day they
    said, else after the days they usually take. What's past its day can come any day: it isn't here. (A day they said and
    missed: their usual days again.)"""
    out = {}
    for r in rows:
        t, soon = turned.get(r.merchant.pk), []
        if r.owed <= 0:
            continue
        for o in sv.merchant_open(r):
            day = said(o.entry)
            if day is None or day < today:
                day = o.entry.date + timedelta(days=t.safe) if t else None
            if day and day > today:
                soon.append((day, o.left, o.entry.card_id))
        if soon:
            out[r.merchant.pk] = soon
    return out


def said_days(rows):
    """{(merchant pk, day)} the days in arrivals that they said themselves."""
    return {(r.merchant.pk, day) for r in rows if r.owed > 0 for o in sv.merchant_open(r) if (day := said(o.entry))}


def lots(merchants, arriving):
    """[[merchant, amount, needed card pk, the day it's expected or None]] for the plan: what each holds, what can come any day
    first. `merchants`: Setup.merchants — the newest payments are the ones still to be waited for."""
    out, arriving = [], dict(arriving)
    for m, amount, card_pk in merchants:
        later = []
        for ready, a, pk in sorted(arriving.pop(m.pk, ()), key=lambda x: x[0], reverse=True):
            a = min(a, amount)
            if a > 0:
                later.append([m, a, pk, ready])
                amount -= a
        if amount > 0:
            out.append([m, amount, card_pk, None])
        out += later[::-1]
    return out
