"""Several records saved together: a week of bank SMS pasted at once (cards/sms/), or the purchases a statement PDF has and the
app doesn't (bank_pdf.py). Each is a row (`Row`) with a tick; what isn't sure is left unticked, with the reason beside it.

Saving goes through the same form as one record (EntryForm) and the same limit guard, in the order of the days — on one day the
payments first, so money put on the card counts before what was bought with it. A row that can't be saved comes back with its
reason; the others are saved all the same. A record that turned up since the page was shown (a second press of the button) stops
its row. The SMS themselves are never kept.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import F
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.wallets.models import Wallet

from . import from_sms as fs
from . import guard
from . import services as sv
from . import sms as sm
from . import watch as wt
from .models import AddonCard, Card, CardEntry, ChargeType, EntryKind, Merchant, PayRoute

ZERO = Decimal(0)
MONEY_IN = (EntryKind.PAY, EntryKind.REFUND)
ICONS = {EntryKind.SPEND: "cart", EntryKind.MERCHANT: "banknotes", EntryKind.CASH: "device-phone", EntryKind.PAY: "check", EntryKind.CHARGE: "percent",
         EntryKind.REFUND: "undo"}


@dataclass
class Row:
    n: int
    kind: str = ""
    card: Card = None
    amount: Decimal = None
    usd: bool = False                              # the amount is in dollars
    day: date = None
    note: str = ""
    category: int = None
    wallet: int = None
    merchant: int = None
    holder: int = None
    charge: str = ""
    on: bool = False                               # ticked
    why: str = ""                                  # why it isn't ticked, or what's still to pick
    twins: list = field(default_factory=list)      # records already in the app that look the same
    seen: str = ""                                 # …their numbers, as the page showed them
    error: str = ""
    others: list = field(default_factory=list)     # other amounts the message has

    @property
    def icon(self):
        return ICONS.get(self.kind, "info")

    @property
    def amount_text(self):
        return f"{self.amount.normalize():f}" if self.amount else ""

    @property
    def day_text(self):
        return self.day.isoformat() if self.day else ""


@dataclass
class Skip:
    """A message with nothing to write down."""
    why: str                                       # "otp", "failed", "bill", "offer", "move" or "unread"
    card: Card = None
    amount: Decimal = None
    shop: str = ""
    text: str = ""                                 # the start of one the app couldn't read
    url: str = ""


class Known:
    """What the rows need to be filled in, read once."""

    def __init__(self, user):
        self.user = user
        self.hints = wt.category_hints(user)
        last = (CardEntry.objects.filter(card__user=user, kind__in=(EntryKind.PAY, EntryKind.CASH), wallet__is_active=True)
                .exclude(route__in=(PayRoute.CARD, PayRoute.MERCHANT)).order_by("date", "pk"))
        self.wallets, self.any_wallet = {}, {}
        for card, kind, wallet in last.values_list("card_id", "kind", "wallet_id"):
            self.wallets[card, kind] = self.any_wallet[kind] = wallet         # the newest stays

    def category(self, note):
        words = wt.norm_note(note)
        keys = [" ".join(words), " ".join(words[:2]), words[0] if len(words[0]) >= 3 else ""] if words else []
        return next((self.hints[k] for k in keys if k in self.hints), None)

    def wallet(self, card, kind):
        return self.wallets.get((card.pk if card else None, kind)) or self.any_wallet.get(kind)


def fill(row, known):
    """The parts of a row that come from what you did before: what for, which wallet."""
    if row.kind == EntryKind.SPEND and not row.category:
        row.category = known.category(row.note)
    if row.kind in (EntryKind.PAY, EntryKind.CASH) and not row.wallet:
        row.wallet = known.wallet(row.card, row.kind)


def lacks(row):
    """What's still to be picked before it can be saved, or ""."""
    if row.card is None:
        return _("Pick the card.")
    if not row.kind:
        return _("Pick what happened.")
    if not row.amount:
        return _("Type how much it was in taka.") if not row.usd else _("Type the dollars.")
    if row.kind == EntryKind.CASH and not row.wallet:
        return _("Pick where the money went.")
    if row.kind == EntryKind.MERCHANT and not row.merchant:
        return _("Pick the merchant.")
    return ""


