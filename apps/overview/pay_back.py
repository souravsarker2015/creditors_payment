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
put them behind the others. A few days later: did they agree (`agree_view`)? If they want it sooner, that day is `firm`: they're paid before
everyone else, and when the amount isn't enough for it the page says which one is (`needed_for`).

How each month went against the plan: pay_back_months.py. If a debtor doesn't pay you: `unpaid`.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F, Sum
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
DEBTORS = 12                                     # shown in "what if they don't pay you?"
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
    firm: bool = False             # …and the one they insisted on: paid before the others
    asked: date = None             # the day you asked them to wait until `due`, while their answer isn't written down
    agreed_to: bool = False        # they said yes to `due`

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
    """[Owed]: everyone active with a balance. `told`: {"creditor:5": [the day it was before, the day you told them, their answer]}; the
    answer is "yes", "wants" (the day is theirs, sooner than you asked for) or not there yet."""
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
            was, p = told.get(f"{ledger.key}:{r.pk}"), said.get(r.pk)
            o.turn = _turn(was, p)
            if o.turn:
                answer = _answer(was)
                o.agreed_to, o.firm, o.asked = answer == "yes", answer == "wants", None if answer else p.said
                if o.firm:
                    o.turn = None                  # their own day says it
            out.append(o)
    return out + pc.read(user, today).rows if cards else out


def _turn(was, promise):
    """The day they had before you gave them this one from here, or None."""
    try:
        return date.fromisoformat(was[0]) if was and promise and was[1] == promise.day.isoformat() else None
    except (TypeError, ValueError, IndexError):
        return None


def _answer(was):
    return was[2] if len(was) > 2 else ""


def ranked(rows, order):
    far = date.max
    keys = {"date": lambda o: (o.turn or o.due or far, -o.costs, o.left), "interest": lambda o: (-o.costs, o.due or far, o.left),
            "small": lambda o: (o.total, o.due or far)}
    return sorted(rows, key=lambda o: (o.due or far if o.firm else far, *keys[order if order in keys else "date"](o), o.name.lower()))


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
        for o in line:                            # a day they insisted on (the first of `line`, by their days)
            if o.firm:
                give(o, now(o))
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
    return _least(rows, months, paid, lambda a: simulate(rows, a, order, today, paid, months).clear)


