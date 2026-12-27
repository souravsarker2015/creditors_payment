"""Closing a card for good, step by step (cards/close.html), and a card nobody uses.

  * steps(): what to settle before asking the bank — what's owed, points, subscriptions, auto-debit, family cards, open
    complaints, money the bank holds — each worked out from the card, with a link that does it.
  * ask(): the day the bank was told, with its number. With nothing owed it has 7 working days (circular 9 of March 2026, 16c):
    `due` is that day, and the alerts say when it's gone by.
  * done(): the bank said it's closed: the card is no longer in use, its history stays, and a line is kept. reopen() takes it back.
  * idle(): the last time the card was used at all; banks mark one unused for 12 months as dormant, and at 24 may switch it off (16e, f).
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import care, rules
from . import services as sv
from .bankdays import Days
from .models import CardChange, EntryKind

ZERO = Decimal(0)
USES = (EntryKind.SPEND, EntryKind.CASH, EntryKind.MERCHANT, EntryKind.PAY)       # 16e: "transactions or payments or cash withdrawal"
WARN_MONTHS = 2               # told this long before a card counts as dormant
OFF_MONTHS = 24               # then the bank may switch it off


@dataclass
class Step:
    key: str
    ok: bool                  # None: nothing to settle, only to know
    title: str
    text: str = ""
    url: str = ""
    action: str = ""


def steps(st, today):
    """What to settle before the bank is asked, in the order to do it."""
    c, out = st.card, []
    here = reverse("card_detail", args=[c.pk])
    if st.owed > 0:
        out.append(Step("owed", False, _("Pay the %(a)s you still owe") % {"a": money(st.owed)},
                        (_("%(e)s of it is EMI still to come. Ask the bank what it takes to close them early.") % {"e": money(st.emi_left)}) if st.emi_left > 0
                        else _("Ask the bank for the exact amount too: a last fee or interest may not be here yet."),
                        reverse("card_entry_add", args=[c.pk, "pay"]) + f"?amount={max(st.owed, ZERO)}", _("Record the payment")))
    else:
        out.append(Step("owed", True, _("Nothing is owed on it")))
    if st.owed < 0:
        out.append(Step("credit", None, _("The bank has %(a)s of yours") % {"a": money(-st.owed)},
                        _("When the card is closed, the bank has to send it to your bank account. Give them the account number.")))
    if c.points_per is not None:
        p = sv.points_state(c, today)
        if p.balance > 0:
            out.append(Step("points", False, ngettext("Use your %(n)s point first", "Use your %(n)s points first", p.balance) % {"n": f"{p.balance:,}"},
                            _("They're gone once the card is closed."), here + "#cc-points-title", _("Your points")))
        else:
            out.append(Step("points", True, _("No points left on it")))
    subs = care.subscriptions(c)
    if subs:
        out.append(Step("subs", False, ngettext("Move %(n)s subscription to another card", "Move %(n)s subscriptions to another card", len(subs)) % {"n": len(subs)},
                        ", ".join(r.label for r in subs[:5]) + ("…" if len(subs) > 5 else ""), reverse("card_repeats"), _("See them")))
    else:
        out.append(Step("subs", True, _("No subscription is charged to it")))
    if c.auto_pay:
        out.append(Step("auto", False, _("Turn off its auto-debit"), _("At the bank first, then here. Otherwise it could take money for a last small bill."),
                        reverse("card_edit", args=[c.pk]) + "#auto_pay-group", _("Edit card")))
    n = c.addons.filter(is_active=True).count()
    if n:
        out.append(Step("family", None, ngettext("%(n)s family card stops too", "%(n)s family cards stop too", n) % {"n": n}, _("Tell them before you ask the bank."),
                        here + "#addons", _("See them")))
    n = care.open_disputes(card=c).count()
    if n:
        out.append(Step("disputes", False, ngettext("%(n)s complaint is still open", "%(n)s complaints are still open", n) % {"n": n},
                        _("Get the money back before the card is closed."), here, _("See them")))
    fee = fee_bill(c, today)
    if fee:
        out.append(Step("fee", None, _("Ask before %(d)s, and there's no next annual fee") % {"d": date_format(fee, "j M Y")},
                        _("%(a)s comes on that bill if the card is still open.") % {"a": money(c.annual_due)}))
    return out


def fee_bill(c, today):
    """The next bill with an annual fee on it, when that's within the next half year."""
    if not (c.annual_fee and c.annual_fee_month):
        return None
    for y in (today.year, today.year + 1):
        s = sv.bill_on(c, y, c.annual_fee_month)
        if s > today:
            return s if (s - today).days <= 183 and not sv.fee_free(c, s) else None
    return None


def ready(rows):
    return all(s.ok is not False for s in rows)


def due(c):
    """The last day the bank has to close it, once it was asked."""
    return Days().add(c.close_asked, rules.CLOSE_DAYS) if c.close_asked else None


def ask(c, on, ref=""):
    c.close_asked, c.close_ref = on, ref.strip()[:60]
    c.save(update_fields=["close_asked", "close_ref"])


def forget(c):
    """Changed your mind, or never asked."""
    c.close_asked, c.close_ref = None, ""
    c.save(update_fields=["close_asked", "close_ref"])


@transaction.atomic
def done(c, on):
    c.closed_on, c.is_active = on, False
    c.save(update_fields=["closed_on", "is_active"])
    CardChange.objects.create(card=c, kind=CardChange.CLOSED, date=on, note=c.close_ref)


@transaction.atomic
def reopen(c):
    """It's used again after all: as if it was never closed."""
    if c.closed_on:
        c.changes.filter(kind=CardChange.CLOSED, date=c.closed_on).delete()
    c.closed_on, c.close_asked, c.close_ref = None, None, ""
    c.save(update_fields=["closed_on", "close_asked", "close_ref"])


# ── A card nobody uses ───────────────────────────────────────────────────────

@dataclass
class Idle:
    last: date                # the last time it was used, or the day you got it
    never: bool
    on: date                  # the day it counts as dormant
    off: date                 # the day the bank may switch it off
    stage: str                # near · dormant · off


def _months_on(d, n):
    y, m = sv._step(d.year, d.month, n)
    return sv._day(y, m, d.day)


def idle(st, today, months):
    """Unused so long that the bank may soon mark it (or has marked it) dormant. None when it's in use, or not checked (months 0)."""
    c = st.card
    if not months or not c.is_active or c.lost_on or c.close_asked:
        return None
    used = [x.date for x in st.events if x.date <= today and (x.kind in USES or x.kind == "pay_other")]
    start = c.opened_on or c.opening_date
    last = max(used) if used else start
    on, off = _months_on(last, months), _months_on(last, OFF_MONTHS)
    if today < _months_on(last, max(months - WARN_MONTHS, 1)):
        return None
    stage = "off" if months < OFF_MONTHS and today >= off - timedelta(days=60) else "dormant" if today >= on else "near"
    return Idle(last, not used, on, off, stage)
