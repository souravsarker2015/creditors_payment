"""Card and merchant statements as PDF / Excel files (apps/core/exports.py — Bangla shaped, a place to sign if asked).

* A card's bill: what was on it (each record), what it came to, the minimum, the pay-by date and how it went.
  Without a bill: the card's whole history, each record with what was owed after it.
* A merchant's statement: every payment you made them by card (and their cut), every taka that came back (into a
  wallet, or as a card bill they paid), what they still hold after each — and, for each payment not back yet, by
  when it's needed (that card bill's pay-by date). This is the file the merchant gets with each email reminder.
"""
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from apps.core import serials
from apps.core.exports import Col, Report
from apps.core.numerals import Said
from apps.core.templatetags.ui import money

from . import services as sv

ZERO = Decimal(0)


def _who(user):
    return (user.get_full_name() or user.username).strip()


def bill_status(b):
    """A bill's state in words (as the badge on the card's page)."""
    if b.status == sv.PAID:
        return _("Paid in full")
    if b.status == sv.LATE:
        return _("Paid late")
    if b.status == sv.OPEN:
        return _("Due today") if b.days == 0 else ngettext("Due in %(n)s day", "Due in %(n)s days", b.days) % {"n": b.days}
    if b.status == sv.PARTIAL:
        return _("Partly paid")
    if b.status == sv.MISSED:
        return _("Minimum not paid")
    return _("Nothing to pay")


def _card_line(c):
    bits = [c.bank.name if c.bank_id else "", f"•••• {c.last4}" if getattr(c, "last4", "") else ""]
    return " · ".join(x for x in bits if x)


def _names(c):
    """What of a card's own stands in the texts: its name and last digits are as on the card, in any language."""
    return [str(c), c.name, c.last4 or "", c.bank.name if c.bank_id else ""]


def _what(e):
    return e.title + (f" — {e.detail}" if e.detail else "")


def card_report(user, card, st, today, bill=None):
    """One bill of a card (services.Bill), or — bill None — the card's whole history."""
    c = card
    if bill is not None:
        b = bill
        rows, plus, minus = [], ZERO, ZERO
        for i, e in enumerate(b.events, 1):
            add = e.billable if e.billable > 0 else None
            off = -e.billable if e.billable < 0 else None
            plus += add or ZERO
            minus += off or ZERO
            rows.append([i, e.date, _what(e), add, off])
        cols = [Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.15, key="date"), Col(_("What"), "text", 4.2, key="what"),
                Col(_("Charged"), "money", 1.4, key="out"), Col(_("Paid or credited"), "money", 1.5, key="back")]
        tone = "good" if b.status == sv.PAID else "critical" if b.overdue else "warn" if b.to_pay else None
        summary = [(_("Left from the bill before"), money(b.opening), None), (_("New on this bill"), money(b.charges), None),
                   (_("Paid in this period"), money(b.payments + b.credits), "good"), (_("The bill"), money(b.closing), "accent")]
        if b.closing > 0:
            summary.append((_("Minimum"), money(b.min_due), None))
        status = bill_status(b)
        facts = [_card_line(c), _("Pay by %(d)s") % {"d": date_format(b.due, "j M Y")}, status]
        if b.to_pay and b.left:
            facts.append(_("%(a)s left") % {"a": money(b.left)})
        return Report(
            title=_("%(card)s — bill of %(d)s") % {"card": c.name, "d": date_format(b.date, "j M Y")},
            filename=f"{c.name}-bill-{b.date:%Y-%m-%d}", columns=cols, rows=rows,
            totals=[_("Total"), "", "", plus, minus] if rows else None, tones=[None] * len(rows),
            subtitle=" · ".join(x for x in facts if x), filters=[_("Bill of %(d)s") % {"d": date_format(b.date, "j M Y")}],
            summary=summary, prepared_for=_who(user),
            note=(_("This bill is paid in full — no interest.") if b.status == sv.PAID else
                  _("The pay-by date has passed. Pay what's left as soon as you can — interest grows each day.") if b.overdue else
                  _("Pay at least the minimum by the pay-by date to avoid a late fee; pay it all to avoid interest.") if b.to_pay else ""),
            look="card_bill", words={"card": c.name, "total": money(b.closing), "left": money(b.left), "due": date_format(b.due, "j M Y"), "period": date_format(b.date, "j M Y")},
            typed=_names(c),
        )
    return card_history_report(user, card, st, today)


