"""The expense ledger as a file (apps/core/exports.py): what the filters show, each category's share, and the total. PDF or Excel."""
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.exports import Col, Report
from apps.core.templatetags.ui import money

TOP = 3                             # categories named on top of the PDF


def _period(year, date_from, date_to):
    """"2026", "1 Jan 2026 – 31 Jan 2026"… or None for all time."""
    if date_from or date_to:
        a, b = (date_format(d, "j M Y") if d else "…" for d in (date_from, date_to))
        return f"{a} – {b}"
    return str(year) if year else None


def filter_names(filters):
    """The filters in words, for the line under the title."""
    out = []
    period = _period(filters["selected_year"], filters["date_from"], filters["date_to"])
    if period:
        out.append(period)
    if filters["selected_category_ids"]:
        names = ", ".join(c.name for c in filters["all_categories"] if c.pk in filters["selected_category_ids"])
        out.append(f"{_('Excluding') if filters['filter_mode'] == 'exclude' else _('Categories')}: {names}")
    if filters["selected_wallet"] == "none":
        out.append(_("No wallet"))
    elif filters["selected_wallet"]:
        out.append(f"{_('Wallet')}: " + next((w.name for w in filters["wallets"] if str(w.pk) == filters["selected_wallet"]), ""))
    if filters["search_query"]:
        out.append(f"{_('Search')}: “{filters['search_query']}”")
    return out


def build(user, expenses, filters):
    expenses = list(expenses)
    cards = {ex.pk: ex.card_entry.card.name for ex in expenses if getattr(ex, "card_entry", None)}
    with_wallet = any(ex.wallet for ex in expenses)
    with_note = any((ex.note or "").strip() for ex in expenses)
    cols = [Col("#", "int", 0.5, key="no"), Col(_("Date"), "date", 1.2, key="date"), Col(_("Category"), "text", 1.7, key="category"),
            *([Col(_("Wallet"), "text", 1.3, key="wallet")] if with_wallet else []), *([Col(_("Credit card"), "text", 1.5, key="card")] if cards else []),
            *([Col(_("Note"), "note", 3, key="note")] if with_note else []), Col(_("Amount"), "money", 1.35, key="amount")]
    rows, by_category = [], {}
    for i, ex in enumerate(expenses, 1):
        name = ex.category.name if ex.category else _("General")
        by_category[name] = by_category.get(name, Decimal(0)) + ex.amount
        rows.append([i, ex.date, name, *([ex.wallet.name if ex.wallet else ""] if with_wallet else []), *([cards.get(ex.pk, "")] if cards else []),
                     *([(ex.note or "").strip()] if with_note else []), ex.amount])
    total = sum(by_category.values(), Decimal(0))
    top = sorted(by_category.items(), key=lambda x: -x[1])[:TOP]
    return Report(
        title=_("Expenses"), filename="expenses", columns=cols, rows=rows, filters=filter_names(filters),
        totals=[_("Total (%(n)s)") % {"n": len(rows)}, *([""] * (len(cols) - 2)), total],
        subtitle=_("What was spent, and on what."),
        summary=[(_("Total Spent"), money(total), "critical"), *((name, f"{money(a)} · {a * 100 / total:.0f}%" if total else money(a), None) for name, a in top)],
        prepared_for=user.get_full_name() or user.username, look="expenses", words={"count": len(rows), "total": money(total)},
        typed=[filters["search_query"], *by_category, *(c.name for c in filters["all_categories"]), *(w.name for w in filters["wallets"])])
