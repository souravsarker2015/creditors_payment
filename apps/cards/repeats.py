"""Repeating purchases (CardRepeat): Netflix, a mobile package, the gym — charged to a card every month.

On its day each one is entered for you as a purchase, through the same form and checks as one you type (so it never
takes a card over its limit). If it can't be entered — no room on the card — it's marked as missed, and an alert asks
you to record it by hand or skip it. Until its day comes, it counts against your caps as "coming".
"""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from .models import CardEntry, CardRepeat, EntryKind

ZERO = Decimal(0)
CATCH_UP = 12          # at most this many months entered in one go (a long time away)


def on_day(rep, year, month):
    """Its day in that month: the 31st is the last day of a shorter month."""
    return date(year, month, min(rep.day, monthrange(year, month)[1]))


def _months(first, last):
    y, m = first.year, first.month
    while (y, m) <= (last.year, last.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def due_days(rep, today):
    """The days it was due, after the last one dealt with, up to today (oldest first)."""
    first = rep.start
    if rep.last_made and rep.last_made >= first:
        first = rep.last_made + timedelta(days=1)
    if first > today:
        return []
    return [d for d in (on_day(rep, y, m) for y, m in _months(first, today)) if first <= d <= today][:CATCH_UP]


def next_day(rep, today):
    """The next day it's due, after today (or today, when not yet dealt with)."""
    start = max(rep.start, today)
    if rep.last_made and rep.last_made >= start:
        start = rep.last_made + timedelta(days=1)
    for y, m in _months(start, date(start.year + 1, start.month, 1)):
        d = on_day(rep, y, m)
        if d >= start:
            return d
    return None


def taka(rep):
    """What it comes to in taka: its amount — or its dollars at the card's rate (and the bank's fee on dollars)."""
    if rep.usd:
        rate = rep.card.usd_rate or ZERO
        fee = (rep.card.usd_fee_rate or ZERO) / 100
        return (rep.usd * rate * (1 + fee)).quantize(Decimal("0.01"))
    return rep.amount or ZERO


def entry_data(rep, on):
    """The purchase form's fields for it, due on `on`."""
    data = {"card": rep.card_id, "holder": rep.holder_id or "", "category": rep.category_id or "",
            "date": on.isoformat(), "note": rep.name, "splits": ""}
    if rep.usd:
        data.update({"currency": "usd", "usd": str(rep.usd), "usd_rate": "", "amount": "", "add_fee": "on"})
    else:
        data.update({"currency": "bdt", "amount": str(rep.amount or "")})
    return data


def due_note(rep, due):
    """The note of one entered on another day than its own: “Netflix (due 5 Dec)”."""
    from django.utils.formats import date_format

    return (_("%(name)s (due %(d)s)") % {"name": rep.name, "d": date_format(due, "j M")})[:200]


def make_one(rep, on, user, due=None):
    """Enter it for day `on` (`due`: its own day, when that's another). (entry, None) — or (None, the reason it couldn't be)."""
    from .forms import EntryForm

    data = entry_data(rep, on)
    if due and due != on:
        data["note"] = due_note(rep, due)
    form = EntryForm(data, user=user, kind=EntryKind.SPEND, instance=CardEntry(repeat=rep))
    if not form.is_valid():
        errs = [str(e) for errors in form.errors.values() for e in errors]
        return None, (errs[0] if errs else _("It didn't fit."))
    return form.save(), None


@dataclass
class Made:
    made: list           # CardEntry entered for you
    missed: list         # CardRepeat that couldn't be (missed_on is set; .why the reason, .new_miss: not said before)


def make_due(user, today):
    """Enter every repeating purchase that's due, once. Safe to call on every page: it claims each day first."""
    made, missed = [], []
    reps = (CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True, start__lte=today)
            .select_related("card", "category", "holder"))
    for rep in reps:
        for on in due_days(rep, today):
            rep.new_miss = rep.missed_on != on            # tried before and didn't fit: no new word about it
            # claim the day first (write first: two pages at once can't both enter it)
            if not CardRepeat.objects.filter(pk=rep.pk, last_made=rep.last_made).update(last_made=on, missed_on=None):
                break
            old, rep.last_made = rep.last_made, on
            entry, why = make_one(rep, on, user)
            if entry is None and on < today:      # it didn't fit on its day: the card had no room then — maybe it has now
                entry, _why = make_one(rep, today, user, due=on)
            if entry is None:
                CardRepeat.objects.filter(pk=rep.pk).update(last_made=old, missed_on=on)
                rep.last_made, rep.missed_on, rep.why = old, on, why
                missed.append(rep)
                break
            rep.missed_on = None
            made.append(entry)
    return Made(made, missed)


def coming(user, today, holder=False):
    """Repeating purchases still to come this month (not entered yet): [(CardRepeat, day)], soonest first.
    `holder`: an AddonCard — only theirs; False — everyone's."""
    reps = CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card", "category", "holder")
    if holder is not False:
        reps = reps.filter(holder=holder)
    end = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    out = []
    for rep in reps:
        if rep.missed_on:
            continue                      # waiting on you: it's in the alerts, not "coming"
        d = next_day(rep, today)
        if d is not None and today <= d < end and d >= rep.start and not (rep.last_made and rep.last_made >= d):
            out.append((rep, d))
    out.sort(key=lambda x: (x[1], x[0].name))
    return out


def coming_by_cat(user, today, holder=False):
    """{category id: taka still coming this month from repeating purchases}."""
    out = {}
    for rep, _d in coming(user, today, holder):
        out[rep.category_id] = out.get(rep.category_id, ZERO) + taka(rep)
    return out


def missed(user):
    return CardRepeat.objects.filter(card__user=user, is_active=True, missed_on__isnull=False).select_related("card")
