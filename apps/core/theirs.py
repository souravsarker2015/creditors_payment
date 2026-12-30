"""The language of one person: what goes to them (a WhatsApp or SMS message, their statement, a slip) is in it by itself.

A field on creditors, debtors, shops, contributors, family members and card merchants (`language`, empty: the one you picked for
everybody). Picking another one on a page for one person still works, for that once.
"""
from django.db import models
from django.utils import translation
from django.utils.translation import gettext_lazy as _, pgettext_lazy

CHOICES = [("", pgettext_lazy("language", "As usual")), ("bn", "বাংলা"), ("en", "English")]
HELP = _("Their messages, statement and slips are in it by themselves. “As usual”: in the language you picked for everybody.")


def field():
    return models.CharField(_("Write to them in"), max_length=2, blank=True, default="", choices=CHOICES)


def of(person):
    """"bn", "en" or "": what was set for them."""
    lang = getattr(person, "language", "")
    return lang if lang in ("bn", "en") else ""


def on(person, lang=""):
    """A context in their language; without one, in `lang` or the one that's on."""
    return translation.override(of(person) or lang or translation.get_language())
