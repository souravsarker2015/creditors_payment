"""Looking after a card: a charge you told the bank is wrong, a card that's lost, how the limit has moved, and the
auto-debit written down for you.

  * A complaint (dispute): on a purchase, a bank charge or money taken out — when you told the bank, and their
    number for it. It stays on the bill (the bank counts it until it's settled); you're reminded every so many days
    (the admin's ServerSettings.card_dispute_days), and told when the bank's 30 days to answer are over (answer_by):
    then a letter to Bangladesh Bank is ready. “Money back for this” / “Got it back” closes it.
  * A charge made after the card was reported lost (after_loss) is the bank's to give back.
  * A lost card: blocked from a day. What's owed and its bills go on (the account is the same), but nothing suggests
    using it and its repeating purchases wait. When the new card comes, its number and date are changed in one go,
    and you're told which subscriptions need the new number.
  * Changes on a card (CardChange): the limit's ups and downs, blocks and new cards.
  * Auto-debit: the day after the pay-by day the payment is written down, when the account had enough. A bill is
    dealt with once (Card.auto_pay_done), so a payment you delete isn't written again.
  * Airport lounge visits (LoungeVisit): the free ones a card gives each calendar year, counted down.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.core.once import rows_of

from . import services as sv
from .models import LOUNGE_ANY, AutoPay, Card, CardChange, CardEntry, CardRepeat, DisputeResult, EntryKind, PayRoute

ZERO = Decimal(0)
DISPUTE_KINDS = (EntryKind.SPEND, EntryKind.CHARGE, EntryKind.CASH, EntryKind.MERCHANT)   # what the bank can have wrong
NEW_NUMBER_DAYS = 14          # after a new card: subscriptions that still need its number, this long
AUTO_PAY_DAYS = 7             # a bill whose pay-by day is longer ago than this isn't written down any more


# ── A charge you told the bank is wrong ──────────────────────────────────────

def dispute_days():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().card_dispute_days


def can_dispute(e):
    return e.kind in DISPUTE_KINDS and e.amount > 0


def open_disputes(user=None, card=None):
    """What the bank was told is wrong and hasn't settled, the oldest first."""
    qs = CardEntry.objects.filter(disputed_on__isnull=False, dispute_closed__isnull=True)
    qs = qs.filter(card=card) if card is not None else qs.filter(card__user=user)
    return qs.select_related("card", "card__bank").order_by("disputed_on", "pk")


def told_bank(e, on, ref=""):
    """Start a complaint (or change the open one's day and number)."""
    e.disputed_on, e.dispute_ref, e.dispute_closed, e.dispute_result = on, ref.strip()[:60], None, ""
    e.save(update_fields=["disputed_on", "dispute_ref", "dispute_closed", "dispute_result"])


def answer_days():
    """The days a bank has to explain a bill you objected to (circular 9 of March 2026, 10g). 0: not counted."""
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().card_answer_days


def answer_by(e, days=None):
    """The day the bank's answer has to be here, for an open complaint. None when there's none, or it isn't counted."""
    days = answer_days() if days is None else days
    return e.disputed_on + timedelta(days=days) if e.disputing and days else None


def after_loss(e):
    """The day the card was reported lost, when this was charged on it afterwards and before a new one came: the bank is liable for it
    (12g). None otherwise. A repeating purchase is yours, so it doesn't count."""
    if e.kind not in (EntryKind.SPEND, EntryKind.CASH, EntryKind.MERCHANT) or e.repeat_id:
        return None
    last = e.card.changes.filter(kind__in=(CardChange.LOST, CardChange.NEW), date__lt=e.date).order_by("-date", "-pk").first()
    return last.date if last and last.kind == CardChange.LOST else None


def back_url(e):
    """The refund form for this charge, filled in (saving it settles the complaint)."""
    return reverse("card_entry_add", args=[e.card_id, "refund"]) + (
        f"?refund_of={e.pk}" if e.kind == EntryKind.SPEND else f"?fee={e.pk}")


def settle(e, result, on):
    """It's over: the money came back, or the bank said the charge is right."""
    e.dispute_closed, e.dispute_result = on, result
    e.save(update_fields=["dispute_closed", "dispute_result"])


def forget_dispute(e):
    """Never told them after all: as if nothing was said."""
    e.disputed_on, e.dispute_ref, e.dispute_closed, e.dispute_result = None, "", None, ""
    e.save(update_fields=["disputed_on", "dispute_ref", "dispute_closed", "dispute_result"])


def got_back(e, on):
    """Money back was recorded for this charge: an open complaint about it is settled. True when there was one."""
    if not e.disputing:
        return False
    settle(e, DisputeResult.BACK, on)
    return True


# ── Lost or stolen ───────────────────────────────────────────────────────────

def subscriptions(card):
    """The repeating purchases charged to this card — each needs the new number."""
    return list(CardRepeat.objects.filter(card=card, is_active=True).order_by("name", "account"))


def block(card, on):
    """Blocked at the bank from this day. False when it was already."""
    with transaction.atomic():
        if not Card.objects.filter(pk=card.pk, lost_on__isnull=True).update(lost_on=on):
            return False
        card.lost_on = on
        CardChange.objects.create(card=card, kind=CardChange.LOST, date=on)
    return True