def card_history_report(user, card, st, today):
    """Every record of the card, oldest first, with what was owed after each."""
    rows, plus, minus = [], ZERO, ZERO
    for i, e in enumerate(reversed(sv.ledger(st, today)), 1):
        add = e.owed if e.owed > 0 else None
        off = -e.owed if e.owed < 0 else None
        plus += add or ZERO
        minus += off or ZERO
        rows.append([i, e.date, _what(e), add, off, e.balance])
    cols = [Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.15, key="date"), Col(_("What"), "text", 3.8, key="what"), Col(_("Added"), "money", 1.35, key="out"),
            Col(_("Paid or credited"), "money", 1.45, key="back"), Col(_("Owed after"), "money", 1.45, key="left")]
    summary = [(_("You owe now"), money(st.owed), "critical" if st.owed > 0 else "good")]
    if card.limit:
        summary.append((_("Limit"), money(card.limit), None))
    if st.to_pay:
        summary.append((_("To pay by %(d)s") % {"d": date_format(st.to_pay.due, "j M")}, money(st.to_pay.left), "warn"))
    return Report(
        title=_("%(card)s — all records") % {"card": card.name}, filename=f"{card.name}-records",
        columns=cols, rows=rows, totals=[_("Total"), "", "", plus, minus, st.owed] if rows else None, tones=[None] * len(rows),
        subtitle=_card_line(card), filters=[_("All time")], summary=summary, prepared_for=_who(user),
        look="card_records", words={"card": card.name, "left": money(st.owed), "period": _("All time")}, typed=_names(card),
    )


# ── A merchant ────────────────────────────────────────────────────────────────

def merchant_report(user, row, today, to_merchant=False):
    """The merchant's statement (row: services.MerchantRow). to_merchant: the copy they get by email — it speaks to
    them ("Still with you") and is prepared for them."""
    w = {"held": _("Still with you") if to_merchant else _("Still with them"),
         "cut": _("Your cut") if to_merchant else _("Their cut"),
         "paid": _("Paid to you by card") if to_merchant else _("Paid to them by card")}
    m = row.merchant
    open_by_entry = {o.entry.pk: o for o in sv.merchant_open(row)} if row.owed > 0 else {}
    rows, tones = [], []
    late_any = False
    moves = list(reversed(row.moves))                    # oldest first
    for i, mv in enumerate(moves, 1):
        x, kind = mv["obj"], mv["kind"]
        note = (getattr(x, "note", "") or "").strip()
        status, tone = "", None
        if kind == "card":
            what = _("Paid with %(card)s") % {"card": x.card.name}
            gross, cut, back = x.amount, x.fee or None, None
            o = open_by_entry.get(x.pk)
            if o is not None:
                left = (o.needed_by - today).days
                when = date_format(o.needed_by, "j M")
                if left < 0:
                    status, tone, late_any = _("%(a)s late — was due %(d)s") % {"a": money(o.left), "d": when}, "critical", True
                else:
                    status, tone = (_("%(a)s still with you · by %(d)s") if to_merchant else _("%(a)s still with them · by %(d)s")) % {
                        "a": money(o.left), "d": when}, "warn"
            else:
                status = _("Settled")
        elif kind == "bill":
            what = _("Paid your %(card)s bill") % {"card": x.card.name}
            gross, cut, back = None, None, x.amount
        else:
            what = _("Gave it back, into %(w)s") % {"w": x.wallet.name} if getattr(x, "wallet_id", None) else _("Gave it back")
            gross, cut, back = None, None, x.amount
        rows.append([i, mv["date"], what + (f" — {note}" if note else ""), gross, cut, back, mv["balance"], Said(status)])
        tones.append(tone)
    cols = [Col("#", "int", 0.45, key="no"), Col(_("Date"), "date", 1.1, key="date"), Col(_("What"), "text", 2.9, key="what"), Col(_("Paid by card"), "money", 1.3, key="out"),
            Col(w["cut"], "money", 1.1, key="cut"), Col(_("Came back"), "money", 1.3, key="back"), Col(w["held"], "money", 1.4, key="left"),
            Col(_("By when"), "text", 2.1, tone=True, key="status")]
    owed = row.owed
    summary = [(w["paid"], money(row.given), None), (w["cut"], money(row.cut), None), (_("Came back"), money(row.back), "good"),
               (w["held"], money(max(owed, ZERO)), "critical" if late_any else "warn" if owed > 0 else "good")]
    facts = [x for x in (_("Merchant: %(name)s") % {"name": m.name}, m.phone,
                         m.cut_now and _("Usually keeps %(x)s%%") % {"x": f"{m.cut_now.normalize():f}"}) if x]
    if to_merchant:
        facts.insert(1, _("From %(who)s") % {"who": _who(user)})
    if owed > 0 and row.needed_by and to_merchant:
        note = _("%(a)s is still with you. The first part is needed by %(d)s — please send it by then.") % {
            "a": money(owed), "d": date_format(row.needed_by, "l, j F Y")}
    elif owed > 0 and row.needed_by:
        note = _("%(a)s is still with %(m)s. The first part is needed by %(d)s, to pay the %(c)s bill.") % {
            "a": money(owed), "m": m.name, "d": date_format(row.needed_by, "l, j F Y"), "c": row.needed_card.name}
    elif owed < 0:
        note = _("%(m)s gave back %(a)s more than they held.") % {"m": m.name, "a": money(-owed)}
    else:
        note = _("All settled — %(m)s holds none of the money.") % {"m": m.name} if row.given else ""
    return Report(
        title=_("Merchant statement"), filename=f"merchant-{m.name}", columns=cols, rows=rows,
        totals=[_("Total"), "", "", row.given, row.cut, row.back, owed, ""] if rows else None, tones=tones,
        subtitle=" · ".join(facts), filters=[_("All time")], summary=summary, prepared_for=m.name if to_merchant else _who(user), note=note,
        look="merchant", words={"name": _who(user), "person": m.name, "phone": m.phone or "", "out": money(row.given), "back": money(row.back), "left": money(max(owed, ZERO)),
                                "period": _("All time")},
        typed=[m.name, m.phone, *(name for x in {mv["obj"].card for mv in moves if mv["kind"] != "back" and getattr(mv["obj"], "card_id", None)} for name in _names(x))],
    )


