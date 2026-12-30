"""Match a card's records with the bank's list: tick each one the bank shows too, and what is different gets smaller until it's found.

The bill check (views.bill_check_view) says *that* a figure differs; this page finds *what*. Two ways in: what the bank's app says is
owed now, against the records since the last bill, or one of the last bills. Ticks are CardEntry.on_statement, the same ones the bill
check's subscriptions and the bank's PDF use. The page looks at the records too and says which one would explain the difference by
itself: one the bank doesn't have, two together, one that went the wrong way, digits that changed places.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from apps.core import matched
from apps.core.templatetags.ui import money, signed_money

from . import services as sv
from .models import BillCheck, Card, CardEntry, EntryKind

ZERO = Decimal(0)
BILLS = 3                    # how many of the last bills can be matched here
NEAR = 1                     # under a taka is rounding, as in services.check_bill
ALL = "all"                  # the period with everything since the last bill, when there is also "new since it matched"
KEPT = "card_match"          # what was typed, in the session: still there after adding or changing a record; gone the next day


@dataclass
class Period:
    key: str                 # "" for now, or the bill's day
    label: str
    first: date
    end: date
    app: Decimal             # what the app says: owed now, or the bill's total
    bill: object = None
    since: object = None     # only what is new after it matched (core/matched.Since)


@dataclass
class Hint:
    icon: str
    text: str
    entries: list
    removed: bool = False    # it's about a record that isn't there any more


def moves_of(st, today):
    """The card's events as core/matched.py reads them, oldest first."""
    return [matched.Move(e.date, e.owed, (e.entry.note if e.entry is not None else "") or str(e.title), e) for e in st.events if e.date <= today and e.owed]


def keep(c, today, fixed=ZERO):
    """The app and the bank say the same now: noted (after whatever put it right was saved)."""
    st = sv.card_state(c, today)
    return matched.keep(c, moves_of(st, today), st.owed, today, fixed)


def periods(st, today, new=None):
    """What can be matched: now (what is new since it last matched, or all since the last bill), and the last bills, newest first."""
    c, last = st.card, st.bill
    since = sv.cutoff(c, last.date) + timedelta(days=1) if last else c.opening_date
    out = [Period("", _("Now"), min(since, today), today, st.owed)]
    if new:
        first = min([m.date for m in new.new] + [new.day])
        name = _("New since today's match") if new.day == today else _("New since it matched, %(d)s") % {"d": date_format(new.day, "j M")}
        out = [Period("", name, first, today, st.owed, since=new), Period(ALL, _("Since the last bill"), min(since, today), today, st.owed)]
    for b in list(reversed(st.bills))[:BILLS]:
        first, end = sv.covers(c, b.date)
        out.append(Period(b.date.isoformat(), _("%(d)s bill") % {"d": date_format(b.date, "j M")}, first, end, b.closing, b))
    return out


def split_rows(st, p):
    """(records to tick, what the app counts by itself: EMI, the dollar's rate, another card's bill paid with this one…), newest first."""
    mine, own = [], []
    for e in reversed(st.events):
        if not p.first <= e.date <= p.end or p.since and not p.since.has(e):
            continue
        if e.entry is not None and e.entry.card_id == st.card.pk and e.kind != "pay_other":
            if e.kind != EntryKind.ADJUST:
                mine.append(e.entry)
                continue
        e.shown = e.billable if p.bill else e.owed
        if e.shown:
            own.append(e)
    return mine, own


def _close(a, b):
    return abs(a - b) < NEAR


def _digits(x):
    return sorted(f"{abs(x):.2f}".replace(".", ""))


def _name(e):
    return f"{e.note or e.title}, {date_format(e.date, 'j M')}, {money(e.debt.copy_abs())}"


