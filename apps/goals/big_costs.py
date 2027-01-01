"""Big costs of the year (/goals/big-costs/): Eid, school fees, insurance… and what to put aside each month so none is a surprise.

The costs are BigCost rows, each with its next day; paying one ("I paid it") writes the expense, takes the money out of the jar and moves the
day on (every year, every half year, or a moon year: MOON days). Repeating expenses that come every year or every 3 months are counted too.

How much a month (`plan`): the smallest amount that, put aside every month from this one on, is enough on each day of the next YEAR days. So
one big cost close by can ask for more now than later; `later` is what's enough after it, and so on (`_steps`). What was put aside already this month is taken off.

The jar is a savings goal (SavingsGoal.is_jar, one a person). Its target follows the costs. No money moves: it says how much of what's in your
wallets is meant for these.
"""
import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy as _l, ngettext
from django.views.decorators.http import require_POST

from apps.core.templatetags.ui import money
from apps.expense.models import Expense, RecurringExpense, RecurringFrequency
from apps.trash.undo import delete_with_undo
from apps.wallets.forms import WalletFieldMixin
from apps.wallets.services import warn_if_short

from .models import BigCost, GoalEntry, SavingsGoal
from .services import add_months, saved_amount, sync_reached

ZERO = Decimal(0)
YEAR = 365                       # days the plan looks ahead
MOON = 354                       # a moon year, as in zakat/services.py
ROUND = Decimal(50)              # the amount a month is rounded up to this
# (what it is, how often it comes, month and day it usually falls on; None: by the moon, from ISLAMIC below)
IDEAS = [
    ("🌙", _l("Eid-ul-Fitr"), BigCost.MOON, "fitr"), ("🐄", _l("Qurbani Eid"), BigCost.MOON, "adha"), ("🎓", _l("School admission and fees"), BigCost.YEAR, (1, 5)),
    ("🛡️", _l("Insurance premium"), BigCost.YEAR, None), ("🧾", _l("Income tax"), BigCost.YEAR, (11, 25)), ("🏠", _l("House repair"), BigCost.ONCE, None),
    ("🧥", _l("Winter clothes"), BigCost.YEAR, (12, 1)), ("✈️", _l("A trip"), BigCost.ONCE, None), ("💍", _l("A wedding"), BigCost.ONCE, None),
    ("🩺", _l("Health check-up"), BigCost.YEAR, None),
]


# ── The days ────────────────────────────────────────────────────────────────

def _islamic(y, m, d):
    """A day of the tabular Islamic calendar, as a date (a day more here, where the moon is usually seen a day later)."""
    jd = (11 * y + 3) // 30 + 354 * y + 30 * m - (m - 1) // 2 + d + 1948440 - 385
    return date.fromordinal(jd - 1721425 + 1)


def eid(which, today):
    """The next Eid, about: the real day depends on the moon."""
    year = int((today.year - 622) * 33 / 32)
    return next(day for y in range(year - 1, year + 4) if (day := _islamic(y, *((10, 1) if which == "fitr" else (12, 10)))) >= today)


def usual_day(rule, today):
    """The day an idea starts with, None when only the person knows."""
    if rule is None:
        return None
    if isinstance(rule, str):
        return eid(rule, today)
    day = date(today.year, *rule)
    return day if day >= today else date(today.year + 1, *rule)


def after(cost, day):
    """When it comes again after `day`; None: never."""
    if cost.every == BigCost.MOON:
        return day + timedelta(days=MOON)
    return add_months(day, {BigCost.HALF: 6, BigCost.YEAR: 12}[cost.every]) if cost.every else None


@dataclass
class Row:
    """One cost on one of its days."""
    name: str
    day: date                    # as it was set (it may have passed)
    amount: Decimal
    cost: BigCost = None         # None: a repeating expense
    url: str = ""
    days: int = 0
    covered: Decimal = ZERO      # …of it is in the jar already, the nearest cost first
    again: bool = False          # not its next day, a later one

    @property
    def late(self):
        return self.days < 0

    @property
    def pct(self):
        return min(int(self.covered * 100 / self.amount), 100)

    @property
    def left(self):
        return self.amount - self.covered