def from_messages(user, texts, today, moves=False):
    """(rows, skips) of many bank SMS. `moves`: some card waits for the bank to move taka to its dollar part."""
    known, rows, skips, used, same = Known(user), [], [], set(), set()
    for text in texts:
        f = fs.find(user, text, today)
        x = f.sms
        if x.nothing or not (x.amounts or x.usd):
            skips.append(Skip(x.nothing or "unread", f.card, x.amount, x.shop, text if x.nothing == "offer" else "" if x.nothing else text[:80]))
            continue
        if moves and sm.MOVED.search(text) and not x.shop:
            skips.append(Skip("move", f.card, url=reverse("card_detail", args=[f.card.pk]) + "#usd-fix" if f.card else reverse("card_dashboard")))
            continue
        row = Row(len(rows), f.kind, f.card, day=x.day or today, note=x.shop if f.kind != EntryKind.PAY else "", charge=x.charge,
                  merchant=f.merchant.pk if f.merchant else None, holder=f.holder.pk if f.holder else None)
        if x.amounts:
            row.amount, row.others = x.amounts[0], x.amounts[1:4]
        elif f.card is not None and f.card.has_usd and f.kind not in (EntryKind.CASH, EntryKind.MERCHANT):
            row.amount, row.usd = x.usd[0], True
        else:                                      # no dollar part on this card: the taka is for you to type
            row.note = f"{row.note} ${x.usd[0].normalize():f}".strip()
        fill(row, known)
        near = [e for e in f.twins if e.pk not in used]              # one record answers for one message, the nearest day first
        near.sort(key=lambda e: abs((e.date - row.day).days))
        key = (row.card and row.card.pk, row.kind, row.amount, row.usd, row.day, row.note.lower())
        if near:
            row.twins = near[:1]
            used.add(near[0].pk)
            row.why = _("Already written down?")
        elif key in same:
            row.why = _("The same as another message here.")
        else:
            row.why = lacks(row)
            if not row.why and not x.day:
                row.why = _("No day in the message: check the date.")
                row.on = True
            else:
                row.on = not row.why
        same.add(key)
        row.seen = " ".join(str(e.pk) for e in f.twins)
        rows.append(row)
    rows.sort(key=lambda r: (r.day, r.n))
    for i, r in enumerate(rows):
        r.n = i
    return rows, skips


def posted(user, data, today, most=200):
    """The rows as sent from the page; only the ticked ones."""
    cards = {c.pk: c for c in Card.objects.filter(user=user, is_active=True).select_related("bank")}
    try:
        count = min(int(data.get("rows", 0)), most)
    except ValueError:
        count = 0

    def pk(name, n):
        v = data.get(f"{name}-{n}", "")
        return int(v) if v.isdigit() and len(v) < 12 else None

    out = []
    for n in range(count):
        if not data.get(f"on-{n}"):
            continue
        try:
            day = date.fromisoformat(data.get(f"date-{n}", ""))
        except ValueError:
            day = None
        kind, charge = data.get(f"kind-{n}", ""), data.get(f"charge-{n}", "")
        out.append(Row(len(out), kind if kind in fs.KINDS else "", cards.get(pk("card", n)), fs.number(data.get(f"amount-{n}", "")), data.get(f"cur-{n}") == "usd", day,
                       " ".join(data.get(f"note-{n}", "").split())[:200], pk("category", n), pk("wallet", n), pk("merchant", n), pk("holder", n),
                       charge if charge in ChargeType.values else "", on=True, seen=data.get(f"seen-{n}", "")[:200]))
    return out


def _saved_rate(row, way, only_saved=False):
    """The % saved for the wallet it went through (charges.py); the form works the whole charge out from it."""
    from .charges import Book

    w = Wallet.objects.filter(pk=row.wallet or None, user=row.card.user).first()
    if w is None or row.day is None:
        return "" if only_saved else str(row.card.transfer_fee_rate or "")
    if only_saved and w.kind != "mobile":
        return ""
    charge = Book(row.card.user).charge(w, way, row.card)
    if not charge.known or not charge.allowed or (only_saved and charge.source not in ("rule", "wallet")):
        return ""
    return str(charge.rate_on(row.day))