def hints(entries, diff, swapped=""):
    """The records that would explain `diff` (the bank's figure less the app's) by themselves, the likeliest first.
    A wallet's records come here too (wallets/match.py), with their own words for one written the wrong way round (`swapped`)."""
    swapped = swapped or _("%(a)s: could it have gone the other way? Written as money back when it was spent, or as spent when it came back.")
    if abs(diff) < NEAR:
        return []
    left = [e for e in entries if not e.on_statement]
    out = []
    for e in left:                                         # gone from the app, it would match
        if _close(-e.debt, diff):
            twin = next((x for x in entries if x.pk != e.pk and x.kind == e.kind and x.amount == e.amount and abs((x.date - e.date).days) <= 3), None)
            if twin and any(twin in h.entries for h in out):
                continue
            out.append(Hint("copy", _("Written down twice? %(a)s is there two times, and one of them is exactly the difference.") % {"a": _name(e)}, [e, twin]) if twin else
                       Hint("search", _("%(a)s is exactly the difference. Isn't it on the bank's list?") % {"a": _name(e)}, [e]))
    if not out:                                            # two together
        for i, a in enumerate(left):
            b = next((x for x in left[i + 1:] if _close(-(a.debt + x.debt), diff)), None)
            if b:
                out.append(Hint("search", _("These two together are exactly the difference: %(a)s and %(b)s.") % {"a": _name(a), "b": _name(b)}, [a, b]))
                break
    for e in left:
        if _close(-2 * e.debt, diff):                      # a purchase that was a refund, or the other way round
            out.append(Hint("repeat", swapped % {"a": _name(e)}, [e]))
        elif not e.in_usd and not e.fee:
            real = (e.debt + diff) * (1 if e.debt > 0 else -1)          # what its amount would have to be
            if real > 0 and (_digits(real) == _digits(e.amount) or real in (e.amount * 10, e.amount / 10)):
                out.append(Hint("edit", _("%(a)s: the bank may have %(b)s. The digits are easy to mix up.") % {"a": _name(e), "b": money(real)}, [e]))
    return out[:3]


def read_amount(text):
    """What was typed as a figure ("12,500.50", "৳12500", Bangla digits too), or None."""
    text = "".join(ch for ch in str(text or "") if ch not in "৳, \u00a0").replace("−", "-")
    try:
        x = Decimal(text)
    except InvalidOperation:
        return None
    return x.quantize(Decimal("0.01")) if x.is_finite() and abs(x) < 10 ** 10 else None


def _typed(request, c, p, today):
    """The bank's figure for this period: just typed, in the address, typed earlier today, or the bill's last check."""
    slot = f"{c.pk}:{p.key if p.bill else ''}"
    box = {k: v for k, v in (request.session.get(KEPT) or {}).items() if v[1] == today.isoformat()}
    given = request.POST.get("bank") if request.method == "POST" else request.GET.get("bank")
    if given is not None:
        x = read_amount(given)
        if x is None:
            box.pop(slot, None)
        else:
            box[slot] = [str(x), today.isoformat()]
        if box != request.session.get(KEPT):
            request.session[KEPT] = box
        return x
    if slot in box:
        return Decimal(box[slot][0])
    last = sv.last_checks(c).get(p.bill.date) if p.bill else None
    return last.total if last else None


def _here(c, p):
    return reverse("card_match", args=[c.pk]) + (f"?{urlencode({'bill': p.key})}" if p.key else "")


def _base(request, c, today):
    """What it was when it last matched. Matched on this page today: the one before that, so the list you're on doesn't empty itself."""
    kept = (request.session.get(KEPT) or {}).get(f"{c.pk}:base")
    return kept[0] if kept and kept[1] == today.isoformat() else c.matched


def _look(request, c, key, today):
    st = sv.card_state(c, today)
    new = matched.since(_base(request, c, today), moves_of(st, today), st.owed)
    every = periods(st, today, new)
    p = next((x for x in every if x.key == key), every[0])
    bank = _typed(request, c, p, today)
    entries, own = split_rows(st, p)
    diff = bank - p.app if bank is not None else None
    if diff is not None and abs(diff) < NEAR:
        diff = ZERO
    ticked = [e for e in entries if e.on_statement]
    left = [e for e in entries if not e.on_statement]
    unticked = sum((e.debt for e in left), ZERO)
    earlier = None                                         # was it different already on the last bill?
    if not p.bill and st.bill and not (new and new.day > st.bill.date):
        chk = sv.last_checks(c).get(st.bill.date)
        gap = chk.total - st.bill.closing if chk else None
        earlier = {"bill": next(x for x in every if x.bill), "checked": chk is not None, "ok": gap is not None and abs(gap) < NEAR,
                   "same": bool(diff) and gap is not None and abs(gap) >= NEAR and _close(gap, diff)}
    found = hints(entries, diff) if diff else []
    if diff and not p.bill:
        found = [Hint(icon, text, [e.entry] if e is not None and e.entry is not None and e.entry.card_id == c.pk else [], removed=icon == "trash")
                 for icon, text, e in matched.reasons(new, diff)] + found
    here = _here(c, p)
    add = {"amount": f"{abs(diff):f}", "date": p.end.isoformat(), "next": here} if diff else {}
    return {
        "c": c, "p": p, "periods": every, "bank": bank, "diff": diff, "more": diff is not None and diff > 0, "gap": abs(diff) if diff else ZERO,
        "entries": entries, "own": own, "ticked": len(ticked), "left": left, "all_ticked": bool(entries) and not left,
        "explained": bool(diff) and bool(ticked) and bool(left) and _close(-unticked, diff),
        "hints": found[:3], "new": new, "earlier": earlier, "here": here,
        "add_charge": reverse("card_entry_add", args=[c.pk, "charge"]) + "?" + urlencode(add),
        "add_spend": reverse("card_entry_add", args=[c.pk, "spend"]) + "?" + urlencode(add),
        "add_refund": reverse("card_entry_add", args=[c.pk, "refund"]) + "?" + urlencode(add),
        "add_pay": reverse("card_entry_add", args=[c.pk, "pay"]) + "?" + urlencode(add),
        "past": matched.past(c), "today": today, "back": reverse("card_detail", args=[c.pk]) + ("?tab=bills" if p.bill else ""),
    }


