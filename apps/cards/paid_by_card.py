"""Paid with a credit card: a bazar purchase or an expense that went on one of your cards, written down once.

You write it where you always do (the bazar log, your expenses) and pick "Credit card" under "Paid with". The card
then gets its own "Bought with the card" record (CardEntry, kind SPEND), linked to it by `CardEntry.bazar` or
`CardEntry.expense`:

    the record you wrote     the one you change and delete; it counts as spent (bazar / the expense)
    the card's record        follows it on every save (card, amount, date, what it was), goes with it when it's
                             deleted (and comes back with Undo); it adds to what you owe, the bill, the limit and
                             points — but isn't counted as spent a second time (services.money_out_querysets)

The card's limit is checked as for any purchase on it (forms.over_limit): a card never goes over its limit.

Written down twice before this existed (once on the card, once as bazar or an expense)? `twins` finds them, and the
card record's page offers to link them (`link`), so they're one purchase, counted once.
"""
import json
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import Card, CardEntry, EntryKind

ME, CARD, MEMBER = "me", "card", "member"
TWIN_DAYS = 3          # the bank may post it a day or two after you bought it


def link_field(record):
    """The CardEntry field that points at this kind of record: "bazar" or "expense"."""
    return {"household.purchase": "bazar", "expense.expense": "expense"}[record._meta.label_lower]


def entry_of(record):
    """The card's record for `record` (None: not paid by card)."""
    if record is None or record.pk is None:
        return None
    return CardEntry.objects.filter(**{link_field(record): record}).select_related("card").first()


def note_for(record):
    """What the card's record says it was: the bazar's category and what was bought, or the expense's note."""
    if link_field(record) == "bazar":
        parts = [record.category.name if record.category_id else "", " ".join((record.description or "").split())]
    else:
        parts = [" ".join((record.note or "").split())]
    return " · ".join(p for p in parts if p)[:200]


def sync(record, card):
    """Make the card's record match `record` on `card` — or take it off the card (card None). Returns the entry."""
    field = link_field(record)
    entry = entry_of(record)
    if card is None:
        if entry is not None:
            entry.delete()
        return None
    if entry is None:
        entry = CardEntry(kind=EntryKind.SPEND, **{field: record})
    elif entry.amount != record.amount and entry.pk:
        entry.splits.all().delete()          # a split of the old amount no longer adds up
    entry.card, entry.amount, entry.date = card, record.amount, record.date
    note = note_for(record)
    if note or not entry.pk:
        entry.note = note
    if field == "expense":                   # your expense categories are the card's "What for?" too: card caps count it
        if entry.pk and entry.category_id != record.category_id:
            entry.splits.all().delete()
        entry.category_id = record.category_id
    entry.save()
    return entry


def twins(entry):
    """For a card purchase: bazar purchases and expenses of the same amount, a few days apart, that look like the same
    purchase written down twice — not paid by card, or (just written down) put on this same card as a new record."""
    from apps.expense.models import Expense
    from apps.household.models import Purchase

    if entry.kind != EntryKind.SPEND or entry.linked or entry.in_usd:
        return []
    near = {"amount": entry.amount, "date__gte": entry.date - timedelta(days=TWIN_DAYS), "date__lte": entry.date + timedelta(days=TWIN_DAYS)}
    free = Q(card_entry__isnull=True) | Q(card_entry__card=entry.card_id, card_entry__created_at__gt=entry.created_at)
    user = entry.card.user
    found = [("bazar", p) for p in Purchase.objects.filter(free, user=user, buyer__isnull=True, **near).select_related("category", "wallet")]
    found += [("expense", x) for x in Expense.objects.filter(free, user=user, **near).select_related("category", "wallet")]
    return sorted(found, key=lambda t: (abs((t[1].date - entry.date).days), -t[1].pk))[:3]


