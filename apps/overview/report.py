"""Money report: one month or one year at a glance — where the money came
from, where it went, how that compares with the period before, the biggest
spends, and loans given and taken. Downloadable as a PDF or an Excel sheet (_file).

The totals follow the same rules as Home: money in is income, contributions
and what family members paid you back for their add-on credit card; money out is what left your hands — expenses, bazar you paid
for yourself, and what you paid shops and family back, and fees on moving money
between wallets (a purchase on credit, or one a family member paid for, is a
balance until then, not spending)."""
import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db.models import Count, DecimalField, IntegerField, Sum, Value
from django.db.models.functions import Coalesce, ExtractMonth

from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, pgettext

from apps.cards.models import AddonCard
from apps.contributors.models import Contribution
from apps.core.exports import Col, Report, Style, respond, wanted
from apps.core.kept_sql import num
from apps.core.numerals import Said
from apps.core.stats import change, ranked
from apps.core.templatetags.ui import money
from apps.creditors.models import Transaction as CreditorTx
from apps.debtors.models import Transaction as DebtorTx
from apps.expense.models import Expense
from apps.goals import samity
from apps.goals.models import GoalEntry
from apps.household.models import Purchase, Settlement
from apps.income.models import IncomeTransaction
from apps.shops.models import Transaction as ShopTx
from apps.wallets.models import Transfer

ZERO = Decimal("0.00")


def _total(qs, field="amount"):
    return qs.aggregate(t=Coalesce(Sum(field), Value(0, output_field=DecimalField())))["t"]


def _period(request, today):
    """(kind, start, end, label) from ?month=YYYY-MM or ?year=YYYY; this month by default."""
    raw_year, raw_month = request.GET.get("year", "").strip(), request.GET.get("month", "").strip()
    if raw_year.isdigit() and 2000 <= int(raw_year) <= 2100:
        y = int(raw_year)
        return "year", date(y, 1, 1), date(y, 12, 31), str(y)
    try:
        y, m = (int(p) for p in raw_month.split("-")[:2])
        start = date(y, m, 1) if 2000 <= y <= 2100 else today.replace(day=1)
    except (TypeError, ValueError):
        start = today.replace(day=1)
    end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    return "month", start, end, date_format(start, "F Y")


def _shift(kind, start, n):
    if kind == "year":
        return date(start.year + n, 1, 1)
    index = start.year * 12 + start.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def _query(kind, start):
    return "?" + urlencode({"year": start.year} if kind == "year" else {"month": f"{start:%Y-%m}"})