def form_data(row):
    """The record form's fields for it."""
    data = {"card": row.card.pk, "holder": row.holder or "", "category": row.category or "", "date": row.day.isoformat() if row.day else "", "note": row.note,
            "splits": "", "wallet": row.wallet or "", "merchant": row.merchant or "", "source": "wallet", "then": "later", "fee": "", "fee_rate": "",
            "charge_type": row.charge or ChargeType.OTHER}
    if row.usd:
        data.update(currency="usd", usd=str(row.amount), usd_rate="", amount="")
    else:
        data.update(currency="bdt", amount=str(row.amount))
    if row.kind == EntryKind.CASH:
        data["fee_rate"] = _saved_rate(row, "in")
    elif row.kind == EntryKind.PAY and row.wallet:
        data["fee_rate"] = _saved_rate(row, "bill", only_saved=True)
    elif row.kind == EntryKind.MERCHANT:
        m = Merchant.objects.filter(pk=row.merchant, user=row.card.user).first()
        data["fee_rate"] = str((sv.last_merchant_rate(m) or m.fee_rate or "") if m else "")
    return data


def _new_twin(row, made, today):
    """A record just like it that the page didn't show and this save didn't make: the button was pressed twice."""
    seen = {int(x) for x in row.seen.split() if x.isdigit()}
    rows = CardEntry.objects.filter(card=row.card, kind=row.kind, date=row.day).exclude(pk__in=seen | made)
    return rows.filter(usd=row.amount).exists() if row.usd else rows.filter(amount=row.amount, usd__isnull=True).exists()


def _save_one(user, row, today, fee, on_statement):
    from .forms import EntryForm

    data = form_data(row)
    if fee and row.usd and row.kind == EntryKind.SPEND:
        data["add_fee"] = "on"                     # the bank's fee on a dollar purchase, as the form adds it
    form = EntryForm(data, user=user, kind=row.kind)
    if not form.is_valid():
        return None, next((str(e) for errors in form.errors.values() for e in errors), _("It didn't fit."))
    try:                                           # the bank's own charges go on whatever room there is
        with guard.within([] if row.kind == EntryKind.CHARGE else [row.card], row.day):
            entry = form.save()
            if on_statement:
                entry.on_statement = True
                entry.save(update_fields=["on_statement"])
            if entry.merchant_id:
                sv.keep_paisa(entry.merchant, today)
    except guard.OverLimit as err:
        return None, str(err)
    return entry, ""


def save(user, rows, today, fee=True, on_statement=False):
    """([records made], [rows that couldn't be, with their reason])."""
    order = sorted(rows, key=lambda r: (r.day or today, r.kind not in MONEY_IN, r.n))
    made, left, pks = [], [], set()
    Card.objects.filter(pk__in={r.card.pk for r in rows if r.card}).update(name=F("name"))          # write first: a second press waits (SQLite)
    for row in order:
        row.error = lacks(row) or (_("Pick the day.") if row.day is None else "")
        if not row.error and _new_twin(row, pks, today):
            row.error = _("The same record was just saved, so this one wasn't.")
            row.on = False
        if not row.error:
            entry, row.error = _save_one(user, row, today, fee, on_statement)
            if entry:
                made.append(entry)
                pks.add(entry.pk)
                continue
        left.append(row)
    left.sort(key=lambda r: r.n)
    for i, r in enumerate(left):
        r.n = i
    return made, left


def choices(user):
    """What the rows' boxes offer."""
    from apps.expense.models import ExpenseCategory
    from apps.wallets.models import Wallet

    return {"cards": list(Card.objects.filter(user=user, is_active=True)), "kinds": [(k, fs.kind_label(k)) for k in fs.KINDS],
            "categories": list(ExpenseCategory.objects.filter(user=user, is_active=True)), "wallets": list(Wallet.objects.filter(user=user, is_active=True)),
            "merchants": list(Merchant.objects.filter(user=user, is_active=True)), "charges": ChargeType.choices,
            "holders": list(AddonCard.objects.filter(card__user=user, card__is_active=True, is_active=True))}