def older_twin(entry):
    """Just put on the card from a bazar purchase or an expense: an earlier purchase of the same amount on the same card,
    a few days apart and not linked to anything — maybe the same one, written on the card before."""
    return (CardEntry.objects.filter(card=entry.card_id, kind=EntryKind.SPEND, amount=entry.amount, usd__isnull=True,
                                     bazar__isnull=True, expense__isnull=True, repeat__isnull=True,
                                     date__gte=entry.date - timedelta(days=TWIN_DAYS), date__lte=entry.date + timedelta(days=TWIN_DAYS))
            .exclude(pk=entry.pk).order_by("-date", "-id").first())


def link(entry, record):
    """`entry` (on the card) and `record` (bazar or an expense) are one purchase: link them. A card record the purchase
    had made for itself goes (it was this one, twice); the purchase no longer comes out of a wallet (the card paid)."""
    field = link_field(record)
    made = entry_of(record)
    if made is not None and made.pk != entry.pk:
        made.delete()
    record.wallet = None
    record.save(update_fields=["wallet"])
    setattr(entry, field, record)
    if field == "expense" and record.category_id and not entry.splits.exists():
        entry.category_id = record.category_id
    entry.save()
    return entry


class PaidWithMixin:
    """"Paid with": you (cash or a wallet) — a credit card — (bazar) a family member. Choosing the card shows the cards
    with what's free on each; the wallet / family member pickers show only for their choice. Call `add_paid_with(user)`
    at the end of __init__, `check_paid_with(data)` in clean, and `save_card(record)` once the record is saved."""

    member_field = None            # "buyer" on the bazar form: a family member fronted it
    member_with_card = False       # …and may be named with a card too (it was their card, or they pay its bill)

    def add_paid_with(self, user):
        from .forms import card_choices
        from .services import free_limit

        self.card_entry = entry_of(self.instance)
        self.card_saved = self.card_twin = None
        self.card_removed = False
        cards = Card.objects.filter(user=user, is_active=True)
        if self.card_entry is not None:
            cards = (cards | Card.objects.filter(pk=self.card_entry.card_id)).distinct()
        cards = list(cards)
        choices = [(ME, _("I paid"))]
        if cards:
            choices.append((CARD, _("Card")))
        if self.member_field:
            choices.append((MEMBER, _("Family")))
        if len(choices) == 1:                # no cards, and no one else could have: nothing to ask
            self.alpine = ""
            return
        now = ME
        if self.card_entry is not None:
            now = CARD
        elif self.member_field and getattr(self.instance, f"{self.member_field}_id", None):
            now = MEMBER
        now = self.initial.get("paid_with") or now          # a copy of one paid by card starts on that card
        self.fields["paid_with"] = forms.ChoiceField(label=gettext_lazy("Paid with"), choices=choices, required=False, initial=now,
                                                     widget=forms.RadioSelect)
        self.fields["paid_with"].seg = "paid"
        if cards:
            today = timezone.localdate()
            exclude = self.card_entry.pk if self.card_entry else None
            self.free = {c.pk: free_limit(c, today, exclude) for c in cards}
            f = forms.ModelChoiceField(label=gettext_lazy("Which card?"), queryset=Card.objects.filter(pk__in=[c.pk for c in cards]),
                                       required=False, widget=forms.Select(attrs={"class": "form-input"}))
            f.choices = [("", _("Choose the card"))] + card_choices(cards, self.free)
            f.hide_optional = True
            f.show_when = "paid === 'card'"
            f.help_text = _("It goes on the card too, as a purchase — on its bill and its limit. Change or delete it here; the card follows.")
            self.fields["card"] = f
            if self.card_entry is not None:
                self.initial["card"] = self.card_entry.card_id
            elif not self.initial.get("card"):          # the card you used last time, ready if you pick "Credit card"
                last = (CardEntry.objects.filter(card__in=cards, card__is_active=True).filter(Q(bazar__isnull=False) | Q(expense__isnull=False))
                        .order_by("-created_at").values_list("card_id", flat=True).first())
                self.initial["card"] = last or (cards[0].pk if len(cards) == 1 else None)
        if "wallet" in self.fields:
            self.fields["wallet"].show_when = "paid === 'me'"
        if self.member_field and self.member_field in self.fields:
            self.fields[self.member_field].show_when = "paid === 'member' || paid === 'card'" if self.member_with_card else "paid === 'member'"
            self.fields[self.member_field].hide_optional = True
        if self.is_bound:
            now = self.data.get(self.add_prefix("paid_with")) or now
        self.alpine = json.dumps({"paid": now if now in dict(choices) else ME})
        order = list(self.fields)
        for name in ("paid_with", "card", "wallet", self.member_field):     # together, right after the amount and what for
            if name in order:
                order.remove(name)
        at = order.index(self.paid_after) + 1 if self.paid_after in order else 1
        order[at:at] = [n for n in ("paid_with", "card", "wallet", self.member_field) if n and n in self.fields]
        self.order_fields(order)

    paid_after = "amount"

    def paid_with_value(self, data):
        if "paid_with" not in self.fields:
            return ME
        paid = data.get("paid_with")
        if not paid:                         # not given (an older page): what the rest says
            paid = MEMBER if self.member_field and data.get(self.member_field) else ME
        return paid

    def check_paid_with(self, data):
        from .forms import over_limit

        paid = data["paid_with"] = self.paid_with_value(data)
        if paid != CARD:
            data["card"] = None
            if paid == ME and self.member_field:
                data[self.member_field] = None
            if paid == MEMBER:
                data["wallet"] = None
                if data.get(self.member_field) is None:
                    self.add_error(self.member_field, _("Pick who paid."))
            return data
        card = data.get("card")
        data["wallet"] = None                # the card paid: no wallet moved
        if self.member_field and not self.member_with_card:
            data[self.member_field] = None
        if card is None:
            self.add_error("card", _("Pick the card you paid with."))
            return data
        when, amount = data.get("date"), data.get("amount")
        if when and when > timezone.localdate():
            self.add_error("date", _("A card purchase can't be in the future — pick today or an earlier day."))
        elif when and amount and amount > 0:
            err = over_limit(card, amount, when, self.card_entry.pk if self.card_entry else None)
            if err:
                self.add_error("card", err)
        return data

    def save_card(self, record):
        """After the record is saved: put it on the card, change it there, or take it off. Says what happened."""
        card = self.cleaned_data.get("card") if self.cleaned_data.get("paid_with") == CARD else None
        if "paid_with" not in self.fields and self.card_entry is None:
            return None
        had = self.card_entry
        entry = sync(record, card)
        self.card_saved = entry
        self.card_removed = had is not None and entry is None
        self.card_twin = older_twin(entry) if entry is not None and had is None else None
        return entry

    def card_messages(self, request):
        """The words after saving: on which card it went, what's free there now — or that it came off the card."""
        from django.contrib import messages
        from django.urls import reverse

        from apps.core.templatetags.ui import money

        from .services import free_limit

        entry = self.card_saved
        if entry is not None:
            free = free_limit(entry.card, timezone.localdate())
            text = _("It's on %(card)s too.") % {"card": entry.card}
            if free is not None:
                text += " " + _("%(free)s is free on it now.") % {"free": money(max(free, Decimal(0)))}
            messages.info(request, text)
            if self.card_twin is not None:
                t = self.card_twin
                messages.warning(request, _("%(card)s already has a purchase of %(amount)s on %(date)s that isn't linked to anything. If it's "
                                            "this one, open it and link them — so the card counts it once.") % {
                    "card": entry.card, "amount": money(t.amount), "date": t.date.strftime("%d %b")},
                    extra_tags="go:" + reverse("card_entry_detail", args=[t.pk]))
        elif self.card_removed:
            messages.info(request, _("It's off the card now."))
