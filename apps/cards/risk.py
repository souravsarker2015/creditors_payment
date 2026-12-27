"""Not too much of your money with one merchant at a time.

The limit is yours for each merchant (Merchant.hold_most), else the admin's usual one (ServerSettings.hold_most); 0 is none.
  · now:   what they hold (services.MerchantRow.owed) against it (`level`)
  · ahead: each step of the pay plan through them adds what they'll hold until the bill it pays is due, on top of what they hold
           already (`step`). Past the limit, the page says so and offers the cheapest other merchant who has room for it
It's a word, not a rule: the plan isn't changed by it, and nothing is refused. (The cards' own limits are — always: guard.py.)
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

ZERO = Decimal(0)
ONE = Decimal(1)


def usual():
    """(the admin's limit, the % of it from which to say so)"""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    return Decimal(s.hold_most), s.hold_near


def limit_of(m, most=None):
    """Their limit, or 0."""
    return m.hold_most if m.hold_most is not None else usual()[0] if most is None else most


@dataclass
class Level:
    """What a merchant holds against their limit."""
    merchant: object
    held: Decimal
    limit: Decimal
    near: int = 80

    @property
    def pct(self):
        return int(self.held * 100 / self.limit)

    @property
    def bar(self):
        return max(0, min(100, self.pct))

    @property
    def over(self):
        return max(self.held - self.limit, ZERO)

    @property
    def left(self):
        return max(self.limit - self.held, ZERO)

    @property
    def tone(self):
        return "critical" if self.over >= ONE else "warn" if self.near and self.pct >= self.near else "good"

    @property
    def words(self):
        v = {"m": self.merchant.name, "h": money(self.held), "x": money(self.over), "l": money(self.limit), "f": money(self.left)}
        if self.over >= ONE:
            return _("%(m)s holds %(h)s of your money: %(x)s over your limit of %(l)s.") % v
        return _("%(m)s holds %(h)s of your money. %(f)s more and your limit of %(l)s is reached.") % v


def level(row, conf=None):
    """Level of one services.MerchantRow — None without a limit."""
    most, near = conf or usual()
    limit = limit_of(row.merchant, most)
    return Level(row.merchant, max(row.owed, ZERO), limit, near) if limit > 0 else None


def levels(rows):
    conf = usual()
    return {r.merchant.pk: x for r in rows if (x := level(r, conf)) is not None}


# ── In the pay plan ──────────────────────────────────────────────────────────

def spans(plan):
    """{merchant pk: [(from, to, amount)]}: the days the plan has money with each merchant. What they hold now is there until the bill
    it pays; what no bill needs stays. What a step gives them, until the bill they pay with it is due."""
    out, left = {}, {}
    for m, owed, _card in plan.setup.merchants if plan.setup else ():
        left[m.pk] = left.get(m.pk, ZERO) + owed
    for b in plan.bills:
        for p in b.parts:
            if p.merchant is None:
                continue
            if p.kind == "merchant":
                out.setdefault(p.merchant.pk, []).append((plan.today, max(p.comes or b.due, plan.today), p.amount))
                left[p.merchant.pk] = left.get(p.merchant.pk, ZERO) - p.amount
            elif p.kind == "roll":
                out.setdefault(p.merchant.pk, []).append((p.on, max(b.due, p.on), p.charge - p.cut))
    for pk, a in left.items():
        if a >= ONE:
            out.setdefault(pk, []).append((plan.today, date.max, a))
    return out


def with_them(rows, day):
    return sum((a for start, end, a in rows if start <= day <= end), ZERO)


def peak(plan, pk):
    """(the most the plan has with them at one time, the first day of it), or None."""
    rows = _spans(plan).get(pk) if plan is not None else None
    if not rows:
        return None
    best = max(sorted({start for start, _e, _a in rows}), key=lambda d: with_them(rows, d))
    return with_them(rows, best), best


def _spans(plan):
    got = plan.__dict__.get("_with_merchants")
    if got is None:
        got = plan.__dict__["_with_merchants"] = spans(plan)
    return got


@dataclass
class Step:
    """A step of the plan that would put more with a merchant than their limit."""
    merchant: object
    total: Decimal               # what they'd hold that day
    limit: Decimal
    other: object = None         # choice.Option: who has room for it…
    more: Decimal = ZERO         # …and what they'd take more (below 0: less)

    @property
    def over(self):
        return self.total - self.limit

    @property
    def less(self):
        return -self.more


def step(plan, g):
    """Step for a plan.Glance through a merchant, or None."""
    from . import choice as ch
    from .plan import merchant_gross

    if plan is None or plan.setup is None or g.kind != "roll" or g.route != "merchant" or g.merchant is None or not g.items:
        return None
    most, all_of = usual()[0], _spans(plan)
    limit, total = limit_of(g.merchant, most), with_them(all_of.get(g.merchant.pk, ()), g.on)
    if limit <= 0 or total < limit + ONE:
        return None
    setup, gone = plan.setup, set()
    for b, _p in g.items:
        gone |= set(setup.refused.get(ch.via_key(b.card, b.date), ()))
    found = []
    for o in setup.board:
        by = g.due - timedelta(days=o.lead)
        if o.merchant.pk == g.merchant.pk or o.merchant.pk in gone or by < setup.today:
            continue
        room = limit_of(o.merchant, most)
        if room > 0 and with_them(all_of.get(o.merchant.pk, ()), by) + g.amount > room:
            continue
        found.append((merchant_gross(g.amount, o.rate_on(by)) - g.amount - g.cut, o.lead, o.merchant.name.lower(), o))
    more, _lead, _name, o = min(found, key=lambda x: x[:3]) if found else (ZERO, 0, "", None)
    return Step(g.merchant, total, limit, o, more)
