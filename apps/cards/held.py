"""Card money waiting in a mobile wallet: sent from a card into bKash, Nagad… and not used for a card bill yet.

It isn't your own money — the card it came from still has to be paid — so the pay plan uses it first (plan.Setup.held):
without this it would ask you to send the same money again. And a bill paid with it isn't "own money put in" either.

Only what a card sent to a mobile wallet: that's the first half of the plan's own step (plan.wallet_done). Cash taken out
of a card, and what a merchant hands back, may well be for living on — it counts as yours, as it always has.

Worked out from the records each time. Money goes in as a lot (its day, how much is left of it); a transfer between your
wallets takes lots along (bKash → bank → the bill); a card bill paid from the wallet uses the oldest first. A lot counts for KEEP days: money that
has been there longer was for something else. And never more than the wallet has now: what's spent is spent.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from .models import CardEntry, EntryKind, PayRoute

ZERO = Decimal(0)
ONE = Decimal(1)
LEAST = Decimal(100)     # less than this left over isn't worth a step in the plan
KEEP = 35                # days card money in a wallet counts as money for the bills
OWN_ROUTES = (PayRoute.DIRECT, PayRoute.MFS_BILL, PayRoute.MFS_BANK, PayRoute.MFS_DEBIT)


@dataclass
class Lot:
    day: object
    made: datetime           # when it was written down
    left: Decimal


@dataclass
class CardMoney:
    waiting: dict = field(default_factory=dict)     # wallet pk → card money still in it
    covered: dict = field(default_factory=dict)     # a bill payment's pk → how much of it was card money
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


def card_money(user, today, data=None, held=None):
    """CardMoney for `user`. `held`: the wallets' balances now, if you have them already."""
    from apps.wallets.models import Transfer, Wallet, WalletKind

    IN, MOVE, OUT = 0, 1, 2                       # within a day: money in, then moved, then the bills
    base = CardEntry.objects.filter(card__user=user, date__lte=today)
    rows = []
    for d, pk, w, a, at in base.filter(kind=EntryKind.CASH, wallet__kind=WalletKind.MOBILE).values_list("date", "pk", "wallet", "amount", "created_at"):
        rows.append((d, IN, pk, w, a, at))
    pays = list(base.filter(kind=EntryKind.PAY, route__in=OWN_ROUTES).order_by("date", "pk").values_list("date", "pk", "wallet", "amount", "fee"))
    out = CardMoney(pays=[(pk, d, a) for d, pk, _w, a, _f in pays])
    if not rows:
        return out
    rows += [(d, OUT, pk, w, a, f) for d, pk, w, a, f in pays if w]
    rows += [(d, MOVE, pk, w, a, to) for d, pk, w, a, to in
             Transfer.objects.filter(user=user, date__lte=today).values_list("date", "pk", "from_wallet", "amount", "to_wallet")]
    rows.sort(key=lambda r: r[:3])
    if data is None:
        from apps.accounts.models import UserProfile

        data = UserProfile.objects.filter(user=user).values_list("card_plan", flat=True).first()
    wallets = {w.pk: w for w in Wallet.objects.filter(user=user)}
    aside = set_aside(data)
    until = {pk: aside[w.name] for pk, w in wallets.items() if w.name in aside}
    lots = {}

    def good(w, lot, day, now=False):
        when = until.get(w)                       # (a bill paid before you said so was paid with it all the same)
        if when is not None and (now or day > timezone.localdate(when)) and (lot.made <= when or lot.day < timezone.localdate(when)):
            return False
        return lot.left > 0 and (day - lot.day).days <= KEEP

    def take(w, amount, day):
        """[(lot, how much of it)] — the oldest first, up to `amount`."""
        got = []
        for lot in lots.get(w, ()):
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
            lots.setdefault(w, []).append(Lot(d, extra, a))
        elif what == MOVE:
            for lot, x in take(w, a, d):
                lots.setdefault(extra, []).append(Lot(lot.day, lot.made, x))
        else:
            got = sum((x for _lot, x in take(w, a + extra, d)), ZERO)
            if got > 0:
                out.covered[pk] = min(got, a)
    waiting = {}
    for w, mine in lots.items():
        if w in wallets and wallets[w].is_active:
            left = sum((lot.left for lot in mine if good(w, lot, today, now=True)), ZERO)
            if left >= LEAST:
                waiting[w] = left
    if waiting and held is None:
        from apps.wallets.services import balances

        held = balances(user)
    for w, left in waiting.items():
        left = min(left, held.get(w, ZERO))
        if left >= LEAST:
            out.waiting[w] = left
    return out


@dataclass
class Purse:
    """Card money waiting in one wallet, and how it can pay each card's bill."""
    wallet: object
    left: Decimal
    ways: dict               # card pk → [(PayRoute, charges.Charge (None: free), {month: gone that way already})]; []: it can't pay it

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


def purses(user, waiting, cards, book=None):
    """[Purse] — the wallet with the most first."""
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
        out.append(Purse(w, waiting[w.pk], ways))
    return sorted(out, key=lambda p: (-p.left, p.wallet.name.lower()))
