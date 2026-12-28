"""Money came in (Income): "how much of it is for your cards this month?"

Asked once for each income, on the income's own page, the cards' dashboard, the today page and the pay plan — also when the
worker entered a monthly salary by itself. The answer is this month's own money in the pay plan: what's still to put in, as
the plan's own form means it (plan_view, action "month"), so what's paid already is never counted twice.

Remembered in card_plan["income"] by the income's day, amount and source's name (a restored backup has new ids):
  done   {key: the day it was answered}
  never  [names of sources not to ask about]
"""
import dataclasses
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from . import plan as pl
from . import services as sv
from .models import Card

ZERO = Decimal(0)
ASK_DAYS = 10            # an income is asked about this long after its day
KEEP_DAYS = 60           # answers remembered
LEAST = Decimal(1000)    # smaller ones aren't worth a question
MONTHLY_PART = 3         # …nor one under a third of what you usually put on the cards


def key_of(tx):
    return f"{tx.date.isoformat()}|{tx.amount.normalize():f}|{tx.source.name}"


def _kept(data):
    x = (data or {}).get("income")
    x = x if isinstance(x, dict) else {}
    done = x.get("done") if isinstance(x.get("done"), dict) else {}
    never = x.get("never") if isinstance(x.get("never"), list) else []
    return done, never


def waiting(user, today, data):
    """[IncomeTransaction] of this month not asked about yet, the newest first. Cheap: no card sums."""
    from apps.income.models import IncomeTransaction

    done, never = _kept(data)
    try:
        usual = max(Decimal(str((data or {}).get("monthly") or 0)), ZERO)
    except ArithmeticError:
        usual = ZERO
    least = max(LEAST, usual / MONTHLY_PART)
    first = max(today - timedelta(days=ASK_DAYS), today.replace(day=1))         # last month's money is in last month's plan
    from apps.core.once import once

    rows = once(("month_income", user.pk, today), lambda: list(
        IncomeTransaction.objects.filter(source__user=user, date__gte=first, date__lte=today, amount__gt=0).select_related("source", "wallet").order_by("-date", "-pk")))
    rows = [t for t in rows if t.source.name not in never and key_of(t) not in done]
    return rows if sum((t.amount for t in rows), ZERO) >= least else []


@dataclass
class Choice:
    amount: Decimal
    kind: str                # "usual" · "all" (every bill till the next payday, with no card used for another) · "now" (as the plan has it)
    plan: object = None      # plan.Plan with this amount

    @property
    def cost(self):
        return self.plan.cost if self.plan else ZERO


@dataclass
class Ask:
    rows: list
    month: date
    now: Decimal                                     # what the plan still has you put in this month
    paid: Decimal                                    # own money that went to the cards this month already
    kept: Decimal                                    # …and what's kept from before, on top of it
    choices: list = field(default_factory=list)
    need: Decimal = ZERO                             # own money that pays every bill till the next payday
    until: date = None
    set: bool = False                                # a usual monthly amount is saved
    payday: int = None                               # the income's day, when the plan doesn't know the payday yet

    @property
    def total(self):
        return sum((t.amount for t in self.rows), ZERO)

    @property
    def keys(self):
        return [key_of(t) for t in self.rows]

    @property
    def source(self):
        """The one source they're all from, or None."""
        names = {t.source.name for t in self.rows}
        return names.pop() if len(names) == 1 else None

    @property
    def wallet(self):
        w = {t.wallet for t in self.rows}
        return w.pop() if len(w) == 1 else None

    @property
    def start(self):
        """What the box begins with."""
        return self.choices[0].amount if self.choices else ZERO

    @property
    def saves(self):
        """What paying every bill from it saves against the plan as it is."""
        a, b = (next((c for c in self.choices if c.kind == k), None) for k in ("all", "usual" if self.set else "now"))
        return max((b.cost if b else ZERO) - a.cost, ZERO) if a and b else ZERO


def _hundreds(x):
    return Decimal(-(-int(x.to_integral_value(rounding="ROUND_CEILING")) // 100) * 100)


def ask(user, today, profile, setup=None, plan=None):
    """Ask, or None: nothing new came in, no cards, or nothing to pay on them."""
    data = (getattr(profile, "card_plan", None) or {}) if profile else {}
    rows = waiting(user, today, data)
    if not rows or not Card.objects.filter(user=user, is_active=True).exists():
        return None
    setup = setup or pl.prepare(user, today)
    if not setup.bills:
        return None
    monthly, overrides = pl.saved(profile, today)
    plan = plan or pl.simulate(setup, monthly, overrides)
    if not plan.months:
        return None
    key = pl.month_key(today)
    pot = pl.pot_now(setup, monthly, overrides)
    now = max(pl.budget_for(key, monthly, overrides)[0] - setup.paid_now, ZERO)
    total = sum((t.amount for t in rows), ZERO)
    out = Ask(rows, today.replace(day=1), now, setup.paid_now, pot, set="monthly" in data)

    def with_(amount):
        return pl.simulate(dataclasses.replace(setup, pot=pot), monthly, {**overrides, key: amount + setup.paid_now})

    # every bill to pay before the money comes again: what your own money still has to cover of them
    payday = setup.payday or rows[0].date.day
    nxt = pl.payday_in((today.replace(day=1) + timedelta(days=32)).replace(day=1), payday)
    bills = [b for m in plan.months[:3] for b in m.bills if b.due < nxt]
    out.until = max((b.due for b in bills), default=None)
    out.need = _hundreds(max(sum((b.own + b.rolled + b.short for b in bills), ZERO) - pot, ZERO))
    picks = [(now, "usual" if out.set and key not in overrides else "now")] if now > 0 or out.set else []
    if 0 < out.need <= total + now and all(abs(out.need - a) >= 1 for a, _k in picks):
        picks.append((out.need, "all"))
    out.choices = [Choice(a, k, with_(a)) for a, k in picks]
    if setup.payday is None:
        out.payday = rows[0].date.day
    return out


def answered(data, today, keys, never=""):
    """card_plan with these incomes answered (and a source never asked about again)."""
    done, stop = _kept(data)
    since = (today - timedelta(days=KEEP_DAYS)).isoformat()
    done = {k: v for k, v in done.items() if isinstance(v, str) and v >= since}
    done.update({k[:200]: today.isoformat() for k in keys})
    if never and never not in stop:
        stop = [*stop, never][-40:]
    data["income"] = {"done": done, "never": stop}
    return data


def stopped(data):
    """The sources you asked not to hear about."""
    return _kept(data)[1]


def words(user, today, data):
    """(title, text) for the day's reminders, or None."""
    rows = waiting(user, today, data)
    if not rows or not Card.objects.filter(user=user, is_active=True).exists():
        return None
    total = sum((t.amount for t in rows), ZERO)
    names = {t.source.name for t in rows}
    return (_("%(a)s came in: how much is for your cards?") % {"a": money(total)},
            _("%(n)s. Say it once, and the pay plan shows what to pay with it, card by card.") % {"n": ", ".join(sorted(names))})
