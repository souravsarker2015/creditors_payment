"""Moving what you owe on a card to another bank (a "balance transfer"): is it cheaper than what you could do anyway? (cards/balance_move.html)

Nothing is saved until "I moved it". Every way is counted for the same amount, paid back in equal parts over the same months:

  * move: the new bank's one-time fee, and its interest (flat, or on what's left).
  * emi: an EMI with the bank it's owed to now, by the terms kept for it, else the usual ones an admin set (emi_compare.Terms).
  * stay: left on the card, at its own yearly rate (pay_less.rate_of).
  * merchant: on through the merchant with the smallest cut each month, on what's left that month.

record() writes it down as the bank does it: the new card pays the old one (EntryKind.PAY with from_card), and the amount becomes an EMI on
the new card. Both or neither, and never over the new card's limit (guard.within).
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from . import emi_compare as ec
from . import guard
from . import pay_less as less
from . import services as sv
from .models import Card, EntryKind, Merchant

ZERO = Decimal(0)
MONTHS = ec.MONTHS
USUAL_MONTHS = 6
CLOSE = 50                      # taka: a difference smaller than this is "about the same"
LIMITS = {"amount": Decimal(10) ** 9, "fee": Decimal(20), "least": Decimal(10) ** 6, "rate": Decimal(60)}


@dataclass
class Way:
    key: str                    # move · emi · stay · merchant
    cost: Decimal               # in all, over the months
    each: Decimal               # a month, in the middle of it (merchant: your own part, without the cut)
    best: bool = False
    fee: Decimal = ZERO
    interest: Decimal = ZERO
    who: object = None          # the merchant
    rate: Decimal = ZERO
    known: bool = True          # False: a usual or a highest rate, not this bank's own


@dataclass
class Move:
    """What was asked, and the ways side by side."""
    card: Card = None           # where it's owed now
    to: Card = None             # the card it would go to, when that's in the app
    amount: Decimal = None
    fee: Decimal = None         # % of the amount
    least: Decimal = None       # …but at least this much
    rate: Decimal = None
    flat: bool = False
    months: int = USUAL_MONTHS
    wrong: list = field(default_factory=list)
    ways: list = field(default_factory=list)
    free: Decimal = None        # room on the new card
    owed: Decimal = None        # all that could be moved off the old one (its EMIs stay there)
    most_fee: Decimal = None    # up to this %, moving is still the cheapest

    @property
    def offered(self):
        """The bank's offer was typed in."""
        return self.fee is not None or self.rate is not None or self.least is not None

    @property
    def taka_fee(self):
        return ec.fee_of(self.amount, self.fee, self.least)

    @property
    def ready(self):
        return self.card is not None and self.amount is not None and self.offered and not self.wrong

    def way(self, key):
        return next((w for w in self.ways if w.key == key), None)

    @property
    def move(self):
        return self.way("move")

    @property
    def next_best(self):
        """The cheapest of what you could do without moving it."""
        return min((w for w in self.ways if w.key != "move"), key=lambda w: w.cost, default=None)

    @property
    def saves(self):
        """Against the next best (below 0: that one is cheaper)."""
        return self.next_best.cost - self.move.cost if self.move and self.next_best else ZERO

    @property
    def extra(self):
        return -self.saves

    @property
    def verdict(self):
        return "yes" if self.saves >= CLOSE else "no" if self.saves <= -CLOSE else "same"

    @property
    def beats_stay(self):
        """What moving saves against leaving it where it is."""
        return self.way("stay").cost - self.move.cost

    @property
    def needs(self):
        """The room it takes on the new card."""
        return self.amount + self.taka_fee

    @property
    def fits(self):
        return self.to is None or self.free is None or self.needs <= self.free

    @property
    def can_record(self):
        return self.ready and self.to is not None and self.fits and not self.too_much

    @property
    def too_much(self):
        """More than is owed there: it can be worked out, not written down (a second tap after the first, too)."""
        return self.owed is not None and self.amount > self.owed


def read(g, user, cards):
    """The question from ?card=&to=&amount=&fee=&least=&rate=&flat=&months=. Anything that can't be right goes in `wrong`."""
    m = Move(flat=g.get("flat") == "1")
    by = {str(c.pk): c for c in cards}
    m.card, m.to = by.get(g.get("card", "")), by.get(g.get("to", ""))
    if m.to is not None and (m.to == m.card or not m.to.usable):
        m.to = None
    for name, most in LIMITS.items():
        raw = (g.get(name) or "").replace(",", "").replace("%", "").strip()
        if not raw:
            continue
        try:
            v = Decimal(raw)
        except InvalidOperation:
            v = None
        if v is None or not v.is_finite() or v < 0 or v > most or (name == "amount" and v <= 0):
            m.wrong.append(name)
        else:
            setattr(m, name, v)
    n = g.get("months", "")
    if n.isdecimal() and int(n) in MONTHS:
        m.months = int(n)
    return m


