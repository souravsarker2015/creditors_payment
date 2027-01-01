"""What closing a card would change (cards/_without.html, on the page for closing it): your total limit, the pay plan, and what goes with it.

The pay plan is made again as if the bank had been asked to close the card today — its own bills still get paid, but nothing new goes on it
(as plan.prepare does for a card being closed) — and set beside the plan as it is. Nothing is saved.
"""
import copy
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Q
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import care
from . import month_review as mr
from . import plan as pl
from . import services as sv
from .models import CardOffer

ZERO = Decimal(0)
ONE = Decimal(1)
DEAR = 100                     # taka more in cuts and charges: worth saying
TIGHT = 30                     # % of all your limits owed: more than this looks worse to a bank


@dataclass
class Row:
    """One thing that changes: before, after, and is that worse (True), better (False) or only different (None)?"""
    name: str
    was: str
    now: str
    worse: bool = None
    note: str = ""


@dataclass
class Without:
    card: object
    now: object                  # the Plan as it is…
    then: object                 # …and without the card. None, both: nothing to pay
    limit: Decimal = ZERO        # all your cards' limits together
    limit_then: Decimal = ZERO
    owed: Decimal = ZERO         # on the other cards
    rows: list = field(default_factory=list)
    gone: list = field(default_factory=list)       # [words] what goes with it
    good: list = field(default_factory=list)       # [words] what you'd be rid of
    last: bool = False           # your only card

    @property
    def pct(self):
        return _pct(self.owed, self.limit)

    @property
    def pct_then(self):
        return _pct(self.owed, self.limit_then)

    @property
    def short(self):
        """Of your bills, what couldn't be paid that can be now."""
        return max(self.then.unpaid - self.now.unpaid, ZERO) if self.then else ZERO

    @property
    def more(self):
        return self.then.cost - self.now.cost if self.then else ZERO

    @property
    def long(self):
        """One of the two plans isn't clear within its 3 years (plan.HORIZON): costs are for all of them."""
        return self.then.free_by is None or self.now.free_by is None

    @property
    def later(self):
        """("2 months later", is it worse?)"""
        if not self.then or self.now.free_by == self.then.free_by:
            return "", False
        if self.then.free_by is None:
            return _("not within 3 years"), True
        return mr.apart(self.then.free_by, self.now.free_by) if self.now.free_by else (_("within 3 years now"), False)

    @property
    def tone(self):
        if self.short >= ONE:
            return "critical"
        return "warn" if self.last or self.more >= DEAR or self.later[1] or self.pct_then > max(TIGHT, self.pct) else "good"

    @property
    def headline(self):
        if self.short >= ONE:
            return _("Keep it for now: without it, %(a)s of your bills couldn't be paid") % {"a": money(self.short.quantize(ONE))}
        if self.last:
            return _("It's your only card")
        if self.more >= DEAR:
            a = money(self.more.quantize(ONE))
            return (_("Every bill still gets paid, but it costs you %(a)s more over 3 years") if self.long else _("Every bill still gets paid, but it costs you %(a)s more")) % {"a": a}
        if self.later[1]:
            return _("Every bill still gets paid, but your cards are clear later")
        if self.tone == "warn":
            return _("The bills are fine, but your other cards would look fuller")
        return _("You'd hardly notice it")


def _pct(a, limit):
    return int((max(a, ZERO) * 100 / limit).quantize(ONE)) if limit else 0


def _closing(sts, pk, today):
    """The card states with this one as if the bank had been asked to close it. (The real ones are shared: not changed.)"""
    out = []
    for st in sts:
        if st.card.pk == pk:
            st = copy.copy(st)
            st.card = copy.copy(st.card)
            st.card.close_asked = st.card.close_asked or today
        out.append(st)
    return out


def _gone(c, st, today, others):
    out = []
    if c.points_per is not None and (n := sv.points_state(c, today).balance) > 0:
        out.append(ngettext("%(n)s point, if you don't use it first", "%(n)s points, if you don't use them first", n) % {"n": f"{n:,}"})
    n = CardOffer.objects.filter(card=c).filter(Q(until__isnull=True) | Q(until__gte=today)).count()
    if n:
        out.append(ngettext("%(n)s offer that's only for this card", "%(n)s offers that are only for this card", n) % {"n": n})
    if c.has_usd and not any(o.card.has_usd for o in others):
        out.append(_("Your only card that can pay in dollars"))
    if c.lounge_free and not any(o.card.lounge_free for o in others):
        out.append(_("Its free airport lounge"))
    if n := len(care.subscriptions(c)):
        out.append(ngettext("%(n)s subscription has to move to another card", "%(n)s subscriptions have to move to another card", n) % {"n": n})
    mine = c.opened_on
    if mine and len(others) and all(o.card.opened_on and o.card.opened_on > mine for o in others):
        out.append(_("Your oldest card, since %(y)s: a long record is good to have") % {"y": mine.year})
    return out


def look(user, c, today, sts=None):
    """None when the card is closed or not in use."""
    if not c.is_active or c.closed_on:
        return None
    sts = sv.states(user, today) if sts is None else sts
    st = next((s for s in sts if s.card.pk == c.pk), None)
    if st is None:
        return None
    others = [s for s in sts if s.card.pk != c.pk and s.card.is_active and not s.card.close_asked]      # (a blocked one is coming back)
    x = Without(c, None, None, last=not others, owed=sum((max(s.owed, ZERO) for s in others), ZERO), limit_then=sum((s.card.limit or ZERO for s in others), ZERO))
    x.limit = x.limit_then + (c.limit or ZERO)
    profile = getattr(user, "profile", None)
    saved = pl.saved(profile, today)
    if c.usable and others:
        setup = pl.prepare(user, today, sts)
        now = pl.simulate_kept(setup, *saved)
        if now.bills:
            x.now, x.then = now, pl.simulate_kept(pl.prepare(user, today, _closing(sts, c.pk, today)), *saved)
    if x.limit and c.limit:
        x.rows.append(Row(_("Your limits together"), money(x.limit), money(x.limit_then)))
        if x.owed and not x.last:
            x.rows.append(Row(_("Used on your other cards"), f"{x.pct}%", f"{x.pct_then}%", x.pct_then > max(TIGHT, x.pct) or None, _("Lenders look at this: under 30% is best.") if x.pct_then > TIGHT else ""))
    if x.then:
        day = lambda p: _date(p.free_by) if p.free_by else _("3+ years")  # noqa: E731
        word, worse = x.later
        x.rows.append(Row(_("Cards clear by"), day(x.now), day(x.then), worse if word else None, word))
        more = x.more
        x.rows.append(Row(_("Cuts and charges"), money(x.now.cost.quantize(ONE)), money(x.then.cost.quantize(ONE)), True if more >= ONE else False if more <= -ONE else None,
                          _("over the next 3 years") if x.long else _("until they're clear")))
        if x.now.unpaid >= ONE or x.then.unpaid >= ONE:
            x.rows.append(Row(_("Can't be paid"), money(x.now.unpaid.quantize(ONE)) if x.now.unpaid >= ONE else _("nothing"), money(x.then.unpaid.quantize(ONE)) if x.then.unpaid >= ONE else _("nothing"), x.short >= ONE or None))
    x.gone = _gone(c, st, today, others)
    if c.annual_fee and not c.waive_count and not c.waive_spend:
        x.good.append(_("%(a)s a year in annual fee") % {"a": money(c.annual_due)})
    return x


def _date(d: date):
    from django.utils.formats import date_format

    return date_format(d, "j M Y")