def merchant_pdf(user, row, today, lang="bn"):
    """The merchant's statement as PDF bytes, in their language (Bangla to begin with) — for the email."""
    from django.utils import translation

    from apps.core import filelook
    from apps.core.exports import as_pdf

    with translation.override(lang):                     # dressed as you set your merchant statements up, if you did
        report = filelook.dress(merchant_report(user, row, today, to_merchant=True), filelook.of(user, "merchant"))
        return bytes(as_pdf(report).content)


def cards_report(user, rows, today):
    """My cards on one page: each with its limit, what's owed, the bill to pay and by when, its bill and pay-by days, and its yearly fee.
    `rows`: the page's own (views.card_list_view), the most urgent first. Only the last four digits, and never a CVV or PIN: none is kept."""
    usd = any(r["c"].has_usd for r in rows)
    cols = [Col("#", "int", 0.4, key="no"), Col(_("Card"), "text", 2.3, key="name"), Col(_("Bank"), "text", 1.5, only="xlsx", key="bank"), Col(_("Ends in"), "text", 0.8, only="xlsx", key="last4"),
            Col(_("Limit"), "money", 1.2, key="limit"), Col(_("You owe"), "money", 1.2, key="left"), Col(_("Free to use"), "money", 1.2, key="free"), Col(_("Used"), "pct", 0.65, key="pct"),
            *([Col(_("Owed in dollars"), "text", 0.95, key="usd")] if usd else []),
            Col(_("Bill to pay"), "money", 1.2, key="bill"), Col(_("Pay by"), "date", 1.15, tone=True, key="due"), Col(_("Minimum"), "money", 1.0, only="xlsx", key="minimum"),
            Col(_("Bill day"), "int", 0.6, only="xlsx", key="bill_day"), Col(_("Annual fee"), "money", 1.0, only="xlsx", key="fee"),
            Col(_("Interest a year"), "pct", 0.8, only="xlsx", key="interest"), Col(_("Expires"), "text", 0.8, only="xlsx", key="expiry"), Col(_("Status"), "text", 1.0, only="xlsx", key="status")]
    out, tones = [], []
    owed = limit = free = to_pay = minimum = ZERO
    mine = any(r["c"].serial for r in rows)                      # then they come in your own order, with your numbers
    for i, r in zip(serials.numbers([r["c"] for r in rows]), rows):
        c, st = r["c"], r["st"]
        b, have = st.to_pay, st.available
        owed += max(st.owed, ZERO)
        if c.is_active and c.limit:
            limit, free = limit + c.limit, free + max(have, ZERO)
        if b:
            to_pay, minimum = to_pay + b.left, minimum + max(b.min_due - b.paid, ZERO)
        out.append([i, c.name + (f" ···{c.last4}" if c.last4 else ""), str(c.bank or ""), c.last4 or "", c.limit, st.owed, have if c.is_active else None,
                    st.use_pct, *([Said(f"${st.usd.owed:,.2f}") if st.usd else ""] if usd else []), b.left if b else None, b.due if b else None,
                    max(b.min_due - b.paid, ZERO) if b else None, c.statement_day, c.annual_fee, c.interest_rate, Said(c.expiry or ""),
                    _("In use") if c.is_active else _("Closed") if c.closed_on else _("Stopped")])
        tones.append("muted" if not c.is_active else "critical" if (b and b.overdue) or st.over else "warn" if b and b.days <= sv.SOON_DAYS else None)
    n = sum(1 for r in rows if r["c"].is_active)
    return Report(
        title=_("My credit cards"), filename="my-cards", columns=cols, rows=out, tones=tones,
        totals=[_("Total"), "", "", "", limit or None, owed, free if limit else None, None, *([""] if usd else []), to_pay or None, None, minimum or None,
                None, None, None, "", ""],
        subtitle=(_("Where every card stands on %(d)s.") if mine else _("Where every card stands on %(d)s, the most urgent first.")) % {"d": date_format(today, "j F Y")},
        filters=[_("%(n)s in use") % {"n": n}, *([_("%(n)s stopped") % {"n": len(rows) - n}] if len(rows) > n else [])],
        summary=[(_("You owe on all cards"), money(owed), "critical" if owed else "good"), (_("Bills to pay now"), money(to_pay), "warn" if to_pay else "good"),
                 *([(_("Free to use"), money(free), "good")] if limit else [])],
        prepared_for=_who(user),
        note=_("Pay each bill in full by its pay-by date: then a purchase costs no interest."),
        look="cards", words={"count": n, "left": money(owed), "bill": money(to_pay)})


