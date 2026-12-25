"""Where the card money is now, in one look (the top of the cards dashboard).

Money goes round: a card pays a merchant, the merchant gives it back (cash, a wallet, or a card bill), and the bill is paid from
a wallet, the salary or another card. This says where it stands today: what's on each card and the room left on it, which
merchants still hold some and by when it's needed, what's in the wallets — and whether that would clear every card.
Everything is worked out from the records each time; nothing here is stored.
"""
from dataclasses import dataclass, field
from decimal import Decimal

ZERO = Decimal(0)


@dataclass
class Where:
    owed: Decimal                                    # on all the cards, EMIs still to come included
    free: Decimal = None                             # room left on the cards in use; None: no limit is written down
    cards: list = field(default_factory=list)        # [CardState], the one to pay first on top
    merchants: list = field(default_factory=list)    # [MerchantRow] that still hold something, the soonest needed first
    with_merchants: Decimal = ZERO
    wallets: list = field(default_factory=list)      # wallets with money in them, each with .balance
    in_wallets: Decimal = ZERO

    @property
    def left(self):
        """After every card is cleared with the merchants' money and the wallets: what's over (+) or missing (−)."""
        return self.with_merchants + self.in_wallets - self.owed

    @property
    def short(self):
        return max(-self.left, ZERO)

    @property
    def parts(self):
        """What would clear the cards, as shares of what's owed: [(key, %)] adding up to 100."""
        if self.owed <= 0:
            return []
        m = min(self.with_merchants, self.owed)
        w = min(self.in_wallets, self.owed - m)
        a, b = round(m * 100 / self.owed, 1), round(w * 100 / self.owed, 1)
        return [(k, f"{p}") for k, p in (("merchants", a), ("wallets", b), ("short", 100 - a - b)) if p > 0]

    @property
    def late(self):
        return any(r.days is not None and r.days < 0 for r in self.merchants)


def where(user, states, merchants, plan=None):
    """`states`: services.states(); `merchants`: services.merchant_rows(). `plan`: which wallets have card money waiting
    for a bill (Plan.waiting → each wallet's .card_money). None when no card owes and nobody holds anything."""
    from apps.wallets.services import holding

    active = [s for s in states if s.card.is_active]
    holds = sorted((r for r in merchants if r.owed > 0), key=lambda r: (r.needed_by is None, r.needed_by or r.last, -r.owed))
    owed = sum((max(s.owed, ZERO) for s in states), ZERO)
    if owed <= 0 and not holds:
        return None
    limited = [s for s in active if s.card.limit is not None]
    have = sorted((w for w in holding(user) if w.balance > 0), key=lambda w: -w.balance)
    waiting = {w.pk: a for w, a in plan.waiting} if plan is not None else {}
    for w in have:
        w.card_money = waiting.get(w.pk)
    # one that's stopped still counts while something is owed on it
    cards = sorted((s for s in states if s.card.is_active or s.owed > 0),
                   key=lambda s: (s.to_pay is None, s.to_pay.due if s.to_pay else s.next_due, s.card.name.lower()))
    return Where(owed=owed, free=sum((max(s.available, ZERO) for s in limited), ZERO) if limited else None, cards=cards,
                 merchants=holds, with_merchants=sum((r.owed for r in holds), ZERO),
                 wallets=have, in_wallets=sum((w.balance for w in have), ZERO))
