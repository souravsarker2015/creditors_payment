"""Your year (/year/): one year of your money on a page anyone enjoys reading, and next year's budgets set from what was really spent.

The figures are the Money report's own (overview/report.build), so the two always agree. Added here:
  * a few things worth knowing: the best month, the dearest one, the biggest purchase, days nothing was spent;
  * who owed what on the first morning of the year and on its last day (or today): people, shops, cards, merchants;
  * budgets: what each category cost a month on average over the year's finished months, rounded up; 5 or 10% less is one tap.
In January it opens on the year that just ended, and the bell says so once (ServerSettings.year_page_days).
"""
import calendar
import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_POST

from apps.budgets.models import Budget, BudgetScope
from apps.core.exports import Col, Report, Style, respond, wanted
from apps.core.templatetags.ui import money

from .report import Ledger, build

ZERO = Decimal(0)
ROWS = 10                     # categories offered a budget
CUTS = (0, 5, 10)             # % less than was spent


def year_from(request, today):
    raw = request.GET.get("year", "").strip()
    if raw.isdigit() and 2000 <= int(raw) <= today.year:
        return int(raw)
    return today.year - 1 if today.month == 1 else today.year


# ── who owes what, on two days ──

@dataclass
class Debt:
    name: str
    before: Decimal
    now: Decimal
    url: str
    mine: bool                # what you owe (less of it is good)

    @property
    def diff(self):
        return self.now - self.before

    @property
    def tone(self):
        return "" if not self.diff else ("good" if (self.diff < 0) == self.mine else "critical")


def _left(model, owner, out_type, back_type, user, day):
    """What was open with everyone still on the list at the end of `day`."""
    got = model.objects.filter(**{f"{owner}__user": user, f"{owner}__is_active": True}, date__lte=day).aggregate(
        out=Sum("amount", filter=Q(transaction_type=out_type)), back=Sum("amount", filter=Q(transaction_type=back_type)))
    return (got["out"] or ZERO) - (got["back"] or ZERO)


def debts(user, first, last):
    """[Debt] on the morning of `first` and at the end of `last`; what was never owed is left out."""
    from apps.cards.services import merchants_owed, total_owed
    from apps.creditors.models import Transaction as CT
    from apps.debtors.models import Transaction as DT
    from apps.goals.samity import balances_on
    from apps.shops.models import Transaction as ST

    eve = first - timedelta(days=1)
    rows = [
        (_("You owe people"), lambda d: _left(CT, "creditor", CT.BORROW, CT.REPAY, user, d), "creditor_list", True),
        (_("You owe shops"), lambda d: _left(ST, "shop", ST.PURCHASE, ST.PAYMENT, user, d), "shop_list", True),
        (_("On your credit cards"), lambda d: total_owed(user, d), "card_dashboard", True),
        (_("Samity payments left"), lambda d: balances_on(user, d)[1], "samity_list", True),
        (_("People owe you"), lambda d: _left(DT, "debtor", DT.LEND, DT.RECEIVE, user, d), "debtor_list", False),
        (_("Merchants owe you"), lambda d: merchants_owed(user, d), "card_merchants", False),
        (_("Your money in samities"), lambda d: balances_on(user, d)[0], "samity_list", False),
    ]
    found = [Debt(name, ask(eve), ask(last), reverse(page), mine) for name, ask, page, mine in rows]
    return [d for d in found if d.before or d.now]


# ── worth knowing ──

def _quiet_days(user, first, last):
    """Days of the year nothing was spent on: (how many, the longest run of them)."""
    spent = Ledger(user).days_spent(first, last)
    if not spent:
        return 0, 0
    quiet = longest = run = 0
    day = min(spent)                                         # before the first entry nobody was writing anything down
    while day <= last:
        run = 0 if day in spent else run + 1
        quiet += day not in spent
        longest = max(longest, run)
        day += timedelta(days=1)
    return quiet, longest


@dataclass
class Fact:
    icon: str
    title: str
    text: str
    url: str = ""
    tone: str = ""


