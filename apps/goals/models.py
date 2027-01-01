from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from apps.core.validators import above_zero

from apps.income.models import WEEKEND_WEEKDAYS, RecurringFrequency


class GoalColor(models.TextChoices):
    # Same six hues as the charts, so a goal keeps its colour everywhere.
    BLUE = "blue", _("Blue")
    ORANGE = "orange", _("Orange")
    GREEN = "green", _("Green")
    GOLD = "gold", _("Gold")
    PINK = "pink", _("Pink")
    TEAL = "teal", _("Teal")


class SavingsGoal(models.Model):
    """A pot of money set aside for something. What's saved is exactly what
    was put in minus what was taken out — it isn't guessed from income and
    spending, and moving money into it isn't counted as an expense."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="savings_goals")
    name = models.CharField(_("Goal"), max_length=120)
    target_amount = models.DecimalField(_("Target amount"), max_digits=12, decimal_places=2, validators=[MinValueValidator(1)])
    target_date = models.DateField(
        _("Target date"), null=True, blank=True,
        help_text=_("Optional. With a date you'll see how much to save each month to make it."),
    )
    color = models.CharField(_("Colour"), max_length=10, choices=GoalColor.choices, default=GoalColor.BLUE)
    note = models.TextField(_("Note"), blank=True, default="")
    is_active = models.BooleanField(
        default=True, help_text=_("Archived goals are hidden from the main list; their history is kept."),
        verbose_name=_("Active"),
    )
    reached_at = models.DateField(null=True, blank=True, editable=False)
    is_jar = models.BooleanField(default=False, editable=False)       # the jar for the year's big costs (big_costs.py): one a person, its target follows them
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["target_date", "name"]

    def __str__(self):
        return self.name


class GoalEntry(models.Model):
    DEPOSIT = "DEPOSIT"
    WITHDRAW = "WITHDRAW"
    KIND_CHOICES = [(DEPOSIT, _("Add money")), (WITHDRAW, _("Take out"))]

    goal = models.ForeignKey(SavingsGoal, on_delete=models.CASCADE, related_name="entries", verbose_name=_("Goal"))
    kind = models.CharField(_("Type"), max_length=10, choices=KIND_CHOICES, default=DEPOSIT)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[MinValueValidator(1)])
    date = models.DateField(_("Date"))
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    is_auto = models.BooleanField(default=False, editable=False, help_text="Created by the goal's auto-save schedule.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def after_restore(self):
        """Put back from Recently deleted: the goal may be reached again."""
        from .services import sync_reached

        sync_reached(self.goal)

    @property
    def signed_amount(self):
        return self.amount if self.kind == self.DEPOSIT else -self.amount


class AutoSave(models.Model):
    """Recurring deposits into one goal (e.g. ৳5,000 on every salary day).

    Works like recurring income: deposits are posted when due, and any missed
    while the app wasn't opened are filled in next time. The schedule stays
    anchored to its dates, so a Friday that moves to Thursday doesn't drift
    the following ones. It never overfills a goal and stops once it's reached.
    """

    goal = models.OneToOneField(SavingsGoal, on_delete=models.CASCADE, related_name="autosave", verbose_name=_("Goal"))
    amount = models.DecimalField(_("Amount each time"), max_digits=12, decimal_places=2, validators=[MinValueValidator(1)])
    frequency = models.CharField(_("How often"), max_length=10, choices=RecurringFrequency.choices, default=RecurringFrequency.MONTHLY)
    next_run_date = models.DateField(_("Next deposit on"))
    start_date = models.DateField(_("Starts on"), null=True, blank=True)
    end_date = models.DateField(_("Ends on"), null=True, blank=True, help_text=_("Leave empty if it goes on. Nothing is created after this date."))
    skip_weekend = models.BooleanField(
        _("Move to the previous working day if it falls on a Friday or Saturday"), default=False,
    )
    is_active = models.BooleanField(default=True, verbose_name=_("Active"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.goal} · {self.get_frequency_display()} · ৳{self.amount}"

    @property
    def has_ended(self):
        """Past its end date: nothing more will be created."""
        return bool(self.end_date and self.next_run_date and self.next_run_date > self.end_date)

    def advance(self, d):
        import calendar

        from .services import add_months

        def months(step):
            st = self.start_date   # stay on the start date's day after short months
            if st and st.day > 28 and d.day == min(st.day, calendar.monthrange(d.year, d.month)[1]):
                return add_months(st, (d.year - st.year) * 12 + d.month - st.month + step)
            return add_months(d, step)

        return {
            RecurringFrequency.WEEKLY: lambda: d + timedelta(days=7),
            RecurringFrequency.BIWEEKLY: lambda: d + timedelta(days=14),
            RecurringFrequency.MONTHLY: lambda: months(1),
            RecurringFrequency.QUARTERLY: lambda: months(3),
        }.get(self.frequency, lambda: months(12))()

    def effective_date(self, d):
        while self.skip_weekend and d.weekday() in WEEKEND_WEEKDAYS:
            d -= timedelta(days=1)
        return d

    @property
    def next_effective_date(self):
        return self.effective_date(self.next_run_date)

    @property
    def per_month(self):
        """The schedule expressed as a monthly amount, to compare with the plan."""
        factor = {
            RecurringFrequency.WEEKLY: Decimal(52) / 12,
            RecurringFrequency.BIWEEKLY: Decimal(26) / 12,
            RecurringFrequency.MONTHLY: Decimal(1),
            RecurringFrequency.QUARTERLY: Decimal(1) / 3,
        }.get(self.frequency, Decimal(1) / 12)
        return self.amount * factor


# ── Samity (samity.py) ───────────────────────────────────────────────────────

class Samity(models.Model):
    """A savings group: everybody puts in the same each time. `turns`: each time one of them takes the whole pot, by turn or by lottery.
    `end`: it's kept by somebody and comes back to everyone at the end. What you put in and got are its entries; nothing else is a record."""

    TURNS, END = "turns", "end"
    KINDS = [(TURNS, _("Each time one takes the whole pot")), (END, _("It all comes back at the end"))]
    OFTEN = [(RecurringFrequency.WEEKLY, _("Every week")), (RecurringFrequency.BIWEEKLY, _("Every 2 weeks")), (RecurringFrequency.MONTHLY, _("Every month"))]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="samities")
    name = models.CharField(_("What do you call it?"), max_length=120)
    kind = models.CharField(_("How does it work?"), max_length=10, choices=KINDS, default=TURNS)
    amount = models.DecimalField(_("One share, each time"), max_digits=12, decimal_places=2, validators=[above_zero])
    shares = models.PositiveSmallIntegerField(_("How many shares are yours?"), default=1, validators=[MinValueValidator(1), MaxValueValidator(20)])
    frequency = models.CharField(_("How often"), max_length=10, choices=OFTEN, default=RecurringFrequency.MONTHLY)
    start_date = models.DateField(_("First payment on"))
    members = models.PositiveSmallIntegerField(_("How many times in all?"), null=True, blank=True, validators=[MinValueValidator(2), MaxValueValidator(520)])
    holder = models.CharField(_("Who keeps the money?"), max_length=120, blank=True, default="")
    phone = models.CharField(_("Their phone"), max_length=20, blank=True, default="")
    note = models.TextField(_("Note"), blank=True, default="")
    runs = models.BooleanField(_("I run this samity"), default=False, help_text=_("You collect from the others: tick who has paid each time, and remind those who haven't."))
    run_from = models.PositiveSmallIntegerField(_("Count who paid from payment number"), default=1, validators=[MinValueValidator(1)])
    is_active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("samity"), _("samities")
        ordering = ["-is_active", "name", "pk"]

    def __str__(self):
        return self.name


