"""What moving money costs: credit card → bKash / Nagad / Rocket…, and from them to a card's bill, a debit card or a bank.

Each bank has its own charge for each wallet, and each wallet its own charge for sending money on. They're saved as
MoveFee rows and nothing is built in: every figure is the person's own. A charge is rarely one plain %: it can have a
fixed part, a least and a most ("1.49% or ৳100, whichever is lower, until ৳50,000 in the month"), a free amount each
month, VAT, or an offer for some days. `Charge.fee` works it out; static/js/charges.js does the same on the page
(tests/test_charges.py runs the two side by side).

Which charge applies (Book.charge), the first there is:
  1. the one saved for this wallet and way, for the card's bank and its type (Visa, Mastercard, Amex…)
  2. the one for the card's bank · 3. the one for its type, whichever the bank · 4. the one for every other card
  5. the older single figures: MfsFees (bill, bank), or what was charged last time, or Card.transfer_fee_rate
Nothing at all: the charge isn't known (`known` is False) — shown as "not set", never as free.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from .models import Card, CardEntry, EntryKind, MfsFees, MfsLink, MoveFee, MoveWay, PayRoute

ZERO = Decimal(0)
# A way of paying a card bill through a wallet → where the money goes from it
WAY_OF = {PayRoute.MFS_BILL: MoveWay.BILL, PayRoute.MFS_DEBIT: MoveWay.DEBIT, PayRoute.MFS_BANK: MoveWay.BANK}
ROUTE_OF = {w: r for r, w in WAY_OF.items()}
BY_BANK = (MoveWay.IN, MoveWay.BILL)          # the ways whose charge can differ by the card's bank


def q(x):
    from .services import q as rounded

    return rounded(x)


def pct(x):
    """1.50 → "1.5%", 0 → "0%"."""
    return format(Decimal(x).normalize(), "f") + "%"


# ── One charge ───────────────────────────────────────────────────────────────

def offer_on(rule, day):
    return (rule.offer_rate is not None and (rule.offer_from is None or rule.offer_from <= day)
            and (rule.offer_until is None or rule.offer_until >= day))


@dataclass
class Charge:
    """The charge for one wallet and way, from wherever it's known."""
    rate: Decimal = ZERO
    source: str = ""              # "rule" · "wallet" (MfsFees) · "last" (used last time) · "card" (the card's own fee) · "" not known
    rule: MoveFee = None
    allowed: bool = True

    @property
    def known(self):
        return bool(self.source)

    @property
    def simple(self):
        """Only a %: it can be changed from a payment itself."""
        r = self.rule
        return r is None or not (r.fixed or r.minimum or r.maximum or r.free_upto or r.vat or r.offer_rate is not None)

    def rate_on(self, day):
        """The % to show in the fee box on that day."""
        return self.rule.offer_rate if self.rule and offer_on(self.rule, day) else self.rate

    def fee(self, amount, before=ZERO, day=None):
        """The charge for `amount`, when `before` has gone the same way already in that month."""
        amount = Decimal(amount or 0)
        if amount <= 0:
            return ZERO
        r = self.rule
        if r is None:
            return q(amount * self.rate / 100)
        if offer_on(r, day or timezone.localdate()):
            fee = amount * r.offer_rate / 100
        else:
            counted = amount - max((r.free_upto or ZERO) - before, ZERO)
            if counted <= 0:
                return ZERO
            fee = counted * r.rate / 100 + r.fixed
            if r.minimum:
                fee = max(fee, r.minimum)
            if r.maximum and (r.cap_upto is None or before + amount <= r.cap_upto):
                fee = min(fee, r.maximum)
        return q(fee * (100 + r.vat) / 100)

    def text(self, day=None):
        """In words: "1.49% + ৳5 · at most ৳100 until ৳50,000 in the month · +15% VAT"."""
        day = day or timezone.localdate()
        if not self.allowed:
            return _("Can't be done")
        if not self.known:
            return _("Not set")
        r = self.rule
        if r is None:
            return pct(self.rate) if self.rate else _("Free")
        if offer_on(r, day):
            what = _("Free") if not r.offer_rate else pct(r.offer_rate)
            if r.offer_until:
                return _("Offer: %(what)s until %(day)s") % {"what": what, "day": date_format(r.offer_until, "j M")}
            return _("Offer: %(what)s") % {"what": what}
        return " · ".join(self.parts())

    def parts(self):
        r = self.rule
        head = " + ".join([pct(r.rate)] * bool(r.rate) + [money(r.fixed)] * bool(r.fixed))
        out = [head or (_("Free") if not r.minimum else _("%(a)s each time") % {"a": money(r.minimum)})]
        if not head:
            return out
        if r.minimum:
            out.append(_("at least %(a)s") % {"a": money(r.minimum)})
        if r.maximum and r.cap_upto:
            out.append(_("at most %(a)s until %(b)s in the month") % {"a": money(r.maximum), "b": money(r.cap_upto)})
        elif r.maximum:
            out.append(_("at most %(a)s") % {"a": money(r.maximum)})
        if r.free_upto:
            out.append(_("first %(a)s a month free") % {"a": money(r.free_upto)})
        if r.vat:
            out.append(_("+%(p)s VAT") % {"p": pct(r.vat)})
        return out

    def offer_note(self, day, soon=1):
        """An offer that's coming, or in its last days (`soon`: ServerSettings.offer_end_days)."""
        r = self.rule
        if r is None or r.offer_rate is None:
            return ""
        if r.offer_from and r.offer_from > day:
            return _("Offer from %(day)s") % {"day": date_format(r.offer_from, "j M")}
        if r.offer_until and 0 <= (r.offer_until - day).days <= max(soon, 1):
            left = (r.offer_until - day).days
            return (_("Offer ends today") if not left else _("Offer ends tomorrow") if left == 1 else
                    _("Offer ends %(day)s") % {"day": date_format(r.offer_until, "j M")})
        return ""

    def js(self, before=None, day=None, url=""):
        """For static/js/charges.js. `before`: {"2026-12": what has gone this way in that month}."""
        day = day or timezone.localdate()
        out = {"rate": float(self.rate), "src": self.source, "ok": self.allowed, "simple": self.simple, "text": self.text(day)}
        if url:
            out["url"] = url
        r = self.rule
        if r is not None:
            for key, value in (("fixed", r.fixed), ("min", r.minimum), ("max", r.maximum), ("cap", r.cap_upto), ("free", r.free_upto),
                               ("vat", r.vat), ("offer", r.offer_rate)):
                if value or (key == "offer" and value is not None):
                    out[key] = float(value)
            if r.offer_rate is not None:
                out["from"] = r.offer_from.isoformat() if r.offer_from else ""
                out["until"] = r.offer_until.isoformat() if r.offer_until else ""
            if r.interest_now:
                out["now"] = True
            if before and (r.free_upto or r.cap_upto):      # the month only matters to these two
                out["before"] = {k: float(v) for k, v in before.items()}
        return out


