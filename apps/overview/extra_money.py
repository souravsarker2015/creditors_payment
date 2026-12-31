"""Extra money came (/people/extra/): a bonus or a gift, split between what's due soon, those you owe and your savings.

You say how much, and whether it's in your wallets already. In this order:

  1. kept: the least that must stay in your wallets so that none of the next AHEAD days runs short because of it (overview/upcoming.py).
     Paying someone now takes what was due to them off those days, so it's what else is due (rent, a loan paid later in the order) that is
     kept for. Without wallets nothing can be told, so nothing is kept;
  2. savings: the share you pick of the rest, as far as those days allow. Nothing by default while anything you owe costs interest (that's the
     dearer hole), else SHARE;
  3. debts: the rest, on top of this month's own amount, as the plan of "When will you be clear?" would give it (pay_back.simulate with the
     money as `extra`). Its order can be tried here; the cheapest is said;
  4. what neither needs is yours. (Everyone paid and still money left, or nobody to pay: HALF of it to savings, unless you picked a share.)

"Do it this way" keeps the split in UserProfile.pay_back["extra"], so it doesn't move while you pay one after another: each part is done once
that much was written down for them since. What's paid from it doesn't count as this month's own amount (`on_top`, used by pay_back.now_plan).
Nothing here is a record.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import pay_back as pb

ZERO = Decimal(0)
AHEAD = 30                     # days the wallets must last
SHARE = 10                     # % to savings when nothing you owe costs anything
HALF = 50                      # …when you owe nobody, or of what's left once they're all paid
SHARES = (0, 10, 20, 30, 50, 100)
STEP = 100                     # kept to the next ৳100
LATELY = 14                    # days back an income is offered as "is it this?"
LEAST = Decimal(1000)          # …and how big it is at least
FORGET = 90                    # days until a kept split is forgotten


@dataclass
class Part:
    """What one of them gets."""
    kind: str                  # "creditor" | "shop" | "card" | "goal"
    pk: int
    name: str
    amount: Decimal
    url: str
    act: str                   # where it's written down
    of: Decimal = ZERO         # all that's owed to them, or still to save
    costs: bool = False        # it costs interest
    late: bool = False
    paid: Decimal = ZERO       # written down since the split was kept
    gone: bool = False         # nothing is owed to them any more (or the goal is reached)

    @property
    def all(self):
        return self.amount >= self.of > 0

    @property
    def done(self):
        return self.gone or self.paid >= self.amount

    @property
    def left(self):
        return ZERO if self.done else self.amount - self.paid


@dataclass
class Split:
    amount: Decimal
    inside: bool = False       # it's in the wallets already
    share: int = 0
    order: str = "date"
    keep: Decimal = ZERO
    why: tuple = None          # (the first day it would be short, the biggest thing to pay by then)
    debts: list = field(default_factory=list)      # [Part]
    goals: list = field(default_factory=list)      # [Part]
    save: Decimal = ZERO       # to savings, also when there's no goal to put it in
    cut: bool = False          # the savings get less than their share: what's due soon needs it
    mine: Decimal = ZERO       # nobody needs it
    clear: date = None         # clear with it, at your own amount a month
    was: date = None           # …and without it
    sooner: int = 0
    saves: Decimal = ZERO      # less interest
    since: datetime = None     # when you decided on it

    @property
    def to_debts(self):
        return sum((p.amount for p in self.debts), ZERO)

    @property
    def parts(self):
        return self.debts + self.goals

    @property
    def done(self):
        return sum((min(p.paid, p.amount) if not p.gone else p.amount for p in self.parts), ZERO)

    @property
    def finished(self):
        return bool(self.parts) and all(p.done for p in self.parts)

    @property
    def bars(self):
        """[(what, amount, % of all)] for the bar."""
        rows = (("keep", self.keep), ("debts", self.to_debts), ("save", self.save), ("mine", self.mine))
        return [(k, a, float(a * 100 / self.amount)) for k, a in rows if a > 0]


def _act(kind, pk, amount):
    a = f"{amount:.2f}"
    if kind == "card":
        return f"{reverse('card_entry_add', args=[pk, 'pay'])}?amount={a}"
    if kind == "goal":
        return f"{reverse('goal_detail', args=[pk])}?amount={a}#record"
    return f"{reverse('shop_detail' if kind == 'shop' else 'creditor_detail', args=[pk])}?record={'PAYMENT' if kind == 'shop' else 'REPAY'}&amount={a}#record"


def _pays(rows, money, order, monthly, today, paid):
    """{Owed: what of `money` goes to them}, on top of this month's own amount."""
    if money <= 0 or not rows:
        return {}
    first, own = today.replace(day=1), monthly or ZERO
    with_it = pb.simulate(rows, own, order, today, paid, 1, {first: money}).months[0].pays
    before = {p.who: p.amount for p in pb.simulate(rows, own, order, today, paid, 1).months[0].pays} if own else {}
    return {p.who: a for p in with_it if (a := p.amount - before.get(p.who, ZERO)) > 0}


