"""The same as before: what you record again and again, one tap to fill the form in with it (the chips over it).

Paying Karim ৳20,000 with the EBL card today as you did yesterday, or ৳5,000 to the same bKash: the card, who or where, the cut and the
amount are filled in from that record (?copy=<id>, "Record again"), dated today, to look over and save. Nothing is saved by the tap,
and saving checks the limit as always.

Shown: what was done most often in DAYS days, the latest first when even. Not what's entered by itself (a repeating purchase) or belongs
to another record (a bazar purchase or an expense paid by card), and not a card, merchant or wallet no longer in use.
"""
from dataclasses import dataclass
from datetime import timedelta

from django.urls import reverse

from .models import CardEntry, EntryKind

DAYS = 60
MOST = 4
LOOK = 200                       # the latest records looked through
KINDS = (EntryKind.MERCHANT, EntryKind.SPEND, EntryKind.CASH)


@dataclass
class Same:
    entry: CardEntry             # the latest one like it
    times: int
    url: str
    with_card: bool              # say which card (the form isn't one card's)

    @property
    def what(self):
        e = self.entry
        who = {EntryKind.MERCHANT: e.merchant, EntryKind.CASH: e.wallet}.get(e.kind)
        return who.name if who else e.note or (e.category.name if e.category_id else "") or e.get_kind_display()


def same(user, kind, today, card=None):
    """[Same]: up to MOST records of this kind to fill the form in with, on this card only when it's one card's form."""
    if kind not in KINDS:
        return []
    rows = CardEntry.objects.filter(card__user=user, card__is_active=True, card__lost_on=None, card__close_asked=None, kind=kind, date__gte=today - timedelta(days=DAYS), date__lte=today,
                                    repeat=None, bazar=None, expense=None).select_related("card", "merchant", "wallet", "category")
    if card is not None:
        rows = rows.filter(card=card)
    found = {}
    for e in rows.order_by("-date", "-pk")[:LOOK]:
        if (e.merchant and not e.merchant.is_active) or (e.wallet and not e.wallet.is_active) or (kind == EntryKind.MERCHANT and e.merchant is None):
            continue
        if kind == EntryKind.SPEND and not (e.note or e.category_id):
            continue                                        # nothing to know it by
        key = (e.card_id, e.merchant_id, e.wallet_id, e.route, e.category_id, " ".join(e.note.casefold().split()) if kind == EntryKind.SPEND else "", e.usd or e.amount, e.in_usd)
        found.setdefault(key, []).append(e)
    best = sorted(found.values(), key=lambda es: (-len(es), -es[0].date.toordinal(), -es[0].pk))[:MOST]
    base = reverse("card_entry_add", args=[card.pk, kind]) if card is not None else reverse("card_entry_new", args=[kind])
    return [Same(es[0], len(es), f"{base}?copy={es[0].pk}", card is None) for es in best]