# ── Every charge of a person ─────────────────────────────────────────────────

class Book:
    """All of one person's charges, read once. `exclude`: an entry being edited, so it isn't counted twice."""

    def __init__(self, user, exclude=None):
        self.user, self.exclude = user, exclude

    @cached_property
    def rules(self):
        return {(r.wallet_id, r.way, r.bank_id, r.network_id): r
                for r in MoveFee.objects.filter(user=self.user).select_related("wallet", "bank", "network")}

    @cached_property
    def _fees(self):
        return {f.wallet_id: f for f in MfsFees.objects.filter(wallet__user=self.user)}

    def fees(self, wallet):
        return self._fees.get(wallet.pk) or MfsFees(wallet=wallet)

    @cached_property
    def _last(self):
        """{(card, wallet, kind, route): the % used last time}, and the same by the card's bank."""
        out = {}
        rows = CardEntry.objects.filter(card__user=self.user, wallet__isnull=False, fee_rate__isnull=False, kind__in=[EntryKind.CASH, EntryKind.PAY]) \
            .order_by("date", "pk").values_list("card_id", "card__bank_id", "wallet_id", "kind", "route", "fee_rate")
        for card, bank, wallet, kind, route, rate in rows:
            route = route if kind == EntryKind.PAY else ""
            out[("card", card, wallet, kind, route)] = rate
            out[("bank", bank, wallet, kind, route)] = rate
        return out

    def last(self, wallet, way, card=None, bank_id=None):
        kind, route = (EntryKind.CASH, "") if way == MoveWay.IN else (EntryKind.PAY, ROUTE_OF[way])
        if card is not None:
            return self._last.get(("card", card.pk, wallet.pk, kind, route))
        return self._last.get(("bank", bank_id, wallet.pk, kind, route))

    @cached_property
    def _card_rates(self):
        """{bank: the usual fee on its newest card in use} — for a bank's square, where no one card is meant."""
        return {b: r for b, r in Card.objects.filter(user=self.user).order_by("is_active", "pk").values_list("bank_id", "transfer_fee_rate")}

    def rule_for(self, wallet, way, bank_id=None, network_id=None):
        """The saved charge that holds: the bank's for this type of card, the bank's, the type's, every other card's."""
        if way not in BY_BANK:
            bank_id = network_id = None
        for key in dict.fromkeys(((bank_id, network_id), (bank_id, None), (None, network_id), (None, None))):
            rule = self.rules.get((wallet.pk, way, *key))
            if rule is not None:
                return rule
        return None

    def charge(self, wallet, way, card=None, bank_id=None, network_id=None):
        """The charge for this wallet and way — for a card (by its bank and type), or for a bank, a type."""
        if card is not None:
            bank_id, network_id = card.bank_id, card.network_id
        rule = self.rule_for(wallet, way, bank_id, network_id)
        fees = self.fees(wallet)
        if rule is not None:
            return Charge(rule.rate, "rule", rule, rule.allowed)
        allowed = fees.pays_bills if way == MoveWay.BILL else True
        saved = fees.bill_rate if way == MoveWay.BILL else ZERO if way == MoveWay.IN else fees.bank_rate
        if saved:
            return Charge(saved, "wallet", None, allowed)
        used = self.last(wallet, way, card, bank_id)
        if used is not None:
            return Charge(used, "last", None, allowed)
        if way == MoveWay.IN:
            usual = card.transfer_fee_rate if card is not None else self._card_rates.get(bank_id)
            if usual:
                return Charge(usual, "card", None, allowed)
        return Charge(ZERO, "", None, allowed)

    # ── what has gone each way in a month ──

    @cached_property
    def _moved(self):
        """{(wallet, way, who): {"2026-12": taka}} — from card records, and transfers to a bank account. `who`: "all", or
        (bank, type) with None for "any"."""
        from apps.wallets.models import Transfer, WalletKind

        out = defaultdict(lambda: defaultdict(Decimal))
        rows = CardEntry.objects.filter(card__user=self.user, wallet__isnull=False).exclude(pk=self.exclude) \
            .filter(kind__in=[EntryKind.CASH, EntryKind.PAY]).annotate(m=TruncMonth("date")) \
            .values_list("wallet_id", "kind", "route", "card__bank_id", "card__network_id", "m").order_by().annotate(t=Sum("amount"))
        for wallet, kind, route, bank, network, month, total in rows:
            way = MoveWay.IN if kind == EntryKind.CASH else WAY_OF.get(route)
            if way:
                for who in whose(bank, network):
                    out[(wallet, way, who)][month.strftime("%Y-%m")] += total
        rows = Transfer.objects.filter(user=self.user, from_wallet__kind=WalletKind.MOBILE, to_wallet__kind=WalletKind.BANK) \
            .annotate(m=TruncMonth("date")).values_list("from_wallet_id", "m").order_by().annotate(t=Sum("amount"))
        for wallet, month, total in rows:
            out[(wallet, MoveWay.BANK, "all")][month.strftime("%Y-%m")] += total
        return out

    @staticmethod
    def counts(way, charge, bank_id=None):
        """Whose moves count towards the charge's monthly figures: what the cards it's for sent, or all that left the wallet."""
        r = charge.rule
        if r is not None and r.network_id:
            return (r.bank_id, r.network_id)
        return (bank_id, None) if way == MoveWay.IN or (r is not None and r.bank_id) else "all"

    def moved(self, wallet, way, charge, bank_id=None):
        return self._moved.get((wallet.pk, way, self.counts(way, charge, bank_id)), {})

    def fee(self, wallet, way, amount, day=None, card=None):
        charge = self.charge(wallet, way, card)
        day = day or timezone.localdate()
        bank = card.bank_id if card is not None else None
        return charge.fee(amount, self.moved(wallet, way, charge, bank).get(day.strftime("%Y-%m"), ZERO), day)

    def js(self, wallet, way, card=None, bank_id=None, day=None, network_id=None):
        """`network_id`: for that type's own charge. For a card, the address changes the charge that holds for it."""
        charge = self.charge(wallet, way, card, bank_id, network_id)
        if card is not None:
            bank_id, network_id = card.bank_id, charge.rule.network_id if charge.rule else None
        return charge.js(self.moved(wallet, way, charge, bank_id), day, edit_url(wallet, way, bank_id, network_id))


