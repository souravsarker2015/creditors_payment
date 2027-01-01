"""Refunds to come: money a shop or the bank said it's sending back to a card, and that isn't there yet (RefundWait).

Something taken back to the shop, an order that was cancelled, the cashback of an offer: it takes days or weeks, and it's easily
forgotten. Nothing here is counted on the card: what you owe goes down only when the refund itself is written down. Until then
the app remembers who, how much and by when, and says so once the day has passed (alerts.care_steps), again every
ServerSettings.card_dispute_days. A complaint about a charge has its own place (care.py).

A wait is over when its refund came (`got`, the record on the card) or you gave up on it (`stopped_on`). The refund deleted:
it's waited for again.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.once import once
from apps.core.templatetags.ui import money

from .models import CardEntry, EntryKind, RefundWait, RefundWhy

ZERO = Decimal(0)
SOON = 3           # days before the day it should come: shown as close
OLD = 20           # of those that are over, shown on the page


def usual_days():
    """How long a refund usually takes (the admin's number): the day filled in for a new one."""
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().refund_days


@dataclass
class Wait:
    obj: RefundWait
    today: object
    found: CardEntry = None         # a refund of just that much, written down on that card since: is this it?

    @property
    def late(self):
        """Days past the day it should have come (0: not yet, or no day given)."""
        return max((self.today - self.obj.by).days, 0) if self.obj.by else 0

    @property
    def left(self):
        return (self.obj.by - self.today).days if self.obj.by and self.obj.by >= self.today else None

    @property
    def waited(self):
        return max((self.today - self.obj.asked_on).days, 0)

    @property
    def tone(self):
        return "warn" if self.late else "good" if self.found else "info"

    @property
    def came_url(self):
        """The refund's own form, filled in."""
        return reverse("card_entry_add", args=[self.obj.card_id, "refund"]) + f"?refund_wait={self.obj.pk}"

    @property
    def message(self):
        """What to send the shop (or tell the bank's customer care)."""
        o = self.obj
        v = {"a": money(o.amount), "d": date_format(o.asked_on, "j M"), "card": o.card.last4, "who": o.who}
        if o.why == RefundWhy.CASHBACK:
            text = _("Hello, I should get %(a)s cashback for my purchase of %(d)s at %(who)s. It hasn't come to my card yet.") % v
        else:
            text = _("Hello, you said on %(d)s that my %(a)s would be sent back to my card. It hasn't come yet.") % v
        if o.card.last4:
            text += " " + _("The card ends in %(card)s.") % v
        if o.ref:
            text += " " + _("The reference is %(r)s.") % {"r": o.ref}
        return text + " " + _("Could you tell me when it was sent, and the bank's reference number for it?")


def _refunds_like(rows):
    """{wait pk: a refund of that amount on that card since, that isn't tied to another wait}"""
    if not rows:
        return {}
    free = list(CardEntry.objects.filter(card__in={r.card_id for r in rows}, kind=EntryKind.REFUND, refund_wait__isnull=True, points_credit__isnull=True,
                                         date__gte=min(r.asked_on for r in rows)).order_by("date", "pk"))
    out = {}
    for r in rows:
        x = next((x for x in free if x.card_id == r.card_id and x.amount == r.amount and x.date >= r.asked_on), None)
        if x:
            out[r.pk] = x
            free.remove(x)
    return out


def waiting(user, today):
    """[Wait] what's still to come, the latest one first, then by the day it should come. Shared within a page: don't change them."""
    return once(("refund waits", user.pk, today), lambda: _waiting(user, today))


def _waiting(user, today):
    rows = list(RefundWait.objects.filter(card__user=user, got__isnull=True, stopped_on__isnull=True).select_related("card", "card__bank", "of"))
    like = _refunds_like(rows)
    return sorted((Wait(r, today, like.get(r.pk)) for r in rows), key=lambda w: (-w.late, w.obj.by or today + timedelta(days=999), w.obj.pk))


def on_card(user, today, card):
    return [w for w in waiting(user, today) if w.obj.card_id == card.pk]


def total(rows):
    return sum((w.obj.amount for w in rows), ZERO)


def over(user):
    """Those that came, or that you stopped waiting for: the newest first."""
    rows = RefundWait.objects.filter(card__user=user).exclude(got__isnull=True, stopped_on__isnull=True).select_related("card", "got")
    return sorted(rows, key=lambda r: (r.got.date if r.got else r.stopped_on, r.pk), reverse=True)[:OLD]


def from_entry(e):
    """What a new wait starts with, from the purchase that was taken back."""
    return {"card": e.card_id, "amount": e.amount, "who": (e.note or "")[:80]}


def settle(wait, entry):
    """Its refund is written down: the wait is over. → how much less came than they said (0: all of it)."""
    RefundWait.objects.filter(pk=wait.pk).update(got=entry, stopped_on=None)
    return max(wait.amount - entry.amount, ZERO)
