"""Check your balances: every wallet and credit card on one page. Type what each one really shows; what differs is put right.

Only what is typed is touched: an empty box leaves that one as it is. A difference is saved the same way as on the wallet's or the
card's own page (a wallet correction, a card "Balance corrected" record), so the history still adds up and either can be removed again.
`checked_on` on the wallet and the card says when each was last looked at, the same one included. When none has been for
ServerSettings.balance_check_days, the bell asks (notifications/sources.balances). One that had to be corrected in two of its last three
checks is asked about after half of that (sooner()).
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from apps.core.matched import past
from apps.core.templatetags.ui import money, signed_money

from .models import Adjustment, Wallet


@dataclass
class Row:
    key: str                 # "w5" or "c3": the name of its box
    thing: object            # the wallet or the card
    shown: Decimal           # what the app says: held in a wallet, owed on a card
    is_card: bool
    url: str
    missing: str             # where to write down what was forgotten, when the money is less (a card: when more is owed)
    field: object = None     # the form's box

    @property
    def often_off(self):
        p = past(self.thing)
        return bool(p and p.often_off)

    @property
    def days(self):
        on = self.thing.checked_on
        return (timezone.localdate() - on).days if on else None


def rows(user):
    from apps.cards.services import states

    from .services import balances

    held = balances(user)
    out = [Row(f"w{w.pk}", w, held.get(w.pk, w.opening_balance), False, reverse("wallet_detail", args=[w.pk]), reverse("expense_create") + f"?wallet={w.pk}")
           for w in Wallet.objects.filter(user=user, is_active=True)]
    out += [Row(f"c{st.card.pk}", st.card, st.owed, True, reverse("card_detail", args=[st.card.pk]), reverse("card_entry_add", args=[st.card.pk, "spend"]))
            for st in states(user, timezone.localdate()) if st.card.is_active]
    return out


def last_checked(user):
    """(the day any of them was last checked or, never, the day the first was added; whether it was ever checked), or None with nothing to check."""
    from apps.cards.models import Card

    dates, added = [], []
    for model in (Wallet, Card):
        for on, made in model.objects.filter(user=user, is_active=True).values_list("checked_on", "created_at"):
            dates.append(on)
            added.append(timezone.localtime(made).date())
    if not added:
        return None
    seen = [d for d in dates if d]
    return (max(seen), True) if seen else (min(added), False)


def overdue(user, today, every):
    """(day, ever checked) when nobody has looked for `every` days (0: never asks), or None."""
    last = last_checked(user) if every else None
    return last if last and today - last[0] >= timedelta(days=every) else None


def half(every):
    return max(every // 2, 1) if every else 0


def sooner(user, today, every):
    """The wallets and cards that were wrong again and again (matched.Past.often_off), once half of the days have gone by."""
    from apps.cards.models import Card

    if not every:
        return []
    return [x for model in (Wallet, Card)
            for x in model.objects.filter(user=user, is_active=True, checked_on__lte=today - timedelta(days=half(every)))
            if (p := past(x)) and p.often_off]


class CheckForm(forms.Form):
    """One box for each wallet and card, empty until something is typed."""

    def __init__(self, *args, rows, **kwargs):
        super().__init__(*args, **kwargs)
        for r in rows:
            self.fields[r.key] = forms.DecimalField(
                required=False, max_digits=12, decimal_places=2, label=r.thing.name,
                widget=forms.NumberInput(attrs={"class": "form-input", "inputmode": "decimal", "step": "0.01", "placeholder": _("It shows"), "x-model": "v"}))
            r.field = self[r.key]


@transaction.atomic
def _save(user, typed, today):
    """typed: {key: what it really shows}. Returns [(wallet or card, difference)] of those put right."""
    from apps.cards import match as cards
    from apps.cards.models import Card, CardEntry, EntryKind

    from . import match as wallets

    for model, letter in ((Wallet, "w"), (Card, "c")):                 # writing first: the balances read after are the last word
        model.objects.filter(user=user, pk__in=[int(k[1:]) for k in typed if k[0] == letter]).update(checked_on=today)
    fixed, put = [], {}
    for r in rows(user):
        diff = typed[r.key] - r.shown if r.key in typed else 0
        if not diff:
            continue
        if r.is_card:
            CardEntry.objects.create(card=r.thing, kind=EntryKind.ADJUST, amount=diff, date=today, note=_("Matched to the bank"))
        else:
            Adjustment.objects.create(wallet=r.thing, amount=diff, date=today, note=_("Checked"))
        fixed.append((r.thing, diff))
        put[r.key] = diff
    for r in rows(user):                                               # what each holds now is where its next check starts from
        if r.key in typed:
            (cards if r.is_card else wallets).keep(r.thing, today, put.get(r.key, 0))
    return fixed


@login_required
def check_view(request):
    from apps.accounts.models import ServerSettings
    from apps.cards.models import Card
    from apps.cards.views import _over_warning as over_warning

    every = rows(request.user)
    form = CheckForm(request.POST if request.method == "POST" else None, rows=every)
    if request.method == "POST" and form.is_valid():
        typed = {k: v for k, v in form.cleaned_data.items() if v is not None}
        if not typed:
            messages.info(request, _("Type what at least one of them shows, or tap “It's the same”."))
            return redirect("wallet_check")
        fixed = _save(request.user, typed, timezone.localdate())
        text = ngettext("%(n)s checked.", "%(n)s checked.", len(typed)) % {"n": len(typed)}
        if fixed:
            text += " " + _("Put right: %(what)s.") % {"what": ", ".join(f"{thing.name} {signed_money(diff)}" for thing, diff in fixed)}
        else:
            text += " " + _("All of it matches. Well kept!")
        messages.success(request, text)
        for thing, diff in fixed:                   # as on their own pages: a card over its limit is said at once
            if isinstance(thing, Card):
                over_warning(request, thing)
        return redirect("wallet_check")
    wallets, cards = [r for r in every if not r.is_card], [r for r in every if r.is_card]
    return render(request, "wallets/check.html", {
        "wallets": wallets, "cards": cards, "all": every, "form": form, "today": timezone.localdate(), "half": half(ServerSettings.current().balance_check_days),
        "done": sum(1 for r in every if r.days == 0),
        "held": money(sum((r.shown for r in wallets), Decimal(0))), "owed": money(sum((r.shown for r in cards), Decimal(0))),
    })
