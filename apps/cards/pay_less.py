"""Can't pay it all? What paying only a part of a bill costs, before you do it (cards/pay_less.html).

Nothing is saved. Interest is an estimate: a month of the card's yearly rate on what's left unpaid (only the unpaid part may bear
interest, rules.py 7c). A card without a rate: the most a bank may take (ServerSettings.card_rate_cap), and the page says so.
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from . import emi_compare as ec
from . import services as sv
from .models import Merchant

ZERO = Decimal(0)
ONE = Decimal(1)
SPREAD = 6                  # months: "pay the rest off in…", and the EMI set beside it
MOST_MONTHS = 600           # paying the minimum for longer than this: never


def about(x):
    """An estimate is shown in whole taka."""
    return x.quantize(ONE, rounding=ROUND_HALF_UP)


def rate_of(card):
    """(the yearly %, is it the card's own?)"""
    from apps.accounts.models import ServerSettings

    if card.interest_rate is not None:
        return card.interest_rate, True
    return Decimal(ServerSettings.current().card_rate_cap or 0), False


def minimum_left(bill):
    """What of the minimum is still to be paid."""
    return min(max(bill.min_due - bill.paid, ZERO), bill.left)


def only_minimum(card, left, rate):
    """(months, interest in all) when only the minimum is paid every month, nothing new bought. (None, None): it never ends."""
    months, total = 0, ZERO
    while left > 0:
        if months >= MOST_MONTHS:
            return None, None
        interest = sv.q(left * rate / 1200)
        owed = left + interest
        pay = sv._min_due(card, owed)
        if pay <= interest:                      # the debt doesn't get smaller
            return None, None
        left, total, months = owed - pay, total + interest, months + 1
    return months, about(total)


@dataclass
class Spread:
    """The rest paid off in equal parts."""
    months: int
    each: Decimal
    cost: Decimal


@dataclass
class Less:
    card: object
    bill: sv.Bill
    pay: Decimal                # paid now
    rate: Decimal
    known: bool                 # the card's own rate (not: the most allowed)
    need: Decimal               # of the minimum, still to pay
    late_fee: Decimal = ZERO
    months: int = None          # paying only the minimum from then on
    total: Decimal = None       # …and the interest of it all
    spread: Spread = None       # the rest in equal parts, left on the card
    emi: Spread = None          # …turned into the bank's EMI
    emi_known: bool = False     # by the terms kept with the bank
    merchant: Merchant = None   # who takes the smallest cut
    cut_rate: Decimal = ZERO
    cut: Decimal = ZERO

    @property
    def left(self):
        return self.bill.left - self.pay

    @property
    def under(self):
        """Less than the minimum: a late fee, and the bank may report it."""
        return self.left > 0 and self.pay < self.need

    @property
    def interest(self):
        return about(self.left * self.rate / 1200)

    @property
    def cost(self):
        return self.interest + self.late_fee

    @property
    def years(self):
        return self.months // 12 if self.months else 0

    @property
    def rest_months(self):
        return self.months % 12 if self.months else 0


def _spread(left, rate):
    each = sv.emi_amount(left, SPREAD, rate)
    return Spread(SPREAD, about(each), about(max(each * SPREAD - left, ZERO)))


def look(card, bill, pay):
    """`bill`: services.Bill still to pay. `pay`: what would be paid now (kept between 0 and what's left)."""
    from apps.accounts.models import ServerSettings

    rate, known = rate_of(card)
    x = Less(card, bill, min(max(Decimal(pay), ZERO), bill.left), rate, known, minimum_left(bill))
    if x.left <= 0:
        return x
    if x.under and not bill.overdue:             # past its date the fee is there already, whatever is paid now
        x.late_fee = card.late_fee or ZERO
    x.months, x.total = only_minimum(card, x.left, rate)
    x.spread = _spread(x.left, rate)
    s, kept = ServerSettings.current(), ec.terms_of(card)
    terms = kept or ec.Terms(s.emi_usual_rate, False, s.emi_usual_fee)
    fee = terms.on(x.left)
    interest = sv.flat_interest(x.left, SPREAD, terms.rate) if terms.flat else max(sv.emi_amount(x.left, SPREAD, terms.rate) * SPREAD - x.left, ZERO)
    x.emi, x.emi_known = Spread(SPREAD, about((x.left + interest) / SPREAD), about(interest + fee)), kept is not None
    cuts = [(sv.merchant_rate(m), m.pk, m) for m in Merchant.objects.filter(user=card.user_id, is_active=True)]
    if cuts:
        x.cut_rate, _pk, x.merchant = min(cuts)
        x.cut = about(x.left * x.cut_rate / 100)
    return x


def suggestions(bill):
    """The amounts to tap: [(key, amount)], each once, the smallest first."""
    half = (bill.left / 2).quantize(Decimal(1))
    out, seen = [], set()
    for key, amount in (("min", minimum_left(bill)), ("half", half), ("all", bill.left)):
        if amount > 0 and amount not in seen:
            seen.add(amount)
            out.append((key, amount))
    return sorted(out, key=lambda r: r[1])
