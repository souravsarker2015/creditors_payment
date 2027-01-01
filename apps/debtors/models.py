import datetime
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Sum, Q
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from apps.core import serials, theirs
from apps.core.contact import Contact
from apps.core.loan_paper import LoanPaper
from apps.core.people_categories import PersonCategory
from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from apps.core.validators import above_zero

DUE_SOON_DAYS = 7


class DefaultDebtorCategory(models.TextChoices):
    """The categories everyone starts with. Each becomes a row of DebtorCategory (with this code), which the person can rename, hide or delete."""

    FAMILY = "FAMILY", _("Family")
    FRIEND = "FRIEND", _("Friend")
    BUSINESS_PARTNER = "BUSINESS_PARTNER", _("Business Partner")
    CLIENT = "CLIENT", _("Client")
    EMPLOYEE = "EMPLOYEE", _("Employee")
    TENANT = "TENANT", _("Tenant")
    SHOPKEEPER = "SHOPKEEPER", _("Shopkeeper")
    SUPPLIER = "SUPPLIER", _("Supplier")
    STUDENT = "STUDENT", _("Student")
    MEDICAL = "MEDICAL", _("Medical")
    EDUCATION = "EDUCATION", _("Education")
    OTHER = "OTHER", _("Other")



class DebtorCategory(PersonCategory):
    """One of a person's debtor categories: the starters, and any they add with the + beside the dropdown."""

    STARTERS = DefaultDebtorCategory

    class Meta(PersonCategory.Meta):
        verbose_name = _("Debtor category")
        verbose_name_plural = _("Debtor categories")
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="debtor_category_unique_name")]


class Debtor(models.Model):
    """A person who owes you money."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="debtors")

    name = models.CharField(max_length=200, verbose_name=_("Name"))
    # The name written in Bangla ("রহিম উদ্দিন"): shown under the name, searched, and in the Excel sheet and the PDF
    name_bn = models.CharField(max_length=200, blank=True, default="", verbose_name=_("Name in Bangla"))
    serial = serials.field()                     # your own order, empty: as the list sorts (core/serials.py)
    category = models.ForeignKey(
        DebtorCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="debtors",
        verbose_name=_("Category"),
    )
    phone = models.CharField(max_length=20, blank=True, default="", verbose_name=_("Phone"))
    language = theirs.field()                   # what goes to them is in it (core/theirs.py)
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))   # may colour parts of it: core/colornote.py
    due_date = models.DateField(
        null=True, blank=True, help_text=_("Next expected repayment date (optional)."),
        verbose_name=_("Due date"),
    )
    reminded_on = models.DateField(_("Last reminded"), null=True, blank=True, editable=False)     # the day a reminder was last opened for them (overview/remind.py)
    is_active = models.BooleanField(
        default=True,
        help_text=_("Inactive ones are set aside: hidden from lists and left out of your totals. Their history is kept."),
        verbose_name=_("Active"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # A new one with no category starts in "Other", as the fixed list's default did.
        if self._state.adding and self.category_id is None and self.user_id:
            from apps.core.people_categories import starting_category

            self.category = starting_category(DebtorCategory, self.user, self.user.debtors.all())
        super().save(*args, **kwargs)

    def get_category_display(self):
        """The category's name ("" for none) — the name the old fixed list gave this, kept for the pages and files that use it."""
        return self.category.label if self.category_id else ""

    # ── Computed properties ──────────────────────────

    @property
    def is_overdue(self):
        """True if there's an outstanding balance and the due date has passed."""
        if not self.due_date or self.remaining <= 0:
            return False
        return self.due_date < timezone.localdate()

    @property
    def is_due_soon(self):
        """True if there's an outstanding balance due within DUE_SOON_DAYS, but not yet overdue."""
        if not self.due_date or self.remaining <= 0 or self.is_overdue:
            return False
        return self.due_date <= timezone.localdate() + datetime.timedelta(days=DUE_SOON_DAYS)

    @property
    def total_lent(self):
        """Total amount lent to this debtor."""
        return (
            self.transactions.filter(transaction_type=Transaction.LEND).aggregate(
                total=Sum("amount")
            )["total"]
            or 0
        )

    @property
    def total_received(self):
        """Total amount received (collected) from this debtor."""
        return (
            self.transactions.filter(transaction_type=Transaction.RECEIVE).aggregate(
                total=Sum("amount")
            )["total"]
            or 0
        )

    @property
    def remaining(self):
        """Outstanding balance this person owes you."""
        return self.total_lent - self.total_received

    @property
    def is_paid(self):
        """True if the debtor has paid everything back."""
        return self.remaining <= 0


