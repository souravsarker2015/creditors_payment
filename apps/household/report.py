"""The household's lists as files (apps/core/exports.py): purchases, months, members, one member's account, categories. PDF or Excel."""
from decimal import Decimal

from django.utils.formats import date_format
from django.utils.translation import gettext as _, pgettext

from apps.core import serials
from apps.core.exports import Col, Report, money_total
from apps.core.numerals import Said
from apps.core.templatetags.ui import money

ZERO = Decimal(0)
TOP = 3                             # categories named on top of the PDF


def _for(user):
    return user.get_full_name() or user.username


def _total(cols, n, *amounts):
    """The last line: "Total (12)" and the sums under the last columns."""
    return [_("Total (%(n)s)") % {"n": n}, *([""] * (len(cols) - 1 - len(amounts))), *amounts]


def period(date_from, date_to):
    if not (date_from or date_to):
        return ""
    a, b = (date_format(d, "j M Y") if d else "…" for d in (date_from, date_to))
    return f"{a} – {b}"


def _biggest(by_name, total):
    top = sorted(by_name.items(), key=lambda x: -x[1])[:TOP]
    return [(name, f"{money(a)} · {a * 100 / total:.0f}%" if total else money(a), None) for name, a in top]


def purchases(user, items, filters, asked=()):
    """What the page of every purchase shows, with its filters (`asked`: what was typed or picked in them)."""
    items = list(items)
    cards = {p.pk: p.card_entry.card.name for p in items if getattr(p, "card_entry", None)}
    with_wallet, with_note = any(p.wallet_id for p in items), any((p.description or "").strip() for p in items)
    cols = [Col("#", "int", 0.5, key="no"), Col(_("Date"), "date", 1.2, key="date"), Col(_("Category"), "text", 1.6, key="category"), Col(pgettext("a person", "Paid by"), "text", 1.3, key="payer"),
            *([Col(_("Wallet"), "text", 1.2, key="wallet")] if with_wallet else []), *([Col(_("Credit card"), "text", 1.4, key="card")] if cards else []),
            *([Col(_("Description"), "text", 2.6, key="note")] if with_note else []), Col(_("Amount"), "money", 1.35, key="amount")]
    rows, by_category, by_me = [], {}, ZERO
    for i, p in enumerate(items, 1):
        name = p.category.name if p.category else _("No category")
        by_category[name] = by_category.get(name, ZERO) + p.amount
        by_me += p.amount if not p.buyer_id else ZERO
        rows.append([i, p.date, name, p.buyer.name if p.buyer_id else _("Me"), *([p.wallet.name if p.wallet_id else ""] if with_wallet else []),
                     *([cards.get(p.pk, "")] if cards else []), *([(p.description or "").strip()] if with_note else []), p.amount])
    total = sum(by_category.values(), ZERO)
    who = [(_("Paid by you"), money(by_me), None), (_("Paid by family"), money(total - by_me), None)] if ZERO < by_me < total else []
    return Report(title=_("Bazar purchases"), filename="bazar-purchases", columns=cols, rows=rows, filters=filters, totals=_total(cols, len(rows), total),
                  subtitle=_("What was bought for the house, and who paid."),
                  summary=[(_("Total Spent"), money(total), "critical"), *who, *_biggest(by_category, total)][:4], prepared_for=_for(user),
                  look="bazar", words={"count": len(rows), "total": money(total)}, typed=[*by_category, *(p.buyer.name for p in items if p.buyer_id), *asked])


def months(user, rows):
    """Each month's bazar: rows of {month, count, total}."""
    rows = [r for r in rows if r["month"]]
    cols = [Col(_("Month"), "text", 1.6, key="month"), Col(_("Purchases"), "int", 1, key="times"), Col(_("Average purchase"), "money", 1.3, key="average"), Col(_("Total Spent"), "money", 1.5, key="total")]
    total, n = money_total(r["total"] for r in rows), sum(r["count"] for r in rows)
    top = max(rows, key=lambda r: r["total"], default=None)
    return Report(
        title=_("Bazar by month"), filename="bazar-by-month", columns=cols,
        rows=[[Said(date_format(r["month"], "F Y")), r["count"], (r["total"] / r["count"]).quantize(Decimal("0.01")), r["total"]] for r in rows],
        totals=[_("Total (%(n)s)") % {"n": len(rows)}, n, "", total], subtitle=_("What the house bought each month."),
        summary=[(_("Total Spent"), money(total), "critical"), (_("A month, on average"), money(total / len(rows)), None),
                 (_("Highest month"), f"{date_format(top['month'], 'M Y')} · {money(top['total'])}", None)] if rows else [], prepared_for=_for(user),
        look="bazar_months", words={"count": n, "total": money(total)})


