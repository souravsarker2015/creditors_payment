"""Income as a file (apps/core/exports.py), PDF or Excel: the list of sources with what each brought in, and one source's money by date."""
from decimal import Decimal

from django.utils.translation import gettext as _

from apps.core.exports import Col, Report
from apps.core.templatetags.ui import money
from apps.expense.report import _period


def _who(user):
    return user.get_full_name() or user.username


def sources(user, rows_qs, filters, status):
    """`rows_qs`: the sources the page shows, with total_amt, times and last_date for the chosen period."""
    items = list(rows_qs)
    total = sum((s.total_amt for s in items), Decimal(0))
    with_note = any((s.description or "").strip() for s in items)
    cols = [Col("#", "int", 0.45, key="no"), Col(_("Source"), "text", 2.4, key="name"), Col(_("Times"), "int", 0.7, key="times"), Col(_("Last received"), "date", 1.3, key="last"),
            Col(_("Share"), "pct", 0.8, key="pct"), Col(_("Total Earned"), "money", 1.5, key="total"), *([Col(_("Description"), "note", 2.6, key="note")] if with_note else [])]
    rows = [[i, s.name, s.times, s.last_date, s.total_amt * 100 / total if total else None, s.total_amt,
             *([(s.description or "").strip()] if with_note else [])] for i, s in enumerate(items, 1)]
    names = [{"active": _("Active"), "inactive": _("Inactive"), "all": _("Active and inactive")}.get(status, "")]
    period = _period(filters["selected_year"], filters["date_from"], filters["date_to"])
    if period:
        names.append(period)
    if filters["selected_source_ids"]:
        chosen = ", ".join(s.name for s in filters["all_sources"] if s.pk in filters["selected_source_ids"])
        names.append(f"{_('Excluding') if filters['filter_mode'] == 'exclude' else _('Sources')}: {chosen}")
    if filters["search_query"]:
        names.append(f"{_('Search')}: “{filters['search_query']}”")
    return Report(
        title=_("Income Sources"), filename="income-sources", columns=cols, rows=rows, tones=[None if s.is_active else "muted" for s in items],
        totals=[_("Total (%(n)s)") % {"n": len(items)}, "", sum(s.times for s in items), None, None, total, *([""] if with_note else [])],
        subtitle=_("Where money comes from, and how much each has brought in."), filters=[n for n in names if n],
        summary=[(_("Total Income"), money(total), "good"), (_("Total Sources"), str(len(items)), None),
                 (_("Avg per Source"), money(total / len(items) if items else 0), None)],
        prepared_for=_who(user), look="income_sources", words={"count": len(items), "total": money(total)},
        typed=[filters["search_query"], *(s.name for s in filters["all_sources"])])


def one_source(user, source, transactions, period, all_time):
    items = list(transactions)
    total = sum((t.amount for t in items), Decimal(0))
    with_wallet = any(t.wallet_id for t in items)
    cols = [Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.2, key="date"), *([Col(_("Wallet"), "text", 1.5, key="wallet")] if with_wallet else []),
            Col(_("Note"), "note", 3.4, key="note"), Col(_("Amount"), "money", 1.4, key="amount")]
    rows = [[i, t.date, *([t.wallet.name if t.wallet else ""] if with_wallet else []), (t.note or "").strip(), t.amount] for i, t in enumerate(items, 1)]
    return Report(
        title=source.name, filename=f"{source.name}-income", columns=cols, rows=rows,
        totals=[_("Total (%(n)s)") % {"n": len(items)}, *([""] * (len(cols) - 2)), total], subtitle=_("Income from this source, the newest first."),
        filters=[period] if period else [],
        summary=[(_("Received"), money(total), "good"), (_("Times"), str(len(items)), None), (_("All Time"), money(all_time), None)],
        prepared_for=_who(user), look="income_source",
        words={"person": source.name, "count": len(items), "total": money(total), "period": period or _("All Time")}, typed=[source.name])