class SamityTurn(models.Model):
    """Whose turn one of the times is. Only what's known is written down."""

    samity = models.ForeignKey(Samity, on_delete=models.CASCADE, related_name="turns")
    number = models.PositiveSmallIntegerField(_("Turn"), validators=[MinValueValidator(1)])
    name = models.CharField(_("Who takes it"), max_length=120, blank=True, default="")
    mine = models.BooleanField(_("It's mine"), default=False)

    class Meta:
        verbose_name, verbose_name_plural = _("samity turn"), _("samity turns")
        ordering = ["number"]
        constraints = [models.UniqueConstraint(fields=["samity", "number"], name="samity_turn_once")]

    def __str__(self):
        return f"{self.number}. {self.name}"


class SamityEntry(models.Model):
    """Money you put into a samity, or got from it."""

    PAY, GET = "PAY", "GET"
    TYPES = [(PAY, _("I paid in")), (GET, _("I got the money"))]

    samity = models.ForeignKey(Samity, on_delete=models.CASCADE, related_name="entries")
    transaction_type = models.CharField(_("Type"), max_length=10, choices=TYPES, default=PAY)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[above_zero])
    turn = models.PositiveSmallIntegerField(_("For which turn"), null=True, blank=True)      # GET only
    more = models.BooleanField(_("The rest is still to come"), default=False)                 # GET only: this wasn't all of it
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Wallet"))
    receipt = models.FileField(_("Receipt photo"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS,
                               help_text=_("Optional: a photo of the memo, slip or signed paper."))
    date = models.DateField(_("Date"))
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("samity entry"), _("samity entries")
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.get_transaction_type_display()} ৳{self.amount}"


