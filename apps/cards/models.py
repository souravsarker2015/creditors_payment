"""Credit cards: what you owe on each card, its bills (statements), the money
you take out of it to bKash/Nagad/Rocket, how you pay it back, and every fee
on the way.

    Card          one credit card (UCB, EBL, DBBL… any bank). The number is
                  never stored — at most its last 4 digits, and only if you want.
    MfsFees       the charges of one mobile-banking wallet (bKash, Nagad,
                  Rocket… they are ordinary Wallets): paying a card bill
                  straight from it, or sending money to a bank account /
                  debit card first.
    CardEntry     one thing that happened on a card: money taken out to a
                  wallet (+ the card's fee), cash through a merchant, something
                  bought, a bank charge, a bill payment (+ its fee) — from a
                  wallet, from another card, or by a merchant — a refund, a
                  correction.
    EmiPlan       part of a card's balance turned into monthly installments.
    Merchant      a shop or agent you pay by card (QR / POS) to get cash: they
                  give it back, minus their cut, or pay one of your bills.
    MerchantReturn  money a merchant handed back, into one of your wallets — kept for a card bill, if you say so.
    ChargeCheck     a month's check: what a bank or a wallet really took, against the charge you saved.

What you owe on a card is never typed in after the start; it is worked out
(services.py) from the opening balance and the entries, the same way a
wallet's balance is. Money taken out to a wallet adds to that wallet, a bill
paid from a wallet takes the payment and its fee out of it. A bill paid from
another card moves the debt there (with its fee); a card never goes over its
limit (forms.py checks every day from the entry on).
"""
import unicodedata
from datetime import date, datetime, time
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.dates import MONTHS as MONTH_NAMES
from django.utils.translation import gettext_lazy as _, pgettext_lazy

from apps.core import serials, theirs
from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from apps.core.contact import Contact

MONTHS = list(MONTH_NAMES.items())
DAY = [MinValueValidator(1), MaxValueValidator(31)]
RATE = [MinValueValidator(0), MaxValueValidator(100)]
ZERO_AMOUNT = Decimal(0)


class _Named(models.Model):
    """A name you pick from a list you keep yourself, with a + beside the dropdown to add one."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(_("Name"), max_length=80)
    is_active = models.BooleanField(_("In use"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ["name"]

    def __str__(self):
        return self.name


class CardBank(_Named):
    """UCB, EBL, DBBL, City Bank… — the banks your cards are from."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_banks")
    # customer care (16236, +880 9612 016236…): saved once, then "Call now" wherever the app says to call the bank
    hotline = models.CharField(_("Customer care number"), max_length=30, blank=True, default="")
    # where complaints go: the letter about a wrong charge opens in the email app already addressed to it
    email = models.EmailField(_("Email for complaints"), blank=True, default="")
    # What this bank's statement PDF calls its figures, when the app was shown (bank_pdf.learn): {"total": "Total Payable Now", …}
    pdf_labels = models.JSONField(default=dict, blank=True, editable=False)
    # What this bank asks for turning a bill into EMI (emi_compare.Terms), kept from "Merchant or EMI?". No rate: not known
    emi_rate = models.DecimalField(_("EMI: interest a year"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE, editable=False)
    emi_flat = models.BooleanField(_("EMI: the rate is flat"), default=False, editable=False)
    emi_fee = models.DecimalField(_("EMI: processing fee, %"), max_digits=5, decimal_places=2, default=0, validators=RATE, editable=False)
    emi_fee_least = models.DecimalField(_("EMI: the fee is at least"), max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)], editable=False)

    class Meta(_Named.Meta):
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="card_bank_unique_per_user")]

    @property
    def tel(self):
        """The number for a tel: link — plain digits, with a leading + kept. Empty when there's no number."""
        n = "".join(str(unicodedata.digit(ch)) for ch in self.hotline if ch.isdigit())      # ১৬২৩৬ → 16236
        return ("+" + n if self.hotline.strip().startswith("+") else n) if n else ""