def _line(f, start, given):
    """What the wallets hold after each day of `f`, from `start`, once `given` ({url: amount}) is paid now: [now, then each day]."""
    left, run = dict(given), start
    out = [run]
    for d in f.days:
        for i in d.items:
            a = i.amount
            if a < 0 and left.get(i.url, ZERO) > 0:
                off = min(left[i.url], -a)
                left[i.url] -= off
                a += off
            run += a
        out.append(run)
    return out


def _room(f, amount, inside, share, pays):
    """(what to keep, why, what can go to savings). `pays(money)`: {url: amount} those you owe get of it. Enough is kept when no day is short
    that wouldn't be short with all of it kept: paying what's due soon anyway takes nothing away from those days. The savings get their share
    only as far as that stays so."""
    if not f.tracked:
        return ZERO, None, _of(amount, share)
    start = f.now + (ZERO if inside else amount)
    most = _line(f, start, {})

    def bad(keep, save=ZERO):
        """The first day it's worse than keeping all (0: now), or None."""
        line = _line(f, start - (amount - keep), pays(amount - keep - save))
        return next((n for n, (a, b) in enumerate(zip(line, most)) if a < min(b, ZERO)), None)

    def least(top, enough):
        """The smallest number of STEPs up to `top` that is `enough`; `top` is."""
        lo, hi = 0, top
        while lo < hi:
            mid = (lo + hi) // 2
            if enough(mid):
                hi = mid
            else:
                lo = mid + 1
        return hi

    keep, why, first = ZERO, None, bad(ZERO)
    if first is not None:
        out = [i for d in f.days[:first] for i in d.items if i.amount < 0]
        why = (f.days[first - 1].date, min(out, key=lambda i: i.amount).title) if out else None
        keep = min(Decimal(least(int(amount // STEP) + 1, lambda n: bad(min(Decimal(n * STEP), amount)) is None) * STEP), amount)
    save = _of(amount - keep, share)
    if save and bad(keep, save) is not None:
        save -= min(Decimal(least(int(save // STEP) + 1, lambda n: bad(keep, max(save - n * STEP, ZERO)) is None) * STEP), save)
    return keep, why, save


def _goals(user, money, today):
    """([Part], left over): the late ones first, then those behind, then by their dates."""
    from apps.goals.services import goal_rows

    out = []
    for g in goal_rows(user, today=today) if money > 0 else []:
        a = min(money, g["remaining"])
        if a < 1:
            continue
        pk = g["goal"].pk
        out.append(Part("goal", pk, g["goal"].name, a, reverse("goal_detail", args=[pk]), _act("goal", pk, a), g["remaining"], late=g["state"] in ("overdue", "behind")))
        money -= a
    return out, money


def suggested(rows):
    """% to savings, until you pick another."""
    return HALF if not rows else 0 if any(o.costs > 0 for o in rows) else SHARE


def split(user, amount, inside=False, share=None, order=None, today=None):
    from .upcoming import forecast

    today = today or timezone.localdate()
    s, rows, paid, _plan = pb.now_plan(user, today)
    order = order if order in pb.ORDERS else s.order
    picked, share = share is not None, suggested(rows) if share is None else share
    out = Split(amount, inside, share, order)

    def pays(money):
        return _pays(rows, money, order, s.monthly, today, paid)

    out.keep, out.why, save = _room(forecast(user, today, AHEAD), amount, inside, share, lambda money: {o.url: a for o, a in pays(money).items()})
    free = amount - out.keep
    out.cut = save < _of(free, share)
    given = pays(free - save)
    for o in pb.ranked(given, order):
        out.debts.append(Part(o.kind, o.person.pk, o.name, given[o], o.url, _act(o.kind, o.person.pk, given[o]), o.total, o.costs > 0, bool(o.due and o.due < today)))
    rest = free - out.to_debts                    # the savings' share, and what those you owe don't need
    if rest > save and not picked:
        save = max(save, _of(rest, HALF))
    out.goals, over = _goals(user, save, today)
    out.save = save - over if out.goals else save                # no goal: money for a bad day
    out.mine = rest - out.save
    if s.monthly and out.debts:
        extra = {today.replace(day=1): out.to_debts}
        was, now = pb.simulate(rows, s.monthly, order, today, paid), pb.simulate(rows, s.monthly, order, today, paid, extra=extra)
        out.clear, out.was = now.clear, was.clear
        if now.clear and was.clear:
            out.sooner, out.saves = was.n - now.n, pb.about(max(was.interest - now.interest, ZERO))
    return out


def _of(money, share):
    return (money * share / 100).quantize(Decimal(1)) if share else ZERO


def cheaper(user, sp, today):
    """Another order that costs clearly less with the same money: {"key", "name", "saves"} or None."""
    s, rows, paid, _plan = pb.now_plan(user, today)
    if not s.monthly or not sp.clear or len(rows) < 2:
        return None
    extra = {today.replace(day=1): sp.to_debts}
    costs = {k: p.interest for k in pb.ORDERS if (p := pb.simulate(rows, s.monthly, k, today, paid, extra=extra)).clear}
    best = min(costs, key=costs.get, default=None)
    if best is None or best == sp.order or sp.order not in costs or costs[sp.order] - costs[best] < 100:
        return None
    return {"key": best, "name": pb.ORDERS[best][0], "saves": pb.about(costs[sp.order] - costs[best])}


# ── The split you decided on ────────────────────────────────────────────────

def _dec(raw):
    return pb.amount_of(raw) or ZERO


def _raw(user):
    from apps.accounts.models import UserProfile

    data = (UserProfile.objects.filter(user=user).values_list("pay_back", flat=True).first() or {}).get("extra")
    return data if isinstance(data, dict) else None


def _since(data):
    try:
        at = datetime.fromisoformat(data["since"])
    except (KeyError, TypeError, ValueError):
        return None
    return at if timezone.is_aware(at) else None


def _written(user, since, first=None):
    """{(kind, pk): what was written down as given to them since then}. `first`: only what's dated from that day on."""
    from apps.cards.models import CardEntry, EntryKind
    from apps.creditors.models import Transaction as CT
    from apps.goals.models import GoalEntry
    from apps.shops.models import Transaction as ST

    when = {"created_at__gte": since} | ({"date__gte": first} if first else {})
    ask = {"creditor": ("creditor_id", CT.objects.filter(creditor__user=user, transaction_type=CT.REPAY, let_go=False, **when)),
           "shop": ("shop_id", ST.objects.filter(shop__user=user, transaction_type=ST.PAYMENT, let_go=False, **when)),
           "card": ("card_id", CardEntry.objects.filter(card__user=user, kind=EntryKind.PAY, **when)),
           "goal": ("goal_id", GoalEntry.objects.filter(goal__user=user, kind=GoalEntry.DEPOSIT, is_auto=False, **when))}
    return {(kind, r[field]): r["t"] for kind, (field, qs) in ask.items() for r in qs.order_by().values(field).annotate(t=Sum("amount"))}


def kept(user, today=None):
    """The Split you decided on, with what's done of it; or None. Once per page."""
    from apps.core.once import once

    today = today or timezone.localdate()
    return once(("extra_money", user.pk, today), lambda: _kept(user, today))


def _kept(user, today):
    from apps.cards.models import Card
    from apps.core.ledgers import everyone
    from apps.goals.models import SavingsGoal
    from apps.goals.services import with_saved

    data = _raw(user)
    since = _since(data) if data else None
    amount = _dec(data.get("amount")) if data else ZERO
    if not since or not amount or since < timezone.now() - timedelta(days=FORGET):
        return None
    out = Split(amount, bool(data.get("in")), keep=_dec(data.get("keep")), save=_dec(data.get("save")), mine=_dec(data.get("mine")),
                sooner=data.get("sooner") if isinstance(data.get("sooner"), int) else 0, saves=_dec(data.get("saves")), since=since)
    creditors, shops, _debtors = everyone(user)
    people = {"creditor": {r.pk: r for r in creditors.active}, "shop": {r.pk: r for r in shops.active}}
    asked = [p for p in data.get("parts") or [] if isinstance(p, list) and len(p) == 3]
    if any(p[0] == "card" for p in asked):
        people["card"] = {c.pk: c for c in Card.objects.filter(user=user)}
    if any(p[0] == "goal" for p in asked):
        people["goal"] = {g.pk: g for g in with_saved(SavingsGoal.objects.filter(user=user))}
    written = _written(user, since) if asked else {}
    for kind, pk, a in asked:
        who, a = people.get(kind, {}).get(pk), _dec(a)
        if who is None or not a:                  # deleted, or set aside, since
            continue
        left = who.left if kind in ("creditor", "shop") else who.target_amount - who.saved if kind == "goal" else None
        p = Part(kind, pk, who.name, a, reverse(f"{kind}_detail", args=[pk]), "", left or ZERO, paid=written.get((kind, pk), ZERO), gone=left is not None and left <= 0)
        p.act = _act(kind, pk, p.left or a)
        (out.goals if kind == "goal" else out.debts).append(p)
    return out


def on_top(user, today):
    """What was paid back this month from extra money: it's on top of the month's own amount."""
    data = _raw(user)
    since = _since(data) if data else None
    if not since:
        return ZERO
    written = _written(user, since, today.replace(day=1))
    return sum((min(_dec(a), written.get((kind, pk), ZERO)) for kind, pk, a in (p for p in data.get("parts") or [] if isinstance(p, list) and len(p) == 3)
                if kind != "goal"), ZERO)


def _lately(user, today):
    """Income of the last days that isn't the regular one: is it this?"""
    from apps.income.models import IncomeTransaction

    return list(IncomeTransaction.objects.filter(source__user=user, date__gt=today - timedelta(days=LATELY), date__lte=today, amount__gte=LEAST, recurring_source=None)
                .select_related("source").order_by("-date", "-pk")[:3])


def _is_income(user, sp):
    """Written down as income around the day the split was kept?"""
    from apps.income.models import IncomeTransaction

    return IncomeTransaction.objects.filter(source__user=user, amount=sp.amount, date__gte=timezone.localdate(sp.since) - timedelta(days=LATELY)).exists()


def _asked(params):
    """(amount, inside, share or None, order or None) as asked for in the address or the form."""
    share = params.get("save", "")
    return (pb.amount_of(params.get("amount")), params.get("in") == "1", int(share) if share.isdecimal() and int(share) in SHARES else None,
            params.get("order") if params.get("order") in pb.ORDERS else None)


@login_required
def extra_view(request):
    user, today = request.user, timezone.localdate()
    amount, inside, share, order = _asked(request.GET)
    mine = kept(user, today)
    s, rows, _paid, _plan = pb.now_plan(user, today)
    ctx = {"typed": f"{amount.normalize():f}" if amount else "", "inside": inside, "today": today, "monthly": s.monthly, "rows": rows,
           "shares": SHARES, "orders": [(k, n) for k, (n, _w) in pb.ORDERS.items()], "kept": None if amount else mine, "other": mine if amount else None}
    if amount:
        sp = split(user, amount, inside, share, order, today)
        ctx |= {"sp": sp, "cheaper": cheaper(user, sp, today), "costly": any(o.costs > 0 for o in rows), "suggested": suggested(rows)}
    elif mine:
        ctx |= {"sp": mine, "ask_income": not mine.inside and not _is_income(user, mine)}
    else:
        ctx["lately"] = _lately(user, today)
    return render(request, "overview/extra_money.html", ctx)


@login_required
@require_POST
def extra_save_view(request):
    """Keep the split as it's shown, or (`off`) be done with it."""
    user, today = request.user, timezone.localdate()
    if request.POST.get("off"):
        pb.change(user, lambda data: data.pop("extra", None))
        messages.success(request, _("Done with it. Good work!") if request.POST["off"] == "done" else _("Forgotten. Nothing you wrote down has changed."))
        return redirect("extra_money")
    amount, inside, share, order = _asked(request.POST)
    if amount is None:
        messages.error(request, _("Enter an amount above zero."))
        return redirect("extra_money")
    sp = split(user, amount, inside, share, order, today)
    data = {"amount": str(amount), "in": inside, "keep": str(sp.keep), "save": str(sp.save), "mine": str(sp.mine), "sooner": sp.sooner, "saves": str(sp.saves),
            "since": timezone.now().isoformat(), "parts": [[p.kind, p.pk, f"{p.amount:.2f}"] for p in sp.parts]}
    pb.change(user, lambda kept_: kept_.__setitem__("extra", data))
    messages.success(request, _("Kept. Write each part down as you give it, and it's ticked off here."))
    return redirect("extra_money")