def owing(st):
    """What could be moved off a card: the bill still to pay, else everything that isn't an EMI already."""
    if st.to_pay:
        return st.to_pay.left
    return max(st.billable, ZERO)


def _interest(amount, months, rate, flat):
    if flat:
        return sv.flat_interest(amount, months, rate)
    return max(sv.emi_amount(amount, months, rate) * months - amount, ZERO)


def best_merchant(user):
    """(their cut %, the merchant) for the smallest cut, or None."""
    cuts = [(sv.merchant_rate(m), m.pk, m) for m in Merchant.objects.filter(user=user, is_active=True)]
    if not cuts:
        return None
    rate, _pk, m = min(cuts)
    return rate, m


def work_out(m, state=None, old=None):
    """Fill in the ways, the cheapest first. `state`, `old`: the new and the old card's services.CardState."""
    from apps.accounts.models import ServerSettings

    if not m.ready:
        return m
    a, n, about = m.amount, m.months, less.about
    interest = _interest(a, n, m.rate or ZERO, m.flat)
    m.ways.append(Way("move", about(interest + m.taka_fee), about((a + interest) / n), fee=about(m.taka_fee), interest=about(interest), rate=m.rate or ZERO))
    s, kept = ServerSettings.current(), ec.terms_of(m.card)
    t = kept or ec.Terms(s.emi_usual_rate, False, s.emi_usual_fee)
    fee, interest = t.on(a), _interest(a, n, t.rate, t.flat)
    m.ways.append(Way("emi", about(interest + fee), about((a + interest) / n), fee=about(fee), interest=about(interest), rate=t.rate, known=kept is not None))
    rate, known = less.rate_of(m.card)
    interest = _interest(a, n, rate, False)
    m.ways.append(Way("stay", about(interest), about((a + interest) / n), interest=about(interest), rate=rate, known=known))
    got = best_merchant(m.card.user_id)
    if got:
        cut, who = got                                     # all of it goes on this month, a part less each month after: (n + 1) / 2 times in all
        m.ways.append(Way("merchant", about(a * cut / 100 * (n + 1) / 2), about(a / n), who=who, rate=cut))
    m.ways.sort(key=lambda w: w.cost)
    m.ways[0].best = True
    spare = m.next_best.cost - m.move.interest             # what the next best leaves for a fee
    m.most_fee = (spare * 100 / a).quantize(Decimal("0.1"), rounding="ROUND_FLOOR") if spare > 0 else None
    if m.to is not None and state is not None:
        m.free = state.available
    if old is not None:
        m.owed = max(old.billable, ZERO)
    return m


class CantRecord(Exception):
    """str() is what to tell the person."""


def record(m, user, today: date):
    """Write the move down: the new card pays the old one, and the amount becomes an EMI there. Returns the EMI."""
    from .forms import EmiForm, EntryForm

    def first(form):
        return next((str(e[0]) for e in form.errors.values()), "")

    say = _("Moved to %(card)s") % {"card": m.to.name}
    pay = EntryForm({"card": m.card.pk, "amount": m.amount, "source": "card", "from_card": m.to.pk, "fee": m.taka_fee, "date": today, "note": say},
                    user=user, kind=EntryKind.PAY)
    if not pay.is_valid():
        raise CantRecord(first(pay))
    emi = EmiForm({"card": m.to.pk, "title": (_("Moved from %(card)s") % {"card": m.card.name})[:80], "new_buy": "True", "amount": m.amount, "months": m.months,
                   "rate": m.rate or 0, "flat": "on" if m.flat else "", "fee": 0, "start": today}, user=user)
    if not emi.is_valid():
        raise CantRecord(first(emi))
    try:
        with guard.within([m.card, m.to], today):
            pay.save()
            plan = emi.save()
    except guard.OverLimit as exc:
        raise CantRecord(_("With the fee and the interest it would take %(card)s %(a)s over its limit. Move a smaller amount.") % {"card": exc.card, "a": exc.amount}) from exc
    return plan


def says(m):
    """The headline."""
    a, other = money(abs(m.saves)), m.next_best
    if m.verdict == "yes":
        return _("Yes: it saves you about %(a)s") % {"a": a}
    if m.verdict == "no" and other.key == "merchant":
        return _("No: going through %(m)s costs %(a)s less") % {"a": a, "m": other.who.name}
    if m.verdict == "no" and other.key == "emi":
        return _("No: EMI with your own bank costs %(a)s less") % {"a": a}
    if m.verdict == "no":
        return _("No: leaving it where it is costs %(a)s less") % {"a": a}
    return _("It comes to about the same")