class Ledger:
    """The person's money in and money out, for any date range."""

    def __init__(self, user):
        self.income = IncomeTransaction.objects.filter(source__user=user)
        self.contrib = Contribution.objects.filter(contributor__user=user)
        self.expense = Expense.objects.filter(user=user)
        self.bazar = Purchase.objects.filter(user=user, buyer__isnull=True)
        self.shops = ShopTx.objects.filter(shop__user=user, transaction_type=ShopTx.PAYMENT, let_go=False)
        self.paid_back = Settlement.objects.filter(member__user=user)
        from apps.cards.services import money_out_querysets

        # Credit cards: what was bought with one, and bank charges, are spent when they happen; money taken
        # out to bKash is borrowed (spent later, from the wallet), and paying the bill is paying that back.
        self.cards, self.card_fees = money_out_querysets(user)
        # ...and a family member paying you back for what they bought on their add-on card is money in.
        from apps.cards.services import money_in_querysets

        self.family_back = money_in_querysets(user)
        self.incomings = (self.income, self.contrib, self.family_back)
        self.outgoings = (self.expense, self.bazar, self.shops, self.paid_back, self.cards)
        self.fees = Transfer.objects.filter(user=user)     # the fee only: the amount just moves between wallets

    def months(self, user, today):
        """{part: {month number: (all of it, up to today's day of the month)}} for every part of the money in and out, in one question.
        A month's number: year × 12 + month. The parts have this class's names; "contrib_on": contributors still active."""
        from django.db.models import CharField, F, Q
        from django.db.models.functions import ExtractMonth, ExtractYear

        from apps.core import kept_sql

        def question():
            asks = []
            for part, qs, amount in (("income", self.income, "amount"), ("contrib", self.contrib, "amount"),
                                     ("contrib_on", self.contrib.filter(contributor__is_active=True), "amount"), ("family_back", self.family_back, "amount"),
                                     ("expense", self.expense, "amount"), ("bazar", self.bazar, "amount"), ("shops", self.shops, "amount"),
                                     ("paid_back", self.paid_back, "amount"), ("cards", self.cards, "amount"),
                                     ("fees", self.fees, "fee"), ("card_fees", self.card_fees, "fee")):
                asks.append(qs.order_by().annotate(flow_part=Value(part, output_field=CharField()), flow_month=ExtractYear("date") * 12 + ExtractMonth("date"))
                            .values("flow_part", "flow_month").annotate(whole=Sum(F(amount)), so_far=Sum(F(amount), filter=Q(date__day__lte=today.day)))
                            .values_list("flow_part", "flow_month", "whole", "so_far"))
            return asks[0].union(*asks[1:], all=True).order_by()

        out = {}
        for part, month, whole, so_far in kept_sql.rows(("months", user.pk, today.day), question):
            out.setdefault(part, {})[int(month)] = (kept_sql.num(whole), kept_sql.num(so_far))
        return out

    @staticmethod
    def _in(qs, start, end):
        return qs.filter(date__gte=start, date__lte=end)

    @property
    def _flows(self):
        """(1 in or -1 out, what, the field that counts, whether each is a record of its own) for everything that moves the totals."""
        return [*((1, qs, "amount", True) for qs in self.incomings), *((-1, qs, "amount", True) for qs in self.outgoings),
                (-1, self.fees, "fee", False), (-1, self.card_fees, "fee", False)]

    def both(self, *spans):
        """[(money in, money out, how many records)] for each (first day, last day), all in one question."""
        asks = []
        for i, (start, end) in enumerate(spans):
            for way, qs, amount, counts in self._flows:
                asks.append(self._in(qs, start, end).order_by()
                            .annotate(flow_span=Value(i, output_field=IntegerField()), flow_way=Value(way, output_field=IntegerField()))
                            .values("flow_span", "flow_way").annotate(flow_sum=Sum(amount), flow_n=Count("pk") if counts else Value(0, output_field=IntegerField()))
                            .values_list("flow_span", "flow_way", "flow_sum", "flow_n"))
        out = [[ZERO, ZERO, 0] for _span in spans]
        for i, way, total, n in asks[0].union(*asks[1:], all=True).order_by():
            out[i][way < 0] += num(total)
            out[i][2] += n
        return out

    def by_month(self, start, end):
        """{month of the year: [in, out]} between two days of one year, in one question."""
        asks = [self._in(qs, start, end).order_by().annotate(flow_month=ExtractMonth("date"), flow_way=Value(way, output_field=IntegerField()))
                .values("flow_month", "flow_way").annotate(flow_sum=Sum(amount)).values_list("flow_month", "flow_way", "flow_sum")
                for way, qs, amount, _counts in self._flows]
        out = {}
        for month, way, total in asks[0].union(*asks[1:], all=True).order_by():
            out.setdefault(month, [ZERO, ZERO])[way < 0] += num(total)
        return out

    def days_spent(self, start, end):
        """The days something was spent on, in one question."""
        asks = [self._in(qs, start, end).order_by().values_list("date", flat=True) for qs in self.outgoings]
        return set(asks[0].union(*asks[1:]).order_by())