def whose(bank, network):
    """Everything a move by a card of this bank and type counts towards (Book._moved)."""
    return {"all", (bank, None), (bank, network), (None, network)} if network else {"all", (bank, None)}


def edit_url(wallet, way, bank_id=None, network_id=None):
    url = reverse("card_charge_edit", args=[wallet.pk, way])
    ask = "&".join(f"{k}={v}" for k, v in (("bank", bank_id), ("type", network_id)) if v and way in BY_BANK)
    return f"{url}?{ask}" if ask else url


# ── Saving ───────────────────────────────────────────────────────────────────

def mirror(rule):
    """The older single figures (MfsFees) follow the charge saved for every other card, so both say the same."""
    if rule.bank_id or rule.network_id or rule.way not in (MoveWay.BILL, MoveWay.BANK):
        return
    if rule.way == MoveWay.BILL:
        MfsFees.objects.update_or_create(wallet=rule.wallet, defaults={"bill_rate": rule.rate, "pays_bills": rule.allowed})
    else:
        MfsFees.objects.update_or_create(wallet=rule.wallet, defaults={"bank_rate": rule.rate})


def follow(fees):
    """The wallet's own form was saved: a charge already saved for its bills or bank follows the new %."""
    MoveFee.objects.filter(wallet=fees.wallet, way=MoveWay.BILL, bank=None, network=None).update(rate=fees.bill_rate, allowed=fees.pays_bills, updated_at=timezone.now())
    MoveFee.objects.filter(wallet=fees.wallet, way=MoveWay.BANK, bank=None, network=None).update(rate=fees.bank_rate, updated_at=timezone.now())


