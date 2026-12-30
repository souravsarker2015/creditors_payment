"""One person's statement as a PDF or Excel file (a creditor, a debtor or a shop): every entry with the balance after it.
A contributor's (respond_given) has no balance: what they gave, added up as it goes.

The statement page (templates/statement.html) prints from the browser; this sends the same as a real file, through
apps/core/exports.py — Bangla shaped properly, the person's note in its colours, and a place to sign at the end if
the person asked for one (?sign=1…, as on the list's Download menu).

A period (year / month) shows only its entries, starting from what was still open before it ("Brought forward"),
so the last balance is always what's open at the end of the period.
"""
from datetime import date
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _

from . import inwords
from .exports import Col, Report, respond
from .templatetags.ui import money

ZERO = Decimal(0)


def statement(request, *, person, side, transactions, out_type, year=None, month=None, period_label="", look=""):
    """side: the words — {"one", "out", "back", "left", "total_out", "total_back"}; out_type: BORROW or LEND; look: filelook.KINDS."""
    every = list(transactions.order_by("date", "created_at", "pk"))
    shown = [t for t in every if (not year or t.date.year == year) and (not month or t.date.month == month)]
    start = date(year, month or 1, 1) if year else None
    before = [t for t in every if start and t.date < start]

    def signed(t):
        return t.amount if t.transaction_type == out_type else -t.amount

    balance = sum((signed(t) for t in before), ZERO)
    rows, tones = [], []
    if before and balance:
        rows.append(["", None, _("Brought forward"), "", None, None, balance])
        tones.append("muted")
    out_sum = back_sum = ZERO
    for i, t in enumerate(shown, 1):
        out = t.transaction_type == out_type
        balance += signed(t)
        out_sum += t.amount if out else ZERO
        back_sum += ZERO if out else t.amount
        rows.append([i, t.date, t.get_transaction_type_display(), (t.note or "").strip(), t.amount if out else None,
                     None if out else t.amount, balance])
        tones.append(None)

    total_out = sum((t.amount for t in every if t.transaction_type == out_type), ZERO)
    total_back = sum((t.amount for t in every if t.transaction_type != out_type), ZERO)
    left = total_out - total_back
    cols = [Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.15, key="date"), Col(_("Type"), "text", 1.2, key="type"),
            Col(_("Note"), "note", 3.6, key="note"), Col(side["out"], "money", 1.35, key="out"), Col(side["back"], "money", 1.35, key="back"),
            Col(_("Balance after"), "money", 1.45, key="balance")]
    totals = [_("This period") if (year or month) else _("Total"), "", "", "", out_sum, back_sum, balance] if shown else None

    who = person.name + (f" ({person.name_bn})" if getattr(person, "name_bn", "") else "")
    facts = [x for x in (person.phone, person.get_category_display() if person.category_id else "",
                         getattr(person, "due_date", None) and _("Due %(d)s") % {"d": date_format(person.due_date, "j M Y")}) if x]
    summary = [(side["total_out"], money(total_out), None), (side["total_back"], money(total_back), "good"),
               (side["left"], money(left), "critical" if left > 0 else "good")]
    if year or month:
        summary.append((_("Period"), period_label, None))
    user = request.user
    return Report(
        title=_("Statement of Account"), filename=f"statement-{person.name}",
        columns=cols, rows=rows, totals=totals, tones=tones,
        subtitle=" · ".join([f"{side['one']}: {who}", *facts]),
        filters=[period_label] if (year or month) else [_("All time")],
        summary=summary, prepared_for=user.get_full_name() or user.username,
        note=_("Note") + ": " + person.note.strip() if (person.note or "").strip() else "", note_kind="note", look=look,
        words={"person": who, "phone": person.phone or "", "left": money(left), "out": money(total_out), "back": money(total_back),
               "period": period_label or _("All time"), "left_words": inwords.taka(left)},
        typed=[who, person.name, person.phone, person.get_category_display() if person.category_id else ""],
    )


def respond_statement(request, fmt, **of):
    return respond(statement(request, **of), fmt, request)


def respond_given(request, fmt, *, person, contributions, one, year=None, month=None, period_label=""):
    """A contributor's statement: each time they gave, and the total so far after it."""
    every = list(contributions.order_by("date", "created_at", "pk"))
    shown = [c for c in every if (not year or c.date.year == year) and (not month or c.date.month == month)]
    start = date(year, month or 1, 1) if year else None
    total = sum((c.amount for c in every if start and c.date < start), ZERO)
    rows, tones = [], []
    if total:
        rows.append(["", None, _("Brought forward"), None, total])
        tones.append("muted")
    for i, c in enumerate(shown, 1):
        total += c.amount
        rows.append([i, c.date, (c.note or "").strip(), c.amount, total])
        tones.append(None)
    period = sum((c.amount for c in shown), ZERO)
    user = request.user
    summary = [(_("Total Given"), money(sum((c.amount for c in every), ZERO)), "good")]
    if year or month:
        summary += [(_("Given This Period"), money(period), None), (_("Period"), period_label, None)]
    facts = [x for x in (person.phone, person.get_category_display() if person.category_id else "") if x]
    who = person.name + (f" ({person.name_bn})" if person.name_bn else "")
    report = Report(
        title=_("Statement of Contributions"), filename=f"statement-{person.name}",
        columns=[Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.15, key="date"), Col(_("Note"), "note", 4.2, key="note"), Col(_("Given"), "money", 1.5, key="amount"),
                 Col(_("Total so far"), "money", 1.6, key="total")],
        rows=rows, totals=[_("This period") if (year or month) else _("Total"), "", "", period, total] if shown else None, tones=tones,
        subtitle=" · ".join([f"{one}: {who}", *facts]), filters=[period_label] if (year or month) else [_("All time")],
        summary=summary, prepared_for=user.get_full_name() or user.username,
        note=_("Note") + ": " + person.note.strip() if (person.note or "").strip() else "", note_kind="note",
        look="contributor", words={"person": who, "phone": person.phone or "", "total": money(period), "count": len(shown), "period": period_label or _("All time")},
        typed=[who, person.name, person.phone, person.get_category_display() if person.category_id else ""],
    )
    return respond(report, fmt, request)
