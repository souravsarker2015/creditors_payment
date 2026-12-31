"""Credit cards inside "When will you be clear?" (pay_back.py): each card you owe on, as one more to pay from the same monthly amount.

What there is to pay comes from the pay plan's own reading (cards/plan.prepare), so the two pages can't disagree: the bill waiting now, the
next one as it stands, and the EMI installments to come, each on its pay-by date. Taken off first: what's yours already for the bills — money
merchants still hold, and card money waiting in your wallets.

  * a bill can wait until its pay-by date; an EMI installment is never paid before its own bill;
  * what's left of a bill after its month costs `cost` a month: the cheapest merchant's cut when it can be moved on to another card, else
    the card's interest (its own, or the most a bank may take: ServerSettings.card_rate_cap);
  * the minimum payment of each card comes before anything else, so there's never a late fee.
New purchases aren't guessed at. Which card and merchant pays which bill is the pay plan's work: /cards/plan/.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

ZERO = Decimal(0)


@dataclass
class Cards:
    """What the plan needs to know of all the cards together."""
    rows: list = field(default_factory=list)       # [pay_back.Owed]
    paid: Decimal = ZERO           # own money that went to them this month
    held: Decimal = ZERO           # taken off: with merchants, or waiting in wallets
    cut: Decimal = None            # % a month to move a bill on through a merchant; None: no way to


def has(user):
    from apps.cards.models import Card

    return Card.objects.filter(user=user).exists()


def read(user, today=None):
    """Cards, once per page."""
    from apps.core.once import once

    today = today or timezone.localdate()
    return once(("pay_back_cards", user.pk, today), lambda: _read(user, today))


def _read(user, today):
    from apps.accounts.models import ServerSettings
    from apps.cards import plan as pl

    if not has(user):
        return Cards()
    setup = pl.prepare(user, today)
    out = Cards(paid=setup.paid_now, held=sum((o for _m, o, _c in setup.merchants), ZERO) + sum((p.left for p in setup.held), ZERO))
    if setup.way is not None and len(setup.rooms) > 1:
        out.cut = setup.way.rate
    parts = {}
    for b in sorted(setup.bills, key=lambda b: b.due):
        amount = b.amount - b.annual                       # a yearly fee still to come isn't owed yet
        if amount > 0:
            parts.setdefault(b.card.pk, []).append(b)
    most = None
    left = out.held
    for pk, bills in sorted(parts.items(), key=lambda x: (x[1][0].due, x[1][0].card.name.lower())):
        card, comes, nxt = bills[0].card, [], False
        for b in bills:
            amount = b.amount - b.annual
            mine = min(left, amount)                       # money that's yours already pays the first ones
            left -= mine
            early = b.current or not nxt                   # past the next bill it's only EMI installments
            nxt = nxt or not b.current
            if amount > mine:
                comes.append((b.due, amount - mine, early))
        if not comes:
            continue
        rate = card.interest_rate
        if rate is None:
            most = ServerSettings.current().card_rate_cap if most is None else most
            rate = most
        rate = Decimal(rate) / 12
        rate = rate if out.cut is None else min(Decimal(out.cut), rate)
        out.rows.append(_owed(card, comes, rate))
    out.held -= left                                       # more than the cards owe: only what was used
    return out


def _owed(card, comes, rate):
    from .pay_back import Owed

    return Owed("card", card, sum((a for _d, a, _e in comes), ZERO), comes[0][0], rate=rate / 100, url=reverse("card_detail", args=[card.pk]),
                comes=tuple(comes), least=(card.min_due_rate / 100, card.min_due_floor))
