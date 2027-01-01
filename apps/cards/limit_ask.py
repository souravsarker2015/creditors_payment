"""Asking the bank for a higher limit (cards/limit_ask.html): is it a good time, how much to ask for, the letter, and then what they said.

  * look(): what a bank looks at, each checked from the card's own records — bills paid in full on time (watch.LIMIT_STREAK in a row), how
    long you've had it, when the limit last went up, how full it is now. `when` is the day it would be a good time, if that's only a matter
    of waiting. Banks decide by their own rules, so the page says "usually".
  * Trying an amount (Try): how much of it your biggest recent bill would take. The one suggested keeps that bill at the healthy level.
  * asked(): kept on the card until the bank answers (raised() · refused()); reminded every ServerSettings.card_dispute_days.

A higher limit isn't more money: the page says so, and nothing here relaxes any check of the limit.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from django.db import transaction
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import care
from . import services as sv
from . import watch as wt
from .models import CardChange

ZERO = Decimal(0)
REST = wt.LIMIT_REST_DAYS        # days after the last raise, or after asking, before asking again
YOUNG = 182                      # days: a card newer than this hasn't shown the bank much yet
FULL = 80                        # % of the limit used now: pay some of it first
BILLS = 12                       # the biggest of this many bills says how much you really need
STEP = Decimal(5000)
SHARES = (Decimal("1.25"), Decimal("1.5"), Decimal(2))
GOOD, WAIT, NO = "good", "wait", "no"


@dataclass
class Check:
    ok: bool                     # None: only to know
    title: str
    text: str = ""
    ready: date = None           # when it's all right by itself


@dataclass
class Try:
    limit: Decimal
    pct: int                     # of it, your biggest recent bill
    best: bool = False           # the one suggested


@dataclass
class Look:
    st: object
    streak: int
    peak: Decimal                # the biggest recent bill (or what's used now)
    checks: list = field(default_factory=list)
    tries: list = field(default_factory=list)
    others: Decimal = ZERO       # the limits of your other cards together
    used: Decimal = ZERO         # owed on all of them

    @property
    def card(self):
        return self.st.card

    @property
    def peak_pct(self):
        return share(self.peak, self.card.limit)

    @property
    def enough(self):
        """Your bills are at the healthy level already: a higher limit would change little."""
        return self.peak_pct <= self.st.target

    @property
    def when(self):
        """The day it's a good time, when nothing but time is needed. None: now, or something has to be done first."""
        bad = [c for c in self.checks if c.ok is False]
        return max(c.ready for c in bad) if bad and all(c.ready for c in bad) else None

    @property
    def verdict(self):
        if all(c.ok is not False for c in self.checks):
            return GOOD
        return WAIT if self.when else NO

    @property
    def tone(self):
        return {GOOD: "good" if not self.enough else "info", WAIT: "info", NO: "warn"}[self.verdict]

    @property
    def asked_on(self):
        return _("You asked on %(d)s") % {"d": date_format(self.card.limit_asked, "j M Y")} if self.card.limit_asked else ""

    @property
    def headline(self):
        if self.verdict == GOOD:
            return _("You could ask, but you don't need to") if self.enough else _("It's a good time to ask")
        return _("Better wait until %(d)s") % {"d": date_format(self.when, "j M Y")} if self.when else _("Not yet: put these right first")

    @property
    def best(self):
        return next((t for t in self.tries if t.best), None)

    def total(self, limit):
        """% owed of all your limits together, with this one at `limit`."""
        return share(self.used, self.others + limit)


def share(a, limit):
    return int((max(a, ZERO) * 100 / limit).quantize(Decimal(1))) if limit else 0


def _up(x):
    """To the next ৳5,000: nobody asks for ৳1,87,333."""
    return (x / STEP).quantize(Decimal(1), rounding=ROUND_CEILING) * STEP


def _streak_day(st, left):
    """The pay-by day of the bill that makes it enough bills in a row."""
    c, day = st.card, st.next_bill
    if st.to_pay:                          # the one waiting is the first of them
        left -= 1
    if left <= 0:
        return st.to_pay.due + timedelta(days=1)
    for _n in range(left - 1):
        day = sv.bill_after(c, day)
    return sv.due_for(c, day) + timedelta(days=1)


