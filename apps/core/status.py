"""Shared Active/Inactive handling for records that can be archived
(creditors, debtors, shops, contributors, household members, income sources, categories, ...).

Inactive records are hidden from list pages (by default) and from pickers.
For the ones with a running balance — creditors, debtors, shops, contributors and household members
(LEDGER_KINDS) — inactive also means set aside: left out of every total, until the record is made
active again or "Count inactive too" is ticked on its dashboard (counted()). What's left out is always
said under the totals, so a balance is never lost from sight. Categories and income sources only name
money that came and went, so marking one inactive changes no number.
"""

from decimal import Decimal

from django.contrib import messages
from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

STATUS_ACTIVE = "active"
STATUS_INACTIVE = "inactive"
STATUS_ALL = "all"
STATUS_CHOICES = (STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ALL)


def apply_status_filter(request, qs):
    """Reads the `status` GET param and narrows `qs` accordingly.

    Returns (status, filtered_qs, counts) where counts holds the number of
    active / inactive / all records in `qs` *before* the status filter, so
    the tabs can show how many records each one would reveal.
    """
    status = request.GET.get("status", STATUS_ACTIVE).strip().lower()
    if status not in STATUS_CHOICES:
        status = STATUS_ACTIVE

    counts = qs.aggregate(
        active=Count("pk", filter=Q(is_active=True)),
        inactive=Count("pk", filter=Q(is_active=False)),
    )
    counts["all"] = counts["active"] + counts["inactive"]

    if status == STATUS_ACTIVE:
        qs = qs.filter(is_active=True)
    elif status == STATUS_INACTIVE:
        qs = qs.filter(is_active=False)
    return status, qs, counts


def active_or_current(qs, current_pk=None):
    """Active records, plus the currently selected one (so editing an old
    entry that points at an inactive record doesn't silently drop it)."""
    condition = Q(is_active=True)
    if current_pk:
        condition |= Q(pk=current_pk)
    return qs.filter(condition)


ZERO = Decimal("0")


def open_balance(qs, out_type, in_type, rel="transactions"):
    """What the people (or shops) in `qs` still have open, all together: money out minus money back."""
    zero = Value(0, output_field=DecimalField())
    row = qs.aggregate(
        out=Coalesce(Sum(f"{rel}__amount", filter=Q(**{f"{rel}__transaction_type": out_type})), zero),
        back=Coalesce(Sum(f"{rel}__amount", filter=Q(**{f"{rel}__transaction_type": in_type})), zero),
    )
    return row["out"] - row["back"]


def counted(request, qs, amount, label=None):
    """The people a dashboard's totals count: inactive ones are left out, unless "Count inactive too"
    (?inactive=1) is ticked. Returns (qs, note) — the note says what was left out, for the line under the
    totals: {"on", "count", "amount", "toggle_url"}. `amount(qs)` is what a set of them adds up to (the
    balance still open, or what they gave)."""
    on = request.GET.get("inactive") == "1"
    idle = qs.filter(is_active=False)
    n = idle.count()
    params = request.GET.copy()
    params.pop("page", None)
    if on:
        params.pop("inactive", None)
    else:
        params["inactive"] = "1"
    note = {"on": on, "count": n, "amount": amount(idle) if n else ZERO, "label": label or _("still open"),
            "toggle_url": request.path + ("?" + params.urlencode() if params else "")}
    return (qs if on else qs.filter(is_active=True)), note


def toggle_active(request, obj, fallback_url, left_open=None):
    """Flips obj.is_active, flashes a message and redirects back to the
    page the request came from (via a `next` field), else `fallback_url`.
    `left_open` (a ledger's open balance, or None for a category/source) says the money set aside with it."""
    from apps.core.templatetags.ui import money

    obj.is_active = not obj.is_active
    obj.save(update_fields=["is_active"])
    if obj.is_active:
        messages.success(request, _("'%(name)s' is active again.") % {"name": obj}
                         + (" " + _("Their balance counts in your totals again.") if left_open else ""))
    elif left_open is None:
        messages.success(
            request,
            _("'%(name)s' marked inactive. It's hidden from lists and pickers; the money already recorded under it still counts.")
            % {"name": obj},
        )
    elif left_open:
        messages.warning(
            request,
            _("'%(name)s' marked inactive: hidden from lists and left out of your totals — %(amount)s still open is not counted. "
              "Make them active again to count it.") % {"name": obj, "amount": money(abs(left_open))},
        )
    else:
        messages.success(request, _("'%(name)s' marked inactive: hidden from lists and left out of your totals.") % {"name": obj})

    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect(fallback_url)


def delete_record(request, obj, list_url, back_url):
    """Deletes a person/shop/source and every entry under it into Recently
    deleted (kept 30 days, restorable as it was), for one added by mistake.
    Archiving stays the way to hide one whose history should keep counting."""
    from apps.trash.undo import delete_with_undo

    name = str(obj)
    delete_with_undo(request, obj, _("Deleted: %(name)s, with all their entries.") % {"name": name}, label=name, back_url=back_url)
    return redirect(list_url)
