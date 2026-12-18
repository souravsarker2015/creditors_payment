from django import forms
from django.utils.translation import gettext_lazy as _
from apps.core.status import active_or_current
from .models import RecurringFrequency, ExpenseCategory, Expense, RecurringExpense
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.core.schedule_forms import ScheduleDatesMixin
from apps.wallets.forms import WalletFieldMixin
from apps.cards.paid_by_card import PaidWithMixin


class ExpenseCategoryForm(forms.ModelForm):
    class Meta:
        model = ExpenseCategory
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. Groceries, Rent, Transport")})}


# Emoji people reach for most, offered as one-tap choices (Money Lover's icon grid).
CATEGORY_ICONS = ["🛒", "🍔", "🍚", "🐟", "☕", "🚌", "⛽", "🏠", "💡", "💧", "📱", "🌐", "💊", "🏥", "🎓", "📚",
                  "👕", "💇", "🎁", "🎉", "✈️", "🚗", "🔧", "🧾", "💳", "🏦", "👶", "🐄", "🕌", "🤲", "🎮", "🐾"]


def show_category_icons(field):
    """A category picker whose options carry their icon."""
    field.label_from_instance = lambda obj: obj.label


class CategoryForm(forms.ModelForm):
    """Adding or changing a category on its own page: name, icon and colour."""

    class Meta:
        model = ExpenseCategory
        fields = ["name", "icon", "color"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. Groceries, Rent, Transport")}),
            "icon": forms.TextInput(attrs={"class": "form-input", "placeholder": "🛒", "maxlength": "8"}),
            "color": forms.RadioSelect,
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["color"].choices = [("", _("None"))] + list(self.fields["color"].choices)[1:]

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if self.user and ExpenseCategory.objects.filter(user=self.user, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("You already have a category with this name."))
        return name

    def clean_icon(self):
        return self.cleaned_data["icon"].strip()


class ExpenseForm(PaidWithMixin, WalletFieldMixin, forms.ModelForm):
    paid_after = "category"

    class Meta:
        model = Expense
        fields = ["amount", "category", "wallet", "date", "note", "receipt"]  # the amount first, like every other entry form: it is what a person has in mind
        widgets = {
            "receipt": ReceiptInput(),
            "category": forms.Select(attrs={"class": "form-input"}),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _("Select Date")}),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": _("Expense details...")}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        if user:
            self.fields["category"].queryset = active_or_current(
                ExpenseCategory.objects.filter(user=user), self.instance.category_id
            )
        show_category_icons(self.fields["category"])
        self.fields["category"].empty_label = _("General (no category)")
        self.fields["category"].quick_add = "expense_category"
        attach_viewer(self, "expense")
        self.fields["category"].help_text = _("Missing one? Use + to add a category without leaving this form.")
        if user:
            self.add_paid_with(user)

    def clean(self):
        data = super().clean()
        if hasattr(self, "card_entry"):
            self.check_paid_with(data)
        return data


class RecurringExpenseForm(ScheduleDatesMixin, WalletFieldMixin, forms.ModelForm):
    class Meta:
        model = RecurringExpense
        fields = ["category", "amount", "wallet", "frequency", "start_date", "end_date", "next_run_date", "skip_weekend", "note"]
        labels = {
            "next_run_date": _("Next Occurrence"),
            "skip_weekend": _("Move to the previous working day if this date falls on a Friday or Saturday"),
        }
        help_texts = {
            "skip_weekend": _("Common for bank auto-debits. Only affects which date the entry is posted on — the schedule itself stays anchored to the original date."),
        }
        widgets = {
            "category": forms.Select(attrs={"class": "form-input"}),
            "frequency": forms.Select(attrs={"class": "form-input"}),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00", "min": "0.01", "step": "0.01"}),
            "next_run_date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _("Select Date")}),
            "skip_weekend": forms.CheckboxInput(attrs={"class": "form-checkbox"}),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": _("Optional note added to each generated entry...")}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        self.setup_schedule_dates()
        self.fields["frequency"].choices = [("", _("Choose how often…"))] + list(RecurringFrequency.choices)
        if user:
            self.fields["category"].queryset = active_or_current(
                ExpenseCategory.objects.filter(user=user), self.instance.category_id
            )
        show_category_icons(self.fields["category"])
        self.fields["category"].empty_label = _("General (no category)")
        self.fields["category"].quick_add = "expense_category"
        self.fields["category"].help_text = _("Missing one? Use + to add a category without leaving this form.")
        self.fields["category"].required = False

    def clean(self):
        return self.clean_schedule_dates(super().clean())

