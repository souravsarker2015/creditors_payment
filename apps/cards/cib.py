"""Your CIB report (cards/cib.html): what banks see about your cards and loans at Bangladesh Bank's Credit Information Bureau.

The bureau gives nothing to people themselves (its citizen's charter: "no direct service to any citizen"). A bank looks a person up, and only
the bank that reported something can correct it. So the page says: ask a bank where you have a card, check these lines, and if one is wrong,
this letter goes to the bank that reported it (letter.cib_ask, letter.cib_wrong). Not settled: Bangladesh Bank's complaint desk (rules.CENTRAL_*).

lines(): what the report should say about each card in the app, by the records here, to hold beside the real one.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from apps.core.templatetags.ui import money

from . import services as sv
from .models import Card, CardPaper, PaperKind

ZERO = Decimal(0)
SOURCE = "https://www.bb.org.bd/aboutus/dept/citizen_charter/11_citichart.pdf"
REASONS = (
    ("open", gettext_lazy("The card is closed, but it shows as open")),
    ("late", gettext_lazy("I paid, but it shows as late")),
    ("amount", gettext_lazy("The amount is wrong")),
    ("notmine", gettext_lazy("It isn't mine")),
)


@dataclass
class Line:
    card: object
    tone: str                   # good · warn · critical · muted
    says: str                   # what the report should say
    more: str = ""
    owed: Decimal = ZERO
    late_since: date = None
    proof: bool = False         # the bank's closing letter is kept here


def lines(user, today):
    """[Line], the ones to look at first on top: late, closed (banks forget to report it), not used but open, the rest."""
    have = set(CardPaper.objects.filter(card__user=user, kind=PaperKind.CLOSED).values_list("card_id", flat=True))
    out, sts = [], {st.card.pk: st for st in sv.states(user, today)}
    for c in Card.objects.filter(user=user).select_related("bank"):
        st = sts.get(c.pk)                       # not there: stopped or closed, with nothing owed
        owed = max(st.owed, ZERO) if st else ZERO
        late = min((b.due for b in st.bills if b.overdue), default=None) if st else None
        if c.closed_on:
            x = Line(c, "muted", _("Closed, and nothing owed"), _("Closed on %(d)s.") % {"d": date_format(c.closed_on, "j M Y")} + " " + (
                _("You have the bank's letter for it.") if c.pk in have else _("Banks sometimes forget to report this, so look closely.")), proof=c.pk in have)
        elif late:
            n = (today - late).days
            x = Line(c, "critical", _("%(a)s owed, and late") % {"a": money(owed)},
                     ngettext("Unpaid since %(d)s, %(n)s day. Pay it first: that helps more than any letter.",
                              "Unpaid since %(d)s, %(n)s days. Pay it first: that helps more than any letter.", n) % {"d": date_format(late, "j M"), "n": n},
                     late_since=late)
        elif not c.is_active:
            x = Line(c, "warn", _("Still open, %(a)s owed") % {"a": money(owed)} if owed else _("Still open, nothing owed"), _("You stopped using it here, but the bank wasn't asked to close it. Its limit still counts as yours."))
        else:
            x = Line(c, "good", _("Open, %(a)s owed, nothing late") % {"a": money(owed)} if owed else _("Open, nothing owed"))
        x.owed = owed
        out.append(x)
    order = {"critical": 0, "muted": 1, "warn": 2, "good": 3}
    return sorted(out, key=lambda x: (x.tone != "critical", x.proof, order[x.tone], x.card.name.lower()))


def guess(line):
    """The reason most likely for a card, before one is picked."""
    if line is None:
        return "notmine"
    return "open" if line.card.closed_on else "amount" if line.late_since else "late"
