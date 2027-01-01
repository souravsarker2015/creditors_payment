"""Banks' offers on their cards: 10% cashback at Shwapno up to ৳500, buy one get one at a restaurant, 0% EMI on a phone.

Saved by the person from the bank's SMS or app (CardOffer). While one is on, the purchase form says so when its shop is typed
(js; matched in the page), the "Which card" tab lists them, and alerts.offer_steps says when one is about to end. It never
changes an amount: what came off or came back is written down as the purchase or the money back it was.

Used: a purchase made with an offer is tied to it (CardEntry.offer: ticked on the form, or said afterwards), so the app knows how
much of it is used, of the most it gives in all or how many times (each month anew when `monthly`), and the cashback still to come.
What each one saved is worked out from the offer, so it's "about". Used up: not suggested any more, and no word before it ends.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core import serials
from apps.core.templatetags.ui import money

from .models import Card, CardEntry, CardOffer, EntryKind, OfferKind

SOON = 7                         # "ends in 5 days" is worth showing in colour
ASK_DAYS = 31                    # a purchase at its shop in the last month: "was it with this offer?"
ASK_MOST = 3
ZERO = Decimal(0)
PLAIN = re.compile(r"[^\w\u0980-\u09ff]+|_")
NO_SHOP = {"any", "all", "the", "and", "shop", "store", "online", "যেকোনো", "সব"}       # not a shop's name (the same words in entry_form.html)


def _words(text):
    return {w for w in PLAIN.sub(" ", unicodedata.normalize("NFC", str(text or "")).lower()).split()}


def at_shop(offer, note):
    """A word of the shop's name is in the purchase's note (as the purchase form looks for it)."""
    return any(len(w) >= 3 and w not in NO_SHOP for w in _words(offer.shop) & _words(note))


def saved(offer, amount):
    """About what one purchase of `amount` (what the card was charged) got from it. A discount was taken off already, so it's counted back."""
    if offer.fixed:
        return offer.fixed if offer.kind == OfferKind.OFF else min(offer.fixed, amount)
    if not offer.rate:
        return ZERO
    share = offer.rate / (100 - offer.rate) if offer.kind == OfferKind.OFF and offer.rate < 100 else offer.rate / 100
    got = (amount * share).quantize(Decimal("0.01"))
    return min(got, offer.most) if offer.most else got


@dataclass
class Use:
    """One purchase made with it."""
    entry: CardEntry
    got: Decimal
    wait: object = None          # its cashback, waited for (refunds.RefundWait) or come


@dataclass
class Live:
    offer: CardOffer
    cards: list                  # the cards it works on that can be used now
    today: date
    uses: list = field(default_factory=list)       # [Use] the newest first
    ask: list = field(default_factory=list)        # purchases at its shop that may have been with it

    @property
    def now(self):
        """The uses that count against its limits: this month's when it starts again each month, else all."""
        o, t = self.offer, self.today
        return [u for u in self.uses if (u.entry.date.year, u.entry.date.month) == (t.year, t.month)] if o.monthly else self.uses

    @property
    def got(self):
        return min(sum((u.got for u in self.now), ZERO), self.offer.total or Decimal("Infinity"))

    @property
    def saved_all(self):
        """About what it saved over all its time."""
        return sum((u.got for u in self.uses), ZERO)

    @property
    def rest(self):
        """What it can still give, by its "in all, at most". None: it has none."""
        return max(self.offer.total - self.got, ZERO) if self.offer.total else None

    @property
    def times_left(self):
        return max(self.offer.times - len(self.now), 0) if self.offer.times else None

    @property
    def ended(self):
        return bool(self.offer.until and self.offer.until < self.today)

    @property
    def used_up(self):
        return self.rest is not None and self.rest < 1 or self.times_left == 0

    @property
    def again(self):
        """Used up this month: the day it starts again, when it's still on then."""
        if not (self.offer.monthly and self.used_up):
            return None
        d = (self.today.replace(day=1) + timedelta(days=32)).replace(day=1)
        return d if self.offer.until is None or d <= self.offer.until else None

    @property
    def pct(self):
        """How much of it is used, for the bar. None: it has no end to it."""
        o = self.offer
        if o.total:
            return 100 if self.used_up else int(self.got * 100 / o.total)
        return min(int(len(self.now) * 100 / o.times), 100) if o.times else None

    @property
    def more(self):
        """This much more shopping gets the rest (a % offer with a most in all)."""
        o = self.offer
        if not self.rest or not o.rate or self.used_up:
            return None
        need = (self.rest * (100 if o.kind == OfferKind.BACK else 100 - o.rate) / o.rate).quantize(Decimal(1))
        return max(need, o.least or ZERO)

    @property
    def used_text(self):
        """How much of it is used, in words; "" when it isn't used yet and has no limits to follow."""
        o, n = self.offer, len(self.now)
        if self.used_up:
            return _("All used this month, again from %(d)s") % {"d": date_format(self.again, "j M")} if self.again else _("All used")
        if o.total and (n or not o.times):
            return (_("About %(g)s of %(t)s used this month") if o.monthly else _("About %(g)s of %(t)s used")) % {"g": money(self.got.quantize(Decimal(1))), "t": money(o.total)}
        if o.times:
            return (_("Used %(n)s of %(t)s times this month") if o.monthly else _("Used %(n)s of %(t)s times")) % {"n": n, "t": o.times}
        if not n:
            return ""
        text = ngettext("Used %(n)s time", "Used %(n)s times", n) % {"n": n}
        return text + (_(", about %(g)s saved") % {"g": money(self.got.quantize(Decimal(1)))} if self.got else "")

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
        """What it saves on a purchase of `amount`: nothing below its least, or when it's no sum of money (a free meal, an EMI); never more than is left of it."""
        o = self.offer
        got = saved(o, amount)
        if not got or o.least and amount + (got if o.kind == OfferKind.OFF else ZERO) < o.least:
            return ZERO
        return min(got, self.rest) if self.rest is not None else got

    def js(self):
        o = self.offer
        return {"id": o.pk, "off": o.kind == OfferKind.OFF, "rest": None if self.rest is None else float(self.rest), "used": self.used_text,
                "cards": [str(c.pk) for c in self.cards], "shop": o.shop, "what": self.what, "names": self.names, "terms": self.terms, "until": date_format(o.until, "j M") if o.until else "",
                "last": o.until.isoformat() if o.until else "", "rate": float(o.rate or 0), "fixed": float(o.fixed or 0), "most": float(o.most or 0), "least": float(o.least or 0)}


