"""Which card gives the longest time to pay back, for each day of a month (services.use_today, day by day).

A purchase right after a card's bill day waits for the next bill, so the best card changes over the month: it's worked out
from the bill days, the pay-by days and what is free on each card now. What's bought between now and then isn't known.
"""
import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils.formats import date_format

from apps.core.templatetags.ui import money

from . import services as sv

MONTHS = 6                      # how far ahead a month can be looked at


def month_of(raw, today):
    """The month asked for ("2027-01"), else this one — never a past one, nor more than MONTHS ahead."""
    this = today.replace(day=1)
    try:
        m = date.fromisoformat(f"{raw}-01")
    except (TypeError, ValueError):
        return this
    ahead = (m.year - this.year) * 12 + m.month - this.month
    return m if 0 <= ahead <= MONTHS else this


@dataclass
class Day:
    day: date
    picks: list = field(default_factory=list)       # services.UseToday, the best first

    @property
    def best(self):
        return self.picks[0] if self.picks and not self.picks[0].late else None

    def js(self):
        return {"title": date_format(self.day, "l, j F"), "cards": [
            {"id": u.state.card.pk, "name": u.state.card.name, "color": u.state.card.color, "days": u.days, "bill": date_format(u.bill, "j M"), "due": date_format(u.due, "j M"),
             "free": money(u.free) if u.free is not None else "", "late": u.late} for u in self.picks]}


@dataclass
class Stretch:
    """Days in a row with the same best card: "use EBL Visa from the 6th to the 20th"."""
    card: object
    start: date
    end: date
    most: int                   # days to pay back on its first day,
    least: int                  # …and on its last


def days(states, month, today, need=None):
    """[Day] for the month, from today on. `need`: only cards with this much free now."""
    fits = [s for s in states if s.card.usable and (need is None or s.available is None or s.available >= need)]
    out = []
    for n in range(1, calendar.monthrange(month.year, month.month)[1] + 1):
        d = month.replace(day=n)
        if d < today:
            continue
        works = [s for s in fits if (end := sv.last_day(s.card)) is None or end >= d]
        out.append(Day(d, sv.use_today(works, d)))
    return out


def stretches(rows):
    out = []
    for r in rows:
        if r.best is None:
            continue
        c, n = r.best.state.card, r.best.days
        if out and out[-1].card.pk == c.pk and out[-1].end == r.day - timedelta(days=1):
            out[-1].end, out[-1].least, out[-1].most = r.day, min(out[-1].least, n), max(out[-1].most, n)
        else:
            out.append(Stretch(c, r.day, r.day, n, n))
    return out


def amount(raw):
    """The price typed in, or None."""
    text = str(raw or "").replace(",", "").replace("৳", "").strip()
    try:
        v = Decimal(text)
    except ArithmeticError:
        return None
    return v if v.is_finite() and 0 < v < 10 ** 10 else None