def costs_of(user):
    return BigCost.objects.filter(user=user, is_active=True).select_related("category").order_by("date", "name")


def rows_for(user, today):
    """[Row] of everything big within YEAR days, by day."""
    until, out = today + timedelta(days=YEAR), []
    for c in costs_of(user):
        day, first = c.date, True
        while day and day <= until:
            out.append(Row(c.name, day, c.amount, c, reverse("big_cost_edit", args=[c.pk]), (day - today).days, again=not first))
            day, first = after(c, day), False
    for r in RecurringExpense.objects.filter(user=user, is_active=True, frequency__in=(RecurringFrequency.YEARLY, RecurringFrequency.QUARTERLY)).select_related("category"):
        day, first = r.next_run_date, True
        while day <= until and (r.end_date is None or day <= r.end_date):
            out.append(Row((r.note or "").strip().splitlines()[0][:80] if (r.note or "").strip() else r.category.name if r.category_id else str(_("Regular spending")),
                           day, r.amount, None, reverse("recurring_expense_list"), (day - today).days, again=not first))
            day, first = r._advance(day), False
    return sorted(out, key=lambda r: (r.day, r.name.lower()))


# ── How much a month ────────────────────────────────────────────────────────

@dataclass
class Month:
    first: date
    rows: list = field(default_factory=list)
    put: Decimal = ZERO
    after: Decimal = ZERO        # in the jar at its end

    @property
    def cost(self):
        return sum((r.amount for r in self.rows), ZERO)


@dataclass
class Plan:
    rows: list
    jar: object                  # the SavingsGoal, or None
    saved: Decimal               # in it now
    put: Decimal                 # put in this month
    a_month: Decimal             # from now on, this month too
    left: Decimal                # …of this month's, still to put aside
    later: Decimal               # what's enough after `until`
    until: Row                   # the cost that asks for `a_month`
    months: list
    today: date

    @property
    def total(self):
        return sum((r.amount for r in self.rows), ZERO)

    @property
    def even(self):
        """All of it, over twelve months."""
        return _up(self.total / 12)

    @property
    def next(self):
        return self.rows[0] if self.rows else None

    @property
    def late(self):
        return [r for r in self.rows if r.late]


def _up(amount):
    return max((amount / ROUND).to_integral_value(rounding=ROUND_CEILING) * ROUND, ZERO)


def _need(rows, start, today, first=0):
    """(the least a month that is enough on every day, the cost that asks for it). `start`: in the jar before this month's.
    `first`: months from now where the paying begins."""
    most, who, whole = ZERO, None, ZERO
    for r in rows:
        whole += r.amount
        n = max((r.day.year - today.year) * 12 + r.day.month - today.month, 0) + 1 - first
        if n < 1:
            continue
        need = (whole - start) / n
        if need > most:
            most, who = need, r
    return _up(most), who


def _steps(rows, start, today):
    """[(a cost, the least a month until it's paid)], one after the other: a month asks for less once the big ones are behind."""
    out, first = [], 0
    while rows:
        rate, who = _need(rows, start, today, first)
        if who is None:
            break
        n, at = max((who.day.year - today.year) * 12 + who.day.month - today.month, 0) + 1, rows.index(who) + 1
        out.append((who, rate))
        start, rows, first = start + rate * (n - first) - sum((r.amount for r in rows[:at]), ZERO), rows[at:], n
    return out


def jar_of(user):
    return SavingsGoal.objects.filter(user=user, is_jar=True, is_active=True).order_by("pk").first()