class Transaction(models.Model):
    """A single lending or receiving event."""

    LEND = "LEND"
    RECEIVE = "RECEIVE"
    TYPE_CHOICES = [
        (LEND, _("Lent")),
        (RECEIVE, _("Received")),
    ]

    debtor = models.ForeignKey(
        Debtor,
        on_delete=models.CASCADE,
        related_name="transactions",
        verbose_name=_("Debtor"),
    )
    transaction_type = models.CharField(
        max_length=10,
        choices=TYPE_CHOICES,
        default=LEND,
        verbose_name=_("Type"),
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Amount"), validators=[above_zero])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               verbose_name=_("Wallet"))
    receipt = models.FileField(_("Receipt photo"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS,
                               help_text=_("Optional: a photo of the memo, slip or signed paper."))
    let_go = models.BooleanField(default=False, editable=False)       # nobody will pay this part: no money moved (core/let_go.py)
    date = models.DateField(verbose_name=_("Date"))
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def get_transaction_type_display(self):
        from apps.core.let_go import label

        return label(self, "debtor")

    def __str__(self):
        return f"{self.get_transaction_type_display()} ৳{self.amount} — {self.debtor.name}"


class DebtorContact(Contact):
    """A reminder you opened for them, or the day they said they'd pay (core/contact.py)."""

    person = models.ForeignKey(Debtor, on_delete=models.CASCADE, related_name="contacts")

    class Meta(Contact.Meta):
        verbose_name = _("Reminder or promise")
        verbose_name_plural = _("Reminders and promises")


class DebtorPaper(LoanPaper):
    """A paper both sign for what you lent them (core/loan_paper.py)."""

    person = models.ForeignKey(Debtor, on_delete=models.CASCADE, related_name="papers")

    class Meta(LoanPaper.Meta):
        verbose_name, verbose_name_plural = _("Loan paper"), _("Loan papers")


class SplitBill(models.Model):
    """A bill shared with others (split.py). You paid it: your own part is a spend and everyone else's is lent to them. One of them paid it:
    your part is a spend, borrowed from them. The bill itself is only what ties those records together."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="split_bills")
    title = models.CharField(_("What was it for?"), max_length=120)
    date = models.DateField(_("Date"))
    total = models.DecimalField(_("The whole bill"), max_digits=12, decimal_places=2, validators=[above_zero])
    mine = models.DecimalField(_("My part"), max_digits=12, decimal_places=2, default=0)
    people = models.PositiveSmallIntegerField(_("How many shared it"), default=2)
    payer = models.CharField(_("Who paid"), max_length=200, blank=True, default="")                 # empty: you
    paid_by = models.ForeignKey("creditors.Creditor", on_delete=models.SET_NULL, null=True, blank=True, related_name="split_bills", verbose_name=_("Creditor"))
    expense = models.ForeignKey("expense.Expense", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Expense"))
    borrowed = models.ForeignKey("creditors.Transaction", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Borrowed"))
    receipt = models.FileField(_("Photo of the bill"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    note = models.TextField(_("Note"), blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("shared bill"), _("shared bills")
        ordering = ["-date", "-pk"]

    def __str__(self):
        return self.title


class SplitShare(models.Model):
    """One person's part of a bill you paid."""

    bill = models.ForeignKey(SplitBill, on_delete=models.CASCADE, related_name="shares")
    debtor = models.ForeignKey(Debtor, on_delete=models.SET_NULL, null=True, blank=True, related_name="split_shares", verbose_name=_("Debtor"))
    name = models.CharField(_("Name"), max_length=200)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[above_zero])
    entry = models.ForeignKey(Transaction, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Entry"))

    class Meta:
        verbose_name, verbose_name_plural = _("share of a bill"), _("shares of bills")
        ordering = ["pk"]

    def __str__(self):
        return f"{self.name} ৳{self.amount}"


class Trip(models.Model):
    """Several people, many bills, each paid by whoever had the money at hand (trips.py). Nothing of it is in your own books until you
    finish it: then your part is a spend, and what's between you and the others goes to your debtors or creditors (TripRecord)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="trips")
    title = models.CharField(_("What do you call it?"), max_length=120)
    date = models.DateField(_("It starts on"))
    note = models.TextField(_("Note"), blank=True, default="")
    done_on = models.DateField(_("Finished on"), null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("trip"), _("trips")
        ordering = ["-date", "-pk"]

    def __str__(self):
        return self.title


class TripPerson(models.Model):
    """One on a trip; `me` is you. `heads`: how many they pay for when a bill is split equally (a family of three: 3)."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="people")
    name = models.CharField(_("Name"), max_length=200)
    me = models.BooleanField(_("It's me"), default=False)
    heads = models.PositiveSmallIntegerField(_("Counts as"), default=1, validators=[MinValueValidator(1), MaxValueValidator(20)])
    phone = models.CharField(_("Phone"), max_length=20, blank=True, default="")

    class Meta:
        verbose_name, verbose_name_plural = _("person on a trip"), _("people on trips")
        ordering = ["-me", "pk"]

    def __str__(self):
        return self.name

    @property
    def user_id(self):                             # whose own words the message is in (core/mywords.py)
        return self.trip.user_id


class TripBill(models.Model):
    """One thing paid for on a trip, by one of them."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="bills")
    title = models.CharField(_("What was it for?"), max_length=120)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[above_zero])
    date = models.DateField(_("Date"))
    payer = models.ForeignKey(TripPerson, on_delete=models.CASCADE, related_name="paid_bills", verbose_name=_("Who paid"))
    even = models.BooleanField(_("Split equally"), default=True)
    receipt = models.FileField(_("Photo of the bill"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)

    class Meta:
        verbose_name, verbose_name_plural = _("trip bill"), _("trip bills")
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.title} ৳{self.amount}"


class TripShare(models.Model):
    """One person's part of a trip's bill."""

    bill = models.ForeignKey(TripBill, on_delete=models.CASCADE, related_name="shares")
    person = models.ForeignKey(TripPerson, on_delete=models.CASCADE, related_name="shares", verbose_name=_("Person"))
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[above_zero])

    class Meta:
        verbose_name, verbose_name_plural = _("part of a trip's bill"), _("parts of trips' bills")
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["bill", "person"], name="trip_share_once")]

    def __str__(self):
        return f"{self.person} ৳{self.amount}"


class TripRecord(models.Model):
    """What finishing a trip wrote in your books: one of the three each. Opening the trip again deletes them."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="records")
    expense = models.ForeignKey("expense.Expense", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Expense"))
    lent = models.ForeignKey(Transaction, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Lent"))
    borrowed = models.ForeignKey("creditors.Transaction", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Borrowed"))

    class Meta:
        verbose_name, verbose_name_plural = _("trip record"), _("trip records")
        ordering = ["pk"]

    def __str__(self):
        return str(self.expense or self.lent or self.borrowed or self.pk)


class LentThing(models.Model):
    """Not money: a book, a drill, a charger somebody has of yours, or you have of theirs (things.py)."""

    LENT, BORROWED = "LENT", "BORROWED"
    WAYS = [(LENT, _("They have mine")), (BORROWED, _("I have theirs"))]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="lent_things")
    way = models.CharField(_("Who has it?"), max_length=8, choices=WAYS, default=LENT)
    thing = models.CharField(_("What is it?"), max_length=120)
    name = models.CharField(_("Who?"), max_length=200)
    phone = models.CharField(_("Phone"), max_length=20, blank=True, default="")
    since = models.DateField(_("Since"))
    due = models.DateField(_("Back by"), null=True, blank=True)
    back_on = models.DateField(_("Came back on"), null=True, blank=True)
    worth = models.DecimalField(_("What it's worth"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[above_zero])
    photo = models.FileField(_("Photo of it"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    note = models.TextField(_("Note"), blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("thing lent"), _("things lent")
        ordering = ["since", "pk"]

    def __str__(self):
        return f"{self.thing} · {self.name}"