def _checks(st, streak, total, peak, today):
    c, out = st.card, []
    b = st.to_pay
    if b and st.late:
        out.append(Check(False, _("A bill is late now"), _("Pay the %(a)s first. The bank sees it at once.") % {"a": money(b.left)}))
    need = wt.LIMIT_STREAK
    if streak >= need:
        out.append(Check(True, ngettext("%(n)s bill in a row paid in full, on time", "%(n)s bills in a row paid in full, on time", streak) % {"n": streak}, _("This is what banks look at most.")))
    else:
        title = ngettext("%(n)s bill in a row paid in full, on time", "%(n)s bills in a row paid in full, on time", streak) % {"n": streak} if streak else (
            _("The last bill wasn't paid in full on time") if total else _("No bill has been paid here yet"))
        out.append(Check(False, title, ngettext("%(n)s more, and it's a record worth showing.", "%(n)s more in a row, and it's a record worth showing.", need - streak) % {"n": need - streak},
                         _streak_day(st, need - streak)))
    if c.opened_on:
        ok = (today - c.opened_on).days >= YOUNG
        out.append(Check(ok, _("You've had it since %(d)s") % {"d": date_format(c.opened_on, "j M Y")}, "" if ok else _("Banks usually want to see six months first."),
                         None if ok else c.opened_on + timedelta(days=YOUNG)))
    last = next((x for x in sorted(c.changes.all(), key=lambda x: (x.date, x.pk), reverse=True) if x.kind == CardChange.LIMIT and x.limit_now and x.limit_was and x.limit_now > x.limit_was), None)
    if last:
        ok = (today - last.date).days >= REST
        out.append(Check(ok, _("The limit last went up on %(d)s") % {"d": date_format(last.date, "j M Y")}, "" if ok else _("Banks rarely raise it twice within six months."),
                         None if ok else last.date + timedelta(days=REST)))
    if st.over:
        out.append(Check(False, _("It's over its limit by %(a)s") % {"a": money(st.over)}, _("Pay at least that much first.")))
    elif (st.used_pct or 0) >= FULL:
        out.append(Check(False, _("It's %(p)s%% full now") % {"p": st.used_pct}, _("A nearly full card looks like trouble to a bank. Ask after the next bill is paid.")))
    else:
        out.append(Check(True, _("%(p)s%% of the limit is used now") % {"p": st.used_pct or 0}))
    return out


def look(st, today, sts=()):
    """None when the card has no limit here, or isn't in use."""
    c = st.card
    if not c.usable or not c.limit:
        return None
    rec = sv.pay_record([st], today, days=3 * 365)
    bills = [b for b in st.bills if b.date > today - timedelta(days=31 * BILLS)]
    peak = max([b.closing for b in bills] + [st.used])
    rest = [x for x in sts if x.card.pk != c.pk and x.card.is_active and x.card.limit]
    x = Look(st, rec.streak, peak, _checks(st, rec.streak, rec.total, peak, today), others=sum((o.card.limit for o in rest), ZERO),
             used=sum((max(o.owed, ZERO) for o in rest), max(st.owed, ZERO)))
    healthy = _up(peak * 100 / st.target) if st.target else ZERO
    best = min(max(healthy, _up(c.limit * SHARES[0])), _up(c.limit * SHARES[-1])) if not x.enough else _up(c.limit * SHARES[0])
    x.tries = [Try(n, share(peak, n), n == best) for n in sorted({_up(c.limit * s) for s in SHARES} | {best})]
    return x


def add_try(x, amount):
    """An amount of your own beside the suggested ones (only above the limit there is)."""
    if amount and amount > x.card.limit and amount not in {t.limit for t in x.tries}:
        x.tries = sorted([*x.tries, Try(amount, share(x.peak, amount))], key=lambda t: t.limit)


# ── Asked, and what they said ────────────────────────────────────────────────

def asked(c, on, amount):
    c.limit_asked, c.limit_asked_for, c.limit_nudged = on, amount, on
    c.save(update_fields=["limit_asked", "limit_asked_for", "limit_nudged"])


def _over(c, today):
    c.limit_asked, c.limit_asked_for, c.limit_nudged = None, None, today


def refused(c, today):
    """They said no: not suggested again for half a year."""
    _over(c, today)
    c.save(update_fields=["limit_asked", "limit_asked_for", "limit_nudged"])


def forget(c):
    """Never asked after all."""
    c.limit_asked = c.limit_asked_for = c.limit_nudged = None
    c.save(update_fields=["limit_asked", "limit_asked_for", "limit_nudged"])


@transaction.atomic
def raised(c, new, today):
    """They raised it: the card's limit is changed, with its line in the history. → the old one"""
    was = c.limit
    _over(c, today)
    c.limit = new
    c.save(update_fields=["limit", "limit_asked", "limit_asked_for", "limit_nudged"])
    care.limit_changed(c, was, today)
    return was
