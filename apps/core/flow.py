"""The "Record money" shortcut: Home → pick a person → their page opens with
the entry form ready (and the right kind already chosen).

A detail page reads ?record=<TYPE> to preselect the kind and open the form;
a create page carries the same parameter through, so adding a new person
lands straight on that form too.
"""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy as _l

from .templatetags.ui import money

PARAM = "record"


def record_initial(request, choices, initial=None):
    """`initial` for an entry form, with the kind from ?record= when it is one
    of `choices` (the model's transaction types)."""
    initial = dict(initial or {})
    kind = request.GET.get(PARAM)
    if kind and kind in {value for value, _label in choices}:
        initial["transaction_type"] = kind
    amount = _amount(request.GET.get("amount"))
    if amount is not None:
        initial["amount"] = amount
    note = " ".join(request.GET.get("note", "").split())[:200]
    if note and kind:
        initial["note"] = note
    return initial


def _amount(raw):
    """A positive amount from a link (?amount=1500.50), else None."""
    from decimal import Decimal, InvalidOperation

    try:
        value = Decimal((raw or "").strip())
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0 or value >= Decimal("1e10"):
        return None
    return value.quantize(Decimal("0.01"))


def record_next(request, url_name, pk):
    """After adding a person from the picker, go to their page with the entry
    form open. None when the person wasn't added from the picker."""
    if PARAM not in request.GET:
        return None
    url = reverse(url_name, args=[pk])
    kind = request.GET.get(PARAM)
    if kind:
        url += "?" + urlencode({PARAM: kind})
    return redirect(url + "#record")


def warn_if_overpaid(request, name, remaining):
    """After a payment: one zero too many is easy to type and hard to see later. It's saved all the same
    (paying ahead is real), but said out loud."""
    if remaining < 0:
        messages.warning(request, _("That's %(extra)s more than the balance with %(name)s. If it was a typing slip, edit the entry.") % {
            "extra": money(-remaining), "name": name})


def warn_if_not_yet(request, day):
    """An entry dated after today counts from now on all the same. Usually it's a wrong month or year, so it's said out loud."""
    if day and day > timezone.localdate():
        messages.warning(request, _("%(d)s hasn't come yet, but it's counted already. If it was a slip, edit the entry's date.") % {"d": date_format(day, "j M Y")})


SAID = {   # what was written down, and where it leaves you with them: (still open, nothing left)
    "BORROW": (_l("%(a)s borrowed from %(n)s. You owe them %(left)s now."), _l("%(a)s borrowed from %(n)s.")),
    "REPAY": (_l("%(a)s paid back to %(n)s. You still owe %(left)s."), _l("%(a)s paid back to %(n)s. All paid back. Well done!")),
    "LEND": (_l("%(a)s lent to %(n)s. They owe you %(left)s now."), _l("%(a)s lent to %(n)s.")),
    "RECEIVE": (_l("%(a)s back from %(n)s. They still owe you %(left)s."), _l("%(a)s back from %(n)s. All settled!")),
    "PURCHASE": (_l("%(a)s bought from %(n)s on credit. You owe them %(left)s now."), _l("%(a)s bought from %(n)s on credit.")),
    "PAYMENT": (_l("%(a)s paid to %(n)s. You still owe %(left)s."), _l("%(a)s paid to %(n)s. Nothing left to pay there. Well done!")),
}


def said_saved(request, person, kind, amount):
    """After an entry on someone's page: what it was, and what's still open between you."""
    left = person.remaining
    messages.success(request, SAID[kind][0 if left > 0 else 1] % {"a": money(amount), "n": person.name, "left": money(max(left, 0))})


def fresh_start(request, person, amount, day):
    """Something new was borrowed (lent, bought on credit) after everything before it was settled: the old due date was for that, so
    it goes, or they'd be late from the first minute. Not with an installment plan, which keeps the date itself (plans/services.py)."""
    if not person.due_date or person.due_date >= day or getattr(person, "plan", None) or person.remaining - amount > 0:
        return
    old, person.due_date = person.due_date, None
    person.save(update_fields=["due_date"])
    messages.info(request, _("The old due date, %(d)s, is taken off: what it was for is settled. If there's a new day, set it with “Edit Profile”.") % {
        "d": date_format(old, "j M Y")})


def once_an_hour(key):
    """True the first time in an hour. A page that sends mail on the way uses it: when mail is down, every
    visit would otherwise wait out the timeout, and two tabs opening together would send it twice."""
    return cache.add(f"once-an-hour:{key}", 1, 60 * 60)
