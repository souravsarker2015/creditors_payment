"""When will you be clear? (/people/pay-back/): everyone you owe and every shop, paid back from one amount a month.

You say how much you can pay back a month (kept in UserProfile.pay_back) and in what order; the page works out who gets how much
each month, when each of them is done, and what the interest comes to. Nothing here is a record: it is worked out afresh from the
ledgers each time, so an "I paid" anywhere moves it. What's already paid back this month counts toward this month's amount.

Each month, in this order: the installments agreed on (plans/), then one person after another by ORDERS — interest that has built up
first, then what was borrowed. Interest is simple, on what's still owed, as everywhere else in the app (creditors/models.py), by the
month: a rate of 2% a month is 2% of what's left, once a month. Shops charge none. An estimate, and the page says so.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_POST

from apps.core.ledgers import everyone

ZERO, PAISA = Decimal(0), Decimal("0.01")
MOST = 360                                       # months looked ahead; not clear by then: "stuck"
SHOWN = 12                                       # months written out on the page
BARS = 24                                        # …and drawn
TARGETS = (6, 12, 24)                            # "to be clear in…"
MONTHS = {"MONTHLY": 1, "QUARTERLY": 3, "SEMI_ANNUAL": 6, "YEARLY": 12}         # creditors.InterestType → months in a period
A_MONTH = {"weekly": Decimal(52) / 12, "biweekly": Decimal(26) / 12, "monthly": Decimal(1)}

ORDERS = {
    "date": (gettext_lazy("By their dates"), gettext_lazy("Whose day comes first is paid first.")),
    "interest": (gettext_lazy("Interest first"), gettext_lazy("Who charges the most is paid first. It costs you the least.")),
    "small": (gettext_lazy("Smallest first"), gettext_lazy("The small ones are done quickly, one after another. Good for the heart.")),
}


@dataclass(eq=False)
class Owed:
    """One person or shop you owe."""
    kind: str                      # "creditor" | "shop"
    person: object
    left: Decimal
    due: date = None               # the day you gave them, else the due date
    rate: Decimal = ZERO           # of what's left, a month
    flat: Decimal = ZERO           # taka a month, however much is left
    built: Decimal = ZERO          # interest built up so far and not on the balance yet
    agreed: Decimal = ZERO         # installments a month
    url: str = ""

    @property
    def name(self):
        return self.person.name

    @property
    def total(self):
        return self.left + self.built

    @property
    def costs(self):
        """What a month costs, as a share of what's left."""
        return self.rate + (self.flat / self.left if self.left else ZERO)


@dataclass
class Pay:
    who: Owed
    amount: Decimal
    done: bool = False             # nothing left after it


@dataclass
class Month:
    first: date
    pays: list = field(default_factory=list)
    left: Decimal = ZERO           # owed to everyone at its end

    @property
    def paid(self):
        return sum((p.amount for p in self.pays), ZERO)


@dataclass
class Plan:
    months: list
    interest: Decimal              # all of it: built up already, and to come
    clear: date = None             # the month everyone is paid; None: never, at this amount
    done: dict = field(default_factory=dict)          # Owed → the month they're done
    begins: dict = field(default_factory=dict)        # Owed → the month they get their first

    @property
    def n(self):
        return len(self.months)


def step(first, n):
    y, m = divmod(first.year * 12 + first.month - 1 + n, 12)
    return date(y, m + 1, 1)


def owed(user, today=None, shops=True):
    """[Owed]: everyone active with a balance."""
    from apps.core import promises

    today = today or timezone.localdate()
    creditors, shop_ledger, _debtors = everyone(user)
    out = []
    for ledger in (creditors, shop_ledger) if shops else (creditors,):
        open_rows = [r for r in ledger.active if r.left > 0]
        said = promises.open_for(user, ledger.key, today) if open_rows else {}
        for r in open_rows:
            plan = getattr(r, "plan", None)
            o = Owed(ledger.key, r, r.left, promises.expected(r, said.get(r.pk)), url=reverse(ledger.page, args=[r.pk]),
                     agreed=(plan.amount * A_MONTH[plan.frequency]).quantize(PAISA) if plan else ZERO)
            if ledger.key == "creditor" and r.interest_type:
                o.built = r.accrued_interest
                months = MONTHS.get(r.interest_type)
                if months and r.interest_basis == "PERCENTAGE":
                    o.rate = (r.interest_rate or ZERO) / 100 / months
                elif months:
                    o.flat = (r.interest_fixed_amount or ZERO) / months
            out.append(o)
    return out


