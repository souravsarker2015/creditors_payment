"""Your own serial numbers: the order you want your creditors, debtors, shops, wallets, cards, merchants, contributors and family members in,
on the page and in the Excel and PDF files.

`serial` is empty for everyone at first, and then nothing changes: the lists sort and count as they always did. As soon as one has a
number the list opens in that order (the ones without a number after them, as before), and "#" in the files is that number; the ones
without get the numbers after the highest, so no number is ever there twice. Another way of sorting can still be picked, and then "#"
simply counts.

Creditors, debtors and shops have a box for it on their own form too; the others (LISTS) only on "Set the order". Their models sort by it
(`first` in Meta.ordering), so the lists you pick from follow it as well.

One number belongs to one person. Giving someone a number that's taken moves that one, and those right behind it, down by one (make_room).
"""
from dataclasses import dataclass
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

LAST = 9999
BY_NUMBER = ("serial", gettext_lazy("My own order"))        # the way to sort, offered first once one has a number


def field():
    """The column, the same on every model that has an order."""
    return models.PositiveSmallIntegerField(gettext_lazy("Serial number"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(LAST)])


def first(*rest):
    """For Meta.ordering and order_by: your own order, then as it was (`rest`)."""
    return [models.F("serial").asc(nulls_last=True), *rest]


def widget():
    from django import forms

    return forms.NumberInput(attrs={"class": "form-input", "inputmode": "numeric", "min": 1, "max": LAST, "step": 1, "placeholder": gettext_lazy("e.g. 1")})


HELP = gettext_lazy("Where they come in your list, and in the Excel and PDF files. Leave it empty and the list stays as it is.")


def any_numbered(model, user):
    return model.objects.filter(user=user, serial__isnull=False).exists()


def make_room(model, user, number, but=None):
    """Frees `number`: whoever has it, and those right behind, move down by one. Returns the names moved."""
    taken = {s: (pk, name) for s, pk, name in
             model.objects.filter(user=user, serial__gte=number).exclude(pk=but).values_list("serial", "pk", "name")}
    moved = []
    while number in taken:
        moved.append((*taken[number], number + 1))
        number += 1
    for pk, _name, new in reversed(moved):
        model.objects.filter(pk=pk).update(serial=new)
    return [name for _pk, name, _new in moved]


def imported(person, raw):
    """A sheet's "Serial number" for someone just added: anything that isn't a number is left out; a taken one moves the others."""
    raw = (raw or "").strip().split(".")[0]
    if raw.isdigit() and len(raw) < 6 and 0 < int(raw) <= LAST:
        make_room(type(person), person.user, int(raw), but=person.pk)
        type(person).objects.filter(pk=person.pk).update(serial=int(raw))


def order_key(p):
    """For sorting: the numbered ones by their number, then the rest."""
    return (p.serial is None, p.serial or 0)


def numbers(rows):
    """"#" for each row, in the order given: its own number, or the next ones after the highest."""
    after = max((p.serial for p in rows if p.serial), default=0)
    out = []
    for p in rows:
        if p.serial:
            out.append(p.serial)
        else:
            after += 1
            out.append(after)
    return out


class SerialFormMixin:
    """For the form of one person: a number that's taken pushes the others down (said on the page: `pushed`)."""

    pushed = ()

    def make_room(self, user):
        number = self.cleaned_data.get("serial")
        if number and ("serial" in self.changed_data or not self.instance.pk):
            self.pushed = make_room(type(self.instance), user, number, but=self.instance.pk)

    def say(self, request, list_key):
        """After saving: who moved down; and a first number makes the list open in that order."""
        if "serial" in self.changed_data:
            request.session.pop(f"list_sort:{list_key}", None)
        if self.pushed:
            messages.info(request, ngettext("%(names)s moved down by one to make room.", "%(names)s moved down by one to make room.", len(self.pushed))
                          % {"names": ", ".join(self.pushed[:3]) + (" +%d" % (len(self.pushed) - 3) if len(self.pushed) > 3 else "")})


# ── "Set the order": everyone on one page ──

@dataclass(frozen=True)
class Listing:
    """One of the other lists, with what the page needs of a party_list.Side."""
    key: str
    model: type
    title: str
    list_url: str
    create_url: str
    amounts: object                   # user → {pk: the amount shown beside the name}
    session: str = ""                 # where its page keeps the way it's sorted: forgotten when the order is set
    after: str = ""                   # added to the address of the list, so it opens in this order

    @property
    def words(self):
        return {"title": self.title}

    @property
    def urls(self):
        return {"list": self.list_url, "create": self.create_url}


