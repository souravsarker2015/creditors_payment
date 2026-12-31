import calendar
from datetime import timedelta

from django.db import models, transaction

from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from django.db.models import Sum, Q
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from apps.core.validators import above_zero


class CategoryColor(models.TextChoices):
    # The goals' six hues, so the palette stays one across the app.
    BLUE = "blue", _("Blue")
    ORANGE = "orange", _("Orange")
    GREEN = "green", _("Green")
    GOLD = "gold", _("Gold")
    PINK = "pink", _("Pink")
    TEAL = "teal", _("Teal")


class ExpenseCategory(models.Model):
    """Grouping for different types of expenses."""

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="expense_categories"
    )
    name = models.CharField(max_length=100, verbose_name=_("Name"))
    # An icon and a colour, as Money Lover and Wallet give each category, so a list is read at a glance.
    icon = models.CharField(_("Icon"), max_length=8, blank=True, default="",
                            help_text=_("An emoji, e.g. 🛒 for groceries. Leave empty to show the first letter."))
    color = models.CharField(_("Colour"), max_length=10, blank=True, default="", choices=CategoryColor.choices)
    is_active = models.BooleanField(
        default=True,
        help_text=_("Inactive records are hidden from lists and pickers but still count in totals."),
        verbose_name=_("Active"),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def label(self):
        """The name with its icon, for pickers."""
        return f"{self.icon} {self.name}" if self.icon else self.name

    @property
    def badge(self):
        """What the round badge shows: the icon, or the first letter."""
        return self.icon or (self.name[:1].upper() if self.name else "?")

    @property
    def total_expense(self):
        """Total spent in this category."""
        return (
            self.expenses.aggregate(total=Sum("amount"))["total"]
            or 0
        )


class Expense(models.Model):
    """A single expenditure record."""

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="expenses"
    )
    category = models.ForeignKey(
        ExpenseCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
        verbose_name=_("Category"),
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Amount"), validators=[above_zero])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               verbose_name=_("Wallet"))
    receipt = models.FileField(_("Receipt photo"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS,
                               help_text=_("Optional: a photo of the memo or receipt."))
    date = models.DateField(verbose_name=_("Date"))
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))
    created_at = models.DateTimeField(auto_now_add=True)
    recurring_source = models.ForeignKey(
        "RecurringExpense",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
    )

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"৳{self.amount} spent on {self.date}"