def facts(user, d, first, last):
    out = []
    lived = [m for m in d["months"] if not m["future"] and (m["in"] or m["out"])]
    full = [m for m in lived if m["start"].replace(day=calendar.monthrange(m["start"].year, m["start"].month)[1]) <= last]
    best = max(full, key=lambda m: m["net"], default=None)
    if best and best["net"] > 0:
        out.append(Fact("trophy", _("Best month: %(m)s") % {"m": date_format(best["start"], "F")}, _("You kept %(a)s.") % {"a": money(best["net"])}, best["url"], "good"))
    dear = max(full, key=lambda m: m["out"], default=None)
    if dear and dear["out"] and len(full) > 1:
        out.append(Fact("cart", _("Costliest month: %(m)s") % {"m": date_format(dear["start"], "F")}, _("%(a)s went out.") % {"a": money(dear["out"])}, dear["url"]))
    if d["biggest"]:
        b = d["biggest"][0]
        note = f" ({b['note']})" if b["note"] else ""
        out.append(Fact("tag", _("Biggest purchase: %(a)s") % {"a": money(b["amount"])}, f"{b['label']}{note}, {date_format(b['date'], 'j M')}", b["url"]))
    if len(full) > 1:
        plus = sum(1 for m in full if m["net"] > 0)
        out.append(Fact("sun", ngettext("%(n)s month you kept something", "%(n)s months you kept something", plus) % {"n": plus},
                        _("out of %(n)s finished months") % {"n": len(full)}, "", "good" if plus * 2 >= len(full) else ""))
    quiet, longest = _quiet_days(user, first, last)
    if quiet:
        out.append(Fact("sparkles", ngettext("%(n)s day without spending", "%(n)s days without spending", quiet) % {"n": quiet},
                        ngettext("The longest run: %(n)s day", "The longest run: %(n)s days", longest) % {"n": longest}))
    out.append(Fact("edit", ngettext("%(n)s thing written down", "%(n)s things written down", d["entries"]) % {"n": d["entries"]}, _("That's why this page can tell you all this.")))
    return out


# ── next year's budgets ──

def tidy(amount):
    """Rounded up to a figure that's easy to remember: steps of ৳100 below ৳2,000, ৳500 above."""
    step = 100 if amount < 2000 else 500
    return Decimal(max(math.ceil(amount / step), 1) * step)


def _span(year, today):
    """The year's finished months, as (first day, last day, how many); in January of a running year there are none."""
    first = date(year, 1, 1)
    last = date(year, 12, 31) if year < today.year else today.replace(day=1) - timedelta(days=1)
    if year == today.year and today == date(year, 12, 31):
        last = today
    return (first, last, last.month) if last >= first else None


def ideas(user, year, today):
    """[{"key", "name", "average", "amount", "now": the budget there is already, or None}] for everything that was spent on."""
    span = _span(year, today)
    if span is None:
        return []
    first, last, _months = span
    spent = user.expenses.filter(date__gte=first, date__lte=last)
    bazar = user.household_purchases.filter(date__gte=first, date__lte=last)
    begun = [d for d in (spent.order_by("date").values_list("date", flat=True).first(), bazar.order_by("date").values_list("date", flat=True).first()) if d]
    if not begun:
        return []
    months = last.month - min(begun).month + 1               # someone who started in October isn't averaged over ten empty months
    have = {(b.scope, b.category_id): b.amount for b in user.budgets.all()}
    rows = [("expenses", BudgetScope.ALL_EXPENSES.label, spent.aggregate(t=Sum("amount"))["t"], ("expenses", None)),
            ("bazar", BudgetScope.BAZAR.label, bazar.aggregate(t=Sum("amount"))["t"], ("bazar", None))]
    for r in (spent.filter(category__is_active=True).order_by().values("category_id", "category__name").annotate(t=Sum("amount")).order_by("-t")[:ROWS]):
        rows.append((str(r["category_id"]), r["category__name"], r["t"], ("category", r["category_id"])))
    return [{"key": key, "name": name, "average": total / months, "amount": tidy(total / months), "now": have.get(at), "all": at[0] != "category"}
            for key, name, total, at in rows if total]


# ── the page ──