def _keep_checked(request, c, p, bank, today, fixed=ZERO):
    """It matches: the card counts as looked at today and what it owes is noted, a bill counts as checked."""
    if p.bill is None:
        before, box = keep(c, today, fixed), dict(request.session.get(KEPT) or {})
        slot = box.get(f"{c.pk}:base")
        if not (slot and slot[1] == today.isoformat()):                # (None: it never matched before)
            request.session[KEPT] = {**box, f"{c.pk}:base": [before, today.isoformat()]}
        return
    last = sv.last_checks(c).get(p.bill.date)
    if last is None or abs(last.total - p.app) >= NEAR:
        BillCheck.objects.create(card=c, bill_date=p.bill.date, total=bank)


@login_required
def match_start_view(request):
    """Which card? Straight on when there is only one."""
    rows = [st for st in sv.states(request.user, timezone.localdate()) if st.card.is_active]
    if not rows:
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    if len(rows) == 1:
        return match_view(request, rows[0].card.pk)
    return render(request, "cards/match_start.html", {"rows": sorted(rows, key=lambda st: st.card.checked_on or date.min), "today": timezone.localdate()})


@login_required
def match_view(request, pk):
    c = get_object_or_404(Card.objects.select_related("bank"), pk=pk, user=request.user)
    today = timezone.localdate()
    key = request.GET.get("bill", "")
    if request.method == "POST":
        shown = {int(i) for i in request.POST.getlist("shown") if i.isdecimal()}
        seen = {int(i) for i in request.POST.getlist("seen") if i.isdecimal()} & shown
        with transaction.atomic():                         # write first, then read (SQLite)
            CardEntry.objects.filter(card=c, pk__in=seen, on_statement=False).update(on_statement=True)
            CardEntry.objects.filter(card=c, pk__in=shown - seen, on_statement=True).update(on_statement=False)
    look = _look(request, c, key, today)
    if request.method == "POST":
        if look["diff"] == 0:
            _keep_checked(request, c, look["p"], look["bank"], today)
        look["bad"] = look["bank"] is None and bool(request.POST.get("bank", "").strip())
        if request.headers.get("HX-Request"):
            return render(request, "cards/_match_result.html", look)
        if look["bad"]:
            messages.error(request, _("That isn't an amount. Type only the figure, like 12500."))
        return redirect(look["here"])
    return render(request, "cards/match.html", look)


@login_required
def match_fix_view(request, pk):
    """The last way out: what couldn't be found is put right with a correction. Only once every record is ticked: before that it may just
    be one of those."""
    c = get_object_or_404(Card, pk=pk, user=request.user)
    today = timezone.localdate()
    if request.method != "POST":
        return redirect("card_match", pk=c.pk)
    with transaction.atomic():
        Card.objects.filter(pk=c.pk).update(checked_on=c.checked_on)      # takes the write lock first: two taps make one correction
        st = sv.card_state(c, today)
        every = periods(st, today, matched.since(_base(request, c, today), moves_of(st, today), st.owed))
        p = next((x for x in every if x.key == request.POST.get("bill", "")), every[0])
        bank = read_amount(request.POST.get("bank"))
        entries, _own = split_rows(st, p)
        diff = bank - p.app if bank is not None else ZERO
        if abs(diff) < NEAR or any(not e.on_statement for e in entries):
            messages.info(request, _("Nothing was changed. Tick the rest of the records first.") if abs(diff) >= NEAR else _("It already matches."))
            return redirect(_here(c, p))
        note = _("Matched to the bank's statement of %(d)s") % {"d": date_format(p.bill.date, "j M Y")} if p.bill else _("Matched to the bank")
        CardEntry.objects.create(card=c, kind=EntryKind.ADJUST, amount=diff, date=min(p.end, today), note=note)
    p.app = bank
    _keep_checked(request, c, p, bank, today, diff)
    from .views import _over_warning

    messages.success(request, _("Corrected by %(a)s. The app and the bank say the same now.") % {"a": signed_money(diff)})
    _over_warning(request, c)
    return redirect(_here(c, p))