def ranked(rows, order):
    far = date.max
    keys = {"date": lambda o: (o.due or far, -o.costs, o.left), "interest": lambda o: (-o.costs, o.due or far, o.left),
            "small": lambda o: (o.total, o.due or far)}
    return sorted(rows, key=lambda o: (*keys[order if order in keys else "date"](o), o.name.lower()))


def simulate(rows, monthly, order="date", today=None, paid=ZERO, upto=MOST):
    """The Plan of paying `rows` with `monthly` taka a month; `paid`: given back already this month."""
    first = (today or timezone.localdate()).replace(day=1)
    line = ranked(rows, order)
    left, built = {o: o.left for o in line}, {o: o.built for o in line}
    plan = Plan([], sum(built.values(), ZERO))
    for k in range(upto):
        if k:                                     # a month has gone by: its interest
            for o in line:
                if left[o] > 0:
                    more = (left[o] * o.rate + o.flat).quantize(PAISA, ROUND_HALF_UP)
                    built[o] += more
                    plan.interest += more
        money = max(monthly - paid, ZERO) if k == 0 else monthly
        month, given = Month(step(first, k)), {}

        def give(o, most):
            nonlocal money
            amount = min(money, most, left[o] + built[o])
            if amount <= 0:
                return
            money -= amount
            given[o] = given.get(o, ZERO) + amount
            on_interest = min(built[o], amount)
            built[o] -= on_interest
            left[o] -= amount - on_interest

        for o in line:
            if o.agreed:
                give(o, o.agreed)
        for o in line:
            give(o, money)
        for o in line:
            if o in given:
                done = left[o] + built[o] <= 0
                month.pays.append(Pay(o, given[o], done))
                plan.begins.setdefault(o, month.first)
                if done:
                    plan.done[o] = month.first
        month.left = sum(left.values(), ZERO) + sum(built.values(), ZERO)
        plan.months.append(month)
        if month.left <= 0:
            plan.clear = month.first
            break
    return plan