def members(user, items, filters, numbered=False, asked=()):
    """Who paid for bazar from their own money, what they got back and what's left. `numbered`: in your own order, with your numbers."""
    cols = [Col("#", "int", 0.4, key="no"), Col(_("Name"), "text", 2, key="name"), Col(_("Phone Number"), "text", 1.4, key="phone"), Col(_("Fronted"), "money", 1.3, key="out"),
            Col(_("Given Back"), "money", 1.3, key="back"), Col(_("Balance Due"), "money", 1.3, key="left"), Col(_("Status"), "text", 1.2, tone=True, key="status")]
    rows, tones = [], []
    for i, m in zip(serials.numbers(items) if numbered else range(1, len(items) + 1), items):
        over = m.balance_due < 0
        rows.append([i, m.name, m.phone, m.total_spent, m.total_settled, m.balance_due,
                     _("Given back too much") if over else _("Settled Up") if m.balance_due == 0 else _("You owe")])
        tones.append("warn" if over else "good" if m.balance_due == 0 else "critical")
    owe = money_total(max(m.balance_due, ZERO) for m in items)
    spent, given = money_total(m.total_spent for m in items), money_total(m.total_settled for m in items)
    return Report(title=_("Family members"), filename="household-members", columns=cols, rows=rows, tones=tones, filters=filters,
                  totals=[_("Total (%(n)s)") % {"n": len(rows)}, "", "", spent, given, spent - given, ""],
                  subtitle=_("Who paid for bazar from their own money, and what you owe them."),
                  summary=[(_("Fronted"), money(spent), None), (_("Given Back"), money(given), "good"), (_("You owe"), money(owe), "critical" if owe else "good")],
                  prepared_for=_for(user), look="members", words={"count": len(rows), "out": money(spent), "back": money(given), "left": money(owe)}, typed=[*asked, *(m.name for m in items)])


def account(user, member, activity, filters):
    """One member's account: what they bought and what you gave back, oldest first, with what was left after each."""
    left, bought, given, rows, tones = ZERO, ZERO, ZERO, [], []
    whole_story = not filters                                     # a part of it: what was left before isn't in the list, so no running balance
    cols = [Col(_("Date"), "date", 1.1, key="date"), Col(_("What"), "text", 1.4, key="what"), Col(_("Details"), "text", 2.4, key="note"), Col(_("They bought"), "money", 1.2, key="out"),
            Col(_("You gave back"), "money", 1.2, key="back"), *([Col(_("Left to give"), "money", 1.2, key="left")] if whole_story else [])]
    for item in sorted(activity, key=lambda x: (x.date, x.created_at)):
        buys = item.kind == "purchase"
        bought, given = bought + (item.amount if buys else ZERO), given + (ZERO if buys else item.amount)
        left = bought - given
        text = " · ".join(t for t in ((item.category.name if item.category else "", item.description) if buys else (item.note,)) if t)
        rows.append([item.date, _("Bazar") if buys else _("Given Back"), text, item.amount if buys else "", "" if buys else item.amount, *([left] if whole_story else [])])
        tones.append(None if buys else "good")
    due = member.balance_due
    return Report(
        title=_("%(name)s's account") % {"name": member.name}, filename=f"{member.name}-account", columns=cols, rows=rows, filters=filters,
        totals=[_("Total (%(n)s)") % {"n": len(rows)}, "", "", bought, given, *([left] if whole_story else [])],
        subtitle=_("Bazar paid from their own money, and what was given back."),
        summary=[(_("They bought"), money(bought), None), (_("You gave back"), money(given), "good"),
                 (_("Given back too much") if due < 0 else _("Left to give now"), money(abs(due)), "warn" if due < 0 else "critical" if due else "good")],
        prepared_for=_for(user), look="member_account",
        words={"person": member.name, "phone": member.phone or "", "out": money(bought), "back": money(given), "left": money(max(due, ZERO)),
               "period": filters[0] if filters else _("All Time")}, typed=[member.name, member.phone])


def categories(user, rows, filters):
    """What each category cost, the most first: rows of {name, total_amt, percent}."""
    cols = [Col("#", "int", 0.4, key="no"), Col(_("Category"), "text", 2.4, key="category"), Col(_("Share"), "pct", 0.9, key="pct"), Col(_("Total Spent"), "money", 1.5, key="total")]
    total = money_total(r["total_amt"] for r in rows)
    return Report(title=_("Bazar by category"), filename="bazar-by-category", columns=cols,
                  rows=[[i, r["name"], r["percent"], r["total_amt"]] for i, r in enumerate(rows, 1)], totals=_total(cols, len(rows), total), filters=filters,
                  subtitle=_("Which kind of thing the money went on."),
                  summary=[(_("Total Spent"), money(total), "critical"), *_biggest({r["name"]: r["total_amt"] for r in rows}, total)], prepared_for=_for(user),
                  look="bazar_categories", words={"count": len(rows), "total": money(total)}, typed=[r["name"] for r in rows])