def _where(led, kind, first, start, end):
    """Where the money went between two days: {what it is: (its name, how much, the page that shows it)}."""
    def span(qs):
        return led._in(qs, start, end)

    dates = urlencode({"date_from": start.isoformat(), "date_to": end.isoformat()})
    out = {}
    for r in span(led.expense).values("category_id", "category__name").annotate(t=Sum("amount")):
        out["expense", r["category_id"]] = (r["category__name"] or _("No category"), r["t"],
                                            f"{reverse('expense_list')}?{dates}" + (f"&category={r['category_id']}" if r["category_id"] else ""))
    family_spent = _total(span(led.cards.filter(kind="spend", holder__isnull=False)))
    for key, name, amount, url in (
            ("bazar", _("Bazar (household)"), _total(span(led.bazar)), reverse("household_dashboard")),
            ("shops", _("Paid to shops"), _total(span(led.shops)), reverse("shop_dashboard")),
            ("paid_back", _("Paid back to family"), _total(span(led.paid_back)), reverse("household_dashboard")),
            ("fees", _("Transfer fees"), _total(span(led.fees), "fee"), reverse("wallet_list")),
            ("cards", _("Credit card spending, by you") if family_spent else _("Credit card spending"),
             _total(span(led.cards.filter(kind="spend", holder__isnull=True))), reverse("card_dashboard")),
            # bought by family members on their add-on cards: still your bill, so still your spending
            ("family", _("Family add-on cards"), family_spent, reverse("card_family") + f"?year={first.year}"),
            ("card_costs", _("Credit card fees & charges"), _total(span(led.cards.exclude(kind="spend"))) + _total(span(led.card_fees), "fee"),
             reverse("card_dashboard"))):
        if amount:
            out[key] = (name, amount, url)
    return out


@dataclass
class Change:
    name: str
    now: Decimal
    before: Decimal
    url: str

    @property
    def diff(self):
        return self.now - self.before


LOANS = (("borrowed", gettext_lazy("Borrowed")), ("repaid", gettext_lazy("Paid back")), ("lent", gettext_lazy("Lent")), ("got_back", gettext_lazy("Got back")))
SAMITY = (("samity_paid", gettext_lazy("Paid into samities")), ("samity_got", gettext_lazy("Got from samities")))
SHOWN = 4                           # the biggest changes, up and down each


def differences(now, before):
    """What made this period cost more or less than the one before: {"up": the biggest rises, "down": the biggest falls, "diff": all of it}.
    A change too small to matter (under 1% of what was spent before) is left out."""
    total_now, total_before = (sum((row[1] for row in d.values()), ZERO) for d in (now, before))
    least = total_before / 100
    rows = []
    for key in {**now, **before}:
        name, _amount, url = now.get(key) or before[key]
        rows.append(Change(str(name), now[key][1] if key in now else ZERO, before[key][1] if key in before else ZERO, url))
    rows = [r for r in rows if abs(r.diff) >= least and r.diff]
    up = sorted((r for r in rows if r.diff > 0), key=lambda r: -r.diff)[:SHOWN]
    down = sorted((r for r in rows if r.diff < 0), key=lambda r: r.diff)[:SHOWN]
    return {"up": up, "down": down, "lists": [("up", up, "critical"), ("down", down, "good")], "diff": total_now - total_before, "less": total_before - total_now}