class Warranty(models.Model):
    """Something you bought that can be repaired or changed for free until a day: its receipt, where it's from, whom to call (warranties.py).
    Not spending by itself: `expense` or `entry` says which record it was, when there is one."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="warranties")
    name = models.CharField(_("What did you buy?"), max_length=120)
    bought_on = models.DateField(_("Bought on"))
    until = models.DateField(_("Last day of the warranty"))
    receipt = models.FileField(_("Photo of the receipt"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    file = models.FileField(_("Photo of the warranty card"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    shop_name = models.CharField(_("Shop or company"), max_length=120, blank=True, default="")
    phone = models.CharField(_("Phone for repairs"), max_length=30, blank=True, default="")
    price = models.DecimalField(_("Price"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[above_zero])
    serial_no = models.CharField(_("Serial or model number"), max_length=80, blank=True, default="")
    note = models.TextField(_("Note"), blank=True, default="")
    expense = models.ForeignKey(Expense, on_delete=models.SET_NULL, null=True, blank=True, related_name="warranties", verbose_name=_("Expense"))
    entry = models.ForeignKey("cards.CardEntry", on_delete=models.SET_NULL, null=True, blank=True, related_name="warranties", verbose_name=_("Card record"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("warranty"), _("warranties")
        ordering = ["until", "pk"]

    def __str__(self):
        return self.name


def _add_months(d, months):
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)


class RecurringFrequency(models.TextChoices):
    WEEKLY = "WEEKLY", _("Weekly")
    BIWEEKLY = "BIWEEKLY", _("Every 2 Weeks")
    MONTHLY = "MONTHLY", _("Monthly")
    QUARTERLY = "QUARTERLY", _("Every 3 Months")
    YEARLY = "YEARLY", _("Yearly")


# A page-load can catch up at most this many missed occurrences at once, so a
# very stale schedule (or a bad date) can't lock up a request generating
# hundreds of rows synchronously. Any remainder is picked up on the next visit.
RECURRING_CATCHUP_LIMIT = 60

# date.weekday(): Monday=0 ... Sunday=6. Bangladesh's weekend is Friday+Saturday.
WEEKEND_WEEKDAYS = {4, 5}


class RecurringExpense(models.Model):
    """A schedule that auto-creates Expenses on a cadence (e.g. monthly rent)."""

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="recurring_expenses"
    )
    category = models.ForeignKey(
        ExpenseCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recurring_expenses",
        verbose_name=_("Category"),
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Amount"), validators=[above_zero])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               verbose_name=_("Wallet"))
    frequency = models.CharField(max_length=10, choices=RecurringFrequency.choices, verbose_name=_("How often"))
    next_run_date = models.DateField(verbose_name=_("Next date"))
    start_date = models.DateField(_("Starts on"), null=True, blank=True)
    end_date = models.DateField(_("Ends on"), null=True, blank=True, help_text=_("Leave empty if it goes on. Nothing is created after this date."))
    skip_weekend = models.BooleanField(default=False, verbose_name=_("Skip weekends"))
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))
    is_active = models.BooleanField(default=True, verbose_name=_("Active"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["next_run_date"]

    def __str__(self):
        label = self.category.name if self.category else _("General")
        return f"{label} · {self.get_frequency_display()} · ৳{self.amount}"

    @property
    def has_ended(self):
        """Past its end date: nothing more will be created."""
        return bool(self.end_date and self.next_run_date and self.next_run_date > self.end_date)

    def _anchored_months(self, from_date, step):
        """Month-based steps stay on the start date's day: from the 31st, Jan 31 → Feb 28 → Mar 31 (not Mar 28)."""
        s = self.start_date
        if s and s.day > 28 and from_date.day == min(s.day, calendar.monthrange(from_date.year, from_date.month)[1]):
            months = (from_date.year - s.year) * 12 + from_date.month - s.month
            return _add_months(s, months + step)
        return _add_months(from_date, step)

    def _advance(self, from_date):
        if self.frequency == RecurringFrequency.WEEKLY:
            return from_date + timedelta(days=7)
        if self.frequency == RecurringFrequency.BIWEEKLY:
            return from_date + timedelta(days=14)
        if self.frequency == RecurringFrequency.MONTHLY:
            return self._anchored_months(from_date, 1)
        if self.frequency == RecurringFrequency.QUARTERLY:
            return self._anchored_months(from_date, 3)
        return self._anchored_months(from_date, 12)  # YEARLY

    def _effective_date(self, scheduled_date):
        """The actual date a charge lands on. The schedule stays anchored to `scheduled_date`
        (e.g. always the 24th) so periods don't drift; only the generated entry's date shifts."""
        if not self.skip_weekend:
            return scheduled_date
        while scheduled_date.weekday() in WEEKEND_WEEKDAYS:
            scheduled_date -= timedelta(days=1)
        return scheduled_date

    @property
    def next_effective_date(self):
        return self._effective_date(self.next_run_date)

    def generate_due_transactions(self, *, today=None):
        """Creates an expense for every missed occurrence up to today. Returns the count created."""
        if today is None:
            today = timezone.localdate()

        created = 0
        while self.is_active and created < RECURRING_CATCHUP_LIMIT:
            if self.end_date and self.next_run_date > self.end_date:
                break  # the schedule has ended
            effective_date = self._effective_date(self.next_run_date)
            if effective_date > today:
                break
            following = self._advance(self.next_run_date)
            with transaction.atomic():
                # Two pages opening together both find this date due: only the one that moves it on posts.
                if not RecurringExpense.objects.filter(pk=self.pk, next_run_date=self.next_run_date).update(
                        next_run_date=following, updated_at=timezone.now()):
                    self.refresh_from_db(fields=["next_run_date"])
                    break
                Expense.objects.create(
                    user=self.user,
                    category=self.category,
                    amount=self.amount,
                    date=effective_date,
                    note=self.note,
                    wallet=self.wallet,
                    recurring_source=self,
                )
            self.next_run_date = following
            created += 1

        return created


def generate_due_recurring_expense(user):
    """Catches up every active recurring expense schedule for this user. Returns the total transactions created."""
    today = timezone.localdate()
    due = RecurringExpense.objects.filter(
        user=user, is_active=True, next_run_date__lte=today
    ).select_related("category")
    total = 0
    for schedule in due:
        total += schedule.generate_due_transactions(today=today)
    return total
