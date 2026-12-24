from django import forms
from django.utils.translation import gettext_lazy as _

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