def _wallets():
    from apps.wallets.models import Wallet
    from apps.wallets.services import balances

    return Listing("wallets", Wallet, _("Wallets"), "wallet_list", "wallet_create", balances)


def _cards():
    from apps.cards.models import Card
    from apps.cards.services import states

    return Listing("cards", Card, _("My cards"), "card_list", "card_create", lambda user: {st.card.pk: st.owed for st in states(user, timezone.localdate())}, after="?sort=mine")


def _merchants():
    from apps.cards.models import Merchant
    from apps.cards.services import merchant_rows

    return Listing("merchants", Merchant, _("Merchants"), "card_merchants", "card_merchant_add",
                   lambda user: {r.merchant.pk: r.owed for r in merchant_rows(user, timezone.localdate())}, session="merchant_sort")


def _contributors():
    from apps.contributors.models import Contributor

    return Listing("contributors", Contributor, _("Contributors"), "contributor_list", "contributor_create",
                   lambda user: dict(Contributor.objects.filter(user=user).order_by().annotate(total=models.Sum("contributions__amount")).values_list("pk", "total")))


def _members():
    from apps.household.models import HouseholdMember

    return Listing("members", HouseholdMember, _("Family members"), "household_member_list", "household_member_create",
                   lambda user: {m.pk: m.balance_due for m in user.household_members.with_balances()}, session="member_sort")


LISTS = {"wallet": _wallets, "card": _cards, "merchant": _merchants, "contributor": _contributors, "member": _members}


def _side(kind):
    from . import party_list

    sides = {"creditor": party_list.creditors, "debtor": party_list.debtors, "shop": party_list.shops, **LISTS}
    if kind not in sides:
        raise Http404
    return sides[kind]()


def _people(request, side):
    """(everyone on that list, in its own order, {pk: amount})."""
    if isinstance(side, Listing):
        return list(side.model.objects.filter(user=request.user)), side.amounts(request.user)
    from .party_list import PartyList

    people = PartyList.everyone(request, side)
    return people, {p.pk: p.remaining_amt for p in people}


def save_all(model, user, wanted):
    """wanted: {pk: number or None}. Two with the same number: the later one gets the next free. Returns how many changed."""
    people = list(model.objects.select_for_update().filter(user=user))
    keep = {p.serial for p in people if p.pk not in wanted and p.serial}
    changed = []
    for p in sorted((p for p in people if p.pk in wanted), key=lambda p: (wanted[p.pk] is None, wanted[p.pk] or 0)):
        n = wanted[p.pk]
        while n is not None and n in keep:
            n += 1
        if n is not None:
            keep.add(n)
        if n != p.serial:
            p.serial = n
            changed.append(p)
    model.objects.bulk_update(changed, ["serial"])
    return len(changed)


def _wanted(post):
    out = {}
    for key, raw in post.items():
        if not key.startswith("n_") or not key[2:].isdigit():
            continue
        raw = raw.strip()
        out[int(key[2:])] = min(LAST, max(1, int(raw))) if raw.isdigit() and len(raw) < 7 else None
    return out


@login_required
def order_view(request, kind):
    """Tap them in the order you want, move one up or down, or type the numbers."""
    side = _side(kind)
    if request.method == "POST":
        with transaction.atomic():
            n = save_all(side.model, request.user, _wanted(request.POST))
        request.session.pop(getattr(side, "session", "") or f"list_sort:{side.key}", None)
        if not n:
            messages.info(request, _("Nothing changed: the order is as it was."))
        elif any_numbered(side.model, request.user):
            messages.success(request, _("Your order is saved. Every box you pick one from follows it too.") if side.key in ("wallets", "merchants") else
                             _("Your order is saved. The list and its Excel and PDF files follow it."))
        else:
            messages.success(request, _("The numbers are gone. The list is sorted the way it was before."))
        return redirect(reverse(side.urls["list"]) + (getattr(side, "after", "") if any_numbered(side.model, request.user) else ""))
    from .templatetags.ui import money

    people, amounts = _people(request, side)
    data = [{"pk": p.pk, "name": p.name, "bn": getattr(p, "name_bn", ""), "left": money(amounts.get(p.pk) or Decimal(0)), "off": not p.is_active, "n": p.serial} for p in people]
    return render(request, "core/serial_order.html", {
        "side": side, "words": side.words, "people": data, "list_url": reverse(side.urls["list"]), "last": LAST})
