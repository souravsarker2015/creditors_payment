"""Your year with the cards on one page: what they cost (merchants' cuts, charges for sending money, interest and late fees, yearly and
other fees), against the year before, month by month; the merchant to keep and the dearest one; and what to change next year.

Everything is worked out elsewhere and only put side by side here, so it can't differ from the pages it links to: services.costs (all
the costs), report_card (merchants), review (cards), ways (each way of moving money), plan.year_journey (what was paid off).
What a change would save is on the year's own payments. They overlap (a cheaper merchant and a lower cut), so they aren't added up.
"""
import calendar
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import lower_cut as lc
from . import plan as pl
from . import report_card as rc
from . import review as rv
from . import services as sv
from . import ways as wy

ZERO = Decimal(0)
ONE = Decimal(1)
LEAST = Decimal(50)              # a change that would save less in a year isn't worth a line
KINDS = {                        # the parts of the cost, in the order they're stacked: fields of services.Costs
    "cuts": ("merchant_fee",),
    "sending": ("card_fee", "wallet_fee", "card_pay_fee"),
    "interest": ("interest", "emi_interest", "late"),
    "fees": ("annual", "vat", "foreign", "other", "emi_fee", "fx"),
}


def name_of(kind):
    return {"cuts": _("Merchants' cuts"), "sending": _("Charges for sending money"), "interest": _("Interest and late fees"),
            "fees": _("Yearly and other fees")}[kind]


def _parts(costs):
    return {k: sum((getattr(costs, f) for f in fields), ZERO) for k, fields in KINDS.items()}


def _between(states, start, end):
    out = sv.Costs()
    for st in states:
        out.add(sv.costs(st.events, start, end))
    return out


@dataclass
class Part:
    kind: str
    name: str
    amount: Decimal
    pct: int = 0                 # of the whole


@dataclass
class Month:
    day: date
    total: Decimal
    parts: list                  # [(kind, name, amount, % of the dearest month)]


@dataclass
class Tip:
    icon: str
    title: str
    text: str
    url: str
    label: str
    save: Decimal = ZERO         # a year; 0: not known, or not about money


@dataclass
class YearEnd:
    year: int
    end: date
    so_far: bool
    costs: sv.Costs
    parts: list                  # [Part] that cost something
    before: Decimal = None       # the year before (the same days, for a year so far); None: nothing on the cards then
    months: list = field(default_factory=list)
    merchants: list = field(default_factory=list)      # [report_card.ReportCard]
    cards: object = None         # review.Review
    journey: object = None       # plan.YearJourney
    tips: list = field(default_factory=list)

    @property
    def total(self):
        return self.costs.total

    @property
    def change(self):
        """(how much more (+) or less (−) than the year before), or None."""
        return self.total - self.before if self.before is not None else None

    @property
    def size(self):
        return abs(self.change or ZERO)

    @property
    def best(self):
        """The merchant to keep: who keeps their word best, then the smallest cut. None with nobody to compare with."""
        return min(self.merchants, key=_good) if len(self.merchants) > 1 else None

    @property
    def dearest(self):
        """The biggest cut for every ৳100 that reached you — when it's more than another's."""
        rows = [c for c in self.merchants if c.per is not None]
        top = max(rows, key=lambda c: (c.cut / c.reached, c.cut), default=None)
        return top if top is not None and any(c.per < top.per for c in rows) else None

    @property
    def only(self):
        return self.merchants[0] if len(self.merchants) == 1 else None

    @property
    def empty(self):
        return self.total == ZERO and not self.merchants and (self.journey is None or self.journey.empty)

    @property
    def dear_month(self):
        return max(self.months, key=lambda m: m.total, default=None) if sum(1 for m in self.months if m.total >= ONE) > 1 else None


def _good(c):
    from .choice import TONES

    return TONES[c.tone], c.per if c.per is not None else ZERO, -c.kept, c.merchant.name.lower()


def year_end(user, year, now, today, states=None):
    """YearEnd for `year`, or None for one still to come."""
    start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    if end < start:
        return None
    states = sv.states(user, today) if states is None else states
    costs = _between(states, start, end)
    parts = [Part(k, name_of(k), a) for k, a in _parts(costs).items() if a]
    whole = sum((p.amount for p in parts if p.amount > 0), ZERO)
    for p in parts:
        p.pct = int(max(p.amount, ZERO) * 100 / whole) if whole else 0
    before = None
    if any(e.date.year == year - 1 for st in states for e in st.events):
        last = date(year - 1, end.month, min(end.day, calendar.monthrange(year - 1, end.month)[1]))
        before = _between(states, date(year - 1, 1, 1), last).total
    out = YearEnd(year, end, end < date(year, 12, 31), costs, parts, before, _months(states, year, end))
    out.merchants = rc.year(user, year, now, records=pl.merchant_record(states, today))
    out.cards = rv.review(user, year, today)
    out.journey = pl.year_journey(user, year, today, states)
    out.tips = _tips(user, out, wy.year(user, year, today))
    return out


