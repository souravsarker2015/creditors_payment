"""A bank offers you a new card: is it worth taking? (cards/new_card.html) Worked out from your own shopping of the last year; nothing is saved.

  * What it gives back in a year on the shopping you'd move to it, less what your cards give you on the same shopping now.
  * Its yearly fee with VAT, unless your shopping would be enough to have it skipped (or it's free).
  * Warnings first: a bill that's late, or a card that's over its level. A new card doesn't help with those.
  * The bill day to ask for: in the widest gap between your cards' own, so one of them always gives a long time to pay.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Min, Sum
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import services as sv
from .models import CardEntry, EntryKind

ZERO = Decimal(0)
VAT = Decimal(15)                # on a bank's fee, %
YEAR = 365
ENOUGH = 60                      # days of records before they say what a month is like
SMALL = 300                      # taka a year: not worth another bill to remember
SHARES = (100, 50, 25)           # % of your shopping that would go on it
FIELDS = (("fee", 10 ** 6), ("count", 1000), ("spend", 10 ** 9), ("back", 100), ("most", 10 ** 6), ("month", 10 ** 8))


@dataclass
class Habit:
    """Your shopping by card: a month's, how many times, and what your cards give back on it."""
    month: Decimal = ZERO
    buys: int = 0                # in a year
    back: Decimal = ZERO         # % of it that comes back as points
    days: int = 0

    @property
    def known(self):
        return self.days >= ENOUGH and self.month > 0


def habit(user, today):
    since = today - timedelta(days=YEAR)
    rows = CardEntry.objects.filter(card__user=user, kind=EntryKind.SPEND, date__gt=since, date__lte=today)
    got = rows.aggregate(n=Count("pk"), first=Min("date"))
    if not got["n"]:
        return Habit()
    days = (today - got["first"]).days + 1
    total = back = ZERO
    for x in rows.values("card", "card__points_per", "card__points_value").annotate(a=Sum("amount")):
        total += x["a"]
        if x["card__points_per"] and x["card__points_value"]:
            back += x["a"] * x["card__points_per"] / 100 * x["card__points_value"]
    whole = max(Decimal(days), Decimal(30))
    return Habit((total * Decimal("30.4") / whole).quantize(Decimal(1)), int(got["n"] * YEAR / whole), back * 100 / total if total else ZERO, days)


def read(g):
    """The card on offer, from ?fee=&count=&spend=&back=&most=&month=&free=&share=. → ({name: amount or None}, [wrong names])"""
    out, wrong = {}, []
    for name, top in FIELDS:
        raw = (g.get(name) or "").replace(",", "").replace("%", "").strip()
        try:
            x = Decimal(raw) if raw else None
        except InvalidOperation:
            x = Decimal(-1)
        if x is not None and not (x.is_finite() and 0 <= x <= top):
            wrong.append(name)
            x = None
        out[name] = x
    out["free"] = g.get("free") == "1"                      # no fee in the first year
    out["any"] = g.get("any") == "1"                        # either target is enough
    out["share"] = int(g["share"]) if g.get("share") in {str(s) for s in SHARES} else 50
    return out, wrong


@dataclass
class Worth:
    fee: Decimal                 # a year, with VAT
    skipped: bool                # your shopping would have it skipped
    skip_words: str              # the target, and how you stand to it
    moved: Decimal               # shopping on it in a year
    back: Decimal                # what it gives back
    already: Decimal             # what your cards give on the same shopping
    free: bool                   # no fee in the first year
    stop: list = field(default_factory=list)       # [words] put these right first
    day: int = None              # the bill day to ask for
    days: list = field(default_factory=list)       # your cards' own

    @property
    def paid(self):
        return ZERO if self.skipped else self.fee

    @property
    def net(self):
        """A usual year."""
        return self.back - self.already - self.paid

    @property
    def net_size(self):
        return abs(self.net)

    @property
    def first(self):
        """The first year, when it has no fee then."""
        return self.net + self.paid if self.free else self.net

    @property
    def tone(self):
        return "warn" if self.stop or self.net <= -SMALL else "good" if self.net >= SMALL else "info"

    @property
    def headline(self):
        a = money(abs(self.net).quantize(Decimal(1)))
        if self.stop:
            return _("Not now")
        if self.net >= SMALL:
            return _("Worth it: about %(a)s a year to the good") % {"a": a}
        if self.net <= -SMALL:
            return _("It would cost you about %(a)s a year") % {"a": a}
        return _("It makes hardly any difference")


def gap_day(days):
    """The middle of the widest gap between these days of the month (1–28)."""
    days = sorted({min(d, 28) for d in days if d})
    if not days:
        return None
    _gap, start = max(((b - a) % 28 or 28, -a) for a, b in zip(days, days[1:] + days[:1]))
    d = (-start + _gap // 2 - 1) % 28 + 1
    return d


def _skip(o, moved, buys):
    """(would the fee be skipped, in words)"""
    bits, ok = [], []
    if o["count"]:
        ok.append(buys >= o["count"])
        bits.append(ngettext("%(n)s purchase a year: you'd make about %(m)s", "%(n)s purchases a year: you'd make about %(m)s", int(o["count"])) % {"n": int(o["count"]), "m": buys})
    if o["spend"]:
        ok.append(moved >= o["spend"])
        bits.append(_("%(a)s a year: you'd spend about %(b)s") % {"a": money(o["spend"]), "b": money(moved)})
    return bool(ok) and (any(ok) if o["any"] else all(ok)), "; ".join(bits)


def _stop(sts):
    out = []
    late = [s.card.name for s in sts if s.late]
    if late:
        out.append(_("A bill is late on %(c)s. Pay that first: the new bank sees it too.") % {"c": ", ".join(late)})
    over = [s.card.name for s in sts if s.over]
    if over:
        out.append(_("%(c)s is over its limit.") % {"c": ", ".join(over)})
    use = sv.use_total(sts)
    if use.limit and use.used * 100 > use.limit * sv.USE_HIGH:
        out.append(_("You owe %(p)s%% of all your limits. Bring it down first: another card makes it easier to owe more.") % {"p": int(use.used * 100 / use.limit)})
    return out


def weigh(o, h, sts):
    """The card on offer `o` (read) for someone who shops like `h` (Habit)."""
    month = o["month"] if o["month"] is not None else h.month
    part = Decimal(o["share"]) / 100
    moved = (month * 12 * part).quantize(Decimal(1))
    buys = int(h.buys * part * (month / h.month if h.month else 0))
    back = moved * (o["back"] or ZERO) / 100
    if o["most"]:
        back = min(back, o["most"] * 12)
    fee = ((o["fee"] or ZERO) * (100 + VAT) / 100).quantize(Decimal(1))
    skipped, words = _skip(o, moved, buys) if fee else (False, "")
    days = [s.card.statement_day for s in sts if s.card.is_active]
    return Worth(fee, skipped, words, moved, back.quantize(Decimal(1)), (moved * h.back / 100).quantize(Decimal(1)), o["free"] and bool(fee), _stop(sts), gap_day(days), sorted(days))
