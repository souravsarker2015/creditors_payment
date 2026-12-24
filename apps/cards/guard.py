"""No card ever goes over its limit — whichever way a record changes.

Adding to a card is checked by the forms (forms.over_limit). This is the rest: a payment made smaller, moved to another
day or card, or deleted; “Not yet” about a merchant's payment; an EMI's fee; Undo of a deleted purchase whose room has been
used since; and two saves at the same moment. What decides is before against after: a change that leaves a card over its limit
AND further over than it was is refused, and nothing is changed. A card that is over already (the bank's own fee, a lowered
limit) can still be put right step by step.

  * within(cards, on): do the change inside it; OverLimit is raised, and everything rolled back, when it doesn't fit.
  * without(entry): why this record can't be deleted (an OverLimit), or None.

What the bank itself puts on the card — its charges, a balance matched to the bank's — is never refused: it happened. Those get a
warning with what to pay (over_now).

Days are looked at by their end, here and in the forms' check (services._points): which came first on one day, the payment or the
next purchase, isn't known.
"""
from contextlib import contextmanager
from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext as _

from . import services as sv
from .models import Card, CardEntry, EmiPlan, UsdMove

ZERO = Decimal(0)


class OverLimit(Exception):
    """The change would take `card` this much over its limit (`usd`: over its dollar part). str() is what to tell the person."""

    def __init__(self, card, over, usd=False):
        from apps.core.templatetags.ui import money
        from apps.core.templatetags.ui import usd as fmt_usd

        self.card, self.over, self.usd = card, over, usd
        self.amount = fmt_usd(over) if usd else money(over)
        if usd:
            text = _("Nothing was changed: the dollar part of %(card)s would go %(over)s over what it has. Something recorded later only fits because "
                     "of this. Change or delete that first.") % {"card": card, "over": self.amount}
        else:
            text = _("Nothing was changed: %(card)s would go %(over)s over its limit of %(limit)s. Something recorded later only fits because of "
                     "this. Change or delete that first.") % {"card": card, "over": self.amount, "limit": money(card.limit)}
        super().__init__(text)


def _free(card, on, exclude=None):
    """(taka free, dollars free) at the worst day's end from `on` to today; None where there's no limit."""
    today = timezone.localdate()
    pts = sv._points(card, min(on, today), exclude, today)
    taka = card.limit - max(sv._taka_used(card, p) for p in pts) if card.limit is not None else None
    dollars = None
    if card.has_usd and card.usd_convert:
        dollars = -max(sv._usd_used(card, p) for p in pts)
    elif card.has_usd and card.usd_limit is not None:
        dollars = card.usd_limit - max(sv._usd_used(card, p) for p in pts)
    return taka, dollars


def _refuse(card, before, after):
    for i, usd in ((0, False), (1, True)):
        if after[i] is not None and after[i] < 0 and (before[i] is None or after[i] < before[i]):
            return OverLimit(card, -after[i], usd)
    return None


def _ids(cards):
    return sorted({getattr(c, "pk", c) for c in cards if c is not None})


@contextmanager
def within(cards, on):
    """Everything done inside is kept only if none of `cards` (Card or pk) ends up (further) over its limit on any day from `on`."""
    ids = _ids(cards)
    with transaction.atomic():
        for pk in ids:                       # a write first: another save on the same card waits until this one is done
            Card.objects.filter(pk=pk).update(name=F("name"))
        before = {c.pk: _free(c, on) for c in Card.objects.filter(pk__in=ids)}
        yield
        for c in Card.objects.filter(pk__in=ids):           # read again: nothing remembered from before the change
            err = _refuse(c, before.get(c.pk, (None, None)), _free(c, on))
            if err:
                raise err


def without(entry):
    """Why this record can't go: the OverLimit its card would be left with. None when it can."""
    for c in Card.objects.filter(pk__in=_ids([entry.card_id, entry.from_card_id])):
        err = _refuse(c, _free(c, entry.date), _free(c, entry.date, exclude=entry.pk))
        if err:
            return err
    return None


def over_now(card):
    """How much the card is over its limit now, or None."""
    return sv.card_state(card, timezone.localdate()).over or None


def restoring(objects):
    """For Recently deleted (trash.services.GUARDS): the cards these records touch that are here now, held within their limits while the
    records are put back. A card coming back with its own records is left as it was."""
    back = {o.pk for o in objects if isinstance(o, Card)}
    cards, days = set(), []
    for o in objects:
        if isinstance(o, CardEntry):
            cards |= {o.card_id, o.from_card_id}
            days.append(o.date)
        elif isinstance(o, EmiPlan):
            cards.add(o.card_id)
            days.append(o.start)
        elif isinstance(o, UsdMove):
            cards.add(o.card_id)
            days.append(o.date)
    cards -= back | {None}
    return _putting_back(cards, min(days)) if cards else None


@contextmanager
def _putting_back(cards, on):
    from apps.trash.services import CannotRestore

    try:
        with within(cards, on):
            yield
    except OverLimit as exc:
        room = _("Not put back: its room on %(card)s has been used since, so the card would go %(over)s over its limit. Pay the card down or remove "
                 "something first — it stays here in Recently deleted.")
        raise CannotRestore(str(exc), room % {"card": exc.card, "over": exc.amount}) from exc
