"""Did the charge match? Once a month: what each bank and each wallet really took for moving money, against what's
recorded and what the charge you've saved gives.

One line for each way money moved that month: a bank's cards into a wallet (the bank took it), and a wallet to card
bills, to a debit card or to a bank account (the wallet took it). The person looks at the statement and says "it
matches", or types what was really taken. Then, when it's different:
  · the records are put right: the difference is spread over that month's records (correct),
  · the saved charge is changed when it's a plain % (new_rate), or its page is opened,
  · a message to the bank or the wallet is ready when they took more than the saved charge gives (ask_text).
Each answer is a ChargeCheck row. Merchants aren't here: their balance page shows what they still owe.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import charges as ch
from .models import CardEntry, ChargeCheck, EntryKind, MoveWay, PayRoute

ZERO = Decimal(0)
NEAR = Decimal(1)               # less than a taka apart is the same
MONTHS = 12                     # how far back a month can be checked
ORDER = {w: i for i, w in enumerate((MoveWay.IN, MoveWay.BILL, MoveWay.DEBIT, MoveWay.BANK))}


def month_of(raw, today):
    """The month asked for ("2026-11"), else the last one — never one to come, nor more than MONTHS back."""
    this, last = today.replace(day=1), (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    try:
        m = date.fromisoformat(f"{raw}-01")
    except (TypeError, ValueError):
        return last
    return m if _first(today) <= m <= this else last


def _first(today):
    n = today.year * 12 + today.month - 1 - MONTHS
    return date(n // 12, n % 12 + 1, 1)


def after(month):
    return (month + timedelta(days=32)).replace(day=1)


@dataclass
class Move:
    """One record: a card's money into a wallet, a bill paid from it, or a transfer to a bank."""
    obj: object                  # CardEntry or wallets.Transfer
    should: Decimal = None       # by the saved charge; None: not set