def tax_report(user, x):
    """The cards for a tax return (tax_year.py): owed on 30 June, bought and taken by the bank in that income year."""
    day, first = date_format(x.last, "j F Y"), date_format(x.first, "j F Y")
    cols = [Col("#", "int", 0.4, key="no"), Col(_("Card"), "text", 2.3, key="name"), Col(_("Bank"), "text", 1.6, key="bank"), Col(_("Owed on the last day"), "money", 1.5, key="left"),
            Col(_("Bought in the year"), "money", 1.5, key="bought"), Col(_("The bank took"), "money", 1.3, key="fee")]
    rows = [[i, r.card.name + (f" ···{r.card.last4}" if r.card.last4 else ""), str(r.card.bank or ""), r.owed, r.bought, r.bank] for i, r in enumerate(x.rows, 1)]
    return Report(
        title=_("Credit cards for the tax return"), filename=f"cards-tax-{x.end}", columns=cols, rows=rows, totals=[_("Total"), "", "", x.owed, x.bought, x.bank],
        subtitle=_("Income year %(a)s to %(b)s") % {"a": first, "b": day}, filters=None,
        summary=[(_("Owed on %(d)s") % {"d": day}, money(x.owed), None), (_("Bought in the year"), money(x.bought), None), (_("The bank took"), money(x.bank), None)],
        prepared_for=_who(user),
        note=_("From the records kept in the app. Attach each bank's own statement for the last day.")
        + (" " + _("Not in the app on that day: %(names)s.") % {"names": ", ".join(r.card.name for r in x.unknown)} if x.unknown else ""),
        typed=[n for r in x.rows for n in _names(r.card)])
