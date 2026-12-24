"""A bank SMS turned into a record: which of your cards it's about, who the shop is, and whether it's written down already.

sms.read_new says what the text says; `Found` puts it beside what's in the app. When everything is certain the filled-in form
opens straight away (`Found.url`); else the page (cards/sms/) asks only what isn't. Nothing is saved from the SMS itself:
the form, with its usual checks (the limit too), does that. The text is never kept or put in an address.
"""
import re
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext as _

from . import sms as sm
from .models import AddonCard, Card, CardEntry, EntryKind, Merchant, PayRoute

TWIN_DAYS = 3                      # the same amount on the same card this near: probably the same thing
OUT = (EntryKind.SPEND, EntryKind.MERCHANT, EntryKind.CASH)        # money off the card: a shop, a merchant, bKash
# what can be picked, in the order it's offered
KINDS = (EntryKind.SPEND, EntryKind.MERCHANT, EntryKind.CASH, EntryKind.PAY, EntryKind.CHARGE, EntryKind.REFUND)


def kind_label(kind):
    return {EntryKind.SPEND: _("Bought something"), EntryKind.MERCHANT: _("A merchant who gives cash back"),
            EntryKind.CASH: _("Money to bKash / Nagad, or cash"), EntryKind.PAY: _("Paid the card's bill"),
            EntryKind.CHARGE: _("A bank charge"), EntryKind.REFUND: _("Money back on the card")}[kind]


@dataclass
class Found:
    sms: sm.NewSms
    cards: list = field(default_factory=list)      # your cards in use
    card: Card = None                              # the one it's about
    by: str = ""                                   # how it was found: "digits", "bank", "only" (you have just one)
    holder: AddonCard = None                       # used with a family member's add-on card
    merchant: Merchant = None                      # the shop is one of your merchants
    kind: str = ""
    twins: list = field(default_factory=list)      # records that look like the same thing

    @property
    def digits(self):
        """The 4 digits in the SMS when they're none of your cards' — offered to be remembered for the card you pick."""
        return self.sms.last4[0] if self.by != "digits" and len(self.sms.last4) == 1 else ""

    @property
    def unnumbered(self):
        """Some card has no number written down yet, so the SMS's can be remembered for it."""
        return any(not c.last4 for c in self.cards)

    @property
    def sure(self):
        """Nothing to ask: one card known by its number, what happened, one amount, and not written down yet."""
        return bool(self.by == "digits" and self.card and self.kind and len(self.sms.amounts) + len(self.sms.usd) == 1 and not self.twins)

    def url(self):
        amount = self.sms.amounts[0] if self.sms.amounts else None
        return form_url(self.card, self.kind, amount, None if amount else (self.sms.usd or [None])[0], self.sms.day, self.sms.shop,
                        self.holder, self.merchant, self.sms.charge)


def form_url(card, kind, amount=None, usd=None, day=None, shop="", holder=None, merchant=None, charge=""):
    """The record form with all of it filled in."""
    q = {"sms": 1}
    if amount:
        q["amount"] = f"{amount.normalize():f}"
    elif usd and card.has_usd and kind not in (EntryKind.CASH, EntryKind.MERCHANT):
        q.update(currency="usd", usd=f"{usd.normalize():f}")
    elif usd:                                      # no dollar part on this card: the taka is for you to type
        shop = f"{shop} ${usd.normalize():f}".strip()
    if day:
        q["date"] = day.isoformat()
    if shop and kind != EntryKind.PAY:
        q["note"] = shop
    if holder and holder.card_id == card.pk and kind in (EntryKind.SPEND, EntryKind.MERCHANT, EntryKind.REFUND):
        q["holder"] = holder.pk
    if merchant and kind == EntryKind.MERCHANT:
        q["merchant"] = merchant.pk
    if charge and kind == EntryKind.CHARGE:
        q["charge_type"] = charge
    if kind == EntryKind.PAY and (last := CardEntry.objects.filter(card=card, kind=EntryKind.PAY, wallet__is_active=True)
                                  .exclude(route__in=(PayRoute.CARD, PayRoute.MERCHANT)).order_by("-date", "-pk").first()):
        q["wallet"] = last.wallet_id               # paid from the same place as last time
    return reverse("card_entry_add", args=[card.pk, kind]) + "?" + urlencode(q)


def _words(text):
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def merchant_for(user, shop):
    """The merchant the shop's name means: by their name — or a payment to them you noted with that name before."""
    name = _words(shop)
    if len(name) < 3:
        return None
    for m in Merchant.objects.filter(user=user, is_active=True):
        mine = _words(m.name)
        if len(mine) >= 3 and re.search(rf"\b(?:{re.escape(mine)})\b", name) or re.search(rf"\b(?:{re.escape(name)})\b", mine):
            return m
    e = (CardEntry.objects.filter(card__user=user, kind=EntryKind.MERCHANT, merchant__is_active=True, note__iexact=shop)
         .select_related("merchant").order_by("-date", "-pk").first())
    return e.merchant if e else None


def twins(card, kind, amount, usd, day, today):
    """Records on this card that look like the same thing: the same amount within a few days."""
    if not (amount or usd):
        return []
    day = day or today
    kinds = OUT if kind in OUT else (kind,) if kind else [k for k in KINDS]
    rows = card.entries.filter(kind__in=kinds, date__gte=day - timedelta(days=TWIN_DAYS), date__lte=day + timedelta(days=TWIN_DAYS))
    rows = rows.filter(amount=amount) if amount else rows.filter(usd=usd)
    return list(rows.select_related("merchant", "wallet", "card").order_by("-date", "-pk")[:3])


def find(user, text, today):
    x = sm.read_new(text, today)
    f = Found(x, cards=list(Card.objects.filter(user=user, is_active=True).select_related("bank")), kind=x.kind)
    mine = [c for c in f.cards if c.last4 and c.last4 in x.last4]
    if len(mine) == 1:
        f.card, f.by = mine[0], "digits"
    elif not mine and x.last4:
        addons = list(AddonCard.objects.filter(card__in=f.cards, is_active=True, last4__in=x.last4).select_related("card"))
        if len(addons) == 1:
            f.holder, f.by = addons[0], "digits"
            f.card = next(c for c in f.cards if c.pk == addons[0].card_id)
    if f.card is None:                             # the bank's name in the text, when only one card is from it
        said = f" {_words(text)} "
        named = [c for c in f.cards if c.bank and _words(c.bank.name) and f" {_words(c.bank.name)} " in said and (not mine or c in mine)]
        named = [c for c in named if not (c.last4 and x.last4 and c.last4 not in x.last4)]          # another number: not this card
        if len(named) == 1:
            f.card, f.by = named[0], "bank"
        elif len(f.cards) == 1:
            f.card, f.by = f.cards[0], "only"
    if f.kind == EntryKind.SPEND and x.shop and (m := merchant_for(user, x.shop)):
        f.merchant, f.kind = m, EntryKind.MERCHANT
    if f.card is not None and not x.nothing:
        f.twins = twins(f.card, f.kind, x.amounts[0] if x.amounts else None, x.usd[0] if x.usd else None, x.day, today)
    return f


def number(text):
    """An amount picked on the page, or None."""
    try:
        v = Decimal(str(text))
    except ArithmeticError:
        return None
    return v if v.is_finite() and 0 < v < 10 ** 10 else None
