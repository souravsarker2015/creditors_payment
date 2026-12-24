from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.validators import above_zero

from .models import ZakatSettings

NUM = {"class": "form-input", "inputmode": "decimal", "step": "any", "min": "0"}


class ZakatForm(forms.ModelForm):
    class Meta:
        model = ZakatSettings
        fields = ["basis", "gold_price", "silver_price", "gold_grams", "silver_grams", "other_assets", "other_debts", "farm_share", "zakat_on"]
        widgets = {
            "basis": forms.RadioSelect,
            "zakat_on": forms.DateInput(attrs={"class": "form-input datepicker", "autocomplete": "off"}, format="%Y-%m-%d"),
            **{f: forms.NumberInput(attrs={**NUM, "x-model.number": f}) for f in
               ("gold_price", "silver_price", "gold_grams", "silver_grams", "other_assets", "other_debts", "farm_share")},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zakat_on"].help_text = _("The day a full lunar year has passed since your wealth reached the nisab. You're reminded in the bell before it, every year.")
        self.fields["basis"].widget.attrs["x-model"] = "basis"
        for name, f in self.fields.items():
            if name != "basis":
                f.required = False          # empty means 0
            if name not in ("basis", "zakat_on") and self.instance.pk:
                value = getattr(self.instance, name)
                self.initial[name] = format(value.normalize(), "f") if hasattr(value, "normalize") else value

    def clean(self):
        data = super().clean()
        for name in self.fields:
            if name not in ("basis", "zakat_on") and data.get(name) in (None, ""):
                data[name] = 100 if name == "farm_share" else 0
        if "zakat_on" not in self.data and self.instance.pk:       # not on the page it came from: kept
            data["zakat_on"] = ZakatSettings.objects.filter(pk=self.instance.pk).values_list("zakat_on", flat=True).first()
        return data


class ZakatPaidForm(forms.Form):
    """“I've paid it”: how much, from which wallet and when — and for which zakat day."""
    amount = forms.DecimalField(label=_("How much did you give?"), max_digits=12, decimal_places=2, validators=[above_zero],
                                widget=forms.NumberInput(attrs={**NUM, "placeholder": "0.00"}))
    wallet = forms.ModelChoiceField(label=_("Paid from"), queryset=None, required=False, empty_label=_("Not from a wallet"),
                                    widget=forms.Select(attrs={"class": "form-input"}))
    date = forms.DateField(label=_("Date"), widget=forms.DateInput(attrs={"class": "form-input datepicker", "autocomplete": "off"}, format="%Y-%m-%d"))
    day = forms.ChoiceField(label=_("Zakat of"), widget=forms.Select(attrs={"class": "form-input"}))
    note = forms.CharField(label=_("Given to"), required=False, max_length=200,
                           widget=forms.TextInput(attrs={"class": "form-input", "autocomplete": "off", "placeholder": _("e.g. madrasa, a relative")}))
    done = forms.BooleanField(label=_("That's all of it — set my next zakat day a lunar year later"), required=False)

    def __init__(self, *args, user, days=(), can_finish=False, **kwargs):
        from django.utils.formats import date_format

        from apps.core.templatetags.ui import money
        from apps.wallets.models import Wallet
        from apps.wallets.services import balances

        super().__init__(*args, **kwargs)
        wallets = Wallet.objects.filter(user=user, is_active=True)
        if wallets.exists():
            held = balances(user)
            self.fields["wallet"].queryset = wallets
            self.fields["wallet"].label_from_instance = lambda w: f"{w.name} · {money(held.get(w.pk, w.opening_balance))}"
            default = wallets.filter(is_default=True).first()
            if default:
                self.initial.setdefault("wallet", default.pk)
        else:
            del self.fields["wallet"]
        if days:
            self.fields["day"].choices = [(d.isoformat(), date_format(d, "j M Y")) for d in days]
        else:
            del self.fields["day"]
        if not can_finish:
            del self.fields["done"]

    def clean_date(self):
        from django.utils import timezone

        d = self.cleaned_data["date"]
        if d > timezone.localdate():
            raise forms.ValidationError(_("Pick today or an earlier day."))
        return d