def _report(user, year, label, d, facts_, owed):
    months = [m for m in d["months"] if not m["future"]]
    rows = [[date_format(m["start"], "F"), m["in"], m["out"], m["net"]] for m in months]
    went = "; ".join(f"{name}: {money(amount)}" for name, amount, _url in d["out_rows"][:8])
    lines = [_("Where it went") + ": " + went if went else "", *(f"{x.name}: " + _("%(a)s to %(b)s") % {"a": money(x.before), "b": money(x.now)} for x in owed)]
    return Report(
        title=_("My year %(y)s") % {"y": year}, filename=f"my-year-{year}", subtitle=_("What came in, what went out and what was left, month by month."),
        columns=[Col(_("Month"), "text", 1.6, key="month"), Col(_("Money in"), "money", 1.4, key="in"), Col(_("Money out"), "money", 1.4, key="out"),
                 Col(_("Saved"), "money", 1.4, key="saved", tone=True)],
        rows=rows, tones=["critical" if m["net"] < 0 else "good" if m["net"] > 0 else None for m in months],
        totals=[_("Total"), d["in_total"], d["out_total"], d["net"]], filters=[label],
        summary=[(_("Money in"), money(d["in_total"]), "good"), (_("Money out"), money(d["out_total"]), "critical"),
                 (_("Saved") if d["net"] >= 0 else _("Overspent"), money(abs(d["net"])), "good" if d["net"] >= 0 else "critical")],
        note="\n".join(x for x in lines if x), prepared_for=user.get_full_name() or user.username, look="year", style=Style(upright=True),
        words={"period": str(year), "total": money(d["net"]), "count": d["entries"]}, typed=[name for name, _amount, _url in d["out_rows"]])


@login_required
def year_view(request):
    today, user = timezone.localdate(), request.user
    year = year_from(request, today)
    first, end = date(year, 1, 1), date(year, 12, 31)
    last = min(end, today)
    d = build(user, "year", first, end, today)
    owed = debts(user, first, last)
    label = str(year) if last == end else _("%(a)s to %(b)s") % {"a": date_format(first, "j F Y"), "b": date_format(last, "j F Y")}
    if wanted(request):
        return respond(_report(user, year, label, d, (), owed), wanted(request), request)
    top = max((abs(m["net"]) for m in d["months"]), default=ZERO)
    for m in d["months"]:
        m["height"] = max(int(abs(m["net"]) / top * 50), 2) if top and m["net"] else 0
    return render(request, "overview/year.html", {
        **d, "year": year, "label": label, "last": last, "running": last < end, "today": today, "facts": facts(user, d, first, last) if d["entries"] else [],
        "owed": owed, "ideas": ideas(user, year, today) if year >= today.year - 1 else [], "cuts": CUTS, "budget_year": year + 1,
        "older": year - 1 if year > 2000 else None, "newer": year + 1 if year < today.year else None, "size": abs(d["net"]),
        "dl_pairs": [("year", year)], "report_url": reverse("money_report") + f"?year={year}",
    })


@login_required
@require_POST
def year_budgets_view(request):
    """The ticked budgets, made or changed; every other one stays as it is."""
    user, saved, wrong = request.user, 0, []
    mine = dict(user.expense_categories.values_list("pk", "name"))
    with transaction.atomic():
        for key in dict.fromkeys(request.POST.getlist("pick")):
            if key in ("expenses", "bazar"):
                at, name = {"scope": key, "category": None}, BudgetScope(key).label
            elif key.isdigit() and int(key) in mine:
                at, name = {"scope": BudgetScope.CATEGORY, "category_id": int(key)}, mine[int(key)]
            else:
                continue
            try:
                amount = Decimal(request.POST.get(f"amount_{key}", "").replace(",", "").strip()).quantize(Decimal("0.01"))
            except InvalidOperation:
                amount = ZERO
            if not 1 <= amount < 10 ** 10:
                wrong.append(str(name))
                continue
            Budget.objects.update_or_create(user=user, **at, defaults={"amount": amount})
            saved += 1
    if wrong:
        messages.error(request, _("These need an amount: %(names)s.") % {"names": ", ".join(wrong)})
    if saved:
        messages.success(request, ngettext("%(n)s budget is set. It counts each month from now on.", "%(n)s budgets are set. They count each month from now on.", saved) % {"n": saved})
        return redirect("budget_list")
    if not wrong:
        messages.info(request, _("Tick the budgets you want first."))
    year = request.POST.get("year", "")
    return redirect(reverse("year") + (f"?year={year}" if year.isdigit() else "") + "#budgets")


def bell(user, today, days):
    """In the first `days` days of January: the year that ended, when something was written down in it. (year) or None."""
    if today.month != 1 or today.day > days:
        return None
    year = today.year - 1
    led = Ledger(user)
    span = date(year, 1, 1), date(year, 12, 31)
    return year if any(led._in(qs, *span).exists() for qs in (*led.outgoings, *led.incomings)) else None
