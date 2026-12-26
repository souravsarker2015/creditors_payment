"""This month's card shopping against your usual month: "৳6,200 of ৳8,400 — ৳180 a day for the 12 days left".

What it's held against, the first there is:
  · the limit you set (card_plan["shop"]["limit"]),
  · the everyday shopping the pay plan counts (card_plan["usual"], usual.py),
  · what you usually buy: the ServerSettings.usual_days days before this month (this month's own shopping doesn't move it).

Counted like the habit (usual.habit): purchases less refunds, on every card, without what was turned into EMI and without a big
one-off (a phone, a fridge), which is shown on its own. A calendar month, from the 1st.

A word (alerts.build, and right after saving a purchase): when it goes over — for a usual worked out by the app only from
SLACK % over, as an ordinary month is as often a little above the usual as below — and, for an amount of your own, once it's
nearly used (ServerSettings.shop_near %). card_plan["shop"]["off"]: no words.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

from . import usual as us
from .models import EntryKind

ZERO = Decimal(0)
SLACK = 20               # % over a usual worked out by the app before it's worth a word
MOST = Decimal(10_000_000)


@dataclass
class Shop:
    limit: Decimal
    source: str                  # "own": your limit · "plan": counted in the pay plan · "usual": worked out
    spent: Decimal
    days: int                    # left this month, today included
    coming: Decimal = ZERO       # repeating purchases still to come this month
    big: list = field(default_factory=list)        # one-offs not counted: [CardEntry], the biggest first
    off: bool = False            # you don't want words about it
    near_at: int = 0             # % — nearly used (0: never said)

    @property
    def left(self):
        return max(self.limit - self.spent, ZERO)

    @property
    def over(self):
        return max(self.spent - self.limit, ZERO)

    @property
    def real_pct(self):
        return int(self.spent * 100 / self.limit) if self.limit else 0

    @property
    def pct(self):
        return max(0, min(100, self.real_pct))

    @property
    def a_day(self):
        """What can be bought each day to stay within it, with what's still coming by itself taken off (whole ৳10s)."""
        return (max(self.left - self.coming, ZERO) / self.days / 10).quantize(Decimal(1), rounding=ROUND_DOWN) * 10

    @property
    def state(self):
        """"over" · "near" · "" — what's worth a word."""
        if self.spent > self.limit * (100 + (SLACK if self.source == "usual" else 0)) / 100:
            return "over"
        if self.source != "usual" and self.near_at and self.real_pct >= self.near_at and not self.over:
            return "near"
        return ""

    @property
    def tone(self):
        return "warn" if self.over or self.state else "good"

    @property
    def key(self):
        """The bell and the email say each once a month — again when you change the amount."""
        return f"{self.state}:{self.limit:.0f}" if self.source != "usual" else self.state


def setting(data):
    """(the limit you set or None, words turned off)"""
    x = (data or {}).get("shop")
    x = x if isinstance(x, dict) else {}
    try:
        a = Decimal(str(x.get("limit") or 0))
        a = a if ZERO < a <= MOST else None
    except ArithmeticError:
        a = None
    return a, x.get("off") is True


def month(user, states, today, data):
    """Shop — or None: nothing to hold this month's shopping against."""
    from apps.accounts.models import ServerSettings

    from .repeats import coming, taka

    first = today.replace(day=1)
    own, off = setting(data)
    limit, source = own, "own"
    if limit is None:
        limit, source = us.amount_from(data), "plan"
    if not limit:
        h = us.habit(states, first - timedelta(days=1))
        if h is None:
            return None
        limit, source = h.month, "usual"
    rows = [e for _c, e in us._bought(states, first, today)]
    before = [e.owed for _c, e in us._bought(states, today - timedelta(days=us.look_days() - 1), today) if e.owed > 0]
    top = us.big_from(before)
    end = (first + timedelta(days=32)).replace(day=1)
    return Shop(limit, source, max(sum((e.owed for e in rows if abs(e.owed) <= top), ZERO), ZERO), (end - today).days,
                sum((taka(r) for r, _d in coming(user, today)), ZERO),
                sorted((e.entry for e in rows if e.owed > top and e.kind == EntryKind.SPEND), key=lambda e: -e.amount), off,
                ServerSettings.current().shop_near)


def words(s):
    """(title, text) for a Shop with something to say."""
    from django.utils.translation import gettext as _, ngettext

    from apps.core.templatetags.ui import money

    v = {"spent": money(s.spent), "limit": money(s.limit), "over": money(s.over), "left": money(s.left), "a": money(s.a_day), "pct": s.real_pct}
    if s.state == "over":
        title = (_("Card shopping is %(over)s above your usual month") if s.source == "usual" else
                 _("Card shopping is %(over)s over your monthly amount")) % v
        text = (_("%(spent)s so far this month; you usually buy about %(limit)s.") if s.source == "usual" else
                _("%(spent)s so far this month, of %(limit)s.")) % v
        text += " " + _("What you buy now comes on the next card bill, so keep it to what you can pay back.")
    else:
        title = _("%(pct)s%% of this month's card shopping is used") % v
        text = _("%(spent)s of %(limit)s, %(left)s left.") % v
        if s.a_day > 0:
            text += " " + ngettext("%(a)s a day keeps you within it for the %(n)s day left.", "%(a)s a day keeps you within it for the %(n)s days left.",
                                   s.days) % {**v, "n": s.days}
    if s.big:
        text += " " + _("Not counting the big one-off of %(b)s.") % {"b": money(s.big[0].amount)}
    return title, text
