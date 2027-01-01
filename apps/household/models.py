from django.db import models

from apps.core import pay_to, serials, theirs
from apps.core.contact import Contact
from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from django.db.models import DecimalField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.contrib.auth.models import User
from apps.core.validators import above_zero


class HouseholdCategory(models.Model):
    """Optional grouping for bazar/household purchases (e.g. Groceries, Fish)."""

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="household_categories"
    )
    name = models.CharField(max_length=100, verbose_name=_("Name"))
    is_active = models.BooleanField(
        default=True,
        help_text=_("Inactive records are hidden from lists and pickers but still count in totals."),
        verbose_name=_("Active"),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "household categories"

    def __str__(self):
        return self.name

    @property
    def total_spent(self):
        """Total spent under this category."""
        return self.purchases.aggregate(total=Sum("amount"))["total"] or 0


class MemberColor(models.TextChoices):
    # The app's six goal and category hues, and two more: a family is often bigger than six.
    BLUE = "blue", _("Blue")
    ORANGE = "orange", _("Orange")
    GREEN = "green", _("Green")
    PINK = "pink", _("Pink")
    PURPLE = "purple", _("Purple")
    GOLD = "gold", _("Gold")
    TEAL = "teal", _("Teal")
    RED = "red", _("Red")


def next_member_color(user, exclude_pk=None):
    """A colour for a new member, as Splitwise and Tricount give one: the first nobody has yet, else the least used."""
    used = {}
    for c in HouseholdMember.objects.filter(user=user).exclude(pk=exclude_pk).values_list("color", flat=True):
        used[c] = used.get(c, 0) + 1
    return min(MemberColor.values, key=lambda c: (used.get(c, 0), MemberColor.values.index(c)))


class HouseholdMemberQuerySet(models.QuerySet):
    def with_balances(self):
        """Load each member's fronted and paid-back totals in the same query,
        so listing members doesn't cost two extra queries per member."""
        def summed(model, fk):
            rows = model.objects.filter(**{fk: OuterRef("pk")}).values(fk).annotate(t=Sum("amount")).values("t")
            return Coalesce(Subquery(rows), Value(0, output_field=DecimalField()))
        return self.annotate(_spent=summed(Purchase, "buyer"), _settled=summed(Settlement, "member"))


class HouseholdMember(models.Model):
    """A person who occasionally fronts their own money for household purchases.

    Tracking a member on a purchase is optional — most day-to-day bazar entries
    don't need one at all.
    """

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="household_members"
    )
    name = models.CharField(max_length=200, verbose_name=_("Name"))
    phone = models.CharField(max_length=20, blank=True, default="", verbose_name=_("Phone"))
    pay_to = pay_to.field()                     # their bKash or bank account (core/pay_to.py)
    language = theirs.field()                   # what goes to them is in it (core/theirs.py)
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))
    color = models.CharField(_("Colour"), max_length=10, blank=True, default="", choices=MemberColor.choices,
                             help_text=_("Shown with their name in the bazar list, so you see at a glance who paid."))
    is_active = models.BooleanField(
        default=True,
        help_text=_("Inactive ones are set aside: hidden from lists and left out of your totals. Their history is kept."),
        verbose_name=_("Active"),
    )
    serial = serials.field()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = HouseholdMemberQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self.color and self.user_id:          # none picked: one of their own, chosen for them
            self.color = next_member_color(self.user, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    class Meta:
        ordering = serials.first("name")

    def __str__(self):
        return self.name

    # ── Computed properties ──────────────────────────
    # Each uses the with_balances() annotation when present, else queries.

    @property
    def total_spent(self):
        """Total this member has fronted for household purchases."""
        if hasattr(self, "_spent"):
            return self._spent
        return self.purchases.aggregate(total=Sum("amount"))["total"] or 0

    @property
    def total_settled(self):
        """Total already given back to this member."""
        if hasattr(self, "_settled"):
            return self._settled
        return self.settlements.aggregate(total=Sum("amount"))["total"] or 0

    @property
    def balance_due(self):
        """Amount still owed back to this member."""
        return self.total_spent - self.total_settled

    @property
    def is_settled(self):
        """True if nothing is currently owed to this member."""
        return self.balance_due <= 0


class Purchase(models.Model):
    """A single household/bazar purchase.

    ``buyer`` and ``category`` are both optional — a purchase can simply be
    "amount + date" with nothing else, since person tracking isn't mandatory.
    """

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="household_purchases"
    )
    buyer = models.ForeignKey(
        HouseholdMember,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="purchases",
        verbose_name=pgettext_lazy("a person", "Paid by"),
    )
    category = models.ForeignKey(
        HouseholdCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="purchases",
        verbose_name=_("Category"),
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Amount"), validators=[above_zero])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               verbose_name=_("Wallet"))
    receipt = models.FileField(_("Receipt photo"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS,
                               help_text=_("Optional: a photo of the memo or receipt."))
    date = models.DateField(verbose_name=_("Date"))
    description = models.TextField(blank=True, default="", verbose_name=_("Description"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"৳{self.amount} bazar on {self.date}"


class Settlement(models.Model):
    """Giving back the accumulated amount to a member who fronted money."""

    member = models.ForeignKey(
        HouseholdMember, on_delete=models.CASCADE, related_name="settlements",
        verbose_name=_("Member"),
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("Amount"), validators=[above_zero])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               verbose_name=_("Wallet"))
    date = models.DateField(verbose_name=_("Date"))
    note = models.TextField(blank=True, default="", verbose_name=_("Note"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"Settled ৳{self.amount} to {self.member.name} on {self.date}"


class MemberContact(Contact):
    """The month's account you sent them (month_end.py, core/contact.py): `day` is the 1st of that month."""

    person = models.ForeignKey(HouseholdMember, on_delete=models.CASCADE, related_name="contacts")

    class Meta(Contact.Meta):
        verbose_name = _("Month's account sent")
        verbose_name_plural = _("Month's account sent")
