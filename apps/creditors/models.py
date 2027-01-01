import datetime
from decimal import Decimal, ROUND_HALF_UP
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum, Q
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from apps.core import pay_to, serials, theirs
from apps.core.contact import Contact
from apps.core.loan_paper import LoanPaper
from apps.core.people_categories import PersonCategory
from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from apps.core.validators import above_zero

DUE_SOON_DAYS = 7


class InterestType(models.TextChoices):
    FIXED = "FIXED", _("Fixed Amount (One-Time)")
    MONTHLY = "MONTHLY", _("Monthly")
    QUARTERLY = "QUARTERLY", _("Every 3 Months")
    SEMI_ANNUAL = "SEMI_ANNUAL", _("Every 6 Months")
    YEARLY = "YEARLY", _("Yearly")


class InterestBasis(models.TextChoices):
    """For the periodic interest types (everything except FIXED), whether
    the per-period charge is a percentage of the outstanding balance or a
    flat amount repeated every period."""

    PERCENTAGE = "PERCENTAGE", _("Percentage")
    FIXED = "FIXED", _("Fixed Amount")


# Day-count convention for the period-rate estimate below: actual days
# elapsed over an approximate period length. This is an approximation —
# real loan agreements may use a different convention (e.g. calendar
# months) — so it's always presented to the user as an estimate, never as
# an authoritative figure.
INTEREST_PERIOD_DAYS = {
    InterestType.MONTHLY: Decimal(30),
    InterestType.QUARTERLY: Decimal(91),
    InterestType.SEMI_ANNUAL: Decimal(182),
    InterestType.YEARLY: Decimal(365),
}

# Natural-language period noun for sentences like "2% per {noun}" — distinct
# from InterestType's choice labels, which are phrased for a dropdown
# ("Every 3 Months") rather than a sentence ("per 3 months").
INTEREST_PERIOD_NOUN = {
    InterestType.MONTHLY: _("month"),
    InterestType.QUARTERLY: _("3 months"),
    InterestType.SEMI_ANNUAL: _("6 months"),
    InterestType.YEARLY: _("year"),
}


class DefaultCreditorCategory(models.TextChoices):
    """The categories everyone starts with. Each becomes a row of CreditorCategory (with this code), which the person can rename, hide or delete."""

    FAMILY = "FAMILY", _("Family")
    FRIEND = "FRIEND", _("Friend")
    BUSINESS_PARTNER = "BUSINESS_PARTNER", _("Business Partner")
    BANK = "BANK", _("Bank")
    MICROFINANCE = "MICROFINANCE", _("Microfinance")
    MONEYLENDER = "MONEYLENDER", _("Moneylender")
    SUPPLIER = "SUPPLIER", _("Supplier")
    LANDLORD = "LANDLORD", _("Landlord")
    UTILITY = "UTILITY", _("Utility")
    MEDICAL = "MEDICAL", _("Medical")
    EDUCATION = "EDUCATION", _("Education")
    OTHER = "OTHER", _("Other")



class CreditorCategory(PersonCategory):
    """One of a person's creditor categories: the starters, and any they add with the + beside the dropdown."""

    STARTERS = DefaultCreditorCategory

    class Meta(PersonCategory.Meta):
        verbose_name = _("Creditor category")
        verbose_name_plural = _("Creditor categories")
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="creditor_category_unique_name")]


