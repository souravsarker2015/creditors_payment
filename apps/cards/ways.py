"""What each way of getting money out of a card cost in a year, side by side: through a merchant, through bKash, Nagad…,
paying a bill straight from another card, or cash from the card. Which was the cheapest, and what it saved.

Only charges for moving money are counted — not a card's interest or its yearly fee, which come whichever way is used:
  · merchant: their cut                                                  (CardEntry MERCHANT)
  · wallet:   the bank's charge to send it there                         (CardEntry CASH into a mobile wallet)
              + the wallet's, on the way out, for the part of it that was card money (held.CardMoney)
  · card:     that card's fee for paying another one's bill              (CardEntry PAY, route CARD)
  · cash:     money sent from a card to a bank account, or drawn as cash (CardEntry CASH, any other wallet)
So they compare fairly, each is given for every ৳100 that reached you or a bill (Way.per).
"""
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.utils.translation import gettext as _

from .held import card_money
from .models import CardEntry, EntryKind, PayRoute
from .services import q

ZERO = Decimal(0)
KEYS = ("merchant", "wallet", "card", "cash")


def _taka(x):
    """To the whole taka: these are "what if" sums, not records."""
    return Decimal(x).quantize(Decimal(1))


@dataclass
class Who:
    """One merchant, one bank → wallet, or one card, within a way."""
    name: str
    out: Decimal = ZERO          # what went on the cards for it
    cost: Decimal = ZERO
    count: int = 0

    @property
    def reached(self):
        return self.out - self.cost

    @property
    def per(self):
        return q(self.cost * 100 / self.reached) if self.reached > 0 else None


@dataclass
class Route(Who):
    key: str = ""
    months: list = field(default_factory=lambda: [ZERO] * 12)      # its cost, month by month
    who: dict = field(default_factory=OrderedDict)
    saved: Decimal = ZERO        # against the merchants' cut (Year.base)
    if_all: Decimal = None       # what everything would have cost this way

    @property
    def people(self):
        return sorted(self.who.values(), key=lambda w: (-w.cost, -w.out, w.name.lower()))

    def add(self, month, who, out, cost, count=1):
        self.months[month - 1] += cost
        for x in (self, self.who.setdefault(who, Who(who))):
            x.out += out
            x.cost += cost
            x.count += count


@dataclass
class Month:
    n: int
    parts: list                  # [(route key, cost, % of the tallest month)]
    total: Decimal


@dataclass
class Year:
    year: int
    routes: list                 # [Route] in use, the cheapest first
    base: Decimal = None         # a merchant's cut for every ৳100 that reaches you: this year's, else the cheapest you know
    base_guess: bool = False     # …none used this year: the cheapest merchant saved

    @property
    def cost(self):
        return sum((r.cost for r in self.routes), ZERO)

    @property
    def reached(self):
        return sum((r.reached for r in self.routes), ZERO)

    @property
    def count(self):
        return sum(r.count for r in self.routes)

    @property
    def per(self):
        return q(self.cost * 100 / self.reached) if self.reached > 0 else None

    @property
    def best(self):
        """The cheapest way, when there's more than one to compare."""
        return self.routes[0] if len(self.routes) > 1 else None

    @property
    def could(self):
        """What everything by the cheapest way would have saved."""
        return max(_taka(self.cost - self.best.if_all), ZERO) if self.best else ZERO

    @property
    def saver(self):
        """The way that saved the most against the merchants' cut."""
        top = max(self.routes, key=lambda r: r.saved, default=None)
        return top if top is not None and top.saved >= 1 else None

    @property
    def legend(self):
        """The ways that cost something, in the order the bars are stacked."""
        return [r for r in sorted(self.routes, key=lambda r: KEYS.index(r.key)) if r.cost]

    @property
    def months(self):
        tall = max((sum((r.months[i] for r in self.routes), ZERO) for i in range(12)), default=ZERO)
        out = []
        for i in range(12):
            parts = [(r, r.months[i], round(r.months[i] * 100 / tall, 2) if tall else 0) for r in sorted(self.routes, key=lambda r: KEYS.index(r.key))]
            out.append(Month(i + 1, [p for p in parts if p[1] > 0], sum((r.months[i] for r in self.routes), ZERO)))
        return out


def name_of(key):
    return {"merchant": _("Through a merchant"), "wallet": _("Through mobile banking"), "card": _("Card to card"), "cash": _("Cash or bank transfer from a card")}[key]


def year(user, y, today):
    from apps.wallets.models import Transfer, WalletKind

    start, end = date(y, 1, 1), min(date(y, 12, 31), today)
    routes = {k: Route(name_of(k), key=k) for k in KEYS}
    span = {"date__gte": start, "date__lte": end}
    entries = CardEntry.objects.filter(card__user=user, **span)
    for e in entries.filter(kind=EntryKind.MERCHANT).select_related("merchant"):
        routes["merchant"].add(e.date.month, str(e.merchant or _("A merchant")), e.amount, e.fee)
    for e in entries.filter(kind=EntryKind.CASH).select_related("card__bank", "wallet"):
        key = "wallet" if e.wallet and e.wallet.kind == WalletKind.MOBILE else "cash"
        routes[key].add(e.date.month, f"{e.card.bank or e.card.name} → {e.wallet or _('Cash')}", e.amount + e.fee, e.fee)
    for e in entries.filter(kind=EntryKind.PAY, route=PayRoute.CARD, from_card__isnull=False).select_related("from_card"):
        routes["card"].add(e.date.month, e.from_card.name, e.amount + e.fee, e.fee)
    # the wallet's own charge on the way out: only for the part that a card had sent there. It comes out of what was sent.
    money = card_money(user, today)
    if money.sent or money.carried:
        for e in entries.filter(kind=EntryKind.PAY, pk__in=list(money.sent), fee__gt=0, wallet__kind=WalletKind.MOBILE).select_related("wallet"):
            routes["wallet"].add(e.date.month, _("%(w)s → card bills") % {"w": e.wallet}, ZERO, q(e.fee * money.sent[e.pk] / e.amount), 0)
        for t in Transfer.objects.filter(user=user, pk__in=list(money.carried), fee__gt=0, from_wallet__kind=WalletKind.MOBILE, **span).select_related("from_wallet"):
            routes["wallet"].add(t.date.month, _("%(w)s → your bank") % {"w": t.from_wallet}, ZERO, q(t.fee * money.carried[t.pk] / t.amount), 0)
    used = [r for r in routes.values() if r.count]
    out = Year(y, sorted(used, key=lambda r: (r.per if r.per is not None else Decimal(10 ** 6), KEYS.index(r.key))))
    out.base = routes["merchant"].per
    if out.base is None:
        out.base, out.base_guess = _usual_cut(user), True
    for r in out.routes:
        if r.per is not None and r.reached > 0:
            r.if_all = _taka(r.cost / r.reached * out.reached)
        if out.base is not None and r.key != "merchant":
            r.saved = _taka(r.reached * out.base / 100 - r.cost)
    return out


def _usual_cut(user):
    """The cheapest merchant's cut, for every ৳100 that reaches you. None without a merchant."""
    from .plan import _best_merchant

    best = _best_merchant(user)
    return q(best.rate * 100 / (100 - best.rate)) if best is not None and best.rate < 100 else None
