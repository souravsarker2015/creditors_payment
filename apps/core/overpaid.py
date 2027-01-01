"""More was paid than was owed: a creditor who got too much back, a debtor who gave too much, a shop paid ahead.

The balance is then below zero. "You still owe −৳600" says nothing to most people, so every page says it in words, with the amount as a
plain number, and offers to write down that it came back. Nothing about the sums changes: what was paid too much is still taken off the
total, and the lists say so, or the cards wouldn't add up to it.
"""
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlencode

from django.utils.translation import gettext as _

from .templatetags.ui import money


@dataclass
class Over:
    amount: Decimal
    label: str           # above the amount
    say: str             # one line: what it means
    hint: str            # under a total that holds more than one person: why the cards don't add up to it
    button: str = ""     # it came back: written as an ordinary entry
    query: str = ""      # …with this in the address of their page, which opens the form filled in


def over(kind, remaining):
    """An Over when `remaining` is below zero, else None. kind: "creditor", "debtor", "shop"."""
    if remaining is None or remaining >= 0:
        return None
    a = -remaining
    words = {"a": money(a)}
    if kind == "debtor":
        return Over(a, _("They gave you too much"), _("They gave you %(a)s more than they owed. It's taken off your total until you give it back or lend to them again.") % words,
                    _("%(a)s you got too much is taken off") % words, _("I gave it back"), _back("LEND", a, _("Gave back what they paid too much")))
    if kind == "shop":
        return Over(a, _("Paid ahead"), _("You've paid %(a)s more than you bought. It comes off the next thing you buy there on credit.") % words, _("%(a)s paid ahead is taken off") % words)
    return Over(a, _("You gave back too much"), _("You gave back %(a)s more than you owed. It's taken off your total until they return it or you borrow again.") % words,
                _("%(a)s you gave too much is taken off") % words, _("They returned it"), _back("BORROW", a, _("They returned what I paid too much")))


def _back(kind, amount, note):
    return urlencode({"record": kind, "amount": f"{amount:.2f}", "note": note})