class Creditor(models.Model):
    """A person you have borrowed money from."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="creditors")

    name = models.CharField(max_length=200, verbose_name=_("Name"))
    # The name written in Bangla ("রহিম উদ্দিন"): shown under the name, searched, and in the Excel sheet and the PDF
    name_bn = models.CharField(max_length=200, blank=True, default="", verbose_name=_("Name in Bangla"))
    serial = serials.field()                     # your own order, empty: as the list sorts (core/serials.py)
    category = models.ForeignKey(
        CreditorCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="creditors",
        verbose_name=_("Category"),
    )
    phone = models.CharField(max_length=20, blank=True, default="", verbose_name=_("Phone"))
    pay_to = pay_to.field()                     # their bKash or bank account (core/pay_to.py)
    language = theirs.field()                   # what goes to them is in it (core/theirs.py)
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))   # may colour parts of it: core/colornote.py
    due_date = models.DateField(
        null=True, blank=True, help_text=_("Next payment due date (optional)."),
        verbose_name=_("Due date"),
    )
    interest_type = models.CharField(
        max_length=16,
        choices=InterestType.choices,
        null=True,
        blank=True,
        help_text=_("How interest is charged (optional). Leave blank for interest-free debt."),
        verbose_name=_("Interest type"),
    )
    interest_basis = models.CharField(
        max_length=16,
        choices=InterestBasis.choices,
        null=True,
        blank=True,
        help_text=_("For Monthly/Every 3 Months/Every 6 Months/Yearly: charge a percentage of the balance, or a flat amount each period."),
        verbose_name=_("Interest basis"),
    )
    interest_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        help_text=_("Interest rate per period, %% — used when the basis is Percentage."),
        verbose_name=_("Interest rate"),
    )
    interest_fixed_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        help_text=_("A flat interest amount (৳) — used for a one-time Fixed Amount type, or a Fixed Amount basis charged every period."),
        verbose_name=_("Fixed interest amount"),
    )
    # Set through CreditorForm's "Count interest from" field (and reset to the
    # posting day by post_accrued_interest); empty means "from the first entry".
    interest_from = models.DateField(_("Interest counted from"), null=True, blank=True, editable=False)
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

            self.category = starting_category(CreditorCategory, self.user, self.user.creditors.all())
        super().save(*args, **kwargs)

    def get_category_display(self):
        """The category's name ("" for none) — the name the old fixed list gave this, kept for the pages and files that use it."""
        return self.category.label if self.category_id else ""

    # ── Computed properties ──────────────────────────

    @property
    def is_overdue(self):
        """True if there's an unpaid balance and the due date has passed."""
        if not self.due_date or self.remaining <= 0:
            return False
        return self.due_date < timezone.localdate()

    @property
    def is_due_soon(self):
        """True if there's an unpaid balance due within DUE_SOON_DAYS, but not yet overdue."""
        if not self.due_date or self.remaining <= 0 or self.is_overdue:
            return False
        return self.due_date <= timezone.localdate() + datetime.timedelta(days=DUE_SOON_DAYS)

    @property
    def total_borrowed(self):
        """Total amount borrowed from this creditor."""
        return (
            self.transactions.filter(transaction_type=Transaction.BORROW).aggregate(
                total=Sum("amount")
            )["total"]
            or 0
        )

    @property
    def total_paid(self):
        """Total amount repaid to this creditor."""
        return (
            self.transactions.filter(transaction_type=Transaction.REPAY).aggregate(
                total=Sum("amount")
            )["total"]
            or 0
        )

    @property
    def remaining(self):
        """Outstanding balance to this creditor."""
        return self.total_borrowed - self.total_paid

    @property
    def is_paid(self):
        """True if nothing is owed to this creditor."""
        return self.remaining <= 0

    @property
    def last_transaction_date(self):
        """Date of the most recent transaction (borrow or repay), if any."""
        last = self.transactions.order_by("-date", "-created_at").first()
        return last.date if last else None

    @property
    def interest_period_noun(self):
        """Natural-language period noun for sentences, e.g. '2% per month'.
        None for FIXED (period-less) or when no interest type is set."""
        return INTEREST_PERIOD_NOUN.get(self.interest_type)

    def _owed_spans(self):
        """[(what was owed, for how many days)] from when interest last started counting up to today."""
        rows = list(self.transactions.order_by("date", "created_at").values_list("date", "transaction_type", "amount"))
        if not rows:
            return []
        today = timezone.localdate()
        at = self.interest_from or rows[0][0]
        owed, spans = Decimal(0), []
        for when, kind, amount in rows:
            if when > today:
                break
            if when > at:
                spans.append((owed, (when - at).days))
                at = when
            owed += amount if kind == Transaction.BORROW else -amount
        if today > at:
            spans.append((owed, (today - at).days))
        return spans

    @property
    def accrued_interest(self):
        """Estimated interest owed right now, on top of the outstanding
        balance. Returns 0 if there's no interest type set or nothing
        outstanding.

        - Fixed Amount (One-Time): the configured flat amount, as-is,
          until it's posted (post_accrued_interest() clears it afterwards
          so the same one-off charge can't be posted twice).
        - Monthly / Every 3 Months / Every 6 Months / Yearly: a per-period
          charge — either rate% of the outstanding balance, or a flat ৳
          amount, per `interest_basis` — counted day by day on what was owed
          each day since interest was last posted, ÷ the period's approximate
          day count, so a partial period accrues a proportional amount and a
          repayment lowers the interest from then on without wiping what had
          already built up.

        This is a live estimate for display only — it is never added to
        the ledger automatically. Use post_accrued_interest() to formalize
        it.
        """
        principal = self.remaining
        if not self.interest_type or principal <= 0:
            return Decimal("0.00")

        if self.interest_type == InterestType.FIXED:
            if not self.interest_fixed_amount:
                return Decimal("0.00")
            return self.interest_fixed_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        period_days = INTEREST_PERIOD_DAYS[self.interest_type]
        spans = self._owed_spans()
        if self.interest_basis == InterestBasis.FIXED:
            if not self.interest_fixed_amount:
                return Decimal("0.00")
            days = sum(days for owed, days in spans if owed > 0)
            interest = self.interest_fixed_amount * days / period_days
        else:
            if not self.interest_rate:
                return Decimal("0.00")
            per_period = self.interest_rate / Decimal(100)
            interest = sum((owed * per_period * days / period_days for owed, days in spans if owed > 0), Decimal(0))
        return interest.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def balance_with_interest(self):
        """Outstanding principal plus today's estimated accrued interest."""
        return self.remaining + self.accrued_interest

    def post_accrued_interest(self):
        """Capitalizes today's accrued interest into the ledger as a BORROW
        transaction, so it starts counting toward the principal (and, for
        period-rate types, resets the accrual clock). Returns the posted
        Transaction, or None if there was nothing (worth) posting.

        Recomputes the amount itself rather than trusting a caller-supplied
        figure, so this is always in sync with the ledger at the moment
        it's called.
        """
        amount = self.accrued_interest
        if amount <= 0:
            return None
        transaction = self.transactions.create(
            transaction_type=Transaction.BORROW,
            amount=amount,
            date=timezone.localdate(),
            note=str(_("Accrued interest (posted)")),
        )
        self.interest_from = timezone.localdate()
        if self.interest_type == InterestType.FIXED:
            # A flat charge is a one-off — once posted, the creditor has no
            # interest terms left, so the type goes too. (Leaving the type set
            # with no amount made the Edit form refuse every later save.) The
            # posted transaction remains as the permanent record.
            self.interest_type = None
            self.interest_fixed_amount = None
        self.save(update_fields=["interest_from", "interest_type", "interest_fixed_amount"])
        return transaction


