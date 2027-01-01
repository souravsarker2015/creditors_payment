"""A month without income (/upcoming/no-income/): how long the wallets last, what can't wait, and whom to ask for more time.

What's to pay comes from the same forecast as "Upcoming money" (upcoming.py), without the regular income; what debtors should give back is
counted only when you say so. Everyday living (food, transport: what isn't regular) is the average of the last MONTHS_BACK whole months, or
your own figure.

Each thing to pay either can't wait or can. At first: regular bills, installments, samity payments and each card's minimum payment can't; a
creditor's or a shop's due, a big cost of the year and the rest of a card bill can. One tap moves one to the other side (UserProfile.pay_back["no_income"]["pick"]), only for this page.

The page shows two days the money would run out: paying everything, and paying only what can't wait. Those to ask are the biggest dues first,
until the months you picked are covered; the message gives them the end of the month after (pay_back.told_view keeps it as a day you gave).
Nothing here is a record.
"""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_UP, Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Min, Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import pay_back as pb

ZERO = Decimal(0)
MONTHS = (1, 2, 3, 6)
LOOK = 366                     # days ahead
MONTHS_BACK = 3
MONTH_DAYS = Decimal("30.44")


@dataclass(eq=False)
class Bill:
    """One thing to pay, on each of its days."""
    key: str                   # "bill:3" (RecurringExpense) | "creditor:5" | "shop:2" | "samity:1" | "big:4" | "card:1" | "card:1:rest"
    name: str
    kind: str                  # "bill" | "creditor" | "shop" | "samity" | "big" | "card"
    url: str
    days: list = field(default_factory=list)       # [(day, amount)] today or later
    must: bool = True
    fixed: bool = False        # a card's two parts can't change sides
    note: str = ""             # "plan" (installments) | "least" (a card's minimum) | "rest" (its days: the whole bills; `by` without the minimum)
    by: Decimal = ZERO         # …of it within the months picked

    @property
    def first(self):
        return self.days[0][0]


@dataclass
class Lasts:
    """How long the money lasts one way of paying."""
    until: date                # the first day it isn't enough; None: longer than LOOK days
    days: int
    need: Decimal              # within the months picked
    left: Decimal              # …what's left at their end; below zero: that much short
    bars: list = field(default_factory=list)       # [(first of the month, what's left at its end)]


def end_of(today, months):
    from apps.goals.services import add_months

    return add_months(today, months)


def usual_living(user, today):
    """What isn't regular, a month: expenses and bazar over the last whole months. (amount, months counted)."""
    from apps.core.stats import month_start

    first, last = month_start(today, -MONTHS_BACK), today.replace(day=1)
    rows = (user.expenses.filter(recurring_source=None, date__gte=first, date__lt=last), user.household_purchases.filter(date__gte=first, date__lt=last))
    got = [qs.order_by().aggregate(t=Sum("amount"), d=Min("date")) for qs in rows]
    begun = min((g["d"] for g in got if g["d"]), default=None)
    if begun is None:
        return ZERO, 0
    months = (last.year - begun.year) * 12 + last.month - begun.month         # someone who began last month isn't averaged over three
    return (sum((g["t"] or ZERO for g in got), ZERO) / months).quantize(Decimal(1)), months


def saved(user):
    """(your own figure for living or None, {key: "must" | "wait"})."""
    from apps.accounts.models import UserProfile

    data = (UserProfile.objects.filter(user=user).values_list("pay_back", flat=True).first() or {}).get("no_income")
    data = data if isinstance(data, dict) else {}
    pick = data.get("pick")
    return pb.amount_of(data.get("living")), pick if isinstance(pick, dict) else {}