def save_rate(user, wallet, way, bank, rate, network=None):
    """A plain % for this wallet, way and bank (and type of card) — made, or changed when the saved one is only a %. Returns it, or None."""
    bank, network = (bank, network) if way in BY_BANK else (None, None)
    rule = MoveFee.objects.filter(user=user, wallet=wallet, way=way, bank=bank, network=network).first()
    if rule is None:
        rule = MoveFee(user=user, wallet=wallet, way=way, bank=bank, network=network)
    elif not Charge(rule.rate, "rule", rule).simple:
        return None
    rule.rate, rule.allowed = rate, True
    rule.save()
    mirror(rule)
    return rule


def remember(entry):
    """"Remember this charge" on a payment: the % it was charged, for next time. Returns the saved charge, or None."""
    wallet = entry.wallet
    way = MoveWay.IN if entry.kind == EntryKind.CASH else WAY_OF.get(entry.route)
    if wallet is None or way is None or wallet.kind != "mobile" or not entry.amount:
        return None
    rate = entry.fee_rate
    if rate is None or q(entry.amount * rate / 100) != entry.fee:       # the fee was typed in taka
        rate = q(entry.fee * 100 / entry.amount)
    if not 0 <= rate <= 100:
        return None
    held = Book(entry.card.user).rule_for(wallet, way, entry.card.bank_id, entry.card.network_id)
    if held is not None and (held.network_id or way != MoveWay.IN):
        return save_rate(entry.card.user, wallet, way, held.bank, rate, held.network)       # the one that held for it
    # else the bank's (from a card), or the wallet's own (a bill), the same for every card until one is set apart
    return save_rate(entry.card.user, wallet, way, entry.card.bank if way == MoveWay.IN else None, rate)


# ── The most a wallet takes in a day and a month ─────────────────────────────

@dataclass
class Limit:
    """One wallet, one direction: used and the most, today and this month (0: no limit)."""
    day_used: Decimal = ZERO
    month_used: Decimal = ZERO
    day: Decimal = ZERO
    month: Decimal = ZERO

    @staticmethod
    def _pct(used, most):
        return min(int(used * 100 / most), 100) if most else 0

    @property
    def day_pct(self):
        return self._pct(self.day_used, self.day)

    @property
    def month_pct(self):
        return self._pct(self.month_used, self.month)

    @property
    def day_left(self):
        return max(self.day - self.day_used, ZERO)

    @property
    def month_left(self):
        return max(self.month - self.month_used, ZERO)

    def js(self):
        return {"day": float(self.day), "month": float(self.month), "dayUsed": float(self.day_used), "monthUsed": float(self.month_used)}


