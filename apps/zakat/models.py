"""What the Zakat helper remembers between visits: today's gold and silver
prices, what you hold of each, and the lines you chose to count."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

GOLD_NISAB_G = Decimal("87.48")      # 7.5 tola
SILVER_NISAB_G = Decimal("612.36")   # 52.5 tola
RATE = Decimal("0.025")


class Basis(models.TextChoices):
    SILVER = "silver", _("Silver (52.5 tola) — the lower, safer line")
    GOLD = "gold", _("Gold (7.5 tola)")


class ZakatSettings(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="zakat_settings")
    basis = models.CharField(_("Nisab by"), max_length=6, choices=Basis.choices, default=Basis.SILVER)
    gold_price = models.DecimalField(_("Gold price per gram"), max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    silver_price = models.DecimalField(_("Silver price per gram"), max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    gold_grams = models.DecimalField(_("Gold you own (grams)"), max_digits=10, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    silver_grams = models.DecimalField(_("Silver you own (grams)"), max_digits=10, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    other_assets = models.DecimalField(_("Other savings & investments"), max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    other_debts = models.DecimalField(_("Other debts due now"), max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    farm_share = models.PositiveSmallIntegerField(_("Your share of the farm (%)"), default=100, validators=[MaxValueValidator(100)])
    skip = models.JSONField(default=list, blank=True, help_text="Keys of the automatic lines left out.")
    # the day you pay zakat each year (a lunar year of 354 days): reminders in the bell before it (services.reminder)
    zakat_on = models.DateField(_("Your next zakat day"), null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Zakat settings · {self.user}"


class ZakatPayment(models.Model):
    """Zakat you gave: an ordinary expense (its amount, wallet, date and note are the expense's, so it's counted once), kept
    here under the zakat day it was for. Deleting the expense deletes this with it, and Undo brings both back."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="zakat_payments")
    expense = models.OneToOneField("expense.Expense", on_delete=models.CASCADE, related_name="zakat")
    zakat_day = models.DateField(_("For the zakat day"), null=True, blank=True)
    due = models.DecimalField(_("Zakat worked out"), max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
                              help_text="What the helper said was due when the first part of it was given. 0: it hadn't been worked out.")

    class Meta:
        ordering = ["-expense__date", "-pk"]

    def __str__(self):
        return f"Zakat · {self.expense}"
