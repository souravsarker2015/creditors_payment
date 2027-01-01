from django.db import models
from django.conf import settings
from django.utils.translation import gettext_lazy as _
from apps.core import serials, theirs
from apps.core.people_categories import PersonCategory
from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path
from apps.core.validators import above_zero


class DefaultContributorCategory(models.TextChoices):
    """The categories everyone starts with. Each becomes a row of ContributorCategory (with this code), which the person can rename, hide or delete."""

    FAMILY = "FAMILY", _("Family")
    FRIEND = "FRIEND", _("Friend")
    BUSINESS_PARTNER = "BUSINESS_PARTNER", _("Business Partner")
    ORGANIZATION = "ORGANIZATION", _("Organization")
    NGO = "NGO", _("NGO")
    SPONSOR = "SPONSOR", _("Sponsor")
    DONOR = "DONOR", _("Donor")
    INVESTOR = "INVESTOR", _("Investor")
    ALUMNI = "ALUMNI", _("Alumni")
    COMMUNITY = "COMMUNITY", _("Community")
    RELATIVE = "RELATIVE", _("Relative")
    OTHER = "OTHER", _("Other")



class ContributorCategory(PersonCategory):
    """One of a person's contributor categories: the starters, and any they add with the + beside the dropdown."""

    STARTERS = DefaultContributorCategory

    class Meta(PersonCategory.Meta):
        verbose_name = _("Contributor category")
        verbose_name_plural = _("Contributor categories")
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="contributor_category_unique_name")]


class Contributor(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="contributors")
    name = models.CharField(max_length=255, verbose_name=_("Name"))
    name_bn = models.CharField(max_length=200, blank=True, default="", verbose_name=_("Name in Bangla"))
    category = models.ForeignKey(
        ContributorCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="contributors",
        verbose_name=_("Category"),
    )
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name=_("Phone"))
    language = theirs.field()                   # what goes to them is in it (core/theirs.py)
    note = models.TextField(blank=True, null=True, verbose_name=_("Note"))
    is_active = models.BooleanField(
        default=True,
        help_text=_("Inactive ones are set aside: hidden from lists and left out of your totals. Their history is kept."),
        verbose_name=_("Active"),
    )
    serial = serials.field()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = serials.first("name")

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # A new one with no category starts in "Other", as the fixed list's default did.
        if self._state.adding and self.category_id is None and self.user_id:
            from apps.core.people_categories import starting_category

            self.category = starting_category(ContributorCategory, self.user, self.user.contributors.all())
        super().save(*args, **kwargs)

    def get_category_display(self):
        """The category's name ("" for none) — the name the old fixed list gave this, kept for the pages and files that use it."""
        return self.category.label if self.category_id else ""

class Contribution(models.Model):
    contributor = models.ForeignKey(Contributor, on_delete=models.CASCADE, related_name="contributions", verbose_name=_("Contributor"))
    amount = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_("Amount"), validators=[above_zero])
    wallet = models.ForeignKey("wallets.Wallet", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                               verbose_name=_("Wallet"))
    date = models.DateField(verbose_name=_("Date"))
    note = models.TextField(blank=True, null=True, verbose_name=_("Note"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.contributor.name} - {self.amount} on {self.date}"


class GiftPerson(models.Model):
    """A person or a family in the gift book (gifts.py)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="gift_people")
    name = models.CharField(_("Name"), max_length=200)
    phone = models.CharField(_("Phone"), max_length=20, blank=True, default="")
    note = models.TextField(_("Note"), blank=True, default="")

    class Meta:
        verbose_name, verbose_name_plural = _("person in the gift book"), _("people in the gift book")
        ordering = ["name", "pk"]
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="gift_person_unique_name")]

    def __str__(self):
        return self.name


class Gift(models.Model):
    """One gift, given or got. It's money or a thing; a thing's price may be left out. `expense` / `contribution`: the record of the
    same money in your books, when you asked for one."""

    GAVE, GOT = "GAVE", "GOT"
    WAYS = [(GAVE, _("I gave")), (GOT, _("I got"))]
    MONEY, THING = "MONEY", "THING"
    KINDS = [(MONEY, _("Money")), (THING, _("A thing"))]
    OCCASIONS = [("WEDDING", _("Wedding")), ("HOLUD", _("Gaye holud")), ("BIRTHDAY", _("Birthday")), ("AKIKA", _("Akika")), ("BABY", _("New baby")),
                 ("EID", _("Eid")), ("PUJA", _("Puja")), ("HOUSE", _("New house")), ("VISIT", _("A visit")), ("OTHER", _("Something else"))]

    person = models.ForeignKey(GiftPerson, on_delete=models.CASCADE, related_name="gifts", verbose_name=_("Person"))
    way = models.CharField(_("Which way?"), max_length=4, choices=WAYS, default=GAVE)
    occasion = models.CharField(_("What was it for?"), max_length=10, choices=OCCASIONS, default="WEDDING")
    event = models.CharField(_("Whose occasion"), max_length=120, blank=True, default="")
    date = models.DateField(_("Date"))
    kind = models.CharField(_("Money or a thing?"), max_length=5, choices=KINDS, default=MONEY)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[above_zero])
    thing = models.CharField(_("What was it?"), max_length=120, blank=True, default="")
    photo = models.FileField(_("Photo"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    note = models.TextField(_("Note"), blank=True, default="")
    expense = models.ForeignKey("expense.Expense", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Expense"))
    contribution = models.ForeignKey(Contribution, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Contribution"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("gift"), _("gifts")
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.person} · {self.what}"

    @property
    def what(self):
        """"৳2,000", or "A sari (৳3,500)"."""
        from apps.core.templatetags.ui import money

        if self.kind == self.MONEY or not self.thing:
            return money(self.amount or 0)
        return f"{self.thing} ({money(self.amount)})" if self.amount else self.thing

    @property
    def title(self):
        """"Rahim's wedding", or just "Wedding"."""
        return self.event or self.get_occasion_display()