@dataclass
class Line:
    wallet: object
    way: str
    bank: object = None          # way "in": whose cards
    moves: list = field(default_factory=list)
    charges: list = field(default_factory=list)      # the different charges that held for these moves (charges.Charge)
    check: ChargeCheck = None

    @property
    def key(self):
        return f"{self.wallet.pk}-{self.way}-{self.bank.pk if self.bank else 0}"

    @property
    def title(self):
        if self.way == MoveWay.IN:
            return f"{self.bank or _('Cards with no bank')} → {self.wallet}"
        return {MoveWay.BILL: _("%(w)s → card bills"), MoveWay.DEBIT: _("%(w)s → debit card"), MoveWay.BANK: _("%(w)s → bank account")}[self.way] % {"w": self.wallet}

    @property
    def taker(self):
        """Who took the charge — whose statement shows it."""
        return str(self.bank or _("The bank")) if self.way == MoveWay.IN else str(self.wallet)

    @cached_property
    def moved(self):
        return sum((m.obj.amount for m in self.moves), ZERO)

    @cached_property
    def recorded(self):
        return sum((m.obj.fee for m in self.moves), ZERO)

    @cached_property
    def should(self):
        """What the saved charge gives for them all; None when it isn't set for one of them."""
        return None if any(m.should is None for m in self.moves) else sum((m.should for m in self.moves), ZERO)

    @property
    def took(self):
        return self.check.took if self.check else None

    @property
    def changed(self):
        """The day the saved charge was changed, when some of these moves came before it: then it isn't fair to compare."""
        days = [timezone.localdate(c.rule.updated_at) for c in self.charges if c.rule]
        day = max(days, default=None)
        return day if day and day > min(m.obj.date for m in self.moves) else None

    @property
    def state(self):
        """"" (not checked) · "ok" · "records" (the records say something else) · "charge" (the records are right, the saved charge isn't)."""
        if self.took is None:
            return ""
        if abs(self.took - self.recorded) >= NEAR:
            return "records"
        return "charge" if self.apart and not self.newer else "ok"

    @property
    def apart(self):
        """What they took isn't what the saved charge gives (and the charge hasn't been changed since it was checked)."""
        return self.took is not None and self.should is not None and abs(self.took - self.should) >= NEAR and not self._settled

    @property
    def newer(self):
        """The saved charge was changed after every one of these: it's for the time since, not for them."""
        day = self.changed
        return day is not None and day > max(m.obj.date for m in self.moves)

    @property
    def _settled(self):
        """The charge was changed after this was checked: the difference has been dealt with."""
        return any(c.rule and c.rule.updated_at > self.check.checked_at for c in self.charges)

    @property
    def more(self):
        """What they took above the saved charge (below 0: less)."""
        return ZERO if self.took is None or self.should is None else self.took - self.should

    @property
    def differ(self):
        return abs(self.more)

    @property
    def off(self):
        return abs(self.took - self.recorded) if self.took is not None else ZERO

    @property
    def rate(self):
        """What they took, as a % of what moved."""
        return ch.q(self.took * 100 / self.moved) if self.took is not None and self.moved else None

    @property
    def words(self):
        """The saved charge in words, when one charge held for them all."""
        return self.charges[0].text(self.moves[-1].obj.date) if len(self.charges) == 1 else ""

    @property
    def can_save(self):
        """The new % can be saved from here: one plain charge holds for all of these."""
        return len(self.charges) == 1 and self.charges[0].simple and self.rate is not None and self.rate <= 100

    @property
    def edit_url(self):
        r = self.charges[0].rule if len(self.charges) == 1 else None
        if r is not None:
            return ch.edit_url(self.wallet, self.way, r.bank_id, r.network_id)
        return ch.edit_url(self.wallet, self.way, self.bank.pk if self.bank else None)

    @property
    def ask_text(self):
        """A message to the bank or the wallet: why more was taken."""
        if self.more < NEAR:
            return ""
        v = {"who": self.taker, "month": date_format(self.moves[0].obj.date, "F Y"), "a": money(self.moved), "n": len(self.moves), "w": self.wallet,
             "took": money(self.took), "rate": self.words, "should": money(self.should), "more": money(self.more)}
        if self.way == MoveWay.IN:
            head = ngettext("Hello, in %(month)s I sent %(a)s from my %(who)s credit card to %(w)s, once.",
                            "Hello, in %(month)s I sent %(a)s from my %(who)s credit card to %(w)s, in %(n)s goes.", len(self.moves)) % v
        else:
            head = ngettext("Hello, in %(month)s I sent %(a)s out of my %(w)s account, once.",
                            "Hello, in %(month)s I sent %(a)s out of my %(w)s account, in %(n)s goes.", len(self.moves)) % v
        why = (_("The charge taken was %(took)s. By the rate I know (%(rate)s) it should be %(should)s.") if self.words else
               _("The charge taken was %(took)s. By the rates I know it should be %(should)s.")) % v
        return " ".join((head, why, _("Please tell me why %(more)s more was taken, or give it back. Thank you.") % v))


def lines(user, month, book=None):
    """[Line] for one month, the biggest charges first within cards → wallets, then wallets → out."""
    from apps.wallets.models import Transfer, WalletKind

    book, end = book or ch.Book(user), after(month)
    rows = []
    for e in CardEntry.objects.filter(card__user=user, wallet__kind=WalletKind.MOBILE, kind__in=[EntryKind.CASH, EntryKind.PAY], date__gte=month, date__lt=end) \
            .select_related("card", "card__bank", "card__network", "wallet"):
        way = MoveWay.IN if e.kind == EntryKind.CASH else ch.WAY_OF.get(e.route)
        if way:
            rows.append((e.date, e.created_at, e, way, e.wallet, e.card))
    for t in Transfer.objects.filter(user=user, from_wallet__kind=WalletKind.MOBILE, to_wallet__kind=WalletKind.BANK, date__gte=month, date__lt=end) \
            .select_related("from_wallet"):
        rows.append((t.date, t.created_at, t, MoveWay.BANK, t.from_wallet, None))
    rows.sort(key=lambda r: r[:2])
    gone, out = defaultdict(Decimal), {}
    for _day, _at, obj, way, wallet, card in rows:
        charge = book.charge(wallet, way, card)
        bank = card.bank if card is not None and way == MoveWay.IN else None
        # what had gone this way before it in the month: the free amount and "until" of a charge count on
        who = book.counts(way, charge, card.bank_id if card is not None else None)
        known = charge.known and charge.allowed and charge.source != "last"            # "last" is only the record itself
        should = charge.fee(obj.amount, gone[(wallet.pk, way, who)], obj.date) if known else None
        for w in ch.whose(card.bank_id, card.network_id) if card is not None else ("all",):
            gone[(wallet.pk, way, w)] += obj.amount
        ln = out.setdefault((wallet.pk, way, bank.pk if bank else 0), Line(wallet, way, bank))
        ln.moves.append(Move(obj, should))
        mark = (charge.rule.pk if charge.rule else None, charge.source, charge.rate)
        if mark not in {(c.rule.pk if c.rule else None, c.source, c.rate) for c in ln.charges}:
            ln.charges.append(charge)
    checks = {(c.wallet_id, c.way, c.bank_id or 0): c for c in ChargeCheck.objects.filter(user=user, month=month)}
    for key, ln in out.items():
        ln.check = checks.get(key)
    return sorted(out.values(), key=lambda x: (ORDER[x.way] > 0, -x.recorded, -x.moved, x.title.lower()))


