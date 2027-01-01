from django import forms
from django.utils.translation import gettext_lazy as _
from django.urls import reverse_lazy
from .models import Shop, ShopCategory, Transaction
from apps.core import colornote, let_go, pay_to, people_categories, serials, theirs
from apps.core.first_entry import FirstEntryMixin
from apps.core.ledger_views import UniqueNameMixin
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.wallets.forms import WalletFieldMixin


class ShopCategoryForm(people_categories.NameForm, forms.ModelForm):
    """The + beside Category: a new category, by name."""

    class Meta:
        model = ShopCategory
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. Fish market, Tailor")})}


class ShopForm(FirstEntryMixin, serials.SerialFormMixin, UniqueNameMixin, forms.ModelForm):
    first_type = Transaction.PURCHASE
    first_words = (_("How much do you owe there now?"), _("What's on their list for you today. New purchases go on the shop's page."),
                   _("As of"), None,
                   _("The day you said you'd pay."))
    owner_related_name = "shops"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.business.core.audit import current_user

        user = self.instance.user if self.instance.user_id else current_user()
        people_categories.setup_field(self, ShopCategory, user, user.shops.all() if user and user.is_authenticated else None,
                                      reverse_lazy("shop_categories"), "shop_category")

    class Meta:
        model = Shop
        fields = ["name", "name_bn", "category", "phone", "due_date", "pay_to", "language", "note", "serial"]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": _("Shop Name")
            }),
            "category": forms.Select(attrs={
                "class": "form-input",
            }),
            "phone": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": _("Phone Number (optional)")
            }),
            "due_date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _("Select Date")}),
            "name_bn": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. রহিম স্টোর (optional)"), "lang": "bn"}),
            "note": colornote.widget(placeholder=_("Address or any additional details...")),
            "serial": serials.widget(),
            "pay_to": pay_to.widget(),
            "language": forms.Select(attrs={"class": "form-input"}),
        }
        help_texts = {
            "name_bn": _("Optional. Shown under the name, found by search, and in the Excel sheet and PDF."),
            "note": _("Colour any part of it — it shows the same in the Excel sheet and the PDF."),
            "serial": serials.HELP,
            "pay_to": pay_to.HELP,
            "language": theirs.HELP,
        }


class TransactionForm(WalletFieldMixin, forms.ModelForm):
    wallet_help = _("For a payment: the wallet you paid from. A purchase on credit doesn't move money.")

    class Meta:
        model = Transaction
        fields = ["transaction_type", "amount", "wallet", "date", "note", "receipt"]
        widgets = {
            "receipt": ReceiptInput(),
            "transaction_type": forms.Select(attrs={"class": "form-input"}),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _("Select Date")}),
            "note": forms.TextInput(attrs={"class": "form-input", "placeholder": _("What did you buy? (optional)")}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        let_go.trim(self)
        attach_viewer(self, "shop", _("See the memo"))
        if "receipt" in self.fields:
            self.fields["receipt"].help_text = _("Optional: a photo of the shop's memo (খাতা) for this entry.")

    def clean(self):
        data = super().clean()
        if data.get("transaction_type") == Transaction.PURCHASE:
            data["wallet"] = None   # bought on credit: no money moved yet
        return data
