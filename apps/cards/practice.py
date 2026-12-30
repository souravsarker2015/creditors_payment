"""Practice: "what if Karim stops working with me?" — the pay plan made again without them, beside the plan as it is. Nothing is saved.

  stop   they take no more payments from today. What they hold still comes back when the plan expects it
  lost   …and what they hold doesn't come back either
  rate   they ask for another cut from today
`every` does "stop" for each merchant in one go: who the plan can do without, and who it can't. The answers are kept ready (ready.py).
"""
from dataclasses import dataclass, field, replace
from decimal import Decimal

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import month_review as mr
from . import plan as pl
from . import ready

ZERO = Decimal(0)
ONE = Decimal(1)
STOP, LOST, RATE = "stop", "lost", "rate"
MORE = (1000, 2000, 3000, 5000, 10_000, 15_000, 20_000, 30_000, 50_000, 75_000, 100_000)      # ৳ a month: tried to pay what can't be paid


def changed(setup, pk, what, rate=None):
    """The setup with that one thing different. (`setup` itself isn't.)"""
    if what == RATE:
        return pl.with_board(setup, [replace(o, rate=rate, then=None) if o.merchant.pk == pk else o for o in setup.board])
    s = pl.with_board(setup, [o for o in setup.board if o.merchant.pk != pk])
    if what == LOST:
        s = replace(s, merchants=[x for x in s.merchants if x[0].pk != pk], arrivals={k: v for k, v in s.arrivals.items() if k != pk})
    return s


@dataclass
class Bill:
    """A bill that would be paid another way."""
    card: object
    due: object
    was: list                    # [words]
    now: list


@dataclass
class Practice:
    merchant: object
    what: str
    now: object                  # the Plan as it is…
    then: object                 # …and in practice
    held: Decimal = ZERO         # of your money they hold today
    rate: Decimal = None
    cure: Decimal = None         # this much more of your own a month pays what couldn't be paid (None: nothing to pay, or not even the most tried)
    bills: list = field(default_factory=list)

    @property
    def used(self):
        """Does the plan count on them at all?"""
        return any(p.merchant is not None and p.merchant.pk == self.merchant.pk for b in self.now.bills for p in b.parts)

    @property
    def short(self):
        """What couldn't be paid that can be now."""
        return max(self.then.unpaid - self.now.unpaid, ZERO)

    @property
    def first_short(self):
        return self.then.first_short if self.short >= ONE else None

    @property
    def more(self):
        """What it would cost more in cuts and charges (below 0: less)."""
        return self.then.cost - self.now.cost

    @property
    def size(self):
        return abs(self.more)

    @property
    def later(self):
        """("2 months later", is it worse?) — ("", False) for the same day."""
        a, b = self.now.free_by, self.then.free_by
        if a == b:
            return "", False
        if b is None:
            return _("not within 3 years"), True
        return mr.apart(b, a) if a is not None else (_("within 3 years now"), False)

    @property
    def lost(self):
        return self.held if self.what == LOST else ZERO

    @property
    def tone(self):
        if self.short >= ONE:
            return "critical"
        return "warn" if self.lost >= ONE or self.more >= 100 or self.later[1] else "good"

    @property
    def headline(self):
        v = {"m": self.merchant.name, "a": money(self.short), "c": money(self.size)}
        if self.short >= ONE:
            return (_("%(a)s more of your bills couldn't be paid") if self.now.unpaid >= ONE else _("%(a)s of your bills couldn't be paid")) % v
        if self.now.short >= ONE and (self.used or self.lost >= ONE):              # (some can't be paid as it is)
            return (_("No more would go unpaid than now, but %(h)s would be gone") % {"h": money(self.lost)} if self.lost >= ONE
                    else _("No more would go unpaid than now, for %(c)s more") % v if self.more >= ONE
                    else _("No more would go unpaid than now, for %(c)s less") % v if self.more <= -ONE else _("No more would go unpaid than now, at the same cost"))
        if self.lost >= ONE:
            return _("Every bill still gets paid, but %(h)s would be gone") % {"h": money(self.lost)}
        if not self.used:
            return _("Nothing changes: the plan doesn't need %(m)s") % v
        if self.more >= ONE:
            return _("Every bill still gets paid, for %(c)s more") % v
        return _("Every bill still gets paid, for %(c)s less") % v if self.more <= -ONE else _("Every bill still gets paid, at the same cost")

    @property
    def takers(self):
        """[(who, how much more goes through them)]: the merchants, cards and wallets that take over, the most first."""
        was, now, who = _through(self.now), _through(self.then), {}
        for k, (name, a) in now.items():
            if (d := a - was.get(k, ("", ZERO))[1]) >= 100:
                who[name] = d
        return sorted(who.items(), key=lambda x: -x[1])


def _through(plan):
    out = {}
    for b in plan.bills:
        for p in b.parts:
            if p.kind == "roll":
                k, name = (("m", p.merchant.pk), p.merchant.name) if p.merchant else (("w", p.wallet.pk), p.wallet.name) if p.wallet else (("c", p.card.pk), p.card.name)
            elif p.kind == "own":
                k, name = ("own",), _("Your own money")
            else:
                continue
            out[k] = (name, out.get(k, ("", ZERO))[1] + p.amount)
    return out


def _bills(now, then, pk):
    """The bills they had a part in, each way."""
    say = lambda b: [mr.say(k, Decimal(a), who) for k, a, who in mr.how(b)] if b is not None else []
    other = {(b.card.pk, b.date): b for b in then.bills}
    out = []
    for b in now.bills:
        if any(p.merchant is not None and p.merchant.pk == pk for p in b.parts):
            x = Bill(b.card, b.due, say(b), say(other.get((b.card.pk, b.date))))
            if x.was != x.now:
                out.append(x)
    return out


def _alone(plan):
    return replace(plan, setup=None)


def practise(setup, now, monthly, overrides, option, what, rate=None):
    """Practice for one merchant (a choice.Option of setup.board). `now`: the plan as it is."""
    m = option.merchant

    def work():
        s = changed(setup, m.pk, what, rate)
        then, cure = pl.simulate(s, monthly, overrides), None
        if then.short >= now.short + ONE:
            cure = next((Decimal(x) for x in MORE if pl.simulate(s, monthly + x, overrides).short < ONE), None)
        return _alone(then), cure

    then, cure = ready.keep(setup, "practice", (m.pk, what, rate, monthly, overrides), work)
    held = sum((a for x, a, _c in setup.merchants if x.pk == m.pk), ZERO)
    return Practice(m, what, now, then, held, rate, cure, _bills(now, then, m.pk))


def every(setup, now, monthly, overrides):
    """[Practice] of "stop" for each merchant in use, the one that would hurt most first."""
    rows = [practise(setup, now, monthly, overrides, o, STOP) for o in setup.board]
    return sorted(rows, key=lambda x: (-x.short, not x.later[1], -x.more, not x.used, x.merchant.name.lower()))


def verdict(rows):
    """How well you'd manage, in one line: (tone, words)."""
    bad = [x.merchant.name for x in rows if x.short >= ONE]
    if not rows:
        return "muted", ""
    if bad:
        return "critical", ngettext("The plan can't do without %(m)s. Find one more merchant before you need them.",
                                    "The plan can't do without any one of these: %(m)s. Find one more merchant before you need them.", len(bad)) % {"m": ", ".join(bad)}
    if rows[0].now.short >= ONE:
        return "warn", _("If any one of them stops, no more goes unpaid than now. But some of your bills can't be paid as it is.")
    return "good", _("If any one of them stops, every bill still gets paid.")