class CardNetwork(_Named):
    """Visa, Mastercard, American Express… — the kinds of card."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_networks")

    class Meta(_Named.Meta):
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="card_network_unique_per_user")]


DEFAULT_NETWORKS = ("Visa", "Mastercard", "American Express", "UnionPay", "JCB", "Diners Club")


class CardColor(models.TextChoices):
    BLUE = "blue", _("Blue")
    GREEN = "green", _("Green")
    PURPLE = "purple", _("Purple")
    RED = "red", _("Red")
    GOLD = "gold", _("Gold")
    TEAL = "teal", _("Teal")
    SLATE = "slate", _("Silver")
    BLACK = "black", _("Black")


class WaiveRule(models.TextChoices):
    ANY = "any", _("Either one is enough")
    ALL = "all", _("Both are needed")


class AutoPay(models.TextChoices):
    """The bank takes the bill from an account by itself on the pay-by day (auto-debit / standing instruction)."""
    NONE = "", pgettext_lazy("switch", "Off")
    MIN = "min", _("Minimum")
    FULL = "full", _("Whole bill")


class WaiveWindow(models.TextChoices):
    """Which 12 months the bank counts towards skipping the annual fee."""
    FEE_YEAR = "fee", _("The 12 months before the fee bill")
    CALENDAR = "year", _("January to December")


class BillCovers(models.TextChoices):
    """Which day a bill is counted up to. Most banks make the bill on the morning of the bill day (it comes by email /
    SMS) and count only up to the day before — something bought on the bill day goes on next month's bill. Some count
    the bill day itself too."""
    DAY_BEFORE = "before", _("Up to the day before the bill day")
    BILL_DAY = "day", _("Up to the bill day itself")


class Card(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cards")
    name = models.CharField(_("Card name"), max_length=80)
    bank = models.ForeignKey(CardBank, on_delete=models.SET_NULL, null=True, blank=True, related_name="cards", verbose_name=_("Bank"))
    network = models.ForeignKey(CardNetwork, on_delete=models.SET_NULL, null=True, blank=True, related_name="cards", verbose_name=_("Card type"))
    last4 = models.CharField(_("Last 4 digits"), max_length=4, blank=True, default="",
                             validators=[RegexValidator(r"^\d{4}$", _("Enter the last 4 digits only."))])
    expiry = models.CharField(_("Expires (MM/YY)"), max_length=5, blank=True, default="",
                              validators=[RegexValidator(r"^(0[1-9]|1[0-2])/\d{2}$", _("Write it like 08/28."))])
    limit = models.DecimalField(_("Credit limit"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    cash_limit = models.DecimalField(_("Cash / transfer limit"), max_digits=12, decimal_places=2, null=True, blank=True,
                                     validators=[MinValueValidator(0)])
    statement_day = models.PositiveSmallIntegerField(_("Bill (statement) day"), validators=DAY)
    due_day = models.PositiveSmallIntegerField(_("Pay-by day"), validators=DAY)
    bill_covers = models.CharField(_("The bill counts what you spend"), max_length=6, choices=BillCovers.choices, default=BillCovers.DAY_BEFORE)
    transfer_fee_rate = models.DecimalField(_("Fee to send money to bKash / Nagad"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    interest_rate = models.DecimalField(_("Interest a year"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    min_due_rate = models.DecimalField(_("Minimum payment"), max_digits=5, decimal_places=2, default=5, validators=RATE)
    min_due_floor = models.DecimalField(_("…but at least"), max_digits=12, decimal_places=2, default=500, validators=[MinValueValidator(0)])
    late_fee = models.DecimalField(_("Late fee"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    annual_fee = models.DecimalField(_("Annual fee"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    annual_fee_month = models.PositiveSmallIntegerField(_("Annual fee month"), choices=MONTHS, null=True, blank=True)
    # Many banks skip the annual fee when the card is used enough in the year before it (services.waiver counts it)
    waive_count = models.PositiveSmallIntegerField(_("Purchases a year that skip it"), null=True, blank=True,
                                                   validators=[MinValueValidator(1), MaxValueValidator(1000)])
    waive_spend = models.DecimalField(_("Spending a year that skips it"), max_digits=12, decimal_places=2, null=True, blank=True,
                                      validators=[MinValueValidator(1)])
    # With both targets: most banks in Bangladesh skip the fee when either is reached ("18 purchases or ৳3 lakh");
    # some ask for both. "all" stays the stored default (cards saved before this kept that meaning); a new card's
    # form starts on "any". And some banks count only purchases of at least so much (e.g. ৳500 each).
    waive_rule = models.CharField(_("With both targets"), max_length=3, choices=WaiveRule.choices, default=WaiveRule.ALL)
    waive_min = models.DecimalField(_("Smallest purchase that counts"), max_digits=12, decimal_places=2, null=True, blank=True,
                                    validators=[MinValueValidator(1)])
    waive_window = models.CharField(_("The bank counts"), max_length=4, choices=WaiveWindow.choices, default=WaiveWindow.FEE_YEAR)
    # Banks add VAT (15%) to the annual fee on the bill: counted in the pay plan and the reminders. Empty: the fee has it in already.
    fee_vat = models.DecimalField(_("VAT added to it"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    # The first year is often free: no fee is expected on a fee bill less than 12 months after the card was opened.
    opened_on = models.DateField(_("You got the card on"), null=True, blank=True)
    first_year_free = models.BooleanField(_("No annual fee in the first year"), default=False)
    # Airport lounge: how many free visits a calendar year (LoungeVisit counts them down). Empty: not followed; LOUNGE_ANY: no end to them.
    lounge_free = models.PositiveSmallIntegerField(_("Free airport lounge visits a year"), null=True, blank=True,
                                                   validators=[MinValueValidator(1), MaxValueValidator(99)])
    # Lost or stolen: blocked at the bank from this day until the new card comes (care.py). What's owed goes on as
    # before — the account is the same — but the card isn't suggested for anything, and repeating purchases wait.
    lost_on = models.DateField(_("Blocked on"), null=True, blank=True, editable=False)
    # Closing the card for good (closing.py): the day the bank was asked and its number for it, then the day it was closed.
    close_asked = models.DateField(_("Asked the bank to close it on"), null=True, blank=True, editable=False)
    close_ref = models.CharField(_("Their number for it"), max_length=60, blank=True, default="", editable=False)
    closed_on = models.DateField(_("Closed on"), null=True, blank=True, editable=False)
    # The dollar (USD) part of a dual-currency card: part of the same limit. What you spend in dollars × the card's
    # rate comes off the taka limit too (services.usd_state); each record keeps the rate it was made at.
    usd_limit = models.DecimalField(_("Dollar limit"), max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    usd_rate = models.DecimalField(_("Taka for 1 dollar"), max_digits=8, decimal_places=2, null=True, blank=True,
                                   validators=[MinValueValidator(Decimal("0.01"))])
    usd_opening = models.DecimalField(_("Dollars already owed when you start"), max_digits=10, decimal_places=2, default=0,
                                      validators=[MinValueValidator(0)])
    # Some dual-currency cards have no fixed dollar limit: you convert part of the taka limit to dollars yourself
    # (BDT → USD in the bank app), and back. Then the dollar part holds only what you converted (UsdMove), the taka
    # part is the limit less it, and nothing can be bought in dollars beyond it. usd_limit is then the most you may convert.
    usd_convert = models.BooleanField(_("I convert part of the limit to dollars myself (BDT ⇄ USD)"), default=False)
    # The bank's fee on each purchase in dollars (foreign / cross-border fee, with its VAT), in %: recorded with the
    # purchase as its own bank charge in dollars (ChargeType.FOREIGN), so the dollar part and the bill include it.
    usd_fee_rate = models.DecimalField(_("Fee on dollar purchases"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    # Reward points (services.points_state): earned on purchases — and on merchant (QR / POS) payments if the bank counts
    # them — at points_per for each ৳100, worth points_value taka each when used. points_opening: on the card at opening_date.
    points_per = models.DecimalField(_("Reward points for each ৳100 spent"), max_digits=6, decimal_places=2, null=True, blank=True,
                                     validators=[MinValueValidator(0)])
    points_value = models.DecimalField(_("Taka a point is worth"), max_digits=8, decimal_places=4, null=True, blank=True,
                                       validators=[MinValueValidator(0)])
    points_opening = models.PositiveIntegerField(_("Points on the card when you start"), default=0)
    points_on_qr = models.BooleanField(_("Merchant (QR / POS) payments earn points too"), default=True)
    # Points go after this many months, counted from the month they're earned (36: earned in Jan 2024, gone after 31 Dec
    # 2026); the oldest are used first. Empty: they never expire.
    points_expire_months = models.PositiveSmallIntegerField(_("Points last (months)"), null=True, blank=True,
                                                            validators=[MinValueValidator(1), MaxValueValidator(120)])
    # "Ask the bank for a higher limit": when you said you asked (or not now) — the nudge rests for half a year after.
    limit_nudged = models.DateField(_("Asked for a higher limit on"), null=True, blank=True)
    # …and really asked (limit_ask.py): when, and for how much, until the bank says yes or no.
    limit_asked = models.DateField(_("Asked the bank on"), null=True, blank=True)
    limit_asked_for = models.DecimalField(_("The limit you asked for"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    # How much of the limit is healthy to owe on the bill day (the day the bank reports it). Empty: the site's
    # default (ServerSettings.card_use_target, 30% unless the admin changed it). Above it, a reminder before the bill day.
    use_target = models.PositiveSmallIntegerField(_("Keep use under (%)"), null=True, blank=True,
                                                  validators=[MinValueValidator(1), MaxValueValidator(100)])
    use_alerts = models.BooleanField(_("Remind me before the bill day when it's over"), default=True)
    # Auto-debit: on the pay-by day the bank takes the minimum or the whole bill from this account by itself. The
    # reminders then say so and warn when the account holds too little (cards/alerts.py). auto_pay_write: the payment
    # is written down for you the day after (care.record_auto_pay) when the account had enough; auto_pay_done is the
    # last bill dealt with, so one you delete or change is never written again.
    auto_pay = models.CharField(_("The bank takes the bill by itself (auto-debit)"), max_length=4, choices=AutoPay.choices,
                                blank=True, default="")
    auto_pay_wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                        verbose_name=_("From the account"))
    auto_pay_write = models.BooleanField(_("Write the payment down for me the day after"), default=True)
    auto_pay_done = models.DateField(null=True, blank=True, editable=False)
    opening_balance = models.DecimalField(_("Already owed when you start"), max_digits=12, decimal_places=2, default=0)
    opening_date = models.DateField(_("As of"), default=date.today)
    color = models.CharField(_("Colour"), max_length=8, choices=CardColor.choices, default=CardColor.BLUE)
    is_active = models.BooleanField(_("In use"), default=True)
    note = models.TextField(_("Note"), blank=True, default="")
    checked_on = models.DateField(null=True, blank=True, editable=False)     # when you last matched it to the bank's app (wallets/check.py)
    matched = models.JSONField(null=True, blank=True, editable=False)        # what it owed then and its last records (core/matched.py)
    match_log = models.JSONField(default=list, blank=True, editable=False)    # its checks, newest first (core/matched.py): [{"day", "balance", "fixed"}]
    month_file = models.CharField(max_length=4, blank=True, default="", editable=False)     # "pdf" | "xlsx": comes with the monthly email (core/monthly_files.py)
    start_done = models.JSONField(default=list, blank=True, editable=False)   # its first month (first_month.py): the keys ticked; "x": not shown any more
    serial = serials.field()                     # your own order (core/serials.py)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_active", *serials.first("name")]
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="card_name_unique_per_user")]

    def __str__(self):
        return self.name

    @property
    def usable(self):
        """Something new can go on it: in use, not blocked, and the bank hasn't been asked to close it."""
        return self.is_active and not self.lost_on and not self.close_asked

    @property
    def masked(self):
        return f"•••• {self.last4}" if self.last4 else ""

    @property
    def has_usd(self):
        """A dual-currency card: it has a dollar part (its limit and the taka rate it's counted at)."""
        return bool(self.usd_rate)

    @property
    def annual_due(self):
        """The annual fee as it comes on the bill: with the VAT the bank adds. None without a fee."""
        if not self.annual_fee:
            return None
        return (Decimal(self.annual_fee) * (100 + Decimal(self.fee_vat or 0)) / 100).quantize(Decimal("0.01"))

    @property
    def usd_opening_taka(self):
        """The dollars owed at the start, in taka at the card's rate (they're on the card's limit from the start)."""
        return (self.usd_opening * self.usd_rate).quantize(Decimal("0.01")) if self.usd_opening and self.usd_rate else ZERO_AMOUNT