def found(card):
    """It turned up and the bank opened it again: the block is taken back, and its line in the history with it."""
    with transaction.atomic():
        on = card.lost_on
        if not Card.objects.filter(pk=card.pk, lost_on__isnull=False).update(lost_on=None):
            return False
        card.lost_on = None
        last = card.changes.filter(kind=CardChange.LOST, date=on).order_by("-pk").first()
        if last:
            last.delete()
    return True


def replaced(card, last4, expiry, on):
    """The new card came: its last 4 digits and date in place of the old ones, and the card works again."""
    with transaction.atomic():
        old = card.last4
        Card.objects.filter(pk=card.pk).update(lost_on=None, last4=last4 or old, expiry=expiry or card.expiry)
        card.lost_on, card.last4, card.expiry = None, last4 or old, expiry or card.expiry
        note = f"•••• {old} → •••• {card.last4}" if old and card.last4 != old else card.masked
        return CardChange.objects.create(card=card, kind=CardChange.NEW, date=on, note=note)


def new_number(card, today):
    """The new card of the last two weeks, while subscriptions may still have the old number: (CardChange, [CardRepeat])
    or None."""
    since = today - timedelta(days=NEW_NUMBER_DAYS)
    c = next((x for x in rows_of(card, "changes", card.changes.all) if x.kind == CardChange.NEW and since <= x.date <= today), None)
    subs = subscriptions(card) if c else []
    return (c, subs) if subs else None


# ── The limit's history ──────────────────────────────────────────────────────

def limit_changed(card, was, on):
    """Keeps a line when the limit isn't what it was."""
    if not was or not card.limit or was == card.limit:
        return None
    return CardChange.objects.create(card=card, kind=CardChange.LIMIT, date=on, limit_was=was, limit_now=card.limit)


@dataclass
class LimitStory:
    """The limit from the first line kept to now, in one sentence's worth of numbers."""
    first: Decimal
    now: Decimal
    since: object

    @property
    def pct(self):
        return int(round((self.now - self.first) * 100 / self.first)) if self.first else 0


def limit_story(card, changes=None):
    rows = [c for c in (changes if changes is not None else card.changes.all()) if c.kind == CardChange.LIMIT and c.limit_was]
    if not rows or not card.limit:
        return None
    first = min(rows, key=lambda c: (c.date, c.pk))
    return LimitStory(first.limit_was, card.limit, first.date)


# ── Auto-debit, written down ─────────────────────────────────────────────────

def start_auto_pay(card, today):
    """Auto-debit was just turned on: a bill whose pay-by day has gone wasn't taken by it, so it isn't written down."""
    b = sv.card_state(card, today).bill
    if b and b.due < today:
        card.auto_pay_done = b.date
        card.save(update_fields=["auto_pay_done"])


def record_auto_pay(user, today):
    """The bank's auto-debits that must have gone by now: each written down as a payment on its pay-by day, once a
    bill, when the account holds enough. Returns the payments made. Too little there: nothing is written (the bank
    couldn't take it), and the reminders go on saying the bill is late."""
    from .alerts import auto_pay

    made = []
    cards = (Card.objects.filter(user=user, is_active=True, auto_pay_write=True, auto_pay_wallet__isnull=False)
             .exclude(auto_pay=AutoPay.NONE).select_related("auto_pay_wallet"))
    for c in cards:
        b = sv.card_state(c, today).to_pay
        if not b or b.due >= today or b.due < today - timedelta(days=AUTO_PAY_DAYS):
            continue
        if c.auto_pay_done and c.auto_pay_done >= b.date:
            continue
        if c.auto_pay == AutoPay.MIN and b.paid >= b.min_due:
            continue                              # the minimum was paid by hand: the bank had nothing to take
        a = auto_pay(user, c, b)
        if a and a["full"] is False:
            a["amount"] = min(max(b.min_due - b.paid, ZERO), b.left)
        if not a or a["amount"] <= 0 or a["have"] < a["amount"]:
            continue
        with transaction.atomic():
            # claim the bill first (write first: two looks at once can't both write it)
            if not Card.objects.filter(pk=c.pk).filter(Q(auto_pay_done__isnull=True) | Q(auto_pay_done__lt=b.date)).update(auto_pay_done=b.date):
                continue
            made.append(CardEntry.objects.create(card=c, kind=EntryKind.PAY, route=PayRoute.DIRECT, wallet=c.auto_pay_wallet,
                                                 amount=a["amount"], date=b.due, note=_("Auto-debit")))
    return made


# ── Airport lounge visits ────────────────────────────────────────────────────

@dataclass
class Lounge:
    card: Card
    year: int
    visits: list = field(default_factory=list)       # this calendar year's, the newest first
    before: list = field(default_factory=list)       # older ones

    @property
    def any(self):
        """The card has no end to its free visits."""
        return self.card.lounge_free == LOUNGE_ANY

    @property
    def used(self):
        return sum(v.people for v in self.visits)

    @property
    def left(self):
        return max(self.card.lounge_free - self.used, 0)

    @property
    def extra(self):
        """Visits past the free ones: the bank charges these."""
        return 0 if self.any else max(self.used - self.card.lounge_free, 0)

    @property
    def dots(self):
        n = self.card.lounge_free
        return [] if self.any or n > 12 else [i < self.used for i in range(n)]


def lounge(card, today):
    """The card's lounge visits this year against its free ones. None when they aren't followed."""
    if not card.lounge_free:
        return None
    rows = list(card.lounge_visits.all())
    return Lounge(card, today.year, [v for v in rows if v.date.year == today.year], [v for v in rows if v.date.year != today.year])