def build(user, kind, start, end, today):
    led = Ledger(user)
    upto = min(end, today) if start <= today else end      # a period still running is counted up to today
    # The period before: the same number of days, so a half-gone month is
    # compared with the same half of last month.
    prev_start = _shift(kind, start, -1)
    prev_upto = prev_start + (upto - start)
    if kind == "month":
        last_day = calendar.monthrange(prev_start.year, prev_start.month)[1]
        prev_upto = min(prev_upto, prev_start.replace(day=last_day))
    partial = start <= today < end
    (in_total, out_total, entries), (prev_in, prev_out, _n), *so_far = led.both((start, end), (prev_start, prev_upto), *([(start, upto)] if partial else []))
    in_now, out_now = so_far[0][:2] if so_far else (in_total, out_total)

    def span(qs):
        return led._in(qs, start, end)

    where = _where(led, kind, start, start, end)
    out_rows = [tuple(row) for row in where.values()]
    family_url = reverse("card_family") + f"?year={start.year}"
    # what was spent more or less on than in the same days before (the same rows, for both)
    now = _where(led, kind, start, start, upto) if partial else where
    before = _where(led, kind, prev_start, prev_start, prev_upto) if prev_out else {}
    changes = differences(now, before) if prev_out else None
    in_rows = [(r["source__name"], r["t"], reverse("income_source_detail", args=[r["source_id"]]))
               for r in span(led.income).values("source_id", "source__name").annotate(t=Sum("amount"))]
    in_rows += [(r["contributor__name"], r["t"], reverse("contributor_detail", args=[r["contributor_id"]]))
                for r in span(led.contrib).values("contributor_id", "contributor__name").annotate(t=Sum("amount"))]
    names = dict(AddonCard.objects.filter(card__user=user).values_list("pk", "name"))
    for r in span(led.family_back).values("addon_id").annotate(t=Sum("amount")):
        url = (reverse("card_addon_statement", args=[r["addon_id"]]) + f"?month={start:%Y-%m}") if kind == "month" else family_url
        in_rows.append((_("%(name)s paid back (add-on card)") % {"name": names.get(r["addon_id"], "")}, r["t"], url))

    biggest = [{"date": e.date, "label": e.category.name if e.category else _("Expense"), "note": e.note, "amount": e.amount,
                "url": reverse("expense_edit", args=[e.pk])}
               for e in span(led.expense).select_related("category").order_by("-amount", "-date")[:6]]
    biggest += [{"date": p.date, "label": _("Bazar") + (f" · {p.category.name}" if p.category else ""), "note": getattr(p, "note", ""),
                 "amount": p.amount, "url": reverse("household_purchase_edit", args=[p.pk])}
                for p in span(led.bazar).select_related("category").order_by("-amount", "-date")[:6]]
    # what was bought on a credit card is spending too (it is in "Where it went"), so a big card purchase shows here as well
    biggest += [{"date": c.date, "label": _("Credit card") + f" · {c.card.name}" + (f" · {c.holder.name}" if c.holder_id else ""),
                 "note": c.note, "amount": c.amount, "url": reverse("card_entry_detail", args=[c.pk])}
                for c in span(led.cards.filter(kind="spend")).select_related("card", "holder").order_by("-amount", "-date")[:6]]
    biggest = sorted(biggest, key=lambda r: (-r["amount"], r["date"]))[:6]

    def tx(model, owner, kind_value):
        return _total(model.objects.filter(**{f"{owner}__user": user, "transaction_type": kind_value, "let_go": False, "date__gte": start, "date__lte": end}))

    loans = {
        "borrowed": tx(CreditorTx, "creditor", CreditorTx.BORROW),
        "repaid": tx(CreditorTx, "creditor", CreditorTx.REPAY),
        "lent": tx(DebtorTx, "debtor", DebtorTx.LEND),
        "got_back": tx(DebtorTx, "debtor", DebtorTx.RECEIVE),
    }
    paid_in, got_out = samity.moved(user, start, end)
    loans.update(samity_paid=paid_in, samity_got=got_out)
    goal_entries = GoalEntry.objects.filter(goal__user=user, date__gte=start, date__lte=end)
    saved_goals = _total(goal_entries.filter(kind=GoalEntry.DEPOSIT)) - _total(goal_entries.filter(kind=GoalEntry.WITHDRAW))

    months = []
    if kind == "year":
        flows = led.by_month(start, end)
        top = Decimal(0)
        for m in range(1, 13):
            first = date(start.year, m, 1)
            a, b = flows.get(m, (ZERO, ZERO))
            months.append({"start": first, "in": a, "out": b, "net": a - b, "future": first > today,
                           "url": reverse("money_report") + _query("month", first)})
            top = max(top, a, b)
        for row in months:
            row["in_bar"] = int(row["in"] / top * 100) if top else 0
            row["out_bar"] = int(row["out"] / top * 100) if top else 0

    days = max((upto - start).days + 1, 1) if start <= today else (end - start).days + 1
    net = in_total - out_total
    return {
        "in_total": in_total,
        "out_total": out_total,
        "net": net,
        "savings_rate": int(net / in_total * 100) if in_total > 0 else None,
        "daily_out": (out_total / days).quantize(Decimal("1")) if out_total else ZERO,
        "days": days,
        "in_change": change(in_now, prev_in),
        "out_change": change(out_now, prev_out),
        "prev_in": prev_in,
        "prev_out": prev_out,
        "partial": partial,
        "in_rank": ranked(in_rows),
        "out_rank": ranked(out_rows),
        "in_rows": sorted(in_rows, key=lambda r: -r[1]),
        "out_rows": sorted(out_rows, key=lambda r: -r[1]),
        "changes": changes,
        "biggest": biggest,
        "loans": loans,
        "has_loans": any(loans.values()),
        "saved_goals": saved_goals,
        "anything": bool(entries or saved_goals or any(loans.values())),        # a month with only a loan in it isn't empty
        "months": months,
        "where": where,
        "now": now,
        "before": before,
        "entries": entries,
        "family_in": _total(span(led.family_back)),
    }


