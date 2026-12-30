from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _, pgettext_lazy


class OfflineReceipt(models.Model):
    """A save that carried an offline key (see apps/core/offline.py).

    Lets the phone send the same entry again — after a dropped connection,
    or from its offline queue — without it being saved twice."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=64)
    location = models.CharField(max_length=500, blank=True, default="")  # empty while the save is in progress
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="one_receipt_per_key")]
        indexes = [models.Index(fields=["created_at"])]

    def __str__(self):
        return f"{self.user_id}:{self.key}:{self.lang}"


class FileLook(models.Model):
    """How one kind of Excel and PDF file looks for one person: their own title, text on top and at the bottom, which columns and in
    what order, the paper, the colour, who signs. One for its files in Bangla and one in English, each with its own words; a language that
    has none borrows the other's paper, colour and columns. No row: the app's own look (apps/core/filelook.py says what each part means)."""

    LEFT, CENTER, RIGHT = "left", "center", "right"
    SIDES = [(LEFT, pgettext_lazy("side", "Left")), (CENTER, _("Middle")), (RIGHT, pgettext_lazy("side", "Right"))]
    SIZES = [("small", _("Small")), ("", _("Normal")), ("large", _("Large"))]
    PAPERS = [("A4", "A4"), ("Letter", "Letter"), ("Legal", "Legal")]
    COLOURS = [("", _("Green")), ("blue", _("Blue")), ("purple", _("Purple")), ("maroon", _("Maroon")), ("brown", _("Brown")), ("black", _("Black"))]
    FIGURES = [("", _("১ ২ ৩ (Bangla)")), ("latin", _("1 2 3 (English)"))]
    NUMBERS = [("", _("My own serial numbers")), ("count", _("Simply count: 1, 2, 3"))]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="file_looks")
    key = models.CharField(max_length=40)                       # which file: filelook.KINDS
    lang = models.CharField(max_length=2, blank=True, default="", editable=False)      # "bn" or "en"; "": made before each had its own, so for both
    figures = models.CharField(_("The figures"), max_length=5, choices=FIGURES, blank=True, default="")      # of a Bangla file
    title = models.CharField(_("Title"), max_length=120, blank=True, default="")
    subtitle = models.CharField(_("Line under the title"), max_length=200, blank=True, default="")
    top_text = models.TextField(_("Text on top"), blank=True, default="")             # may colour parts of it: colornote.py
    top_side = models.CharField(_("Where it stands"), max_length=6, choices=SIDES, default=LEFT)
    bottom_text = models.TextField(_("Text at the bottom"), blank=True, default="")
    bottom_side = models.CharField(_("Where it stands"), max_length=6, choices=SIDES, default=LEFT)
    text_size = models.CharField(_("Size of these texts"), max_length=5, choices=SIZES, blank=True, default="")
    foot_line = models.CharField(_("Small line at the foot of every page"), max_length=160, blank=True, default="")
    columns = models.JSONField(default=list, blank=True)        # [{"key", "on", "label"}] in the order wanted; a column not in it keeps its usual place
    numbers = models.CharField(_("The numbers in the first column"), max_length=5, choices=NUMBERS, blank=True, default="")
    hidden = models.JSONField(default=list, blank=True)         # the parts left out: filelook.PARTS
    upright = models.BooleanField(_("Upright paper"), default=False)
    paper = models.CharField(_("Paper"), max_length=6, choices=PAPERS, default="A4")
    table_size = models.CharField(_("Size of the letters in the table"), max_length=5, choices=SIZES, blank=True, default="")
    colour = models.CharField(_("Colour"), max_length=8, choices=COLOURS, blank=True, default="")
    sign = models.BooleanField(_("A place to sign on every file"), default=False)
    sign_name = models.CharField(_("Prepared by"), max_length=80, blank=True, default="")
    sign_title = models.CharField(_("Your title"), max_length=80, blank=True, default="")
    sign_second = models.CharField(_("Second person to sign"), max_length=80, blank=True, default="")
    sign_date = models.BooleanField(_("A line for the date"), default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["user", "key", "lang"], name="one_look_per_file")]

    def __str__(self):
        return f"{self.user_id}:{self.key}"


class MessageText(models.Model):
    """Your own words for one of the ready messages, in one language. No row: the app's own words go (apps/core/mywords.py)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="message_texts")
    key = models.CharField(max_length=20)                       # which message: mywords.KINDS
    lang = models.CharField(max_length=5)                       # "bn" or "en": nudges.LANGUAGES
    text = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["user", "key", "lang"], name="one_text_per_message")]

    def __str__(self):
        return f"{self.user_id}:{self.key}:{self.lang}"