def limits(user, today, exclude=None):
    """{wallet: {"in": Limit, "out": Limit}} for every mobile banking wallet: from cards and banks, and to them."""
    from apps.accounts.models import ServerSettings
    from apps.wallets.models import Transfer, Wallet, WalletKind

    s = ServerSettings.current()
    out = {}
    for w in Wallet.objects.filter(user=user, kind=WalletKind.MOBILE).select_related("card_fees"):
        f = getattr(w, "card_fees", None)
        day = f.day_limit if f and f.day_limit is not None else Decimal(s.mfs_day_limit)
        month = f.month_limit if f and f.month_limit is not None else Decimal(s.mfs_month_limit)
        out[w.pk] = {"in": Limit(day=day, month=month), "out": Limit(day=day, month=month)}

    def add(wallet, side, day, amount):
        if wallet in out:
            lim = out[wallet][side]
            lim.month_used += amount
            if day == today:
                lim.day_used += amount

    span = {"date__gte": today.replace(day=1), "date__lte": today}
    for wallet, kind, day, amount in CardEntry.objects.filter(card__user=user, wallet_id__in=list(out), kind__in=[EntryKind.CASH, EntryKind.PAY], **span) \
            .exclude(pk=exclude).values_list("wallet_id", "kind", "date", "amount"):
        add(wallet, "in" if kind == EntryKind.CASH else "out", day, amount)
    for a, b, ka, kb, day, amount in Transfer.objects.filter(user=user, **span) \
            .values_list("from_wallet_id", "to_wallet_id", "from_wallet__kind", "to_wallet__kind", "date", "amount"):
        if kb == WalletKind.MOBILE and ka == WalletKind.BANK:
            add(b, "in", day, amount)
        elif ka == WalletKind.MOBILE and kb == WalletKind.BANK:
            add(a, "out", day, amount)
    return out


# ── What it has cost ─────────────────────────────────────────────────────────

@dataclass
class Paid:
    """The charges paid this year, by wallet and way, and the same moves by the cheapest charges saved today."""
    total: Decimal = ZERO
    moved: Decimal = ZERO
    count: int = 0
    could: Decimal = ZERO
    rows: list = None

    @property
    def save(self):
        return self.total - self.could

    @property
    def rate(self):
        return q(self.total * 100 / self.moved) if self.moved else ZERO


def paid(user, start, end, book=None):
    """`could`: each move at the cheapest charge that's *known* for it (its own fee if nothing known is cheaper)."""
    from apps.wallets.models import Wallet, WalletKind

    book = book or Book(user)
    wallets = list(Wallet.objects.filter(user=user, is_active=True, kind=WalletKind.MOBILE))
    out, rows = Paid(), {}
    entries = CardEntry.objects.filter(card__user=user, wallet__kind=WalletKind.MOBILE, kind__in=[EntryKind.CASH, EntryKind.PAY],
                                       date__gte=start, date__lte=end).select_related("card", "card__bank", "wallet")
    cache = {}
    for e in entries:
        way = MoveWay.IN if e.kind == EntryKind.CASH else WAY_OF.get(e.route)
        if way is None:
            continue
        ways = (MoveWay.IN,) if way == MoveWay.IN else (MoveWay.BILL, MoveWay.DEBIT, MoveWay.BANK)
        key = (e.card_id, way == MoveWay.IN)
        if key not in cache:
            cache[key] = [c for w in wallets for v in ways if (c := book.charge(w, v, e.card)).known and c.allowed]
        best = min([c.fee(e.amount, ZERO, end) for c in cache[key]] + [e.fee])
        out.total += e.fee
        out.moved += e.amount
        out.count += 1
        out.could += best
        r = rows.setdefault((e.card.bank_id if way == MoveWay.IN else None, e.wallet_id, way == MoveWay.IN), {
            "bank": (e.card.bank.name if e.card.bank_id else _("Other cards")) if way == MoveWay.IN else "", "wallet": e.wallet,
            "moved": ZERO, "fee": ZERO, "count": 0})
        r["moved"] += e.amount
        r["fee"] += e.fee
        r["count"] += 1
    out.rows = sorted(rows.values(), key=lambda r: (-r["fee"], -r["moved"]))
    return out


def over_saved(entry):
    """An entry charged more than the charge saved for it: (what the saved charge gives, the difference), or None."""
    way = MoveWay.IN if entry.kind == EntryKind.CASH else WAY_OF.get(entry.route)
    if way is None or entry.wallet is None:
        return None
    book = Book(entry.card.user, exclude=entry.pk)
    charge = book.charge(entry.wallet, way, entry.card)
    if charge.source != "rule" or not charge.allowed or timezone.localdate(charge.rule.updated_at) > entry.date:
        return None                          # changed since: the old record was right on its day
    should = book.fee(entry.wallet, way, entry.amount, entry.date, entry.card)
    return (should, entry.fee - should) if entry.fee - should >= 1 else None


