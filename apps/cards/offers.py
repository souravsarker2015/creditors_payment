"""Banks' offers on their cards: 10% cashback at Shwapno up to ৳500, buy one get one at a restaurant, 0% EMI on a phone.

Saved by the person from the bank's SMS or app (CardOffer). While one is on, the purchase form says so when its shop is typed
(js; matched in the page), the "Which card" tab lists them, and alerts.offer_steps says when one is about to end. It never
changes an amount: what came off or came back is written down as the purchase or the money back it was.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Q
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _

from apps.core import serials
from apps.core.templatetags.ui import money

from .models import Card, CardOffer, OfferKind

SOON = 7                         # "ends in 5 days" is worth showing in colour


@dataclass
class Live:
    offer: CardOffer
    cards: list                  # the cards it works on that can be used now
    today: date

    @property
    def left(self):
        """Days to its last one; None when it has none."""
        return (self.offer.until - self.today).days if self.offer.until else None

    @property
    def soon(self):
        return self.left is not None and self.left <= SOON

    @cached_property
    def what(self):
        """"10% cashback, up to ৳500"."""
        o = self.offer
        if o.kind in (OfferKind.OFF, OfferKind.BACK) and o.fixed:
            return (_("%(a)s off") if o.kind == OfferKind.OFF else _("%(a)s cashback")) % {"a": money(o.fixed)}
        if o.kind in (OfferKind.OFF, OfferKind.BACK):
            text = (_("%(r)s%% off") if o.kind == OfferKind.OFF else _("%(r)s%% cashback")) % {"r": f"{o.rate or 0:f}".rstrip("0").rstrip(".")}
            return text + (_(", up to %(a)s") % {"a": money(o.most)} if o.most else "")
        return str(o.get_kind_display())

    @property
    def terms(self):
        """What it asks for: "from ৳2,000 · Fridays only"."""
        return " · ".join(x for x in (_("on %(a)s or more") % {"a": money(self.offer.least)} if self.offer.least else "", self.offer.note) if x)

    @property
    def names(self):
        """The cards, in words."""
        if self.offer.bank_id:
            return _("every %(b)s card") % {"b": self.offer.bank.name}
        return self.offer.card.name

    def gain(self, amount):
        """What it saves on a purchase of `amount`: nothing below its least, or when it's no sum of money (a free meal, an EMI)."""
        o = self.offer
        if o.fixed and not (o.least and amount < o.least):
            return min(o.fixed, amount)
        if not o.rate or o.least and amount < o.least:
            return Decimal(0)
        got = (amount * o.rate / 100).quantize(Decimal("0.01"))
        return min(got, o.most) if o.most else got

    def js(self):
        o = self.offer
        return {"cards": [str(c.pk) for c in self.cards], "shop": o.shop, "what": self.what, "names": self.names, "terms": self.terms, "until": date_format(o.until, "j M") if o.until else "",
                "last": o.until.isoformat() if o.until else "", "rate": float(o.rate or 0), "fixed": float(o.fixed or 0), "most": float(o.most or 0), "least": float(o.least or 0)}


def live(user, today):
    """[Live] the offers on now that one of your cards can use, the soonest to end first."""
    rows = list(CardOffer.objects.filter(user=user).filter(Q(until__isnull=True) | Q(until__gte=today)).select_related("card", "bank"))
    if not rows:
        return []
    cards = [c for c in Card.objects.filter(user=user, is_active=True).order_by(*serials.first("name")) if c.usable]
    out = [Live(o, [c for c in cards if c.pk == o.card_id or o.bank_id and c.bank_id == o.bank_id], today) for o in rows]
    return [x for x in out if x.cards]


def over(user, today, shown):
    """The rest: ended, or on a card that isn't used any more. The latest first."""
    ids = {x.offer.pk for x in shown}
    rows = CardOffer.objects.filter(user=user).exclude(pk__in=ids).select_related("card", "bank")
    return sorted((Live(o, [], today) for o in rows), key=lambda x: x.offer.until or today, reverse=True)