def plan(user, today):
    rows, jar = rows_for(user, today), jar_of(user)
    saved = saved_amount(jar) if jar else ZERO
    put = jar.entries.filter(kind=GoalEntry.DEPOSIT, date__gte=today.replace(day=1), date__lte=today).aggregate(t=Sum("amount"))["t"] or ZERO if jar else ZERO
    start = saved - put
    steps = _steps(rows, start, today)
    who, a_month = steps[0] if steps else (None, ZERO)
    room = max(saved, ZERO)
    for r in rows:                                     # the nearest first
        r.covered = min(room, r.amount)
        room -= r.covered
    later = steps[1][1] if len(steps) > 1 else ZERO    # what's enough once that one is paid
    months, balance = [], start
    for k in range(12):
        y, m = divmod(today.year * 12 + today.month - 1 + k, 12)
        month = Month(date(y, m + 1, 1))
        month.rows = [r for r in rows if (max(r.day, today).year, max(r.day, today).month) == (y, m + 1)]
        month.put = max(next((rate for r, rate in steps if month.first <= max(r.day, today)), ZERO), put if k == 0 else ZERO)
        balance += month.put - month.cost
        month.after = balance
        months.append(month)
    return Plan(rows, jar, saved, put, a_month, max(a_month - put, ZERO), later, who, months, today)


def follow(user, today=None):
    """The jar's target is what the next YEAR days cost."""
    jar = jar_of(user)
    if jar:
        whole = max(sum((r.amount for r in rows_for(user, today or timezone.localdate())), ZERO), Decimal(1))
        if jar.target_amount != whole:
            jar.target_amount = whole
            jar.save(update_fields=["target_amount", "updated_at"])
        sync_reached(jar)
    return jar


# ── For the other pages ─────────────────────────────────────────────────────

def items(user, today, until):
    """For "Upcoming money" (repeating expenses are there by themselves)."""
    from apps.core.forecast import Item

    out = []
    for c in costs_of(user):
        day = c.date
        while day and day <= until:
            url = reverse("big_costs")
            out.append(Item(day, -c.amount, c.name, _("Big cost"), url + f"#c{c.pk}", "big", act=_("I paid it"), act_url=url + f"?pay={c.pk}#c{c.pk}"))
            day = after(c, day)
    return out


def bell(user, today, s):
    """For notifications/sources.py: a big cost is near, and what's in the jar for it."""
    from apps.notifications.models import Kind, Level

    if not s.big_cost_days or not BigCost.objects.filter(user=user, is_active=True, date__lte=today + timedelta(days=s.big_cost_days)).exists():
        return []
    out = []
    p = plan(user, today)
    for r in p.rows:
        if r.cost is None or r.again or r.days > s.big_cost_days:
            continue
        late, url = r.late, reverse("big_costs") + f"#c{r.cost.pk}"
        title = (_("%(name)s: did you pay it?") % {"name": r.name} if late else _("%(name)s is today: %(a)s") % {"name": r.name, "a": money(r.amount)} if r.days == 0 else
                 ngettext("%(name)s in %(n)s day: %(a)s", "%(name)s in %(n)s days: %(a)s", r.days) % {"name": r.name, "n": r.days, "a": money(r.amount)})
        body = (_("It was due on %(d)s. Tick it off, and the next time is set by itself.") % {"d": date_format(r.day, "j M")} if late else
                _("All of it is in your jar.") if not r.left else
                _("%(c)s is in your jar, %(l)s is still missing.") % {"c": money(r.covered), "l": money(r.left)} if r.covered else
                _("Nothing is put aside for it yet."))
        step = "late" if late else "day" if r.days <= 1 else "soon"
        out.append((Kind.DUE, Level.INFO if step == "soon" and not r.left else Level.WARN, title, body, url, f"big:{r.cost.pk}:{r.day.isoformat()}:{step}"))
    return out


# ── The forms ───────────────────────────────────────────────────────────────