def live(user, today):
    """[Live] the offers on now that one of your cards can use, the soonest to end first."""
    rows = list(CardOffer.objects.filter(user=user).filter(Q(until__isnull=True) | Q(until__gte=today)).select_related("card", "bank"))
    if not rows:
        return []
    cards = [c for c in Card.objects.filter(user=user, is_active=True).order_by(*serials.first("name")) if c.usable]
    out = [Live(o, [c for c in cards if c.pk == o.card_id or o.bank_id and c.bank_id == o.bank_id], today) for o in rows]
    out = [x for x in out if x.cards]
    _fill(out)
    return out


def _fill(rows):
    """The purchases made with each, read together."""
    by = {x.offer.pk: x for x in rows}
    for e in CardEntry.objects.filter(offer__in=by, kind=EntryKind.SPEND).select_related("card").prefetch_related("refund_waits").order_by("-date", "-pk"):
        by[e.offer_id].uses.append(Use(e, saved(by[e.offer_id].offer, e.amount), next(iter(e.refund_waits.all()), None)))


def of_entry(user, e, today):
    """(the Live it was bought with or None, [Live] it may have been bought with) for a purchase's own page."""
    rows = [Live(o, [e.card], today) for o in CardOffer.objects.filter(user=user).filter(Q(card=e.card_id) | Q(bank__isnull=False, bank=e.card.bank_id)).select_related("card", "bank")]
    with_ = next((x for x in rows if x.offer.pk == e.offer_id), None)
    if with_ is None and e.offer_id:                         # the offer moved to another card since: still this one
        with_ = Live(e.offer, [e.card], today)
    if with_:
        _fill([with_])
        return with_, []
    return None, [x for x in rows if can_be(x.offer, e, today)]


def can_be(o, e, today):
    """May this purchase have been made with it? At its shop, on its days, for enough."""
    return (e.kind == EntryKind.SPEND and not e.offer_no and (o.until is None or e.date <= o.until) and e.date >= o.created_at.date() - timedelta(days=ASK_DAYS)
            and at_shop(o, e.note) and not (o.least and e.amount + saved(o, e.amount) < o.least))


def ask(user, rows, today):
    """Puts on each offer the purchases that may have been made with it, not said either way yet."""
    open_ = [x for x in rows if not x.used_up]
    if not open_:
        return
    cards = {c.pk for x in open_ for c in x.cards}
    for e in CardEntry.objects.filter(card__in=cards, kind=EntryKind.SPEND, offer__isnull=True, offer_no=False, date__gte=today - timedelta(days=ASK_DAYS), date__lte=today).exclude(note="").select_related("card").order_by("-date", "-pk"):
        x = next((x for x in open_ if len(x.ask) < ASK_MOST and e.card_id in {c.pk for c in x.cards} and can_be(x.offer, e, today)), None)
        if x:
            x.ask.append(e)


def use(e, offer):
    """Bought with this offer (None: with none, and not asked again)."""
    e.offer, e.offer_no = offer, offer is None
    e.save(update_fields=["offer", "offer_no"])


def over(user, today, shown):
    """The rest: ended, or on a card that isn't used any more. The latest first."""
    ids = {x.offer.pk for x in shown}
    rows = CardOffer.objects.filter(user=user).exclude(pk__in=ids).select_related("card", "bank")
    out = [Live(o, [], today) for o in rows]
    _fill(out)
    return sorted(out, key=lambda x: x.offer.until or today, reverse=True)
