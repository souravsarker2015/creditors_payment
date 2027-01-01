from django import forms

from apps.core import pay_to, theirs
from apps.core.ledger_views import UniqueNameMixin
from django.utils.translation import gettext_lazy as _
from apps.core.status import active_or_current
from .models import HouseholdCategory, HouseholdMember, Purchase, Settlement
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.wallets.forms import WalletFieldMixin
from apps.cards.paid_by_card import PaidWithMixin


class HouseholdCategoryForm(forms.ModelForm):
    class Meta:
        model = HouseholdCategory
        fields = ["name"]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": _("e.g. Vegetables, Fish, Groceries"),
            }),
        }


class HouseholdMemberForm(UniqueNameMixin, forms.ModelForm):
    owner_related_name = "household_members"

    class Meta:
        model = HouseholdMember
        fields = ["name", "color", "phone", "pay_to", "language", "note"]
        widgets = {
            "color": forms.RadioSelect,          # drawn as colour dots (partials/field.html: `swatches`)
            "name": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": _("Full Name"),
            }),
            "phone": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": _("Phone Number (optional)"),
            }),
            "note": forms.Textarea(attrs={
                "class": "form-input",
                "placeholder": _("Add any additional details..."),
                "rows": 3,
            }),
            "pay_to": pay_to.widget(),
            "language": forms.Select(attrs={"class": "form-input"}),
        }
        help_texts = {"pay_to": pay_to.HELP, "language": theirs.HELP}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["color"].swatches = True
        self.fields["color"].choices = [c for c in self.fields["color"].choices if c[0]]      # always one: none picked → chosen for them
        self.fields["color"].help_text = _("Shown with their name in the bazar list. One is picked for you; change it if you like.")


class PurchaseForm(PaidWithMixin, WalletFieldMixin, forms.ModelForm):
    wallet_help = _("The wallet you paid from. Leave it when someone else paid — you'll owe them instead.")
    member_field, paid_after = "buyer", "category"
    member_with_card = True        # "Who paid?" stays with a card: their card, or they pay its bill — it counts in their total

    class Meta:
        model = Purchase
        fields = ["amount", "date", "category", "buyer", "wallet", "description", "receipt"]
        widgets = {
            "receipt": ReceiptInput(),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _("Select Date")}),
            "category": forms.Select(attrs={"class": "form-input"}),
            "buyer": forms.Select(attrs={"class": "form-input"}),
            "description": forms.Textarea(attrs={
                "class": "form-input",
                "placeholder": _("What was bought (optional)..."),
                "rows": 2,
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        self.fields["category"].required = False
        self.fields["category"].empty_label = _("No category")
        self.fields["buyer"].required = False
        self.fields["buyer"].empty_label = _("No one in particular")
        self.fields["buyer"].help_text = _("Only pick someone if they paid with their own money — you'll owe it back to them.")
        self.fields["category"].quick_add = "household_category"
        self.fields["buyer"].quick_add = "household_member"
        if user:
            self.fields["category"].queryset = active_or_current(
                HouseholdCategory.objects.filter(user=user), self.instance.category_id
            )
            self.fields["buyer"].queryset = active_or_current(
                HouseholdMember.objects.filter(user=user), self.instance.buyer_id
            )
        attach_viewer(self, "bazar")
        if user:
            self.add_paid_with(user)
            if "paid_with" in self.fields:
                self.fields["buyer"].label = _("Who paid?")
                self.fields["buyer"].empty_label = _("Choose the family member")
                if "card" in self.fields:           # a card can be named with the member too: it counts in their total
                    self.fields["buyer"].help_text = _("Only pick someone if they paid with their own money — you'll owe it back to them. "
                                                       "With a card: pick them if it was their card or they pay its bill; leave it empty if you do.")
                if "wallet" in self.fields:
                    self.fields["wallet"].help_text = _("The wallet you paid from.")

    def clean(self):
        data = super().clean()
        if hasattr(self, "card_entry"):
            self.check_paid_with(data)
        if data.get("buyer"):
            data["wallet"] = None   # a member fronted it: your wallet didn't move
        return data


class SettlementForm(WalletFieldMixin, forms.ModelForm):
    class Meta:
        model = Settlement
        fields = ["amount", "wallet", "date", "note"]
        widgets = {
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _("Select Date")}),
            "note": forms.TextInput(attrs={"class": "form-input", "placeholder": _("Quick note...")}),
        }