def bills(user, today, items, pick):
    """[Bill] of the money going out: `items` of the forecast, and the regular spending by its own rules."""
    from apps.cards.services import states
    from apps.core.forecast import repeat
    from apps.core.ledgers import everyone

    from .upcoming import recurring_rules

    until, out = today + timedelta(days=LOOK), {}
    whose = {reverse(ledger.page, args=[r.pk]): (ledger.key, r) for ledger in everyone(user)[:2] for r in ledger.active}
    cards = {reverse("card_detail", args=[st.card.pk]): st.card for st in states(user, today)}

    def add(key, name, kind, url, day, amount, must, **more):
        if amount > 0:
            b = out.setdefault(key, Bill(key, name, kind, url, must=must, **more))
            b.days.append((max(day, today), amount))

    for r in recurring_rules(user)[1]:
        name = r.category.name if r.category_id else _("Regular spending")
        name += f" ({r.note})" if r.note and len(r.note) <= 30 else ""
        for d in repeat(r.next_run_date, r._advance, until, r.end_date):
            add(f"bill:{r.pk}", name, "bill", reverse("recurring_expense_list"), r._effective_date(d), r.amount, pick.get(f"bill:{r.pk}") != "wait")
    for i in items:
        if i.amount >= 0 or i.kind == "recurring":
            continue
        if i.url in whose:
            kind, r = whose[i.url]
            key, plan = f"{kind}:{r.pk}", i.kind == "plan"
            add(key, r.name, kind, i.url, i.date, -i.amount, pick.get(key, "must" if plan else "wait") == "must", note="plan" if plan else "")
        elif i.url in cards:
            add(f"card:{cards[i.url].pk}:rest", i.title, "card", i.url, i.date, -i.amount, False, fixed=True, note="rest")
        elif i.kind in ("samity", "big"):
            key = f"{i.kind}:{re.findall(r'[0-9]+', i.url)[-1]}"
            add(key, i.title, i.kind, i.url, i.date, -i.amount, pick.get(key, "must" if i.kind == "samity" else "wait") == "must")
        else:
            add(i.url or i.title, i.title, "bill", i.url, i.date, -i.amount, True, fixed=True)
    for b in out.values():
        b.days.sort()
    for url, card in cards.items():
        if rest := out.get(f"card:{card.pk}:rest"):
            for d, a in _minimums(card, rest.days, until):
                add(f"card:{card.pk}", card.name, "card", url, d, a, True, fixed=True, note="least")
    return sorted(out.values(), key=lambda b: (b.first, b.name.lower()))


def _minimums(card, whole, until):
    """[(day, amount)] of the minimum payments, month after month, when nothing more is paid of its bills (`whole`): what's left costs interest."""
    from apps.accounts.models import ServerSettings
    from apps.goals.services import add_months

    rate = card.interest_rate if card.interest_rate is not None else ServerSettings.current().card_rate_cap
    left, out, first, n = ZERO, [], whole[0][0], 0
    while (day := add_months(first, n)) <= until:
        new = sum((a for d, a in whole if (d <= day if n == 0 else add_months(first, n - 1) < d <= day)), ZERO)
        left += (left * Decimal(rate) / 1200) + new
        if left <= 0 and day > whole[-1][0]:
            break
        least = min(max((left * card.min_due_rate / 100).quantize(Decimal(1), ROUND_UP), card.min_due_floor), left).quantize(pb.PAISA)
        if least > 0:
            out.append((day, least))
        left -= least
        n += 1
    return out


def lasts(now, today, end, living, bill_list, coming):
    """Lasts, paying `bill_list` and `living` a month out of `now`. `coming`: [(day, amount)] still counted on."""
    moves = {}
    for d, a in [(d, -a) for b in bill_list for d, a in b.days] + coming:
        moves[d] = moves.get(d, ZERO) + a
    a_day, run, until, need, left, bars = living / MONTH_DAYS, now, None, ZERO, now, []
    for n in range(LOOK + 1):
        d = today + timedelta(days=n)
        spent = a_day if n else ZERO
        run += moves.get(d, ZERO) - spent
        if run < 0 and until is None:
            until = d
        if d <= end:
            left = run
        if (d + timedelta(days=1)).day == 1:
            bars.append((d.replace(day=1), run))
    need = sum((a for b in bill_list for d, a in b.days if d <= end), ZERO) + a_day * (end - today).days
    return Lasts(until, (until - today).days if until else LOOK, need.quantize(Decimal(1)), left.quantize(Decimal(1)), bars)


def low_point(now, today, end, living, bill_list, coming):
    """The least there is on any day up to `end`."""
    a_day, run, least = living / MONTH_DAYS, now, now
    moves = {}
    for d, a in [(d, -a) for b in bill_list for d, a in b.days] + coming:
        moves[d] = moves.get(d, ZERO) + a
    for n in range((end - today).days + 1):
        run += moves.get(today + timedelta(days=n), ZERO) - (a_day if n else ZERO)
        least = min(least, run)
    return least


def ask_first(waiting, short):
    """(the ones to ask first, the others): the biggest first, until `short` is covered."""
    first, rest, got = [], [], ZERO
    for b in sorted(waiting, key=lambda b: (-b.by, b.first)):
        (first if got < short else rest).append(b)
        got += b.by
    return first, rest


def _months(raw):
    return int(raw) if raw and raw.isdecimal() and int(raw) in MONTHS else 1


