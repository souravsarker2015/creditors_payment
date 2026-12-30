"""A wallet's money in and out as a file (apps/core/exports.py), PDF or Excel: every record with what it held after it, like a bank's
statement. With a period, it starts from what the wallet held before that.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _, pgettext

from apps.core import inwords
from apps.core.exports import Col, Report
from apps.core.numerals import Said
from apps.core.templatetags.ui import money

ZERO = Decimal(0)


@dataclass
class Period:
    key: str
    label: str
    first: date = None
    end: date = None

    def has(self, day):
        return (not self.first or day >= self.first) and (not self.end or day <= self.end)


def periods(today):
    this = today.replace(day=1)
    end = this - timedelta(days=1)
    return [Period("", _("All")), Period("month", _("This month"), this), Period("last", _("Last month"), end.replace(day=1), end),
            Period("year", _("This year"), today.replace(month=1, day=1))]


@dataclass
class Shown:
    """The records of a period, newest first, and what the wallet held before and after them."""

    rows: list
    before: Decimal
    after: Decimal

    @property
    def came(self):
        return sum((m.amount for m in self.rows if m.amount > 0), ZERO)

    @property
    def went(self):
        return -sum((m.amount for m in self.rows if m.amount < 0), ZERO)


def shown(rows, balance, period):
    """rows, balance: services.history()."""
    mine = [m for m in rows if period.has(m.date)]
    if mine:
        return Shown(mine, mine[-1].balance - mine[-1].amount, mine[0].balance)
    old = next((m.balance for m in rows if not period.end or m.date <= period.end), None)
    held = old if old is not None else rows[-1].balance - rows[-1].amount if rows else balance
    return Shown([], held, held)


def in_words(period, rows):
    """The days it's about: "1 Dec 2026 – 30 Dec 2026"; everything: from the first record to the last."""
    if not period.first and not rows:
        return _("All time")
    first, end = period.first or rows[-1].date, period.end or max(rows[0].date if rows else period.first, period.first or rows[0].date)
    return f"{date_format(first, 'j M Y')} – {date_format(end, 'j M Y')}"


def statement(user, w, rows, balance, period):
    s = shown(rows, balance, period)
    said = in_words(period, s.rows)
    lines, tones = [["", None, Said(_("Held before")), "", None, None, s.before]], ["muted"]
    for i, m in enumerate(reversed(s.rows), 1):
        lines.append([i, m.date, m.title, m.detail, m.amount if m.amount > 0 else None, -m.amount if m.amount < 0 else None, m.balance])
        tones.append("muted" if m.kind == "adjust" else None)
    who = user.get_full_name() or user.username
    kind = " · ".join(x for x in (str(w.get_kind_display()), w.number) if x)
    return Report(
        title=w.name, filename=f"{w.name}-statement", rows=lines, tones=tones,
        columns=[Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.15, key="date"), Col(_("What"), "text", 2.3, key="what"), Col(_("Details"), "text", 2.4, key="note"),
                 Col(pgettext("money", "In"), "money", 1.25, key="in"), Col(pgettext("money", "Out"), "money", 1.25, key="out"), Col(_("Balance after"), "money", 1.4, key="balance")],
        totals=[_("Total (%(n)s)") % {"n": len(s.rows)}, "", "", "", s.came, s.went, s.after],
        subtitle=" · ".join(x for x in (_("Money in and out"), kind) if x), filters=[said],
        summary=[(_("Held before"), money(s.before), None), (pgettext("wallet", "Money in"), money(s.came), "good"), (pgettext("wallet", "Money out"), money(s.went), None),
                 (_("Balance at the end"), money(s.after), "critical" if s.after < 0 else "good")],
        prepared_for=who, look="wallet", typed=[w.name, w.number],
        words={"person": w.name, "period": said, "count": len(s.rows), "left": money(s.after), "left_words": inwords.taka(s.after) if s.after >= 0 else ""})
