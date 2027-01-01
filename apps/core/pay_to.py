"""Where the money goes. Two things, both plain text, a line for each place ("bKash 01711-111111"):

- theirs: a field on creditors, shops and family members (`pay_to`), shown on their page with a button that copies just the number;
- yours: on the page of your own words (mywords.py), put at the end of the messages that ask for money, or where {pay_to} stands in your
  own text. Kept as a MessageText with the key MINE and no language: a number is the same in both.
"""
import re
from dataclasses import dataclass

from django import forms
from django.db import models
from django.utils.translation import gettext as _, gettext_lazy as _l

MINE = "pay_to"
MOST = 200                                                          # letters of yours: it goes along in an SMS
NUMBER = re.compile(r"\+?[0-9০-৯](?:[ .\-]?[0-9০-৯]){4,}")           # five digits or more, however they're grouped
HELP = _l("Their bKash, Nagad or bank account, a line for each. It's on their page, with a button to copy the number.")


def field():
    return models.TextField(_l("Where to send the money"), max_length=300, blank=True, default="")


def widget():
    return forms.Textarea(attrs={"class": "form-input", "rows": 2, "maxlength": 300, "placeholder": _l("e.g. bKash 01711-111111")})


def tidy(text):
    """No empty lines, no spaces at the ends."""
    return "\n".join(x for x in (" ".join(line.split()) for line in (text or "").splitlines()) if x)


@dataclass
class Line:
    text: str
    number: str          # what the button copies: the longest number in the line, without spaces and dashes; none: the whole line


def lines(text):
    out = []
    for line in tidy(text).splitlines():
        found = [re.sub(r"[ .\-]", "", n) for n in NUMBER.findall(line)]
        out.append(Line(line, max(found, key=len) if found else line))
    return out


def mine(user_id):
    """Where people can send you money, as you wrote it; "" when you didn't."""
    from .mywords import saved

    return saved(user_id).get((MINE, ""), "") if user_id else ""


def tail(where):
    return f"\n\n{_('You can send it here:')}\n{where}"


def asked(person, text):
    """`text` asks this person for money: with your numbers under it, unless they're in it already ({pay_to} in your own words)."""
    where = mine(getattr(person, "user_id", None))
    return text if not where or where in text else text + tail(where)