def answer(user, month, line, took):
    """Keep what they really took for this line."""
    line.check, _made = ChargeCheck.objects.update_or_create(
        user=user, month=month, wallet=line.wallet, way=line.way, bank=line.bank, defaults={"took": took, "should": line.should})
    return line.check


def shares(line, took):
    """[(the record, its part of what was taken)] — by what each should have cost (else by what is recorded, else by its
    amount), to the paisa: together exactly `took`."""
    for weights in ([m.should or ZERO for m in line.moves], [m.obj.fee for m in line.moves], [m.obj.amount for m in line.moves]):
        total = sum(weights, ZERO)
        if total > 0:
            break
    out, left = [], took
    for i, (m, w) in enumerate(zip(line.moves, weights)):
        part = left if i == len(line.moves) - 1 else min(ch.q(took * w / total), left)
        left -= part
        out.append((m.obj, part))
    return out


def set_fee(obj, fee):
    """This record's charge is `fee`. Whether that changed it."""
    if fee == obj.fee:
        return False
    obj.fee, names = fee, ["fee"]
    if isinstance(obj, CardEntry):
        obj.fee_rate, names = min(ch.q(fee * 100 / obj.amount), Decimal(100)) if obj.amount else None, ["fee", "fee_rate"]
    obj.save(update_fields=names)
    return True


def correct(line):
    """The month's records say what was really taken. How many changed. (The caller keeps the cards within their limits.)"""
    return sum(set_fee(obj, fee) for obj, fee in shares(line, line.took))


def new_rate(user, line):
    """What they took, as the saved charge from now on. The MoveFee, or None when it isn't a plain %."""
    if not line.can_save:
        return None
    r = line.charges[0].rule
    if r is not None and (r.network_id or line.way != MoveWay.IN):        # the one that held; else the bank's own, as "Remember" does
        return ch.save_rate(user, line.wallet, line.way, r.bank, line.rate, r.network)
    return ch.save_rate(user, line.wallet, line.way, line.bank, line.rate)


@dataclass
class Month:
    start: date
    lines: list

    @property
    def done(self):
        return sum(1 for x in self.lines if x.check)

    @property
    def left(self):
        return len(self.lines) - self.done

    @property
    def pct(self):
        return self.done * 100 // len(self.lines) if self.lines else 0

    @property
    def moved(self):
        return sum((x.moved for x in self.lines), ZERO)

    @property
    def recorded(self):
        return sum((x.recorded for x in self.lines), ZERO)

    @property
    def to_settle(self):
        """Checked, and something still isn't right."""
        return [x for x in self.lines if x.state in ("records", "charge")]

    @property
    def over(self):
        """Taken above the saved charges, in all."""
        return sum((x.more for x in self.lines if x.state in ("records", "charge") and x.more >= NEAR), ZERO)


def month(user, start, book=None):
    return Month(start, lines(user, start, book))


def waiting(user, today):
    """Last month, when some of it is still to be checked; None otherwise."""
    m = month(user, (today.replace(day=1) - timedelta(days=1)).replace(day=1))
    return m if m.left else None
