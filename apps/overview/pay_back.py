"""When will you be clear? (/people/pay-back/): everyone you owe, every shop and every card, paid back from one amount a month.

You say how much you can pay back a month (kept in UserProfile.pay_back) and in what order; the page works out who gets how much
each month, when each of them is done, and what the interest comes to. Nothing here is a record: it is worked out afresh from the
ledgers each time, so an "I paid" anywhere moves it. What's already paid back this month counts toward this month's amount.

Each month, in this order: the installments agreed on (plans/), then one person after another by ORDERS — interest that has built up
first, then what was borrowed. Interest is simple, on what's still owed, as everywhere else in the app (creditors/models.py), by the
month: a rate of 2% a month is 2% of what's left, once a month. Shops charge none. An estimate, and the page says so.
Cards (pay_back_cards.py) bring their pay-by dates: a bill costs nothing until its month is over, and each card's minimum is paid first.

Someone whose day comes before the plan gets to them: a message is ready that gives them the day the plan does (`tell`). Opening it keeps that
day as one you gave them (core/promises.py), and `told` in UserProfile.pay_back remembers whose turn it was, so giving a later day doesn't
put them behind the others.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_POST

from apps.core.ledgers import everyone

from . import pay_back_cards as pc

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
    """One person, shop or card you owe."""
    kind: str                      # "creditor" | "shop" | "card"
    person: object
    left: Decimal
    due: date = None               # the day you gave them, else the due date
    rate: Decimal = ZERO           # of what's left, a month
    flat: Decimal = ZERO           # taka a month, however much is left
    built: Decimal = ZERO          # interest built up so far and not on the balance yet
    agreed: Decimal = ZERO         # installments a month
    url: str = ""
    comes: tuple = ()              # a card: ((pay-by date, amount, can it be paid sooner), …), the first one first
    least: tuple = None            # …its minimum payment: (share of the bill, but at least)
    turn: date = None              # the day that says when it's their turn, when they were told a later one (`told`)
    said: bool = False             # `due` is a day you gave them

    @property
    def name(self):
        return self.person.name

    def not_due(self, end, fixed=False):
        """Of a card: what only has to be paid after `end` (`fixed`: only what can't be paid sooner)."""
        return sum((a for d, a, early in self.comes if d > end and not (fixed and early)), ZERO)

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


def month_end(first):
    return step(first, 1) - timedelta(days=1)


def owed(user, today=None, shops=True, cards=False, told=None):
    """[Owed]: everyone active with a balance. `told`: {"creditor:5": [the day it was before, the day you told them]}."""
    from apps.core import promises

    today, told = today or timezone.localdate(), told or {}
    creditors, shop_ledger, _debtors = everyone(user)
    out = []
    for ledger in (creditors, shop_ledger) if shops else (creditors,):
        open_rows = [r for r in ledger.active if r.left > 0]
        said = promises.open_for(user, ledger.key, today) if open_rows else {}
        for r in open_rows:
            plan = getattr(r, "plan", None)
            o = Owed(ledger.key, r, r.left, promises.expected(r, said.get(r.pk)), url=reverse(ledger.page, args=[r.pk]), said=r.pk in said,
                     agreed=(plan.amount * A_MONTH[plan.frequency]).quantize(PAISA) if plan else ZERO)
            if ledger.key == "creditor" and r.interest_type:
                o.built = r.accrued_interest
                months = MONTHS.get(r.interest_type)
                if months and r.interest_basis == "PERCENTAGE":
                    o.rate = (r.interest_rate or ZERO) / 100 / months
                elif months:
                    o.flat = (r.interest_fixed_amount or ZERO) / months
            o.turn = _turn(told.get(f"{ledger.key}:{r.pk}"), said.get(r.pk))
            out.append(o)
    return out + pc.read(user, today).rows if cards else out


def _turn(was, promise):
    """The day they had before you gave them this one from here, or None."""
    try:
        return date.fromisoformat(was[0]) if was and promise and was[1] == promise.day.isoformat() else None
    except (TypeError, ValueError, IndexError):
        return None


def ranked(rows, order):
    far = date.max
    keys = {"date": lambda o: (o.turn or o.due or far, -o.costs, o.left), "interest": lambda o: (-o.costs, o.due or far, o.left),
            "small": lambda o: (o.total, o.due or far)}
    return sorted(rows, key=lambda o: (*keys[order if order in keys else "date"](o), o.name.lower()))


def simulate(rows, monthly, order="date", today=None, paid=ZERO, upto=MOST, extra=None):
    """The Plan of paying `rows` with `monthly` taka a month; `paid`: given back already this month. `extra`: {month: more money that month}."""
    first = (today or timezone.localdate()).replace(day=1)
    line = ranked(rows, order)
    left, built = {o: o.left for o in line}, {o: o.built for o in line}
    # by the dates, a card's bills each take their own place: the one due next week before someone who waits until March
    stops = sorted(((d, i, o) for i, o in enumerate(line) for d in ([c[0] for c in o.comes] or [o.turn or o.due or date.max])), key=lambda x: x[:2]) \
        if order == "date" or order not in ORDERS else [(None, i, o) for i, o in enumerate(line)]
    plan = Plan([], sum(built.values(), ZERO))
    for k in range(upto):
        month, given = Month(step(first, k)), {}
        if k:                                     # a month has gone by: its interest (on a card: only on what was to be paid by then)
            before = month.first - timedelta(days=1)
            for o in line:
                on = max(left[o] - o.not_due(before), ZERO) if o.comes else left[o]
                if on > 0:
                    more = (on * o.rate + o.flat).quantize(PAISA, ROUND_HALF_UP)
                    built[o] += more
                    plan.interest += more
        money = max(monthly - paid, ZERO) if k == 0 else monthly
        money += (extra or {}).get(month.first, ZERO)
        end = month_end(month.first)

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

        def now(o):
            """What there is to pay them now: all of it, or a card's bills up to the end of this month."""
            return max(left[o] - o.not_due(end), ZERO) + built[o] if o.comes else money

        for o in line:
            if o.agreed:
                give(o, o.agreed)
            elif o.least:
                give(o, max((now(o) * o.least[0]).quantize(PAISA, ROUND_UP), min(o.least[1], now(o))))
        for day, _i, o in stops:
            sooner = o.comes and day and day > end and next(c[2] for c in o.comes if c[0] == day)
            give(o, max(left[o] - o.not_due(day), ZERO) + built[o] if sooner else now(o))
        for o in line:                            # money left over: the next bill sooner
            if o.comes:
                give(o, max(left[o] - o.not_due(end, fixed=True), ZERO))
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
    """The least a month, to the next ৳100, that clears everyone within `months` months (this one is the first). None: an EMI goes on for longer."""
    end = month_end(step((today or timezone.localdate()).replace(day=1), months - 1))
    if any(o.not_due(end, fixed=True) > 0 for o in rows):
        return None
    lo, hi = 0, int((sum((o.total * (1 + o.rate * months) + o.flat * months for o in rows), ZERO) + paid) // 100) + 2
    while lo < hi:
        mid = (lo + hi) // 2
        if simulate(rows, Decimal(mid * 100), order, today, paid, months).clear:
            hi = mid
        else:
            lo = mid + 1
    return Decimal(lo * 100)


def paid_now(user, today, shops=True, cards=False):
    """Given back this month so far."""
    from apps.creditors.models import Transaction as CT
    from apps.shops.models import Transaction as ST

    now = {"date__gte": today.replace(day=1), "date__lte": today}
    total = CT.objects.filter(creditor__user=user, creditor__is_active=True, transaction_type=CT.REPAY, **now).aggregate(t=Sum("amount"))["t"] or ZERO
    if shops:
        total += ST.objects.filter(shop__user=user, shop__is_active=True, transaction_type=ST.PAYMENT, **now).aggregate(t=Sum("amount"))["t"] or ZERO
    return total + pc.read(user, today).paid if cards else total


def amount_of(raw):
    from apps.core.flow import _amount

    return _amount(str(raw or "").replace(",", ""))


def about(amount):
    """An estimate said as one: to the nearest ৳10."""
    return (amount / 10).quantize(Decimal(1), ROUND_HALF_UP) * 10


@dataclass(frozen=True)
class Saved:
    """What you said, as last kept in UserProfile.pay_back."""
    monthly: Decimal = None
    order: str = "date"
    shops: bool = True
    cards: bool = True
    payday: bool = True            # tell me who to pay when money comes in (pay_day.py)
    told: dict = field(default_factory=dict)


def saved(user):
    from apps.accounts.models import UserProfile

    p = UserProfile.objects.filter(user=user).values_list("pay_back", flat=True).first() or {}
    monthly, order, told = amount_of(p.get("monthly")), p.get("order"), p.get("told")
    # an amount said before cards were counted here was meant without them: the page asks
    return Saved(monthly, order if order in ORDERS else "date", p.get("shops", True) is not False, p.get("cards", monthly is None) is not False,
                 p.get("payday", True) is not False, told if isinstance(told, dict) else {})


def now_plan(user, today=None):
    """(Saved, [Owed], paid so far this month, Plan or None) as the page has it. Once per page."""
    from apps.core.once import once

    today = today or timezone.localdate()

    def work():
        s = saved(user)
        rows = owed(user, today, s.shops, s.cards, s.told)
        paid = paid_now(user, today, s.shops, s.cards) if rows else ZERO
        return s, rows, paid, simulate(rows, s.monthly, s.order, today, paid) if rows and s.monthly else None

    return once(("pay_back", user.pk, today), work)


def mini(user, today=None):
    """For the overviews of creditors and shops: None when nobody is owed, else what the link to the page says."""
    s, rows, paid, plan = now_plan(user, today)
    if all(o.kind == "card" for o in rows):
        return None
    out = {"monthly": s.monthly, "n": len(rows), "total": sum((o.total for o in rows), ZERO)}
    if plan:
        out |= {"clear": plan.clear, "now": plan.months[0].pays[:2], "more": max(len(plan.months[0].pays) - 2, 0), "paid": paid}
    return out


# ── "I'll need until…": a new day for those the plan reaches later ──────────

@dataclass
class Tell:
    who: Owed
    day: date                      # the new day
    message: object                # nudges.Message
    url: str                       # opening it is noted here
    part: Decimal = ZERO           # what they get this month already


def tell(line, plan, today, lang):
    """[Tell] of those in `line` (the page's) who are late, or will be paid after the day they expect."""
    from apps.core import nudges

    out = []
    for x in line:
        o, done = x["o"], x["done"]
        if o.kind == "card" or not done or not (x["late"] or x["after"]):
            continue
        day = month_end(done)
        if day <= today:                          # the last day of the month: pay it, there's no other day to give
            continue
        part = next((p.amount for p in plan.months[0].pays if p.who is o), ZERO) if done > plan.months[0].first else ZERO
        out.append(Tell(o, day, nudges.new_day(o.person, o.left, day, x["late"], part, lang),
                        f"{reverse('pay_back_told', args=[o.kind, o.person.pk])}?day={day.isoformat()}", part))
    return out


@login_required
@require_POST
def told_view(request, kind, pk):
    """Asked in the background when that message is opened: the day is kept as one you gave them. `off`: it wasn't sent after all."""
    from apps.accounts.models import UserProfile
    from apps.core import contact, promises

    k = promises.KINDS.get(kind)
    if k is None or kind not in ("creditor", "shop"):
        raise Http404
    person, today = get_object_or_404(k.model, pk=pk, user=request.user), timezone.localdate()
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    data, key = dict(profile.pay_back or {}), f"{kind}:{pk}"
    told = {a: b for a, b in (data.get("told") or {}).items() if a != key}
    mine = person.contacts.filter(what=contact.What.PROMISED, date=today)
    if request.POST.get("off"):
        was = (data.get("told") or {}).get(key)
        if was:
            mine.filter(day=was[1]).delete()
    else:
        try:
            day = date.fromisoformat(request.GET.get("day", ""))
        except ValueError:
            return HttpResponse(status=400)
        left = person.remaining
        if left <= 0 or not today < day <= today + timedelta(days=366 * 31):
            return HttpResponse(status=400)
        now = promises.open_now(kind, person, today)
        if not (now and now.day == day):          # tapped twice, or by SMS as well
            before = _turn((data.get("told") or {}).get(key), now) or promises.expected(person, now)
            person.contacts.create(what=contact.What.PROMISED, date=today, day=day, amount=left)
            told[key] = [before.isoformat() if before else day.isoformat(), day.isoformat()]
        elif key in (data.get("told") or {}):
            told[key] = data["told"][key]
    data["told"] = told
    profile.pay_back = data
    profile.save(update_fields=["pay_back"])
    return HttpResponse(status=204)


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


def _with_debtors(user, rows, s, amount, today, paid, plan):
    """If those who owe you pay as they usually do, and it all goes to those you owe: {"months": sooner, "sum"}, or None."""
    from .pay_me_back import by_month

    if not plan.clear or plan.n < 3:
        return None
    coming = {m: a for m, a in by_month(user, today).items() if m <= plan.clear}
    if not coming:
        return None
    p = simulate(rows, amount, s.order, today, paid, extra=coming)
    return {"months": plan.n - p.n, "sum": about(sum(coming.values(), ZERO))} if p.clear and p.n < plan.n else None


@login_required
def pay_back_view(request):
    from apps.core import nudges

    user, today = request.user, timezone.localdate()
    s, rows, paid, plan = now_plan(user, today)
    trying = amount_of(request.GET.get("try"))              # "what if": shown, not kept
    amount, order = trying or s.monthly, s.order
    has_cards = pc.has(user)
    cards = pc.read(user, today) if has_cards else pc.Cards()
    ctx = {"rows": rows, "monthly": s.monthly, "amount": amount, "typed": f"{amount.normalize():f}" if amount else "", "trying": trying if trying and trying != s.monthly else None, "order": order,
           "shops": s.shops, "with_cards": s.cards, "payday": s.payday, "today": today, "paid": paid,
           "total": sum((o.total for o in rows), ZERO), "built": sum((o.built for o in rows), ZERO), "carded": any(o.kind == "card" for o in rows),
           "has_shops": any(r.left > 0 for r in everyone(user)[1].active), "has_cards": bool(cards.rows), "cards_sum": sum((o.left for o in cards.rows), ZERO), "cards_held": cards.held,
           "orders": [(k, n, w) for k, (n, w) in ORDERS.items()]}
    if rows:
        ctx["targets"] = [(n, a) for n in TARGETS if (a := needed(rows, n, order, today, paid)) is not None]
    if rows and amount:
        if amount != s.monthly:
            plan = simulate(rows, amount, order, today, paid)
        months = plan.months if plan.clear else plan.months[:SHOWN]
        top = max((m.left for m in months), default=ZERO)
        now = plan.months[0]
        line = [{"o": o, "from": plan.begins.get(o), "done": plan.done.get(o),
                 # done after the day they were given; or that day has gone already
                 "late": bool(o.due and o.due < today), "after": bool(o.kind != "card" and o.due and o.due >= today and (plan.done.get(o) or date.max) > o.due.replace(day=1))}
                for o in ranked(rows, order)]
        line.sort(key=lambda x: (x["done"] or date.max))
        others = {k: simulate(rows, amount, k, today, paid) for k in ORDERS if k != order} if plan.clear else {}
        better = min((p for p in others.items() if p[1].clear), key=lambda p: p[1].interest, default=None)
        lang = nudges.language(request)
        ctx |= {
            "plan": plan, "interest": about(plan.interest), "now": now, "month_list": plan.months[:SHOWN], "rest": max(plan.n - SHOWN, 0) if plan.clear else 0, "line": line,
            "bars": [{"first": m.first, "left": m.left, "h": max(int(m.left * 100 / top), 2) if top and m.left else 0} for m in months[:BARS]],
            "bars_more": len(months) > BARS, "now_done": paid >= amount, "now_pct": min(int(paid * 100 / amount), 100),
            "tell": tell(line, plan, today, lang) if plan.clear and not ctx["trying"] else [], "lang": lang, "languages": nudges.LANGUAGES,
            "least": ZERO if plan.clear else needed(rows, 60, order, today, paid),
            "faster": _faster(rows, amount, order, today, paid, plan), "debtors": _with_debtors(user, rows, s, amount, today, paid, plan),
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
        data.setdefault("cards", amount_of(data.get("monthly")) is None)       # as it's shown when the amount is said
        data["monthly"] = str(amount)
    if request.POST.get("order") in ORDERS:
        data["order"] = request.POST["order"]
    for key in ("shops", "cards", "payday"):
        if key in request.POST:
            data[key] = request.POST[key] == "1"
    profile.pay_back = data
    profile.save(update_fields=["pay_back"])
    return redirect("pay_back")
