"""Card money waiting for a bill: sent from a card into bKash, Nagad… and not used yet, or money you said you keep for a
card bill when you wrote it down — cash drawn from a card, card money in your bank account, what a merchant handed back
(CardEntry.for_bills, MerchantReturn.for_bills: for one card's bill, or whichever comes first).

It isn't your own money — the card it came from still has to be paid — so the pay plan uses it first (plan.Setup.held):
without this it would ask you to send the same money again. And a bill paid with it isn't "own money put in" either.

Only what a card sent to a mobile wallet (that's the first half of the plan's own step, plan.wallet_done) and what you kept
for a bill. Other cash taken out of a card, and the rest of what merchants hand back, may well be for living on — it counts as
yours. So does what you sent to a wallet and said is yours to use (for_bills=False).

Worked out from the records each time. Money goes in as a lot (its day, how much is left of it); a transfer between your
wallets takes lots along (bKash → bank → the bill); a card bill paid from the wallet uses the oldest first. A lot counts for KEEP days: money that
has been there longer was for something else (KEPT days when you kept it for a bill). And never more than the wallet has now: what's spent is spent.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from .models import CardEntry, EntryKind, MerchantReturn, PayRoute

ZERO = Decimal(0)
ONE = Decimal(1)
LEAST = Decimal(100)     # less than this left over isn't worth a step in the plan
KEEP = 35                # days card money in a wallet counts as money for the bills
KEPT = 62                # …and money you kept for a bill: its bill can be that far away
OWN_ROUTES = (PayRoute.DIRECT, PayRoute.MFS_BILL, PayRoute.MFS_BANK, PayRoute.MFS_DEBIT)


@dataclass
class Lot:
    day: object
    made: datetime           # when it was written down
    left: Decimal
    card: int = None         # kept for this card's bill only
    kept: bool = False       # you said it's for a bill (else: sent from a card to a mobile wallet)
    sent: bool = True        # it came straight from a card (else: a merchant handed it back)


@dataclass
class CardMoney:
    waiting: dict = field(default_factory=dict)     # wallet pk → card money still in it
    marks: dict = field(default_factory=dict)       # wallet pk → {card pk: how much of it is kept for that card's bill}
    kept: dict = field(default_factory=dict)        # wallet pk → how much of it you kept for a bill yourself
    covered: dict = field(default_factory=dict)     # a bill payment's pk → how much of it was card money,
    sent: dict = field(default_factory=dict)        # …of that, how much a card had sent to the wallet (the rest a merchant gave you)
    carried: dict = field(default_factory=dict)     # a transfer's pk → how much of it was money a card had sent
    pays: list = field(default_factory=list)        # [(pk, day, amount)] every bill paid from a wallet, up to today

    def own(self, start, end):
        """Your own money paid to the cards from `start` to `end`."""
        return sum((a - self.covered.get(pk, ZERO) for pk, d, a in self.pays if start <= d <= end), ZERO)

    def own_by_month(self, start, end):
        out = {}
        for pk, d, a in self.pays:
            if start <= d <= end:
                out[d.month] = out.get(d.month, ZERO) + a - self.covered.get(pk, ZERO)
        return out


def set_aside(data):
    """Wallets whose card money you said is for something else (card_plan["aside"]): {wallet name: up to when}."""
    out = {}
    for name, when in ((data or {}).get("aside") or {}).items():
        try:
            at = datetime.fromisoformat(when)
        except (TypeError, ValueError):
            continue
        out[name] = timezone.make_aware(at) if timezone.is_naive(at) else at
    return out


def saved_plan(user):
    """What the pay plan keeps for this person (UserProfile.card_plan), {} when nothing yet. Read once per page."""
    from apps.accounts.models import UserProfile
    from apps.core.once import once

    return dict(once(("card_plan", user.pk), lambda: UserProfile.objects.filter(user=user).values_list("card_plan", flat=True).first() or {}))


def card_money(user, today, data=None):
    """CardMoney for `user`, worked out once per page (read it, don't change it). `data`: their saved_plan, if you have it."""
    from apps.core.once import once

    aside = repr(sorted(((data if data is not None else saved_plan(user)).get("aside") or {}).items()))
    return once(("card_money", user.pk, today, aside), lambda: _card_money(user, today, data))


def _card_money(user, today, data):
    from apps.wallets.models import Transfer, Wallet, WalletKind

    IN, MOVE, OUT = 0, 1, 2                       # within a day: money in, then moved, then the bills
    base = CardEntry.objects.filter(card__user=user, date__lte=today)
    rows = []
    out_of_card = base.filter(kind=EntryKind.CASH, wallet__isnull=False).filter(Q(for_bills=True) | Q(for_bills__isnull=True, wallet__kind=WalletKind.MOBILE))
    for d, pk, w, a, at, kept, card in out_of_card.values_list("date", "pk", "wallet", "amount", "created_at", "for_bills", "for_card"):
        rows.append((d, IN, pk, w, a, (at, card, bool(kept), True)))
    for d, pk, w, a, at, card in MerchantReturn.objects.filter(merchant__user=user, for_bills=True, wallet__isnull=False, date__lte=today) \
            .values_list("date", "pk", "wallet", "amount", "created_at", "for_card"):
        rows.append((d, IN, pk, w, a, (at, card, True, False)))
    pays = list(base.filter(kind=EntryKind.PAY, route__in=OWN_ROUTES).order_by("date", "pk").values_list("date", "pk", "wallet", "amount", "fee", "card"))
    out = CardMoney(pays=[(pk, d, a) for d, pk, _w, a, _f, _c in pays])
    if not rows:
        return out
    rows += [(d, OUT, pk, w, a, (f, card)) for d, pk, w, a, f, card in pays if w]
    rows += [(d, MOVE, pk, w, a, to) for d, pk, w, a, to in
             Transfer.objects.filter(user=user, date__lte=today).values_list("date", "pk", "from_wallet", "amount", "to_wallet")]
    rows.sort(key=lambda r: r[:3])
    if data is None:
        data = saved_plan(user)
    wallets = {w.pk: w for w in Wallet.objects.filter(user=user)}
    aside = set_aside(data)
    until = {pk: aside[w.name] for pk, w in wallets.items() if w.name in aside}
    lots = {}

    def good(w, lot, day, now=False):
        when = until.get(w)                       # (a bill paid before you said so was paid with it all the same)
        if when is not None and (now or day > timezone.localdate(when)) and (lot.made <= when or lot.day < timezone.localdate(when)):
            return False
        return lot.left > 0 and (day - lot.day).days <= (KEPT if lot.kept else KEEP)

    def take(w, amount, day, card=None):
        """[(lot, how much of it)] — the oldest first, up to `amount`. For a `card`'s bill: what's kept for it first, and
        nothing that's kept for another's."""
        got, mine = [], lots.get(w, ())
        if card is not None:
            mine = sorted((lot for lot in mine if lot.card in (card, None)), key=lambda lot: lot.card is None)
        for lot in mine:
            if amount <= 0:
                break
            if good(w, lot, day):
                x = min(lot.left, amount)
                lot.left -= x
                amount -= x
                got.append((lot, x))
        return got

    for d, what, pk, w, a, extra in rows:
        if what == IN:
            lots.setdefault(w, []).append(Lot(d, extra[0], a, *extra[1:]))
        elif what == MOVE:
            for lot, x in take(w, a, d):
                lots.setdefault(extra, []).append(Lot(lot.day, lot.made, x, lot.card, lot.kept, lot.sent))
                if lot.sent:
                    out.carried[pk] = out.carried.get(pk, ZERO) + x
        else:
            took = take(w, a + extra[0], d, extra[1])
            got = sum((x for _lot, x in took), ZERO)
            if got > 0:
                out.covered[pk] = min(got, a)
                out.sent[pk] = min(sum((x for lot, x in took if lot.sent), ZERO), a)
    waiting = {}
    for w, mine in lots.items():
        if w in wallets and wallets[w].is_active:
            mine = [lot for lot in mine if good(w, lot, today, now=True)]
            if sum((lot.left for lot in mine), ZERO) >= LEAST:
                waiting[w] = mine
    held = {}
    if waiting:
        from apps.wallets.services import balances

        held = balances(user)
    for w, mine in waiting.items():
        room, marks, kept, left = held.get(w, ZERO), {}, ZERO, ZERO
        for lot in sorted(mine, key=lambda lot: (lot.card is None, not lot.kept)):      # some of it spent: what's kept for a bill is the last to go
            x = min(lot.left, max(room, ZERO))
            room -= x
            left += x
            kept += x if lot.kept else ZERO
            if lot.card is not None and x > 0:
                marks[lot.card] = marks.get(lot.card, ZERO) + x
        if left >= LEAST:
            out.waiting[w], out.marks[w], out.kept[w] = left, marks, kept
    return out


@dataclass
class Purse:
    """Card money waiting in one wallet, and how it can pay each card's bill."""
    wallet: object
    left: Decimal
    ways: dict               # card pk → [(PayRoute, charges.Charge (None: free), {month: gone that way already})]; []: it can't pay it
    marks: dict = field(default_factory=dict)       # card pk → how much of `left` is kept for its bill only
    kept: bool = False       # you kept it for a bill (or some of it), not just sent it to a wallet

    def hand(self):
        """What's there to start with: {card pk: kept for its bill, None: for any}. The plan takes from a copy (spend)."""
        return {**self.marks, None: self.left - sum(self.marks.values(), ZERO)}

    @staticmethod
    def there(hand, card_pk):
        """How much of it can go to this card's bill."""
        return hand.get(card_pk, ZERO) + hand[None]

    @staticmethod
    def spend(hand, card_pk, amount):
        mine = min(hand.get(card_pk, ZERO), amount)
        if mine:
            hand[card_pk] -= mine
        hand[None] -= amount - mine

    def pay(self, card_pk, left, amount, on):
        """(what reaches the bill, the wallet's charge, the way, is the charge known) with `left` in the wallet, for a
        bill of `amount` — the way that brings the most, or None."""
        best = None
        for route, charge, gone in self.ways.get(card_pk, ()):
            known = charge is None or charge.known
            net, fee = min(left, amount), ZERO
            if charge is not None and known:
                for _try in range(40):
                    fee = charge.fee(net, gone.get(on.strftime("%Y-%m"), ZERO), on)
                    over = net + fee - left
                    if over <= 0 or net < ONE:
                        break
                    net = Decimal(int(net - (over / Decimal("1.2") if over > 2 else over)))
                else:
                    continue
            if net < ONE or net + fee > left:
                continue
            key = (known, net, -fee)
            if best is None or key > best[0]:
                best = (key, (net, fee, route, known))
        return best[1] if best else None


def purses(user, money, cards, book=None):
    """[Purse] — the wallet with the most first. `money`: CardMoney."""
    waiting = money.waiting
    if not waiting:
        return []
    from apps.wallets.models import Wallet, WalletKind

    from .charges import ROUTE_OF, WAY_OF, Book

    out = []
    for w in Wallet.objects.filter(pk__in=waiting):
        ways = {}
        for c in cards:
            if w.kind != WalletKind.MOBILE:
                ways[c.pk] = [(PayRoute.DIRECT, None, {})]
                continue
            book = book or Book(user)
            mine = [(way, book.charge(w, way, c)) for way in WAY_OF.values()]
            ways[c.pk] = [(ROUTE_OF[way], x, book.moved(w, way, x, c.bank_id)) for way, x in mine if x.allowed and (way != "debit" or x.source == "rule")]
        out.append(Purse(w, waiting[w.pk], ways, money.marks.get(w.pk, {}), bool(money.kept.get(w.pk))))
    return sorted(out, key=lambda p: (-p.left, p.wallet.name.lower()))


# ── "Keep it for a bill": what the forms offer ──

@dataclass
class Keep:
    """One bill the money can be kept for: a card's bill waiting now, or what's on its next one so far."""
    card: object
    amount: Decimal
    due: object
    waiting: bool


def keep_rows(states, also=None):
    """[Keep] — the cards with something to pay, the soonest first. `also`: a card kept for already (its bill may be paid now)."""
    out = []
    for st in states:
        b = st.to_pay
        if b and b.left >= ONE:
            out.append(Keep(st.card, b.left, b.due, True))
        elif st.next_new >= ONE or st.card.pk == also:
            out.append(Keep(st.card, max(st.next_new, ZERO), st.next_due, False))
    return sorted(out, key=lambda k: (k.due, k.card.name.lower()))


def count_again(user, back):
    """`back`: a MerchantReturn, or money out of a card (CardEntry). Money kept for a bill counts, even in a wallet whose card money you said is for something else: that's taken back
    when it would leave this out (an older record, ticked now)."""
    from apps.accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    if profile is None or not back.for_bills or back.wallet_id is None:
        return
    when = set_aside(profile.card_plan).get(back.wallet.name)
    if when is not None and (back.created_at <= when or back.date < timezone.localdate(when)):
        aside = {k: v for k, v in profile.card_plan["aside"].items() if k != back.wallet.name}
        profile.card_plan = {**profile.card_plan, "aside": aside}
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=profile.card_plan)