@login_required
def report_view(request):
    today = timezone.localdate()
    kind, start, end, label = _period(request, today)
    data = build(request.user, kind, start, end, today)
    if wanted(request):
        return respond(_file(request.user, kind, start, label, data, today), wanted(request), request)
    if request.GET.get("format") in ("xlsx", "csv"):
        return _csv(kind, start, label, data)
    prev, nxt = _shift(kind, start, -1), _shift(kind, start, 1)
    first_year = min((d.year for d in (
        Expense.objects.filter(user=request.user).order_by("date").values_list("date", flat=True)[:1].first(),
        IncomeTransaction.objects.filter(source__user=request.user).order_by("date").values_list("date", flat=True)[:1].first(),
    ) if d), default=today.year)
    return render(request, "overview/report.html", {
        **data,
        "kind": kind,
        "start": start,
        "end": end,
        "label": label,
        "today": today,
        "prev": prev,
        "prev_url": _query(kind, prev),
        "next_url": _query(kind, nxt) if nxt <= today else None,
        "this_url": _query(kind, today.replace(day=1) if kind == "month" else date(today.year, 1, 1)),
        "is_current": start <= today <= end,
        "switch_url": _query("year" if kind == "month" else "month", start if kind == "month" else
                             (today.replace(day=1) if start.year == today.year else date(start.year, 12, 1))),
        "dl_pairs": [("year", start.year) if kind == "year" else ("month", f"{start:%Y-%m}")],
        "years": list(range(today.year, min(first_year, today.year) - 1, -1)),
        "month_value": f"{start:%Y-%m}",
    })


