"""One person's statement as a PDF or Excel file (a creditor or a debtor): every entry with the balance after it.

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

from .exports import Col, Report, respond
from .templatetags.ui import money

ZERO = Decimal(0)


def respond_statement(request, fmt, *, person, side, transactions, out_type, year=None, month=None, period_label=""):
    """side: the words — {"one", "out", "back", "left", "total_out", "total_back"}; out_type: BORROW or LEND."""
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
    cols = [Col("#", "int", 0.45), Col(_("Date"), "date", 1.15), Col(_("Type"), "text", 1.2), Col(_("Note"), "note", 3.6),
            Col(side["out"], "money", 1.35), Col(side["back"], "money", 1.35), Col(_("Balance after"), "money", 1.45)]
    totals = [_("This period") if (year or month) else _("Total"), "", "", "", out_sum, back_sum, balance] if shown else None

    who = person.name + (f" ({person.name_bn})" if getattr(person, "name_bn", "") else "")
    facts = [x for x in (person.phone, person.get_category_display() if person.category_id else "",
                         person.due_date and _("Due %(d)s") % {"d": date_format(person.due_date, "j M Y")}) if x]
    summary = [(side["total_out"], money(total_out), None), (side["total_back"], money(total_back), "good"),
               (side["left"], money(left), "critical" if left > 0 else "good")]
    if year or month:
        summary.append((_("Period"), period_label, None))
    user = request.user
    report = Report(
        title=_("Statement of Account"), filename=f"statement-{person.name}",
        columns=cols, rows=rows, totals=totals, tones=tones,
        subtitle=" · ".join([f"{side['one']}: {who}", *facts]),
        filters=[period_label] if (year or month) else [_("All time")],
        summary=summary, prepared_for=user.get_full_name() or user.username,
        note=_("Note") + ": " + person.note.strip() if (person.note or "").strip() else "", note_kind="note",
    )
    return respond(report, fmt, request)