@login_required
def no_income_view(request):
    from apps.cards import repeats
    from apps.cards.models import CardRepeat
    from apps.core import nudges
    from apps.goals.services import totals

    from .upcoming import forecast

    user, today = request.user, timezone.localdate()
    months, count_back = _months(request.GET.get("months")), request.GET.get("back") == "1"
    end = end_of(today, months)
    f = forecast(user, today, LOOK)
    own, pick = saved(user)
    usual, over = usual_living(user, today)
    living = usual if own is None else own
    every = bills(user, today, f.items, pick)
    for b in every:
        b.by = sum((a for d, a in b.days if d <= end), ZERO)
    least = {b.url: b.by for b in every if b.note == "least"}
    for b in every:
        if b.note == "rest":
            b.by = max(b.by - least.get(b.url, ZERO), ZERO)
    back = [(max(i.date, today), i.amount) for i in f.items if i.amount > 0 and i.kind != "recurring"]
    coming = back if count_back else []
    must, wait = [b for b in every if b.must], [b for b in every if not b.must]
    whole = [b for b in every if b.note != "least"]                           # paying everything: the bills whole
    slow = lasts(f.now, today, end, living, must, coming)
    full = lasts(f.now, today, end, living, whole, coming)
    top = max([a for _d, a in slow.bars if a > 0] + [f.now, Decimal(1)])
    shown = [(d, a) for d, a in slow.bars if a > 0][:12]
    here_wait = [b for b in wait if b.by > 0]
    people = {f"{o.kind}:{o.person.pk}": o for o in pb.owed(user, today, True, False, pb.saved(user).told)} if here_wait else {}
    short = max(-low_point(f.now, today, end, living, whole, coming), ZERO) if f.tracked else ZERO
    # what a card bill can leave for later helps too, at a cost: those who charge nothing are asked first
    first, others = ask_first([b for b in here_wait if b.key in people and b.note != "plan"], short)
    lang, day = nudges.language(request), pb.month_end(pb.step(end.replace(day=1), 1))

    def tell(rows):
        out = []
        for b in rows:
            o = people[b.key]
            late = bool(o.due and o.due < today)
            out.append(pb.Tell(o, day, nudges.new_day(o.person, o.left, day, late, ZERO, lang),
                               f"{reverse('pay_back_told', args=[o.kind, o.person.pk])}?day={day.isoformat()}"))
        return out

    asked = sum((b.by for b in first), ZERO)
    reps = list(CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card"))
    pots = totals(user)["saved"]
    ctx = {
        "f": f, "today": today, "months": months, "choices": MONTHS, "end": end, "count_back": count_back, "back": sum((a for d, a in back if d <= end), ZERO),
        "living": living, "own": own, "usual": usual, "over": over, "typed": f"{living.normalize():f}" if living else "",
        "must": [b for b in must if b.by > 0], "wait": here_wait, "must_sum": sum((b.by for b in must), ZERO), "wait_sum": sum((b.by for b in here_wait), ZERO),
        "living_sum": (living / MONTH_DAYS * (end - today).days).quantize(Decimal(1)),
        "slow": slow, "full": full, "short": short, "bars": [{"first": d, "left": a, "h": max(int(a * 100 / top), 2)} for d, a in shown],
        "first": tell(first), "others": tell(others), "day": day, "lang": lang, "languages": nudges.LANGUAGES,
        "minimum": short > asked and any(b.note == "rest" for b in here_wait), "still": max(short - asked - sum((b.by for b in here_wait if b.note == "rest"), ZERO), ZERO), "card_rest": sum((b.by for b in here_wait if b.note == "rest"), ZERO),
        "pots": pots, "pot_days": int(pots / (slow.need / max((end - today).days, 1))) if pots > 0 and slow.need > 0 else 0,
        "subs": sum((repeats.per_month(r) for r in reps), ZERO), "subs_n": len(reps),
        "here": urlencode({"months": months, **({"back": 1} if count_back else {})}), "nothing": not every and not living,
    }
    return render(request, "overview/no_income.html", ctx)


@login_required
@require_POST
def no_income_save_view(request):
    """Your own figure for living (`living`, empty: the average again), or one thing moved to the other side (`key`, `side`)."""
    key, side, living = request.POST.get("key", ""), request.POST.get("side"), None
    if "living" in request.POST:
        raw = request.POST["living"].strip()
        living = pb.amount_of(raw)
        if raw and living is None:
            messages.error(request, _("Enter an amount above zero."))
            return redirect(_back(request))

    def edit(data):
        mine = dict(data.get("no_income") or {})
        if "living" in request.POST:
            mine["living"] = str(living) if living else ""
        elif side in ("must", "wait") and len(key) < 40 and key.split(":")[0] in ("bill", "creditor", "shop", "samity", "big"):
            mine["pick"] = dict(mine.get("pick") or {}) | {key: side}
        data["no_income"] = mine

    pb.change(request.user, edit)
    return redirect(_back(request))


def _back(request):
    q = {"months": _months(request.POST.get("months"))} | ({"back": 1} if request.POST.get("back") == "1" else {})
    return f"{reverse('no_income')}?{urlencode(q)}" + ("#list" if request.POST.get("key") else "")