def _file(user, kind, start, label, d, today):
    """The report as a PDF or Excel file (apps/core/exports.py): one table in parts, each part starting with its own total. The part of the
    whole stands beside each line and, for what went out, what it was in the same days before."""
    rows, tones = [], []

    def line(name, amount, whole=None, before=None, diff=None):
        rows.append([name, amount, round(amount * 100 / whole) if whole and amount > 0 else None, before, diff])
        tones.append(None if not diff else "critical" if diff > 0 else "good")

    def part(name, amount=None):
        rows.append([Said(name), amount, None, None, None])
        tones.append("head")

    if d["in_rows"]:
        part(_("Where it came from"), d["in_total"])
        for name, amount, _url in d["in_rows"]:
            line(name, amount, d["in_total"])
    if d["out_rows"]:
        part(_("Where it went"), d["out_total"])
        gone = {key: (row[0], ZERO, "") for key, row in d["before"].items() if key not in d["where"]}      # spent on before, nothing now
        for key, (name, amount, _url) in [*sorted(d["where"].items(), key=lambda kv: -kv[1][1]), *gone.items()]:
            if not d["before"]:
                line(name, amount, d["out_total"])
                continue
            old = d["before"][key][1] if key in d["before"] else ZERO
            line(name, amount, d["out_total"], old, (d["now"][key][1] if key in d["now"] else ZERO) - old)
    if d["months"]:
        part(_("What was kept, month by month"), d["net"])
        for m in d["months"]:
            if m["in"] or m["out"]:
                line(Said(date_format(m["start"], "F")), m["net"])
    if d["has_loans"]:
        part(_("Loans"))
        for key, title in (*LOANS, *SAMITY):
            if d["loans"][key]:
                line(title, d["loans"][key])
    if d["saved_goals"]:
        part(_("Put aside for goals"), d["saved_goals"])
    columns = [Col(_("What"), "text", 3, key="what"), Col(_("Amount"), "money", 1.4, key="amount"), Col(_("Part of it"), "pct", 0.9, key="part"),
               Col(pgettext("money", "Before"), "money", 1.4, key="before"), Col(_("More or less"), "money", 1.4, key="diff", tone=True)]
    if not d["before"]:                          # nothing to compare with: no two empty columns
        columns, rows = columns[:3], [row[:3] for row in rows]
    lines = []
    if d["biggest"]:
        lines.append(_("Biggest spends") + ": " + "; ".join(
            f"{date_format(b['date'], 'j M')}, {b['label']}" + (f" ({b['note']})" if b["note"] else "") + f": {money(b['amount'])}" for b in d["biggest"]))
    if d["partial"] and d["before"]:
        lines.append(_("“Before” and “More or less” are for the same days, up to %(day)s.") % {"day": date_format(today, "j M")})
    kept = d["net"] >= 0
    typed = [r[0] for r in rows if not isinstance(r[0], Said)] + [x for b in d["biggest"] for x in (b["label"], b["note"]) if x]
    return Report(
        title=_("Money report"), filename=f"money-report-{start.year}" + ("" if kind == "year" else f"-{start.month:02d}"),
        subtitle=_("Where the money came from and where it went."), filters=[label],
        columns=columns, rows=rows, tones=tones, totals=[_("Saved") if kept else _("Overspent"), abs(d["net"]), *[None] * (len(columns) - 2)],
        summary=[(_("Money in"), money(d["in_total"]), "good"), (_("Money out"), money(d["out_total"]), "critical"),
                 (_("Saved") if kept else _("Overspent"), money(abs(d["net"])), "good" if kept else "critical"),
                 (_("A day on average"), money(d["daily_out"]), None)],
        note="\n".join(lines), prepared_for=user.get_full_name() or user.username, look="money_report", style=Style(upright=True),
        words={"period": label, "total": money(d["net"]), "count": d["entries"]}, typed=typed)


def _csv(kind, start, label, data):
    """The old ?format=xlsx address, which bookmarks may still have: a plain sheet of the totals, where money came from and went, by month."""
    from apps.core import sheets

    name = f"money-report-{start.year}" + ("" if kind == "year" else f"-{start.month:02d}")
    w = sheets.Writer(_("Money report"))
    w.title(_("Money report"), label)
    w.writerow([])
    w.header([_("In short"), _("Amount")])
    w.writerow([_("Money in"), data["in_total"]])
    w.writerow([_("Money out"), data["out_total"]])
    w.total([_("Saved"), data["net"]])
    w.writerow([])
    w.header([_("Where it came from"), _("Amount")])
    for name_, value, _url in data["in_rows"]:
        w.writerow([name_, value])
    w.writerow([])
    w.header([_("Where it went"), _("Amount")])
    for name_, value, _url in data["out_rows"]:
        w.writerow([name_, value])
    if data["changes"] and (data["changes"]["up"] or data["changes"]["down"]):
        w.writerow([])
        w.header([_("What made the difference"), _("Before"), _("Now"), _("Change")])
        for row in (*data["changes"]["up"], *data["changes"]["down"]):
            w.writerow([row.name, row.before, row.now, row.diff])
    if data["months"]:
        w.writerow([])
        w.header([_("Month"), _("Money in"), _("Money out"), _("Saved")])
        for m in data["months"]:
            w.writerow([date_format(m["start"], "F Y"), m["in"], m["out"], m["net"]])
    if data["has_loans"]:
        w.writerow([])
        w.header([_("Loans"), _("Amount")])
        loans = data["loans"]
        for key, title in (*LOANS, *(row for row in SAMITY if loans[row[0]])):
            w.writerow([title, loans[key]])
    return w.response(f"{name}.xlsx")