def _least(rows, months, paid, enough):
    """The least a month, to the next ৳100, that is `enough`: never more than all of it at once."""
    lo, hi = 0, int((sum((o.total * (1 + o.rate * months) + o.flat * months for o in rows), ZERO) + paid) // 100) + 2
    while lo < hi:
        mid = (lo + hi) // 2
        if enough(Decimal(mid * 100)):
            hi = mid
        else:
            lo = mid + 1
    return Decimal(lo * 100)


def in_time(o, plan):
    """Are they paid by their day? By the month, as the plan goes."""
    done = plan.done.get(o)
    return bool(done and o.due and done <= o.due)


def needed_for(rows, firm, order="date", today=None, paid=ZERO):
    """The least a month that pays each of `firm` by their day."""
    first = (today or timezone.localdate()).replace(day=1)
    last = max(o.due for o in firm)
    months = max((last.year - first.year) * 12 + last.month - first.month + 1, 1)

    def enough(a):
        plan = simulate(rows, a, order, today, paid, months)
        return all(in_time(o, plan) for o in firm)

    return _least(rows, months, paid, enough)


def paid_now(user, today, shops=True, cards=False):
    """Given back this month so far."""
    from apps.creditors.models import Transaction as CT
    from apps.shops.models import Transaction as ST

    now = {"date__gte": today.replace(day=1), "date__lte": today}
    total = CT.objects.filter(creditor__user=user, creditor__is_active=True, transaction_type=CT.REPAY, let_go=False, **now).aggregate(t=Sum("amount"))["t"] or ZERO
    if shops:
        total += ST.objects.filter(shop__user=user, shop__is_active=True, transaction_type=ST.PAYMENT, let_go=False, **now).aggregate(t=Sum("amount"))["t"] or ZERO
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
    review: bool = True            # tell me each month if I kept to it (pay_back_months.py)
    months: dict = field(default_factory=dict)      # …how each one began


def saved(user):
    from apps.accounts.models import UserProfile

    p = UserProfile.objects.filter(user=user).values_list("pay_back", flat=True).first() or {}
    monthly, order, told, months = amount_of(p.get("monthly")), p.get("order"), p.get("told"), p.get("months")
    # an amount said before cards were counted here was meant without them: the page asks
    return Saved(monthly, order if order in ORDERS else "date", p.get("shops", True) is not False, p.get("cards", monthly is None) is not False,
                 p.get("payday", True) is not False, told if isinstance(told, dict) else {}, p.get("review", True) is not False,
                 months if isinstance(months, dict) else {})


def change(user, edit):
    """Keep what `edit(data)` does to UserProfile.pay_back. The row is written first, so a page and the worker doing it at the same moment
    wait for each other, and neither loses what the other kept."""
    from apps.accounts.models import UserProfile

    UserProfile.objects.get_or_create(user=user)
    with transaction.atomic():
        UserProfile.objects.filter(user=user).update(pay_back=F("pay_back"))
        profile = UserProfile.objects.get(user=user)
        data = dict(profile.pay_back or {})
        edit(data)
        profile.pay_back = data
        profile.save(update_fields=["pay_back"])


def now_plan(user, today=None):
    """(Saved, [Owed], paid so far this month (without what came from extra money), Plan or None) as the page has it. Once per page."""
    from apps.core.once import once

    from .extra_money import on_top

    today = today or timezone.localdate()

    def work():
        s = saved(user)
        rows = owed(user, today, s.shops, s.cards, s.told)
        paid = max(paid_now(user, today, s.shops, s.cards) - on_top(user, today), ZERO) if rows else ZERO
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
        if o.kind == "card" or not done or not (x["late"] or x["after"]) or (o.firm and not x["late"]):
            continue                              # (they insisted on that day: `firm` on the page says what it takes)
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
    from apps.core import contact, promises

    person, today, key = _theirs(request, kind, pk), timezone.localdate(), f"{kind}:{pk}"
    mine = person.contacts.filter(what=contact.What.PROMISED, date=today)
    told = saved(request.user).told
    if request.POST.get("off"):
        was = told.get(key)
        if was:
            mine.filter(day=was[1]).delete()
        new = None
    else:
        day, left = _day(request.GET.get("day")), person.remaining
        if day is None or left <= 0 or not today < day <= today + timedelta(days=366 * 31):
            return HttpResponse(status=400)
        now = promises.open_now(kind, person, today)
        if now and now.day == day:                # tapped twice, or by SMS as well
            new = told.get(key)
        else:
            new = _give(person, day, left, told.get(key), now, today)
    change(request.user, lambda data: _keep_told(data, key, new))
    return HttpResponse(status=204)


def _theirs(request, kind, pk):
    from apps.core import promises

    if kind not in ("creditor", "shop"):
        raise Http404
    return get_object_or_404(promises.KINDS[kind].model, pk=pk, user=request.user)


def _day(raw):
    try:
        return date.fromisoformat(raw or "")
    except ValueError:
        return None


def _give(person, day, left, was, now, today, answer=""):
    """`day` is kept as one you gave them; what `told` remembers of it. `now`: the promise that counted before."""
    from apps.core import contact, promises

    before = _turn(was, now) or promises.expected(person, now)
    person.contacts.create(what=contact.What.PROMISED, date=today, day=day, amount=left)
    return [before.isoformat() if before else day.isoformat(), day.isoformat()] + ([answer] if answer else [])


def _keep_told(data, key, new):
    told = {a: b for a, b in (data.get("told") or {}).items() if a != key}
    data["told"] = told | ({key: new} if new else {})


# ── A few days later: did they agree? ───────────────────────────────────────

@login_required
@require_POST
def agree_view(request, kind, pk):
    """`answer` "yes": the day you asked for is fine with them. "no", with the `day` they want: the plan pays them by it."""
    from django.utils.formats import date_format

    from apps.core import promises

    user, today, key = request.user, timezone.localdate(), f"{kind}:{pk}"
    person = _theirs(request, kind, pk)
    was, now, back = saved(user).told.get(key), promises.open_now(kind, person, today), redirect(reverse("pay_back") + "#agree")
    if not was or not _turn(was, now):            # paid meanwhile, or another day was given
        messages.info(request, _("That's settled already."))
        return back
    day = now.day
    if request.POST.get("answer") == "no":
        day = _day(request.POST.get("day"))
        if day is None or not today <= day <= today + timedelta(days=366 * 3):
            messages.error(request, _("Pick the day they want."))
            return back
    if day >= now.day:                            # fine with them, or they can wait even longer
        new = [*was[:2], "yes"] if day == now.day else _give(person, day, person.remaining, was, now, today, "yes")
        change(user, lambda data: _keep_told(data, key, new))
        messages.success(request, _("Good. %(name)s agreed to %(d)s.") % {"name": person.name, "d": date_format(day, "j F Y")})
        return back
    _s, _rows, _paid, before = now_plan(user, today)
    new = _give(person, day, person.remaining, was, now, today, "wants")
    change(user, lambda data: _keep_told(data, key, new))
    _s, _rows, _paid, after = now_plan(user, today)
    words = {"name": person.name, "d": date_format(day, "j F Y")}
    mine = next((o for o in after.done if (o.kind, o.person.pk) == (kind, pk)), None) if after else None
    if mine is None or not in_time(mine, after):
        messages.warning(request, _("Noted: %(name)s wants it by %(d)s. This amount a month isn't enough for that. See below what is.") % words)
        return redirect(reverse("pay_back") + "#firm")
    was_done = {(o.kind, o.person.pk): d for o, d in before.done.items()} if before else {}
    later = [f"{o.name} ({date_format(d, 'M Y')})" for o, d in after.done.items() if was_done.get((o.kind, o.person.pk), date.max) < d]
    text = _("The plan now pays %(name)s by %(d)s.") % words
    if later:
        text += " " + _("Later because of it: %(who)s.") % {"who": ", ".join(later[:4]) + (f" +{len(later) - 4}" if len(later) > 4 else "")}
    messages.success(request, text)
    return back


def agree_bell(user, today, s):
    """For notifications/sources.py: asked in the bell ServerSettings.agree_days days after you asked them to wait."""
    from django.utils.formats import date_format

    from apps.notifications.models import Kind, Level

    mine = saved(user)
    if not s.agree_days or all(_answer(w) for w in mine.told.values() if isinstance(w, list)):
        return []
    return [(Kind.DUE, Level.INFO, _("Did %(name)s agree to %(d)s?") % {"name": o.name, "d": date_format(o.due, "j F")},
             _("You asked for more time on %(d)s. Say yes, or the day they want, and the plan follows.") % {"d": date_format(o.asked, "j F")},
             reverse("pay_back") + "#agree", f"agree:{o.kind}:{o.person.pk}:{o.due.isoformat()}")
            for o in owed(user, today, mine.shops, False, mine.told) if o.asked and o.due >= today and o.asked + timedelta(days=s.agree_days) <= today]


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


# ── What if a debtor doesn't pay you? ───────────────────────────────────────

@dataclass
class Unpaid:
    clear: date                    # everyone pays you as they usually do, and you pass it all on
    sooner: int                    # months before the plan without any of it
    coming: Decimal                # what should come by the time the plan ends
    rows: list                     # [{"r": pay_me_back.Row, "sum", "later": months, "picked"}] the biggest first
    more: int = 0                  # debtors not shown
    unknown: list = field(default_factory=list)     # there's no telling when: not counted on anyway
    picked: list = field(default_factory=list)      # those who may not pay
    then: date = None              # clear without them
    later: int = 0
    lost: Decimal = ZERO
    interest: Decimal = ZERO       # …and what more interest that costs


def unpaid(user, rows, amount, order, today, paid, plan, picked=()):
    """What each debtor's money does for your clear day, and the day without those `picked` (their ids). None: no money of theirs in it."""
    from .pay_me_back import by_month, rows_for

    debtors = rows_for(user, today)
    if not plan.clear or not debtors:
        return None

    def go(without=()):
        return simulate(rows, amount, order, today, paid, extra=by_month(user, today, without))

    end = month_end(plan.clear)
    sums = {r.person.pk: sum((a for d, a in r.parts if d <= end), ZERO) for r in debtors}
    counted = sorted((r for r in debtors if sums[r.person.pk] > 0), key=lambda r: (r.person.pk not in picked, -sums[r.person.pk], r.person.name.lower()))
    if not counted:
        return None
    all_pay = go()
    out = Unpaid(all_pay.clear, plan.n - all_pay.n, sum(sums.values(), ZERO), [], max(len(counted) - DEBTORS, 0), [r for r in debtors if not r.parts])
    for r in sorted(counted[:DEBTORS], key=lambda r: (-sums[r.person.pk], r.person.name.lower())):        # (a tick doesn't move them)
        out.rows.append({"r": r, "sum": sums[r.person.pk], "later": go({r.person.pk}).n - all_pay.n, "picked": r.person.pk in picked})
    out.picked = [x["r"] for x in out.rows if x["picked"]]
    if out.picked:
        then = go({r.person.pk for r in out.picked})
        out.then, out.later, out.lost = then.clear, then.n - all_pay.n, sum((sums[r.person.pk] for r in out.picked), ZERO)
        out.interest = about(max(then.interest - all_pay.interest, ZERO))
    return out


@login_required
def pay_back_view(request):
    from apps.core import nudges

    from . import extra_money, pay_back_months as pm

    user, today = request.user, timezone.localdate()
    pm.note(user, today)
    s, rows, paid, plan = now_plan(user, today)
    trying = amount_of(request.GET.get("try"))              # "what if": shown, not kept
    amount, order = trying or s.monthly, s.order
    has_cards = pc.has(user)
    cards = pc.read(user, today) if has_cards else pc.Cards()
    ctx = {"rows": rows, "monthly": s.monthly, "amount": amount, "typed": f"{amount.normalize():f}" if amount else "", "trying": trying if trying and trying != s.monthly else None, "order": order,
           "shops": s.shops, "with_cards": s.cards, "payday": s.payday, "today": today, "paid": paid,
           "total": sum((o.total for o in rows), ZERO), "built": sum((o.built for o in rows), ZERO), "carded": any(o.kind == "card" for o in rows),
           "has_shops": any(r.left > 0 for r in everyone(user)[1].active), "has_cards": bool(cards.rows), "cards_sum": sum((o.left for o in cards.rows), ZERO), "cards_held": cards.held,
           "orders": [(k, n, w) for k, (n, w) in ORDERS.items()], "review": s.review, "kept": pm.reviews(user, s, today),
           "extra": extra_money.kept(user, today)}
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
                 "late": bool(o.due and o.due < today), "after": bool(o.kind != "card" and o.due and o.due >= today and not in_time(o, plan))}
                for o in ranked(rows, order)]
        line.sort(key=lambda x: (x["done"] or date.max))
        others = {k: simulate(rows, amount, k, today, paid) for k in ORDERS if k != order} if plan.clear else {}
        better = min((p for p in others.items() if p[1].clear), key=lambda p: p[1].interest, default=None)
        lang = nudges.language(request)
        firm = [o for o in rows if o.firm and o.due >= today]
        missed = [{"o": o, "done": plan.done.get(o)} for o in firm if not in_time(o, plan)]
        picked = {int(x) for x in request.GET.getlist("without") if x.isdecimal() and len(x) < 12}
        without = unpaid(user, rows, amount, order, today, paid, plan, picked)
        ctx |= {
            "plan": plan, "interest": about(plan.interest), "now": now, "month_list": plan.months[:SHOWN], "rest": max(plan.n - SHOWN, 0) if plan.clear else 0, "line": line,
            "bars": [{"first": m.first, "left": m.left, "h": max(int(m.left * 100 / top), 2) if top and m.left else 0} for m in months[:BARS]],
            "bars_more": len(months) > BARS, "now_done": paid >= amount, "now_pct": min(int(paid * 100 / amount), 100),
            "tell": tell(line, plan, today, lang) if plan.clear and not ctx["trying"] else [], "lang": lang, "languages": nudges.LANGUAGES,
            "least": ZERO if plan.clear else needed(rows, 60, order, today, paid),
            "faster": _faster(rows, amount, order, today, paid, plan), "unpaid": without,
            "debtors": {"months": without.sooner, "sum": about(without.coming)} if without and without.sooner > 0 and plan.n > 2 else None,
            "missed": missed, "firm_needs": needed_for(rows, firm, order, today, paid) if missed else None,
            "asked": [{"o": o, "message": nudges.new_day(o.person, o.left, o.due, lang=lang)} for o in rows if o.asked and o.due >= today],
            "better": {"key": better[0], "name": ORDERS[better[0]][0], "saves": about(plan.interest - better[1].interest)}
            if better and plan.interest - better[1].interest >= 100 else None,
        }
    return render(request, "overview/pay_back.html", ctx)


@login_required
@require_POST
def pay_back_save_view(request):
    from . import pay_back_months as pm

    amount = None
    if "monthly" in request.POST:
        amount = amount_of(request.POST["monthly"])
        if amount is None:
            messages.error(request, _("Enter an amount above zero."))
            return redirect("pay_back")

    def edit(data):
        if amount is not None:
            data.setdefault("cards", amount_of(data.get("monthly")) is None)       # as it's shown when the amount is said
            data["monthly"] = str(amount)
        if request.POST.get("order") in ORDERS:
            data["order"] = request.POST["order"]
        for key in ("shops", "cards", "payday", "review"):
            if key in request.POST:
                data[key] = request.POST.getlist(key)[-1] == "1"

    change(request.user, edit)
    pm.note(request.user, timezone.localdate(), again=True)
    return redirect("pay_back")