class BigCostForm(forms.ModelForm):
    class Meta:
        model = BigCost
        fields = ["name", "amount", "date", "every", "category", "note"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. Qurbani, school fees, car insurance")}),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _l("Select Date")}),
            "every": forms.Select(attrs={"class": "form-input"}),
            "category": forms.Select(attrs={"class": "form-input"}),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
        }
        help_texts = {
            "amount": _l("A guess is fine. You can correct it any time."),
            "date": _l("When you'll need the money, a few days before is better than after."),
            "category": _l("Which category the spend goes under when you pay it."),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.core.status import active_or_current
        from apps.expense.forms import show_category_icons
        from apps.expense.models import ExpenseCategory

        f = self.fields
        f["every"].hide_optional = True
        f["category"].queryset = active_or_current(ExpenseCategory.objects.filter(user=user), self.instance.category_id)
        show_category_icons(f["category"])
        f["category"].empty_label, f["category"].quick_add = _("General (no category)"), "expense_category"

    def clean_date(self):
        d = self.cleaned_data["date"]
        if not self.instance.pk and d < timezone.localdate():
            raise forms.ValidationError(_("Pick the next day it's needed, not one that has passed."))
        return d


class PayForm(WalletFieldMixin, forms.ModelForm):
    """"I paid it": the spend it becomes."""
    out = forms.BooleanField(label=_l("Take it out of the jar"), required=False, initial=True)
    same = forms.BooleanField(label=_l("Count on this much next time too"), required=False, initial=True)

    class Meta:
        model = Expense
        fields = ["amount", "wallet", "date"]
        widgets = {"amount": forms.NumberInput(attrs={"class": "form-input"}), "date": forms.DateInput(attrs={"class": "form-input datepicker"})}

    def __init__(self, *args, cost, jar, **kwargs):
        super().__init__(*args, prefix=f"p{cost.pk}", **kwargs)
        self.initial.setdefault("amount", cost.amount)
        self.initial.setdefault("date", timezone.localdate())
        if not jar:
            del self.fields["out"]
        if not cost.every:
            del self.fields["same"]


# ── The pages ───────────────────────────────────────────────────────────────

def _page(request, bad=None):
    from .views import catch_up_autosaves

    if request.method == "GET":
        catch_up_autosaves(request, page=True)
    today = timezone.localdate()
    p = plan(request.user, today)
    last = {}
    from .models import BigCostPaid

    for x in BigCostPaid.objects.filter(cost__user=request.user, amount__isnull=False).order_by("date", "pk"):
        last[x.cost_id] = x
    for r in p.rows:
        if r.cost is not None and not r.again:
            r.form = bad if bad is not None and bad.cost_pk == r.cost.pk else PayForm(cost=r.cost, jar=p.jar and p.saved > 0)
            r.last = last.get(r.cost.pk)
    top = max((max(m.cost, m.put) for m in p.months), default=ZERO) or Decimal(1)
    for m in p.months:
        m.h, m.line = int(m.cost * 100 / top), int(m.put * 100 / top)
    have = {r.name.strip().lower() for r in p.rows}
    ideas = [{"icon": icon, "name": str(name), "n": n} for n, (icon, name, _every, _rule) in enumerate(IDEAS) if str(name).lower() not in have]
    return render(request, "goals/big_costs.html", {
        "p": p, "today": today, "ideas": ideas, "open": bad.cost_pk if bad is not None else request.GET.get("pay", ""), "moon": any(r.cost and r.cost.every == BigCost.MOON for r in p.rows),
        "listed": [r for r in p.rows if not r.again], "autosave": getattr(p.jar, "autosave", None) if p.jar else None,
        "over": BigCost.objects.filter(user=request.user, is_active=False).prefetch_related("paid")[:20]})


@login_required
def big_costs_view(request):
    return _page(request)


def _form(request, cost=None):
    today, start = timezone.localdate(), {}
    raw = request.GET.get("idea", "")
    if cost is None and raw.isdecimal() and int(raw) < len(IDEAS):
        _icon, name, every, rule = IDEAS[int(raw)]
        start = {"name": name, "every": every, "date": usual_day(rule, today)}
    form = BigCostForm(request.POST or None, instance=cost, initial=start, user=request.user)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        c.user = request.user
        c.is_active = True
        c.save()
        follow(request.user, today)
        messages.success(request, _("%(name)s is in the plan.") % {"name": c.name} if cost is None else _("Saved."))
        return redirect("big_costs")
    return render(request, "goals/big_cost_form.html", {"form": form, "title": _("Add a big cost") if cost is None else BigCost.objects.get(pk=cost.pk).name, "cost": cost,
                                                       "moon": start.get("every") == BigCost.MOON})


@login_required
def create_view(request):
    return _form(request)


@login_required
def edit_view(request, pk):
    return _form(request, get_object_or_404(BigCost, pk=pk, user=request.user))


@login_required
@require_POST
def delete_view(request, pk):
    c = get_object_or_404(BigCost, pk=pk, user=request.user)
    delete_with_undo(request, c, _("%(name)s deleted.") % {"name": c.name}, label=c.name, back_url=reverse("big_costs"))
    follow(request.user)
    return redirect("big_costs")


def _move_on(cost, today):
    """Its next day, still to come; a one-time one is over."""
    day = after(cost, cost.date)
    while day and day < today:
        day = after(cost, day)
    if day:
        cost.date = day
    else:
        cost.is_active = False


@login_required
@require_POST
def paid_view(request, pk):
    """Paid (the spend is written down), or `skip`: not this time, or it's written down already."""
    today = timezone.localdate()
    c = get_object_or_404(BigCost, pk=pk, user=request.user, is_active=True)
    skip = request.POST.get("skip") == "1"
    jar = jar_of(request.user)
    if skip:
        with transaction.atomic():
            due = c.date
            _move_on(c, today)
            c.save()
            c.paid.create(due=due, date=today)
        follow(request.user, today)
        messages.success(request, _("Ticked off, nothing was written down as spent. The next time is %(d)s.") % {"d": date_format(c.date, "j M Y")} if c.is_active else _("Ticked off, nothing was written down as spent."))
        return redirect("big_costs")
    saved = saved_amount(jar) if jar else ZERO
    form = PayForm(request.POST, cost=c, jar=jar and saved > 0)
    if not form.is_valid():
        form.cost_pk = c.pk
        return _page(request, form)
    data = form.cleaned_data
    with transaction.atomic():
        e = form.save(commit=False)
        e.user, e.category, e.note = request.user, c.category, c.name
        e.save()
        took = min(saved, e.amount) if data.get("out") else ZERO
        if took >= 1:
            GoalEntry.objects.create(goal=jar, kind=GoalEntry.WITHDRAW, amount=took, date=e.date, note=c.name[:200])
        c.paid.create(due=c.date, date=e.date, amount=e.amount, expense=e)
        if data.get("same"):
            c.amount = e.amount
        _move_on(c, today)
        c.save()
    follow(request.user, today)
    said = _("%(a)s spent on %(name)s, written down.") % {"a": money(e.amount), "name": c.name}
    if took >= 1:
        said += " " + _("%(a)s of it came out of the jar.") % {"a": money(took)}
    if c.is_active:
        said += " " + _("The next time is %(d)s.") % {"d": date_format(c.date, "j M Y")}
    messages.success(request, said)
    warn_if_short(request, e.wallet_id)
    return redirect("big_costs")


@login_required
@require_POST
def put_view(request):
    """Put money aside: into the jar, which is made the first time."""
    from apps.core.flow import _amount

    today, amount = timezone.localdate(), _amount(request.POST.get("amount"))
    if amount is None or amount < 1:
        messages.error(request, _("Enter an amount above zero."))
        return redirect("big_costs")
    with transaction.atomic():
        jar = jar_of(request.user) or SavingsGoal.objects.create(user=request.user, name=_("Big costs of the year"), target_amount=Decimal(1), is_jar=True, color="gold")
        jar.entries.create(kind=GoalEntry.DEPOSIT, amount=amount, date=today)
    follow(request.user, today)
    left = plan(request.user, today).left
    messages.success(request, _("%(a)s is in the jar. That's enough for this month. Well done!") % {"a": money(amount)} if not left else
                     _("%(a)s is in the jar. %(l)s more this month and nothing will be a surprise.") % {"a": money(amount), "l": money(left)})
    return redirect("big_costs")