def needed(rows, months, order="date", today=None, paid=ZERO):
    """The least a month, to the next ৳100, that clears everyone within `months` months (this one is the first)."""
    lo, hi = 0, int((sum((o.total * (1 + o.rate * months) + o.flat * months for o in rows), ZERO) + paid) // 100) + 2
    while lo < hi:
        mid = (lo + hi) // 2
        if simulate(rows, Decimal(mid * 100), order, today, paid, months).clear:
            hi = mid
        else:
            lo = mid + 1
    return Decimal(lo * 100)


def paid_now(user, today, shops=True):
    """Given back this month so far."""
    from apps.creditors.models import Transaction as CT
    from apps.shops.models import Transaction as ST

    now = {"date__gte": today.replace(day=1), "date__lte": today}
    total = CT.objects.filter(creditor__user=user, creditor__is_active=True, transaction_type=CT.REPAY, **now).aggregate(t=Sum("amount"))["t"] or ZERO
    if shops:
        total += ST.objects.filter(shop__user=user, shop__is_active=True, transaction_type=ST.PAYMENT, **now).aggregate(t=Sum("amount"))["t"] or ZERO
    return total


def amount_of(raw):
    from apps.core.flow import _amount

    return _amount(str(raw or "").replace(",", ""))


def about(amount):
    """An estimate said as one: to the nearest ৳10."""
    return (amount / 10).quantize(Decimal(1), ROUND_HALF_UP) * 10


def saved(user):
    """(monthly or None, order, shops?) as last kept."""
    from apps.accounts.models import UserProfile

    p = UserProfile.objects.filter(user=user).values_list("pay_back", flat=True).first() or {}
    order = p.get("order")
    return amount_of(p.get("monthly")), order if order in ORDERS else "date", p.get("shops", True) is not False


def mini(user, today=None):
    """For the overviews of creditors and shops: None when nobody is owed, else what the link to the page says."""
    today = today or timezone.localdate()
    monthly, order, shops = saved(user)
    rows = owed(user, today, shops)
    if not rows:
        return None
    out = {"monthly": monthly, "n": len(rows), "total": sum((o.total for o in rows), ZERO)}
    if monthly:
        paid = paid_now(user, today, shops)
        plan = simulate(rows, monthly, order, today, paid)
        out |= {"clear": plan.clear, "now": plan.months[0].pays[:2], "more": max(len(plan.months[0].pays) - 2, 0), "paid": paid}
    return out


def _faster(rows, monthly, order, today, paid, plan):
    """(what more a month, months sooner, interest saved): a small push that does something, or None."""
    if not plan.clear or plan.n < 3:
        return None
    base = max((monthly / 10 / 500).quantize(Decimal(1), ROUND_UP) * 500, Decimal(500))
    for more in (base, base * 2, base * 4):
        p = simulate(rows, monthly + more, order, today, paid)
        if p.clear and p.n < plan.n:
            return {"more": more, "months": plan.n - p.n, "saves": about(max(plan.interest - p.interest, ZERO)), "amount": monthly + more}
    return None


@login_required
def pay_back_view(request):
    user, today = request.user, timezone.localdate()
    monthly, order, shops = saved(user)
    trying = amount_of(request.GET.get("try"))              # "what if": shown, not kept
    amount = trying or monthly
    rows = owed(user, today, shops)
    paid = paid_now(user, today, shops)
    ctx = {"rows": rows, "monthly": monthly, "amount": amount, "typed": f"{amount.normalize():f}" if amount else "", "trying": trying if trying and trying != monthly else None, "order": order, "shops": shops, "today": today, "paid": paid,
           "total": sum((o.total for o in rows), ZERO), "built": sum((o.built for o in rows), ZERO),
           "has_shops": any(r.left > 0 for r in everyone(user)[1].active), "orders": [(k, n, w) for k, (n, w) in ORDERS.items()]}
    if rows:
        ctx["targets"] = [(n, needed(rows, n, order, today, paid)) for n in TARGETS]
    if rows and amount:
        plan = simulate(rows, amount, order, today, paid)
        months = plan.months if plan.clear else plan.months[:SHOWN]
        top = max((m.left for m in months), default=ZERO)
        now = plan.months[0]
        line = [{"o": o, "from": plan.begins.get(o), "done": plan.done.get(o),
                 # done after the day they were given; or that day has gone already
                 "late": bool(o.due and o.due < today), "after": bool(o.due and o.due >= today and (plan.done.get(o) or date.max) > o.due.replace(day=1))}
                for o in ranked(rows, order)]
        line.sort(key=lambda x: (x["done"] or date.max))
        others = {k: simulate(rows, amount, k, today, paid) for k in ORDERS if k != order} if plan.clear else {}
        better = min((p for p in others.items() if p[1].clear), key=lambda p: p[1].interest, default=None)
        ctx |= {
            "plan": plan, "interest": about(plan.interest), "now": now, "month_list": plan.months[:SHOWN], "rest": max(plan.n - SHOWN, 0) if plan.clear else 0, "line": line,
            "bars": [{"first": m.first, "left": m.left, "h": max(int(m.left * 100 / top), 2) if top and m.left else 0} for m in months[:BARS]],
            "bars_more": len(months) > BARS, "now_done": paid >= amount, "now_pct": min(int(paid * 100 / amount), 100),
            "after": [x for x in line if x["after"]], "least": ZERO if plan.clear else needed(rows, 60, order, today, paid),
            "faster": _faster(rows, amount, order, today, paid, plan),
            "better": {"key": better[0], "name": ORDERS[better[0]][0], "saves": about(plan.interest - better[1].interest)}
            if better and plan.interest - better[1].interest >= 100 else None,
        }
    return render(request, "overview/pay_back.html", ctx)


@login_required
@require_POST
def pay_back_save_view(request):
    from apps.accounts.models import UserProfile

    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    data = dict(profile.pay_back or {})
    if "monthly" in request.POST:
        amount = amount_of(request.POST["monthly"])
        if amount is None:
            messages.error(request, _("Enter an amount above zero."))
            return redirect("pay_back")
        data["monthly"] = str(amount)
    if request.POST.get("order") in ORDERS:
        data["order"] = request.POST["order"]
    if "shops" in request.POST:
        data["shops"] = request.POST["shops"] == "1"
    profile.pay_back = data
    profile.save(update_fields=["pay_back"])
    return redirect("pay_back")