# ── The big costs of the year (big_costs.py) ─────────────────────────────────

class BigCost(models.Model):
    """Something big that has to be paid on a known day: Eid, school fees, insurance. `every`: when it comes again."""

    ONCE, HALF, YEAR, MOON = "", "half", "year", "moon"
    EVERY = [(YEAR, _("Every year")), (MOON, _("Every year by the moon (Eid)")), (HALF, _("Every 6 months")), (ONCE, _("Only this once"))]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="big_costs")
    name = models.CharField(_("What is it?"), max_length=120)
    amount = models.DecimalField(_("About how much"), max_digits=12, decimal_places=2, validators=[above_zero])
    date = models.DateField(_("When is the money needed?"))
    every = models.CharField(_("Does it come again?"), max_length=5, choices=EVERY, blank=True, default=YEAR)
    category = models.ForeignKey("expense.ExpenseCategory", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Category"))
    note = models.TextField(_("Note"), blank=True, default="")
    is_active = models.BooleanField(_("Active"), default=True)              # off: a one-time cost that's paid
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("big cost"), _("big costs")
        ordering = ["date", "name"]

    def __str__(self):
        return self.name


class BigCostPaid(models.Model):
    """One time a big cost was paid (or skipped: no amount)."""

    cost = models.ForeignKey(BigCost, on_delete=models.CASCADE, related_name="paid")
    due = models.DateField(_("Due date"))
    date = models.DateField(_("Date"))
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, null=True, blank=True)
    expense = models.ForeignKey("expense.Expense", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Expense"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("big cost paid"), _("big costs paid")
        ordering = ["-date", "-pk"]


class SamityMember(models.Model):
    """One of the others in a samity you run (samity_run.py). You aren't among them: your own part is the samity's `shares`."""

    samity = models.ForeignKey(Samity, on_delete=models.CASCADE, related_name="people")
    name = models.CharField(_("Name"), max_length=120)
    phone = models.CharField(_("Phone"), max_length=20, blank=True, default="")
    shares = models.PositiveSmallIntegerField(_("Shares"), default=1, validators=[MinValueValidator(1), MaxValueValidator(20)])

    class Meta:
        verbose_name, verbose_name_plural = _("samity member"), _("samity members")
        ordering = ["pk"]

    def __str__(self):
        return self.name

    @property
    def user_id(self):                             # whose own words the message is in (core/mywords.py)
        return self.samity.user_id


class SamityPaid(models.Model):
    """One member has paid one time's share. It's only a tick: their money isn't yours, so no wallet and no total knows of it."""

    member = models.ForeignKey(SamityMember, on_delete=models.CASCADE, related_name="paid")
    number = models.PositiveSmallIntegerField(_("Payment number"), validators=[MinValueValidator(1)])
    date = models.DateField(_("Date"))

    class Meta:
        verbose_name, verbose_name_plural = _("samity tick"), _("samity ticks")
        ordering = ["number", "pk"]
        constraints = [models.UniqueConstraint(fields=["member", "number"], name="samity_paid_once")]

    def __str__(self):
        return f"{self.member} #{self.number}"