class Transaction(models.Model):
    """A single borrow or repayment event."""

    BORROW = "BORROW"
    REPAY = "REPAY"
    TYPE_CHOICES = [
        (BORROW, _("Borrowed")),
        (REPAY, _("Repaid")),
    ]

    creditor = models.ForeignKey(
        Creditor,
        on_delete=models.CASCADE,
        related_name="transactions",
        verbose_name=_("Creditor"),
    )
    transaction_type = models.CharField(
        max_length=10,
        choices=TYPE_CHOICES,
        default=BORROW,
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

        return label(self, "creditor")

    def __str__(self):
        return f"{self.get_transaction_type_display()} ৳{self.amount} — {self.creditor.name}"


class CreditorContact(Contact):
    """The day you told a creditor you'd pay them (core/contact.py)."""

    person = models.ForeignKey(Creditor, on_delete=models.CASCADE, related_name="contacts")

    class Meta(Contact.Meta):
        verbose_name = _("Promise to a creditor")
        verbose_name_plural = _("Promises to creditors")


class CreditorPaper(LoanPaper):
    """A paper both sign for what you borrowed from them (core/loan_paper.py)."""

    person = models.ForeignKey(Creditor, on_delete=models.CASCADE, related_name="papers")

    class Meta(LoanPaper.Meta):
        verbose_name, verbose_name_plural = _("Loan paper"), _("Loan papers")