# ── A card just added to a wallet ────────────────────────────────────────────

@dataclass
class LinkState:
    """A card added to a wallet a few hours ago: only `limit` goes until `opens`; `used` of it has gone."""
    link: MfsLink
    opens: datetime
    limit: Decimal
    used: Decimal = ZERO

    @property
    def left(self):
        return max(self.limit - self.used, ZERO)

    @property
    def opens_text(self):
        return date_format(timezone.localtime(self.opens), "j M, g:i A")

    def js(self):
        return {"limit": float(self.limit), "used": float(self.used), "opens": self.opens_text}


def _link_rules():
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    return Decimal(s.mfs_link_limit), s.mfs_link_hours


def new_links(user, now=None, exclude=None):
    """{(card, wallet): LinkState} for the cards linked so lately that only the first small amount goes."""
    now, (limit, hours) = now or timezone.now(), _link_rules()
    if not hours:
        return {}
    out = {}
    for x in MfsLink.objects.filter(card__user=user, linked_at__gt=now - timedelta(hours=hours), linked_at__lte=now).select_related("card", "wallet"):
        used = CardEntry.objects.filter(card=x.card, wallet=x.wallet, kind=EntryKind.CASH, date__gte=timezone.localdate(x.linked_at)) \
            .exclude(pk=exclude).aggregate(t=Sum("amount"))["t"] or ZERO
        out[(x.card_id, x.wallet_id)] = LinkState(x, x.linked_at + timedelta(hours=hours), limit, used)
    return out


def opened_links(user, now=None):
    """The links whose first hours ended within the last day: the full amount can go now."""
    now, (_limit, hours) = now or timezone.now(), _link_rules()
    if not hours:
        return []
    end = now - timedelta(hours=hours)
    return list(MfsLink.objects.filter(card__user=user, card__is_active=True, wallet__is_active=True, linked_at__lte=end,
                                       linked_at__gt=end - timedelta(days=1)).select_related("card", "wallet"))


def used_pairs(user):
    """{(card, wallet)} that have sent money before, or were marked as linked: not a first time."""
    out = set(CardEntry.objects.filter(card__user=user, kind=EntryKind.CASH, wallet__isnull=False).values_list("card_id", "wallet_id").distinct())
    return out | set(MfsLink.objects.filter(card__user=user).values_list("card_id", "wallet_id"))


# ── Offers with dates ────────────────────────────────────────────────────────

@dataclass
class Offer:
    """Charges on offer, the same % on the same days, put together: "City Bank → bKash, Nagad: free until 4 Jun"."""
    rate: Decimal
    start: date
    until: date
    rules: list

    def names(self):
        return ", ".join(rule_name(r) for r in self.rules)

    @property
    def what(self):
        return _("free") if not self.rate else pct(self.rate)


def rule_name(r):
    """"City Bank Amex → bKash", "bKash → UCB bill", "Nagad → debit card" — what a saved charge is for."""
    who = " ".join(str(x) for x in (r.bank, r.network) if x is not None)
    if r.way == MoveWay.IN:
        return f"{who or _('Any other card')} → {r.wallet}"
    if r.way == MoveWay.BILL:
        return (_("%(w)s → %(who)s bill") if who else _("%(w)s → card bill")) % {"w": r.wallet, "who": who}
    return (_("%(w)s → debit card") if r.way == MoveWay.DEBIT else _("%(w)s → bank account")) % {"w": r.wallet}


def offers(user, today, ends_within=None, starting=False):
    """The offers running today: those whose last day is within `ends_within` days, or that begin today (`starting`)."""
    rows = MoveFee.objects.filter(user=user, allowed=True, wallet__is_active=True, offer_rate__isnull=False).select_related("wallet", "bank", "network")
    if starting:
        rows = rows.filter(offer_from=today).exclude(offer_until__lt=today)
    else:
        rows = rows.filter(offer_until__gte=today, offer_until__lte=today + timedelta(days=ends_within or 0)).exclude(offer_from__gt=today)
    out = {}
    for r in sorted(rows, key=lambda r: rule_name(r).lower()):
        if r.offer_rate < r.rate or r.fixed or r.minimum:               # an "offer" that isn't cheaper isn't worth a word
            out.setdefault((r.offer_rate, r.offer_from, r.offer_until), []).append(r)
    return sorted((Offer(rate, a, b, rs) for (rate, a, b), rs in out.items()), key=lambda o: (o.until or date.max, o.rate))