class CardChange(models.Model):
    """Something about the card itself that changed, kept as its history: the limit raised or lowered, the card
    blocked (lost, stolen), a new card with a new number, or the bank's rates and fees (`note`: rules.write_terms)."""
    LIMIT, LOST, NEW, TERMS, CLOSED = "limit", "lost", "new", "terms", "close"
    KINDS = ((LIMIT, _("Credit limit changed")), (LOST, _("Card blocked")), (NEW, _("New card")), (TERMS, _("The bank's rates or fees changed")),
             (CLOSED, _("Card closed for good")))

    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="changes")
    kind = models.CharField(_("What happened"), max_length=5, choices=KINDS, default=LIMIT)
    date = models.DateField(_("Date"), default=date.today)
    limit_was = models.DecimalField(_("Limit before"), max_digits=12, decimal_places=2, null=True, blank=True)
    limit_now = models.DecimalField(_("Limit after"), max_digits=12, decimal_places=2, null=True, blank=True)
    note = models.CharField(_("Note"), max_length=300, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = _("change on a card")

    def __str__(self):
        return f"{self.card} · {self.get_kind_display()} · {self.date}"

    @property
    def terms(self):
        """What changed, for a line about rates and fees: [rules.Term]."""
        from .rules import read_terms

        return read_terms(self.note) if self.kind == self.TERMS else []

    @property
    def worse(self):
        return any(t.worse for t in self.terms)

    @property
    def raised(self):
        return self.limit_was is not None and self.limit_now is not None and self.limit_now > self.limit_was

    @property
    def pct(self):
        """How much the limit went up (+) or down (−), in %."""
        return int(round((self.limit_now - self.limit_was) * 100 / self.limit_was)) if self.limit_was and self.limit_now is not None else None


class MfsFees(models.Model):
    """The charges of one mobile-banking wallet when it is used for a card."""

    wallet = models.OneToOneField("wallets.Wallet", on_delete=models.CASCADE, related_name="card_fees")
    bill_rate = models.DecimalField(_("Pay a card bill straight from it"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    pays_bills = models.BooleanField(_("Can pay card bills"), default=True)
    bank_rate = models.DecimalField(_("Send to a bank account / debit card"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    # The most it takes in, and sends out, in a day and a month (charges.limits). Empty: the admin's usual figures. Only warned about.
    day_limit = models.DecimalField(_("Most in a day"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    month_limit = models.DecimalField(_("Most in a month"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])

    def __str__(self):
        return str(self.wallet)


class MoveWay(models.TextChoices):
    """Where money moves to or from a mobile banking wallet, each with its own charge."""
    IN = "in", _("From a credit card")
    BILL = "bill", _("To a credit card bill")
    DEBIT = "debit", _("To a debit card")
    BANK = "bank", _("To a bank account")


class MoveFee(models.Model):
    """What moving money between cards and one mobile banking wallet costs (charges.py works the fee out).

    `bank`: only for that bank's cards — each bank has its own charge for each wallet; empty: every other card.
    `network`: only for that kind of card (Visa, Mastercard, Amex…) — of the bank, or of any bank when `bank` is empty.
    For a debit card or a bank account both are always empty: the wallet sets that charge."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="move_fees")
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.CASCADE, related_name="move_fees")
    way = models.CharField(max_length=6, choices=MoveWay.choices)
    bank = models.ForeignKey(CardBank, on_delete=models.CASCADE, null=True, blank=True, related_name="move_fees")
    network = models.ForeignKey(CardNetwork, on_delete=models.CASCADE, null=True, blank=True, related_name="move_fees")
    allowed = models.BooleanField(_("It can be done"), default=True)
    rate = models.DecimalField(_("Charge"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    fixed = models.DecimalField(_("Plus a fixed charge"), max_digits=9, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    minimum = models.DecimalField(_("At least"), max_digits=9, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    maximum = models.DecimalField(_("At most"), max_digits=9, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    # "1.49% or ৳100, whichever is lower, until ৳50,000 in the month": past it the most no longer holds
    cap_upto = models.DecimalField(_("“At most” holds until the month's total passes"), max_digits=12, decimal_places=2, null=True, blank=True,
                                   validators=[MinValueValidator(0)])
    free_upto = models.DecimalField(_("Free each month up to"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    vat = models.DecimalField(_("VAT on the charge"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    # An offer for some days ("free until 4 June"): this % instead of everything above
    offer_rate = models.DecimalField(_("Charge during the offer"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    offer_from = models.DateField(_("Offer from"), null=True, blank=True)
    offer_until = models.DateField(_("Offer until"), null=True, blank=True)
    interest_now = models.BooleanField(_("The bank charges interest from the first day"), default=False)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["wallet", "way", "bank", "network"]
        constraints = [              # an empty bank or type isn't "the same" to the database: each shape has its own
            models.UniqueConstraint(fields=["wallet", "way", "bank", "network"], name="move_fee_once_per_bank_type"),
            models.UniqueConstraint(fields=["wallet", "way", "bank"], condition=models.Q(network__isnull=True), name="move_fee_once_per_bank"),
            models.UniqueConstraint(fields=["wallet", "way", "network"], condition=models.Q(bank__isnull=True), name="move_fee_once_per_type"),
            models.UniqueConstraint(fields=["wallet", "way"], condition=models.Q(bank__isnull=True, network__isnull=True), name="move_fee_once_for_the_rest"),
        ]

    def __str__(self):
        who = " ".join(str(x) for x in (self.bank, self.network) if x is not None)
        return f"{self.wallet} · {self.get_way_display()}" + (f" · {who}" if who else "")


class MfsLink(models.Model):
    """The moment a card was added to a mobile banking wallet. Bangladesh Bank lets only a small amount go at first
    (ServerSettings.mfs_link_limit) until some hours have passed (mfs_link_hours) — charges.link_state."""

    card = models.ForeignKey("cards.Card", on_delete=models.CASCADE, related_name="mfs_links")
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.CASCADE, related_name="card_links")
    linked_at = models.DateTimeField(_("When you linked it"))

    class Meta:
        ordering = ["-linked_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["card", "wallet"], name="mfs_link_once")]

    def __str__(self):
        return f"{self.card} → {self.wallet}"


class ChargeCheck(models.Model):
    """One line of a month's charge check (charge_check.py): what a bank or a wallet really took for one way of moving money,
    from its statement or app, against what the saved charge gives. A line that isn't here hasn't been checked."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="charge_checks")
    month = models.DateField(_("Month"))                         # its first day
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.CASCADE, related_name="charge_checks")
    way = models.CharField(max_length=6, choices=MoveWay.choices)
    bank = models.ForeignKey(CardBank, on_delete=models.CASCADE, null=True, blank=True, related_name="charge_checks")    # from a card: whose card
    took = models.DecimalField(_("What they really took"), max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    should = models.DecimalField(_("By the saved charge"), max_digits=12, decimal_places=2, null=True, blank=True)      # that day; empty: not set
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-month", "wallet", "way"]
        constraints = [
            models.UniqueConstraint(fields=["user", "month", "wallet", "way", "bank"], name="charge_check_once_per_bank"),
            models.UniqueConstraint(fields=["user", "month", "wallet", "way"], condition=models.Q(bank__isnull=True), name="charge_check_once"),
        ]

    def __str__(self):
        return f"{self.wallet} · {self.get_way_display()} · {self.month:%Y-%m}"


MERCHANT_STATEMENT_DAYS = [(0, _("Never")), *[(d, str(d)) for d in range(1, 29)], (31, _("The last day of the month"))]


class TextVia(models.TextChoices):
    """How a merchant is reminded on their phone (merchant_text.py), when the admin has turned that way on."""
    SMS = "sms", _("SMS")
    WHATSAPP = "whatsapp", _("WhatsApp")


class Merchant(models.Model):
    """A shop or agent you pay by card (QR / POS) to get cash back: they hand the money over — less their
    cut — in cash, to bKash or your bank, or pay one of your card bills for you."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_merchants")
    name = models.CharField(_("Name"), max_length=80)
    phone = models.CharField(_("Phone"), max_length=20, blank=True, default="")
    # Reminders by email before the money they hold is needed (cards/merchant_mail.py): the days come from the admin
    # (ServerSettings.merchant_mail_*); each one goes once — `mail_sent` keeps {"<needed by>:<step>": day sent}.
    email = models.EmailField(_("Email"), blank=True, default="")
    mail_on = models.BooleanField(_("Email them a reminder before the money is needed"), default=True)
    mail_sent = models.JSONField(default=dict, blank=True, editable=False)
    # The same reminders on their phone (cards/merchant_text.py): sent by the app through the admin's SMS gateway or
    # WhatsApp account. `text_sent` keeps what went, like mail_sent.
    text_via = models.CharField(_("Remind them on their phone"), max_length=8, choices=TextVia.choices, blank=True, default="")
    text_sent = models.JSONField(default=dict, blank=True, editable=False)
    # The day you last opened a reminder for them yourself (overview/remind.py)
    reminded_on = models.DateField(_("Last reminded"), null=True, blank=True, editable=False)
    # Their monthly statement by email: empty = the admin's day (ServerSettings.merchant_statement_day, with the
    # reminders on), 0 = never, 1–28 or 31 (the month's last day) = their own day, even with the reminders off.
    statement_day = models.PositiveSmallIntegerField(_("Email them their statement every month"), null=True, blank=True,
                                                     choices=MERCHANT_STATEMENT_DAYS)
    # Their own page, opened with a secret link and no sign-in: what they still hold, "I've given it", "I need more time"
    # (cards/claims.py). The key is made when it's first needed; a new one ends the old link.
    link_on = models.BooleanField(_("Their own page"), default=True)
    link_key = models.CharField(max_length=40, blank=True, default="", editable=False, db_index=True)
    fee_rate = models.DecimalField(_("Their cut"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    # When that cut was agreed (services.merchant_rate): what they took on payments written down before it no longer counts as "their
    # last cut". Empty: never changed since they were added.
    cut_from = models.DateTimeField(null=True, blank=True, editable=False)
    # A cut they promised from a day to come ("1.25% from 1 January", lower_cut.py): both or neither. From that day it's their cut
    # (`agreed`) with nothing to run or save; the next one agreed takes its place.
    cut_next = models.DecimalField(_("The cut they promised"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    cut_next_from = models.DateField(_("From"), null=True, blank=True)
    # The most of your money they should hold at one time (risk.py). Empty: the admin's usual (ServerSettings.hold_most); 0: no limit.
    hold_most = models.DecimalField(_("The most they should hold at one time"), max_digits=12, decimal_places=2, null=True, blank=True,
                                    validators=[MinValueValidator(0)])
    is_active = models.BooleanField(_("In use"), default=True)
    language = theirs.field()                   # what goes to them is in it (core/theirs.py)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    serial = serials.field()                     # your own order (core/serials.py)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_active", *serials.first("name")]
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="card_merchant_unique_per_user")]

    def __str__(self):
        return self.name

    def agreed(self, day=None):
        """(the cut agreed with them, the moment it began or None) on `day` (today)."""
        if self.cut_next is not None and self.cut_next_from and self.cut_next_from <= (day or timezone.localdate()):
            return self.cut_next, timezone.make_aware(datetime.combine(self.cut_next_from, time.min))
        return self.fee_rate, self.cut_from

    @property
    def cut_now(self):
        return self.agreed()[0]

    @property
    def promised(self):
        """(the day, the cut) promised from a day still to come, or None."""
        return (self.cut_next_from, self.cut_next) if self.cut_next is not None and self.cut_next_from and self.cut_next_from > timezone.localdate() else None


class MerchantReturn(models.Model):
    """Money a merchant handed back to you, into one of your wallets (cash in hand, bank / debit card, bKash…)."""

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="returns", verbose_name=_("Merchant"))
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Into"))
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    date = models.DateField(_("Date"), default=date.today)
    # Kept for a card bill: it came out of a card, so the pay plan pays that bill with it before asking for more (held.py).
    # `for_card` empty: whichever bill comes first.
    for_bills = models.BooleanField(_("Kept for a card bill"), default=False)
    for_card = models.ForeignKey("cards.Card", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("For the bill of"))
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.merchant} · {self.amount}"


class MerchantContact(Contact):
    """A reminder you opened for a merchant (core/contact.py)."""

    person = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="contacts")

    class Meta(Contact.Meta):
        verbose_name = _("Reminder to a merchant")
        verbose_name_plural = _("Reminders to merchants")


class ClaimHow(models.TextChoices):
    CASH = "cash", _("In cash")
    BANK = "bank", _("To the bank or debit card")
    MOBILE = "mobile", _("bKash, Nagad, Rocket…")
    BILL = "bill", _("Paid a card bill")


def claim_photo_path(claim, filename):
    import uuid

    return f"receipts/{claim.merchant.user_id}/claim-{uuid.uuid4().hex}.jpg"


class MerchantClaim(models.Model):
    """What a merchant said on their own page (cards/claims.py): "I've given back ৳50,000" and/or "I need until the 28th".
    It changes nothing by itself: you say yes (the money is written down, the new time is set) or no."""

    OPEN, YES, NO, GONE = "open", "yes", "no", "gone"
    STATUS = [(OPEN, _("Waiting for you")), (YES, _("Yes")), (NO, _("No")), (GONE, _("Taken back"))]

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="claims", verbose_name=_("Merchant"))
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])   # 0: only more time
    how = models.CharField(_("How"), max_length=8, choices=ClaimHow.choices, blank=True, default="")
    until = models.DateTimeField(_("The rest by"), null=True, blank=True)       # …or all of it, when nothing's been given
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    photo = models.FileField(_("Photo"), upload_to=claim_photo_path, blank=True)      # the bank slip, the bKash screenshot (cards/proof.py)
    said_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=6, choices=STATUS, default=OPEN)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-said_at", "-id"]

    def __str__(self):
        return f"{self.merchant} · {self.amount}"


class EntryKind(models.TextChoices):
    CASH = "cash", _("Money taken out")
    MERCHANT = "merchant", _("Cash through a merchant")
    SPEND = "spend", _("Bought with the card")
    CHARGE = "charge", _("Bank charge")
    PAY = "pay", _("Bill paid")
    REFUND = "refund", _("Refund / cashback")
    ADJUST = "adjust", _("Balance corrected")


class ChargeType(models.TextChoices):
    INTEREST = "interest", _("Interest")
    LATE = "late", _("Late fee")
    ANNUAL = "annual", _("Annual fee")
    VAT = "vat", _("VAT / tax")
    FOREIGN = "foreign", _("Foreign purchase fee")
    OTHER = "other", _("Other charge")


class PayRoute(models.TextChoices):
    DIRECT = "direct", _("Straight from the bank or cash")
    MFS_BILL = "mfs_bill", _("Bill pay in bKash / Nagad / Rocket")
    MFS_BANK = "mfs_bank", _("Mobile banking → bank account → card")
    MFS_DEBIT = "mfs_debit", _("Mobile banking → debit card → card")
    CARD = "card", _("From another credit card")
    MERCHANT = "merchant", _("A merchant paid it")


class AddonCard(models.Model):
    """A family member's add-on (supplementary) card on this card: the same limit and the same bill — the bank shows
    what they spend on your statement. Records can say who used the card (CardEntry.holder)."""
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="addons")
    name = models.CharField(_("Whose card"), max_length=60)
    last4 = models.CharField(_("Last 4 digits"), max_length=4, blank=True, default="")
    # your own cap for them, each calendar month (the bank may have set its own limit on the add-on card too)
    month_cap = models.DecimalField(_("Spending cap a month"), max_digits=12, decimal_places=2, null=True, blank=True,
                                    validators=[MinValueValidator(1)])
    is_active = models.BooleanField(_("In use"), default=True)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    # their WhatsApp number: the statement and reminders open a chat with them, ready to send
    phone = models.CharField(_("WhatsApp number"), max_length=20, blank=True, default="")
    reminded_on = models.DateField(_("Last reminded"), null=True, blank=True, editable=False)     # by you, by hand (overview/remind.py)
    # off: their spending is only to see and share — nothing "to settle", no reminders
    pays_back = models.BooleanField(_("They pay me back"), default=True)
    # its own yearly fee, on this card's bill. Many banks give one or two add-on cards free (no fee here), and skip the fee
    # of the others either together with the main card's or when the add-on card itself is used enough (services.fee_cards)
    annual_fee = models.DecimalField(_("Its annual fee"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    fee_vat = models.DecimalField(_("VAT added to it"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    annual_fee_month = models.PositiveSmallIntegerField(_("Annual fee month"), choices=MONTHS, null=True, blank=True)
    waive_with_card = models.BooleanField(_("Skipped whenever the main card's fee is skipped"), default=False)
    waive_count = models.PositiveSmallIntegerField(_("Their purchases a year that skip it"), null=True, blank=True,
                                                   validators=[MinValueValidator(1), MaxValueValidator(1000)])
    waive_spend = models.DecimalField(_("Their spending a year that skips it"), max_digits=12, decimal_places=2, null=True, blank=True,
                                      validators=[MinValueValidator(1)])
    waive_rule = models.CharField(_("With both targets"), max_length=3, choices=WaiveRule.choices, default=WaiveRule.ANY)
    opened_on = models.DateField(_("They got the card on"), null=True, blank=True)
    first_year_free = models.BooleanField(_("No fee in the first year"), default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["card", "name", "id"]
        verbose_name = _("add-on card")

    def __str__(self):
        return f"{self.card} · {self.name}"

    @property
    def fee_month(self):
        """The month its fee comes: its own, else the main card's."""
        return self.annual_fee_month or self.card.annual_fee_month

    @property
    def own_target(self):
        """The bank counts this add-on card's purchases by themselves, towards skipping its own fee."""
        return bool(self.annual_fee and (self.waive_count or self.waive_spend) and not self.waive_with_card)


class AddonCap(models.Model):
    """A family member's monthly cap on one kind of spending (one of your expense categories): “Rina: groceries
    up to ৳8,000 a month”. Counted from the purchases on their add-on card with that category."""
    addon = models.ForeignKey(AddonCard, on_delete=models.CASCADE, related_name="caps")
    category = models.ForeignKey("expense.ExpenseCategory", on_delete=models.CASCADE, related_name="+", verbose_name=_("Category"))
    month_cap = models.DecimalField(_("Cap a month"), max_digits=12, decimal_places=2, validators=[MinValueValidator(1)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["addon", "category__name", "id"]
        constraints = [models.UniqueConstraint(fields=["addon", "category"], name="cards_addoncap_one_per_category")]

    def __str__(self):
        return f"{self.addon} · {self.category} · {self.month_cap}"


class CardCap(models.Model):
    """Your monthly cap on one kind of spending across all your cards: “Eating out up to ৳5,000 a month”. Counted from
    everything bought on your cards with that category (“What for?”) — family add-on cards included: it's all your bill.
    (A family member's own cap on top of it is an AddonCap.)"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_caps")
    category = models.ForeignKey("expense.ExpenseCategory", on_delete=models.CASCADE, related_name="+", verbose_name=_("Category"))
    month_cap = models.DecimalField(_("Cap a month"), max_digits=12, decimal_places=2, validators=[MinValueValidator(1)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category__name", "id"]
        constraints = [models.UniqueConstraint(fields=["user", "category"], name="cards_cardcap_one_per_category")]
        verbose_name = _("monthly cap on card spending")

    def __str__(self):
        return f"{self.category} · {self.month_cap}"


class AddonSettle(models.Model):
    """Money a family member paid you back for what they spent on their add-on card in a month (the family
    statement's “settle up”). Into one of your wallets, if you say which — its balance goes up."""
    addon = models.ForeignKey(AddonCard, on_delete=models.CASCADE, related_name="settles")
    month = models.DateField(_("For the month of"))           # the 1st of the month it's for
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Into"))
    date = models.DateField(_("Date"), default=date.today)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = _("paid back by family")

    def __str__(self):
        return f"{self.addon} · {self.month:%Y-%m} · {self.amount}"


REPEAT_EVERY = [(1, _("Every month")), (3, _("Every 3 months")), (6, _("Every 6 months")), (12, _("Every year"))]


class AddonContact(Contact):
    """A reminder you opened for a family member with an add-on card (core/contact.py)."""

    person = models.ForeignKey(AddonCard, on_delete=models.CASCADE, related_name="contacts")

    class Meta(Contact.Meta):
        verbose_name = _("Reminder to a family member")
        verbose_name_plural = _("Reminders to family members")


class CardRepeat(models.Model):
    """A purchase the bank charges to a card every month — Netflix, a mobile package, the gym — entered for you on its
    day (repeats.make_due), and counted against your caps before it comes."""
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="repeats", verbose_name=_("Card"))
    name = models.CharField(_("What it is"), max_length=60)
    # the same service paid for more than one login (Claude for work and for home): which one this is
    account = models.CharField(_("Which account"), max_length=60, blank=True, default="")
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    # charged in dollars: the taka is worked out at the card's rate on the day (with the bank's fee, if the card has one)
    usd = models.DecimalField(_("Dollars"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    day = models.PositiveSmallIntegerField(_("Day of the month"), validators=[MinValueValidator(1), MaxValueValidator(31)])
    # every this many months, counted from the month of `start`: 12 — a yearly plan
    every = models.PositiveSmallIntegerField(_("How often"), choices=REPEAT_EVERY, default=1)
    category = models.ForeignKey("expense.ExpenseCategory", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                 verbose_name=_("What for?"))
    holder = models.ForeignKey(AddonCard, on_delete=models.SET_NULL, null=True, blank=True, related_name="repeats", verbose_name=_("Used by"))
    start = models.DateField(_("From"), default=date.today)
    # a free trial: nothing is charged before this day (start is moved to it); you're reminded a few days before
    trial_until = models.DateField(_("Free until"), null=True, blank=True)
    # going to cancel it: the last day it's charged. You're reminded to cancel with the provider before the next one,
    # and on that day it pauses itself (repeats.end_due)
    until = models.DateField(_("Stop after"), null=True, blank=True)
    # what the provider charges for a whole year (dollars, if it's in dollars): "Pay yearly and save"
    yearly_price = models.DecimalField(_("Yearly price"), max_digits=12, decimal_places=2, null=True, blank=True,
                                       validators=[MinValueValidator(Decimal("0.01"))])
    # the last time you said you still use it ("Still using these?", once a quarter)
    checked_on = models.DateField(null=True, blank=True)
    # a family plan: these family members (add-on cards) each pay an equal part — on their statement (CardShare)
    share_with = models.ManyToManyField(AddonCard, blank=True, related_name="shared_repeats", verbose_name=_("Shared with"))
    share_me = models.BooleanField(_("I pay a part too"), default=True)
    # where to cancel or manage it with the provider: shown by "Not any more" and the cancel reminders. Empty: a known
    # service's own page (repeats.cancel_link), when there is one
    manage_url = models.URLField(_("Where to cancel it"), max_length=300, blank=True, default="")
    # the provider can't move its billing date: no "get more time to pay" suggestion for it (repeats.better_days)
    day_fixed = models.BooleanField(default=False)
    # on a break ("Pause for 2 months"): the charges before this day are skipped (last_made is set past them), and this
    # is the first one charged again. Only to say so — and to give a word a few days before it comes back.
    hold_until = models.DateField(_("Back on"), null=True, blank=True)
    last_made = models.DateField(null=True, blank=True)        # the last day it was due and dealt with (entered, or couldn't be)
    missed_on = models.DateField(null=True, blank=True)        # a day it couldn't be entered (no room on the card): to record by hand
    is_active = models.BooleanField(_("Still paying"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["day", "name", "id"]
        verbose_name = _("repeating purchase")

    def __str__(self):
        return f"{self.label} · {self.card}"

    @property
    def label(self):
        """Its name, with the account when it has one: “Claude Pro — Office”."""
        return f"{self.name} — {self.account}" if self.account else self.name


class DisputeResult(models.TextChoices):
    BACK = "back", _("Got the money back")
    KEPT = "kept", _("The bank said it's right")


class CardEntry(models.Model):
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="entries")
    kind = models.CharField(_("What happened"), max_length=8, choices=EntryKind.choices)
    charge_type = models.CharField(_("Charge"), max_length=10, choices=ChargeType.choices, blank=True, default="")
    route = models.CharField(_("How you paid"), max_length=10, choices=PayRoute.choices, blank=True, default="")
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2)
    fee_rate = models.DecimalField(_("Fee"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    fee = models.DecimalField(_("Fee amount"), max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    # In dollars (the card's dollar part): `amount` is then usd × usd_rate, in taka — what it takes off the limit.
    usd = models.DecimalField(_("Dollars"), max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    usd_rate = models.DecimalField(_("Taka for 1 dollar"), max_digits=8, decimal_places=2, null=True, blank=True,
                                   validators=[MinValueValidator(Decimal("0.01"))])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Wallet"))
    merchant = models.ForeignKey(Merchant, on_delete=models.SET_NULL, null=True, blank=True, related_name="entries", verbose_name=_("Merchant"))
    from_card = models.ForeignKey("Card", on_delete=models.SET_NULL, null=True, blank=True, related_name="paid_for",
                                  verbose_name=_("Paid with card"))
    # who used the card, when it was a family member's add-on card (empty: you)
    holder = models.ForeignKey(AddonCard, on_delete=models.SET_NULL, null=True, blank=True, related_name="entries",
                               verbose_name=_("Used by"))
    # entered for you from a repeating purchase (Netflix…): which one
    repeat = models.ForeignKey("CardRepeat", on_delete=models.SET_NULL, null=True, blank=True, related_name="entries")
    # what it was for: one of your expense categories (a purchase or its refund) — the family caps and statement use it
    category = models.ForeignKey("expense.ExpenseCategory", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                 verbose_name=_("Category"))
    # a bank charge the app found odd (services.fee_flags) and you said is right, or got back: no more warnings about it
    fee_checked = models.BooleanField(_("Checked"), default=False)
    # a charge you told the bank is wrong (care.py): since when, their complaint number, and how it ended. It stays on the
    # bill meanwhile — the bank counts it until it's settled. Reminded about every ServerSettings.card_dispute_days.
    disputed_on = models.DateField(_("Told the bank on"), null=True, blank=True)
    dispute_ref = models.CharField(_("Complaint number"), max_length=60, blank=True, default="")
    dispute_closed = models.DateField(_("Settled on"), null=True, blank=True)
    dispute_result = models.CharField(_("How it ended"), max_length=4, choices=DisputeResult.choices, blank=True, default="")
    # ticked off against the bank's statement (the bill check): yes, the bank charged this one
    on_statement = models.BooleanField(_("On the bank's statement"), default=False)
    # Written down elsewhere and paid with this card (paid_by_card.py): a bazar purchase or an expense. That record is
    # the one you change; this one follows it, and goes with it. It is spent once — as bazar / the expense, not here too.
    bazar = models.OneToOneField("household.Purchase", on_delete=models.CASCADE, null=True, blank=True, related_name="card_entry",
                                 verbose_name=_("Bazar purchase"))
    expense = models.OneToOneField("expense.Expense", on_delete=models.CASCADE, null=True, blank=True, related_name="card_entry",
                                   verbose_name=_("Expense"))
    # Money out of a card (CASH), kept for a card bill (held.py)? None: as usual — what goes to bKash, Nagad… is for the bills,
    # cash and what goes to a bank account is yours. True: kept, for `for_card`'s bill or (empty) whichever comes first. False: yours.
    for_bills = models.BooleanField(_("Kept for a card bill"), null=True, blank=True)
    for_card = models.ForeignKey("Card", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("For the bill of"))
    # Through a merchant: the time they took the card (the day is `date`), and the day and time they said they'd give the
    # money back (promise.py). Not back by then: they get an email, you get an alert and an email.
    taken_at = models.TimeField(_("Time they took it"), null=True, blank=True)
    back_at = models.DateTimeField(_("They'll give it back"), null=True, blank=True)
    back_look = models.DateTimeField(null=True, blank=True, db_index=True)       # when to look next (None: nothing left to do)
    back_told = models.PositiveSmallIntegerField(default=0)                      # how many times it's been said
    back_soon = models.BooleanField(default=False)                               # the polite word before that time went (or isn't needed)
    back_missed = models.PositiveSmallIntegerField(default=0)                    # times they gave before this one, and missed
    offer = models.ForeignKey("CardOffer", on_delete=models.SET_NULL, null=True, blank=True, related_name="uses", verbose_name=_("Bought with the offer"))    # offers.py
    offer_no = models.BooleanField(default=False, editable=False)                # …asked, and it wasn't: not asked again
    date = models.DateField(_("Date"), default=date.today)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["card", "date"])]

    def __str__(self):
        return f"{self.card} · {self.get_kind_display()} · {self.amount}"

    @property
    def debt(self):
        """How much this adds to (+) or takes off (−) what you owe on the card."""
        if self.kind == EntryKind.CASH:
            return self.amount + self.fee          # the card's own fee is billed on the card
        if self.kind in (EntryKind.PAY, EntryKind.REFUND):
            return -self.amount                    # a payment's fee is the wallet's (or the other card's), not this card's
        return self.amount                         # spend, charge, adjust (signed); through a merchant: their cut isn't on the card

    @property
    def disputing(self):
        """Told the bank it's wrong, and no answer yet."""
        return self.disputed_on is not None and self.dispute_closed is None

    @property
    def in_usd(self):
        return self.usd is not None and self.usd_rate is not None

    @property
    def usd_debt(self):
        """How much this adds to (+) or takes off (−) the dollars owed on the card's dollar part."""
        if not self.in_usd:
            return ZERO_AMOUNT
        return -self.usd if self.kind in (EntryKind.PAY, EntryKind.REFUND) else self.usd

    @property
    def from_other_card(self):
        return self.kind == EntryKind.PAY and self.route == PayRoute.CARD

    @property
    def back_from_merchant(self):
        """Through a merchant: what they owe you back for it (the amount less their cut)."""
        return self.amount - self.fee if self.kind == EntryKind.MERCHANT else ZERO_AMOUNT

    @property
    def total(self):
        """Amount plus fee: what reached the card from a wallet (a payment), or what the card owes (money taken out)."""
        return self.amount + self.fee

    @property
    def linked(self):
        """Written down as a bazar purchase or an expense: changed and deleted there."""
        return bool(self.bazar_id or self.expense_id)

    @property
    def source_label(self):
        return _("Bazar") if self.bazar_id else _("Expense") if self.expense_id else ""

    @property
    def source_url(self):
        """Where it was written down, to change it (this record follows)."""
        from django.urls import reverse

        if self.bazar_id:
            return reverse("household_purchase_edit", args=[self.bazar_id])
        if self.expense_id:
            return reverse("expense_edit", args=[self.expense_id])
        return ""

    @property
    def title(self):
        if self.kind == EntryKind.CHARGE and self.charge_type:
            return self.get_charge_type_display()
        return self.get_kind_display()


class UsdMove(models.Model):
    """Part of a card's limit converted between its taka part and its dollar part (BDT → USD or back), on a card
    where you do that yourself (Card.usd_convert). $50 at ৳120 to dollars: ৳6,000 comes off the taka part and the
    dollar part has $50 to spend. Back to taka, the dollars come off at the rate they were converted at (on average),
    so nothing is left over in either part."""

    TO_USD, TO_BDT = "to_usd", "to_bdt"
    DIRECTIONS = ((TO_USD, _("Taka to dollars")), (TO_BDT, _("Dollars back to taka")))

    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="usd_moves")
    direction = models.CharField(_("Which way"), max_length=6, choices=DIRECTIONS, default=TO_USD)
    usd = models.DecimalField(_("Dollars"), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    rate = models.DecimalField(_("Taka for 1 dollar"), max_digits=8, decimal_places=2, null=True, blank=True,
                               validators=[MinValueValidator(Decimal("0.01"))])
    date = models.DateField(_("Date"), default=date.today)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.card} · {self.get_direction_display()} · ${self.usd}"

    @property
    def to_usd(self):
        return self.direction == self.TO_USD


class EmiPlan(models.Model):
    """Part of a card's balance paid in equal monthly installments, one on each bill."""

    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="emis")
    title = models.CharField(_("What for"), max_length=120)
    amount = models.DecimalField(_("Amount turned into EMI"), max_digits=12, decimal_places=2, validators=[MinValueValidator(1)])
    months = models.PositiveSmallIntegerField(_("Months"), validators=[MinValueValidator(2), MaxValueValidator(60)])
    rate = models.DecimalField(_("Interest a year"), max_digits=5, decimal_places=2, default=0, validators=RATE)
    # Many banks give the rate "flat": on the whole amount every month until the end (services.flat_interest)
    flat = models.BooleanField(_("The bank calls it a flat rate"), default=False)
    fee = models.DecimalField(_("Processing fee"), max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    start = models.DateField(_("Started on"), default=date.today)
    # Turned into EMI after a bill was made: does it come off that bill, or was it bought since (that bill then stays as it is)?
    new_buy = models.BooleanField(_("Bought since the last bill"), default=False)
    closed_on = models.DateField(_("Paid off early on"), null=True, blank=True)
    close_fee = models.DecimalField(_("The bank's fee for paying it off early"), max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start", "-id"]

    def __str__(self):
        return f"{self.card} · {self.title}"


class UsdQuota(models.Model):
    """The dollars a person may spend abroad and online in a calendar year — the travel quota endorsed on the passport,
    shared by all their cards. What's bought in dollars on any card this year counts against it (services.quota_state)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="usd_quota")
    usd = models.DecimalField(_("Dollars a year"), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("1"))])
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")

    def __str__(self):
        return f"{self.user} · ${self.usd}"


class PointsMove(models.Model):
    """Reward points used (for a bill credit, a voucher, miles…), given as a bonus, or corrected to match the bank.
    The points earned on purchases aren't stored: they're worked out from the records (services.points_state)."""

    USE, BONUS, FIX = "use", "bonus", "fix"
    KINDS = ((USE, _("Points used")), (BONUS, _("Bonus points")), (FIX, _("Matched to the bank")))

    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="points_moves")
    kind = models.CharField(_("What happened"), max_length=5, choices=KINDS, default=USE)
    points = models.IntegerField(_("Points"))        # used / bonus: how many (above 0); matched: the difference, + or −
    value = models.DecimalField(_("Worth in taka"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    # used as a credit on the bill: the refund recorded on the card for it (it takes no points back, as a refund would).
    # Deleting that refund deletes this too, so the points come back with it.
    credit = models.OneToOneField(CardEntry, on_delete=models.CASCADE, null=True, blank=True, related_name="points_credit")
    date = models.DateField(_("Date"), default=date.today)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.card} · {self.get_kind_display()} · {self.points}"

    @property
    def change(self):
        """What it does to the points: − for used, + for a bonus, as it is for a correction."""
        return -self.points if self.kind == self.USE else self.points


class BillCheck(models.Model):
    """A bill checked against the bank's statement: the bank's own figures, kept to show whether it matched."""

    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="bill_checks")
    bill_date = models.DateField(_("Bill date"))
    total = models.DecimalField(_("Total amount due"), max_digits=12, decimal_places=2)
    min_due = models.DecimalField(_("Minimum amount due"), max_digits=12, decimal_places=2, null=True, blank=True,
                                  validators=[MinValueValidator(0)])
    due = models.DateField(_("Payment due date"), null=True, blank=True)
    usd = models.DecimalField(_("Dollar part (USD)"), max_digits=10, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-bill_date", "-id"]

    def __str__(self):
        return f"{self.card} · {self.bill_date} · {self.total}"


class CardShare(models.Model):
    """A family member's part of a purchase on your card — a family plan (Netflix for the house) split equally. The
    purchase stays as it is; their part shows on their statement, to settle up like their own spending."""
    entry = models.ForeignKey(CardEntry, on_delete=models.CASCADE, related_name="shares")
    addon = models.ForeignKey(AddonCard, on_delete=models.CASCADE, related_name="shares", verbose_name=_("Family member"))
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["entry", "id"]
        verbose_name = _("family member's part")

    def __str__(self):
        return f"{self.entry_id} · {self.addon} · {self.amount}"


class RepeatPart(models.Model):
    """A family plan split by percentage: this family member pays `percent` of each charge (you pay the rest).
    None for a plan: equal parts. Only for those it's shared with (CardRepeat.share_with)."""
    repeat = models.ForeignKey(CardRepeat, on_delete=models.CASCADE, related_name="parts")
    addon = models.ForeignKey(AddonCard, on_delete=models.CASCADE, related_name="repeat_parts", verbose_name=_("Family member"))
    percent = models.DecimalField(_("Part"), max_digits=5, decimal_places=2,
                                  validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(100)])

    class Meta:
        ordering = ["repeat", "id"]
        constraints = [models.UniqueConstraint(fields=["repeat", "addon"], name="repeat_part_once")]
        verbose_name = _("family member's percentage")

    def __str__(self):
        return f"{self.repeat_id} · {self.addon} · {self.percent}%"


class PlanAnswer(models.Model):
    """A family member's answer from the link you sent them: do they still use this family plan? The latest only."""
    repeat = models.ForeignKey(CardRepeat, on_delete=models.CASCADE, related_name="answers")
    addon = models.ForeignKey(AddonCard, on_delete=models.CASCADE, related_name="plan_answers", verbose_name=_("Family member"))
    uses = models.BooleanField(_("Still uses it"))
    on = models.DateField(_("Answered on"))

    class Meta:
        ordering = ["repeat", "id"]
        constraints = [models.UniqueConstraint(fields=["repeat", "addon"], name="plan_answer_once")]
        verbose_name = _("family member's answer")

    def __str__(self):
        return f"{self.repeat_id} · {self.addon} · {self.uses}"


class CardSplit(models.Model):
    """One part of a purchase split across categories: ৳3,000 at Shwapno = ৳2,000 groceries + ৳1,000 household. The
    record keeps its one amount (as the bank shows it); its parts (which add up to it) are what the categories count."""
    entry = models.ForeignKey(CardEntry, on_delete=models.CASCADE, related_name="splits")
    category = models.ForeignKey("expense.ExpenseCategory", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                 verbose_name=_("Category"))
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["-amount", "id"]
        verbose_name = _("part of a purchase")

    def __str__(self):
        return f"{self.entry_id} · {self.category} · {self.amount}"


LOUNGE_ANY = 99              # Card.lounge_free: "as often as you like"


class LoungeVisit(models.Model):
    """Airport lounge visits used on a card: you and your guests each take one of the free ones (Card.lounge_free)."""
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="lounge_visits")
    date = models.DateField(_("Date"), default=date.today)
    people = models.PositiveSmallIntegerField(_("How many of you"), default=1, validators=[MinValueValidator(1), MaxValueValidator(20)])
    place = models.CharField(_("Which lounge"), max_length=80, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = _("airport lounge visit")

    def __str__(self):
        return f"{self.card} · {self.date} · {self.people}"


class OfferKind(models.TextChoices):
    OFF = "off", _("Discount")
    BACK = "back", _("Cashback")
    BOGO = "bogo", _("Buy one, get one")
    EMI = "emi", _("0% EMI")


class CardOffer(models.Model):
    """A bank's offer on its cards at a shop (offers.py): on one card, or on every card of that bank. Only what it says is
    kept — whether the shop still gives it is for the person to ask."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_offers")
    card = models.ForeignKey(Card, on_delete=models.CASCADE, null=True, blank=True, related_name="offers", verbose_name=_("Card"))
    bank = models.ForeignKey(CardBank, on_delete=models.CASCADE, null=True, blank=True, related_name="offers", verbose_name=_("Every card of"))
    shop = models.CharField(_("Where"), max_length=80)
    kind = models.CharField(_("What do you get?"), max_length=4, choices=OfferKind.choices, default=OfferKind.OFF)
    rate = models.DecimalField(_("How much off or back"), max_digits=5, decimal_places=2, null=True, blank=True, validators=RATE)
    fixed = models.DecimalField(_("Or a fixed amount"), max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])      # "flat ৳100 off"
    most = models.DecimalField(_("At most"), max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    least = models.DecimalField(_("Spend at least"), max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    total = models.DecimalField(_("In all, at most"), max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])     # over every purchase together
    times = models.PositiveSmallIntegerField(_("How many times"), null=True, blank=True)
    monthly = models.BooleanField(_("These two start again each month"), default=False)
    until = models.DateField(_("Last day"), null=True, blank=True)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [models.F("until").asc(nulls_last=True), "shop", "id"]
        verbose_name = _("card offer")

    def __str__(self):
        return f"{self.shop} · {self.card or self.bank}"


class RefundWhy(models.TextChoices):
    SHOP = "shop", _("Shop's refund")
    CASHBACK = "back", _("Cashback")
    OTHER = "other", _("Something else")


class RefundWait(models.Model):
    """Money on its way back to a card: a shop's refund, a cancelled order, an offer's cashback (refunds.py). It isn't counted
    on the card until it's there: then it's a refund like any other (`got`)."""
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="refund_waits", verbose_name=_("Card"))
    why = models.CharField(_("What is it?"), max_length=5, choices=RefundWhy.choices, default=RefundWhy.SHOP)
    who = models.CharField(_("Who is sending it?"), max_length=80)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    of = models.ForeignKey(CardEntry, on_delete=models.SET_NULL, null=True, blank=True, related_name="refund_waits", verbose_name=_("The purchase"))
    asked_on = models.DateField(_("They said so on"), default=date.today)
    by = models.DateField(_("It should come by"), null=True, blank=True)
    ref = models.CharField(_("Their number for it"), max_length=60, blank=True, default="")
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    got = models.OneToOneField(CardEntry, on_delete=models.SET_NULL, null=True, blank=True, related_name="refund_wait", editable=False)
    stopped_on = models.DateField(null=True, blank=True, editable=False)        # you stopped waiting for it
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["by", "id"]
        verbose_name = _("refund to come")

    def __str__(self):
        return f"{self.who} · {self.amount}"


class PaperKind(models.TextChoices):
    AGREE = "agree", _("Agreement or welcome letter")
    FEES = "fees", _("List of fees")
    CLOSED = "closed", _("Letter that says it's closed")
    OTHER = "other", _("Something else")


class CardPaper(models.Model):
    """A paper the bank gave about a card (papers.py): a photo or PDF of it, or only where the paper itself is kept."""
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="papers", verbose_name=_("Card"))
    kind = models.CharField(_("Which paper?"), max_length=6, choices=PaperKind.choices, default=PaperKind.AGREE)
    title = models.CharField(_("What is it?"), max_length=80, blank=True, default="")
    file = models.FileField(_("Photo or PDF"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    place = models.CharField(_("Where the paper is"), max_length=80, blank=True, default="")
    date = models.DateField(_("Date on it"), null=True, blank=True)
    note = models.CharField(_("Note"), max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["card", "kind", "-date", "-id"]
        verbose_name = _("card paper")

    def __str__(self):
        return f"{self.card} · {self.name}"

    @property
    def name(self):
        return self.title or str(self.get_kind_display())


class PlanMonthSaid(models.Model):
    """What the pay plan said for a month, kept so the month can be looked back on: what you meant to do beside what you did
    (month_review.py). Written once when the month begins (or the plan does), and again when you change the plan yourself."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="plan_months")
    month = models.DateField(_("Month"))                       # the 1st
    made_on = models.DateField(_("Worked out on"))
    own = models.DecimalField(_("Your own money to pay in"), max_digits=14, decimal_places=2, default=0)
    through = models.DecimalField(_("Through merchants and other cards"), max_digits=14, decimal_places=2, default=0)
    cost = models.DecimalField(_("Cuts and charges"), max_digits=12, decimal_places=2, default=0)
    # When the cards would be clear, as the plan had it then (empty with `clear_known`: not within its 3 years). Never changed later:
    # a month's end is the next month's beginning, so two rows say how much closer it got.
    free_by = models.DateField(_("Cards clear by"), null=True, blank=True)
    clear_known = models.BooleanField(default=False)
    bills = models.JSONField(default=list, blank=True)         # [{"card": name, "date", "due", "amount", "how": [[kind, amount, who]]}]

    class Meta:
        ordering = ["-month"]
        constraints = [models.UniqueConstraint(fields=["user", "month"], name="plan_month_said_once")]
        verbose_name = _("pay plan for a month")

    def __str__(self):
        return f"{self.user_id} · {self.month:%Y-%m}"


class CardAsk(models.Model):
    """One question to the AI helper about the cards, and its answer (cards/ai.py). Kept so the same question about
    the same plan is answered again without asking the AI (no new tokens), and so the month's tokens add up."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_asks")
    question = models.CharField(_("Question"), max_length=500)
    answer = models.TextField(_("Answer"))
    key = models.CharField(max_length=64, db_index=True)       # the question + the plan's facts + language + model, hashed
    model = models.CharField(_("Model"), max_length=40)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(_("Asked at"), default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("question to the AI helper")

    def __str__(self):
        return f"{self.user_id} · {self.question[:40]}"

    @property
    def tokens(self):
        return self.tokens_in + self.tokens_out