def _months(states, year, end):
    rows = []
    for n in range(1, end.month + 1):
        first = date(year, n, 1)
        rows.append((first, _parts(_between(states, first, min(date(year, n, calendar.monthrange(year, n)[1]), end)))))
    tall = max((sum((max(a, ZERO) for a in got.values()), ZERO) for _d, got in rows), default=ZERO)
    return [Month(d, sum(got.values(), ZERO), [(k, name_of(k), a, round(float(a * 100 / tall), 1)) for k, a in got.items() if a > 0]) for d, got in rows] if tall > 0 else []


def _tips(user, y, ways):
    """What to change next year, the biggest saving first."""
    from apps.accounts.models import ServerSettings

    out, c = [], y.costs
    if (a := c.interest + c.late) >= ONE:
        out.append(Tip("calendar", _("Pay every bill in full by its date"),
                       _("Interest and late fees were %(a)s. Paid in full and on time, that's ৳0. The pay plan shows how to pay each bill.") % {"a": money(a)},
                       reverse("card_plan"), _("Open the pay plan"), a))
    by = {x.merchant.pk: x for x in y.merchants}
    for x in y.merchants:
        ok = x.than is not None and x.merchant.is_active and not (x.than.pk in by and by[x.than.pk].tone == "critical")      # not to someone who's often late
        if ok and x.more >= LEAST:
            out.append(Tip("swap", _("Use %(o)s instead of %(m)s") % {"o": x.than.name, "m": x.merchant.name},
                           _("%(m)s took %(c)s of the %(g)s you paid them. The same money through %(o)s would have cost %(a)s less.") % {
                               "m": x.merchant.name, "o": x.than.name, "c": money(x.cut), "g": money(x.given), "a": money(x.more)},
                           reverse("card_merchant_report") + f"?year={y.year}", _("Compare the merchants"), x.more))
    step = ServerSettings.current().lower_cut
    less = sum((lc.saves(x.pays, step) for x in y.merchants if x.merchant.is_active and not x.merchant.promised), ZERO)      # (not from one who promised it already)
    if less >= LEAST:
        out.append(Tip("chat", _("Ask for a lower cut"),
                       _("%(s)s%% less from each merchant would have saved you %(a)s. A message to send them is ready.") % {"s": lc.pct(step), "a": money(less)},
                       reverse("card_merchant_report") + f"?year={y.year}", _("See the message"), less))
    if ways.best is not None and ways.best.key != "merchant" and ways.could >= LEAST:
        out.append(Tip("scale", _("Use the cheapest way more: %(w)s") % {"w": ways.best.name},
                       _("If everything had gone that way, it would have cost %(a)s less. Wallets have a daily limit, so not all of it always can.") % {"a": money(ways.could)}
                       if ways.best.key == "wallet" else _("If everything had gone that way, it would have cost %(a)s less.") % {"a": money(ways.could)},
                       reverse("card_ways") + f"?year={y.year}", _("What each way cost"), ways.could))
    for x in y.cards.cards if y.cards else ():
        if x.costs.annual >= LEAST and x.card.is_active:
            out.append(Tip("cards", _("Ask the bank to take off %(c)s's yearly fee") % {"c": x.card.name},
                           (_("It was %(a)s. Many banks do when you ask, or when the card is used enough in the year.") if x.used else
                            _("It was %(a)s, and you didn't use the card. Ask the bank to take the fee off, or close the card.")) % {"a": money(x.costs.annual)},
                           reverse("card_detail", args=[x.card.pk]), _("Open the card"), x.costs.annual))
    out.sort(key=lambda t: -t.save)
    late = [x for x in y.merchants if x.tone == "critical" and x.merchant.is_active]
    if late:
        x = max(late, key=lambda x: x.missed)
        out.append(Tip("clock", _("Be careful with %(m)s") % {"m": x.merchant.name},
                       ngettext("Your money came back late %(n)s time of %(t)s. Set the most they should hold, or pay them some days earlier.",
                                "Your money came back late %(n)s times of %(t)s. Set the most they should hold, or pay them some days earlier.", x.missed) % {"n": x.missed, "t": x.times},
                       reverse("card_merchant_detail", args=[x.merchant.pk]) + "#limit", _("Set a limit")))
    return out


def years(user, today):
    return rv.years(user, today)
