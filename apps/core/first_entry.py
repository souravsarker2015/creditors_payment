"""Adding a creditor, a debtor or a shop with what's owed already, in one go: "How much did you borrow?" on the form of the person.

The amount is optional. Filled in, saving the person also writes their first entry (BORROW, LEND or PURCHASE), as if it had been typed on
their page. The wallet starts empty here: a debt from before the app moved no money in it. Only when adding; a person who is there already
gets entries on their own page.

The form is short: what matters is in front (FRONT), the rest is folded under "More" (partials/person_form.html).
"""
from decimal import Decimal

from django import forms
from django.core.validators import MinValueValidator
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

FRONT = ("name", "first_amount", "first_date", "first_wallet", "due_date", "phone", "category")


class FirstEntryMixin:
    """Put before forms.ModelForm. `first_type`: the entry it writes; `first_words`: (amount's label, its help, day's label, wallet's label or None, the due date's help)."""

    first_type = ""
    first_words = ("", "", "", None, "")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        label, hint, day, wallet, due = self.first_words
        self.fields["due_date"].help_text = due
        if self.instance.pk:
            return
        from apps.wallets.forms import _user_wallets
        from apps.business.core.audit import current_user

        self.fields["first_amount"] = forms.DecimalField(
            label=label, help_text=hint, required=False, max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))],
            widget=forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00", "inputmode": "decimal", "step": "0.01", "min": "0.01", "x-model": "first"}))
        self.fields["first_date"] = forms.DateField(
            label=day, required=False, initial=timezone.localdate, widget=forms.DateInput(attrs={"class": "form-input datepicker"}, format="%Y-%m-%d"))
        user = current_user()
        wallets = _user_wallets(user, None) if wallet and user is not None and user.is_authenticated else None
        if wallets is not None and wallets.exists():
            self.fields["first_wallet"] = forms.ModelChoiceField(
                wallets, label=wallet, required=False, empty_label=_("Not from a wallet"), widget=forms.Select(attrs={"class": "form-input"}),
                help_text=_("Just now? Pick the wallet, and its balance follows. An old one, from before you used the app? Leave it."))

    @property
    def front(self):
        return [self[n] for n in FRONT if n in self.fields]

    @property
    def rest(self):
        return [f for f in self if f.name not in FRONT]

    @property
    def rest_open(self):
        """Something under "More" is filled in, or needs another look."""
        return any(f.errors or (self.instance.pk and f.value() not in (None, "", False)) for f in self.rest)

    def save_first(self, person):
        """The first entry, if an amount was typed. `person` is saved already."""
        amount = self.cleaned_data.get("first_amount")
        if not amount:
            return None
        return person.transactions.create(transaction_type=self.first_type, amount=amount, wallet=self.cleaned_data.get("first_wallet"),
                                          date=self.cleaned_data.get("first_date") or timezone.localdate())
