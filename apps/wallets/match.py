"""Match a wallet's records with the bank's or bKash's own list: tick each one it shows too, until what differs is found.

The same idea as a card's page (cards/match.py, whose hints and figures are used here). What differs is always about the balance now; the
days picked only say which records are worth looking at: usually what is new since it last matched (core/matched.py).

The ticks are kept in the session for today only. They help you to count along; they say nothing about your money, so nothing of them is
saved, backed up or sent anywhere. When it matches, the wallet counts as checked today, and what it held is noted (`matched`): the next
check starts from there, and says when an earlier record was changed or removed after it.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from apps.cards.match import NEAR, Hint, hints, read_amount
from apps.core import matched
from apps.core.templatetags.ui import money, plain_amount

from . import services
from .models import Wallet, WalletKind

ZERO = Decimal(0)
KEPT = "wallet_match"                       # in the session: {wallet: {day, bank, ticks, since, base}}
DAYS = (7, 30, 90)
MOST = 400                                  # more records than this can't be ticked by hand
CHARGE = (Decimal("0.4"), Decimal("2"))     # a forgotten charge is about this % of what went out (bKash, Nagad, Rocket)
FLAT = (5, 10)                              # …or one of these, for sending money


@dataclass
class Period:
    key: str
    label: str
    first: date
    since: object = None        # only what is new after it matched (matched.Since)


def moves_of(rows):
    """services.history()'s rows as core/matched.py reads them, oldest first."""
    return [matched.Move(m.date, m.amount, " · ".join(x for x in (m.title, " ".join(m.detail.split())) if x), m) for m in reversed(rows)]


def keep(w, today, fixed=ZERO):
    """The app and the wallet say the same now: noted (after whatever put it right was saved)."""
    rows, balance = services.history(w)
    return matched.keep(w, moves_of(rows), balance, today, fixed)


def periods(since, today, new=None):
    """The days to look at: what is new since it matched (or since the last check), or the last week, month, three months."""
    out = []
    if new:
        first = min([m.date for m in new.new] + [new.day])
        out.append(Period("check", _("New since today's match") if new.day == today else _("New since it matched, %(d)s") % {"d": date_format(new.day, "j M")}, first, new))
    elif since:
        out.append(Period("check", _("Since %(d)s, the last check") % {"d": date_format(since, "j M")}, since))
    names = {7: _("Last 7 days"), 30: _("Last 30 days"), 90: _("Last 3 months")}
    out += [Period(str(n), names[n], today - timedelta(days=n - 1)) for n in DAYS]
    return out


def _record(m, ticks):
    """A movement in the shape cards/match.py looks at."""
    return SimpleNamespace(pk=m.ref, on_statement=m.ref in ticks, debt=m.amount, amount=abs(m.amount), kind=m.amount > 0, note="", title=m.title,
                           detail=m.detail, date=m.date, url=m.url, in_usd=False, fee=ZERO)


def _charge_hint(w, records, diff):
    """Mobile banking holds a little less than the app says: often the charge of something sent or cashed out."""
    if w.kind != WalletKind.MOBILE or diff >= 0:
        return None
    gap = -diff
    for e in records:
        if e.debt >= 0 or not e.amount:
            continue
        pct = (gap * 100 / e.amount).quantize(Decimal("0.01"))
        if CHARGE[0] <= pct <= CHARGE[1] and abs(e.amount * pct / 100 - gap) < Decimal("0.01"):
            return Hint("percent", _("Could it be a charge? %(g)s is %(p)s%% of %(a)s (%(w)s, %(d)s).") % {
                "g": money(gap), "p": plain_amount(pct), "a": money(e.amount), "w": e.title, "d": date_format(e.date, "j M")}, [])
    if gap in FLAT and any(e.debt < 0 for e in records):
        return Hint("percent", _("Could it be a charge? Sending money often costs %(g)s.") % {"g": money(gap)}, [])
    return None


# ── what is kept for today ──

def _kept(request, w, today):
    """(all wallets' notes of today, this one's): copies, so _keep sees what changed."""
    box = {k: dict(v) for k, v in (request.session.get(KEPT) or {}).items() if v.get("day") == today.isoformat()}
    since = w.checked_on.isoformat() if w.checked_on and w.checked_on < today else ""       # the check before today's: matching now sets a new one
    return box, box.get(str(w.pk)) or {"day": today.isoformat(), "bank": None, "ticks": [], "since": since}


def _keep(request, w, box, mine):
    box[str(w.pk)] = mine
    if box != request.session.get(KEPT):
        request.session[KEPT] = box


def _here(w, key):
    return reverse("wallet_match", args=[w.pk]) + (f"?{urlencode({'days': key})}" if key else "")


def _look(w, key, mine, today):
    moves, app = services.history(w)
    since = date.fromisoformat(mine["since"]) if mine["since"] else None
    new = matched.since(mine["base"] if "base" in mine else w.matched, moves_of(moves), app)
    every = periods(since, today, new)
    usual = "check" if new or since and (today - since).days <= DAYS[-1] else "30"
    p = next((x for x in every if x.key == key), None) or next(x for x in every if x.key == usual)
    ticks = set(mine["ticks"])
    rows = [m for m in moves if p.since.has(m)] if p.since else [m for m in moves if m.date >= p.first]
    records = [_record(m, ticks) for m in rows if m.kind != "adjust"][:MOST]
    bank = Decimal(mine["bank"]) if mine["bank"] is not None else None
    diff = bank - app if bank is not None else None
    if diff is not None and abs(diff) < NEAR:
        diff = ZERO
    ticked = [e for e in records if e.on_statement]
    left = [e for e in records if not e.on_statement]
    found = []
    if diff:
        found = hints(records, diff, _("%(a)s: could it have gone the other way? Written as money in when it went out, or the other way round."))
        extra = _charge_hint(w, records, diff) if not found else None
        found += [extra] if extra else []
        found = [Hint(icon, text, [SimpleNamespace(url=m.url, date=m.date, amount=abs(m.amount))] if m else [], removed=icon == "trash")
                 for icon, text, m in matched.reasons(new, diff)] + found
    here = _here(w, p.key)
    gap = abs(diff) if diff else ZERO
    add = urlencode({"amount": f"{gap:f}", "next": here}) if diff else urlencode({"next": here})
    return {
        "w": w, "p": p, "periods": every, "app": app, "bank": bank, "diff": diff, "gap": gap, "more": diff is not None and diff > 0,
        "entries": records, "own": [m for m in rows if m.kind == "adjust"], "ticked": len(ticked), "left": left, "all_ticked": bool(records) and not left,
        "explained": bool(diff) and bool(ticked) and bool(left) and abs(-sum((e.debt for e in left), ZERO) - diff) < NEAR,
        "hints": found[:3], "new": new, "past": matched.past(w), "here": here, "today": today, "mobile": w.kind == WalletKind.MOBILE,
        "add_expense": reverse("expense_create") + f"?wallet={w.pk}&{add}", "add_out": reverse("wallet_transfer") + f"?from={w.pk}&{add}",
        "add_in": reverse("wallet_transfer") + f"?to={w.pk}&{add}", "back": reverse("wallet_detail", args=[w.pk]),
    }


@login_required
def start_view(request):
    """Which wallet? Straight on when there is only one."""
    wallets = list(Wallet.objects.filter(user=request.user, is_active=True))
    if not wallets:
        messages.info(request, _("Add a wallet first."))
        return redirect("wallet_create")
    if len(wallets) == 1:
        return match_view(request, wallets[0].pk)
    held = services.balances(request.user)
    today = timezone.localdate()
    for w in wallets:
        w.balance = held.get(w.pk, w.opening_balance)
    return render(request, "wallets/match_start.html", {"wallets": sorted(wallets, key=lambda w: w.checked_on or date.min), "today": today})


@login_required
def match_view(request, pk):
    w = get_object_or_404(Wallet, pk=pk, user=request.user)
    today = timezone.localdate()
    box, mine = _kept(request, w, today)
    given = request.POST.get("bank") if request.method == "POST" else request.GET.get("bank")
    bad = False
    if given is not None:
        x = read_amount(given)
        bad = x is None and bool(given.strip())
        mine["bank"] = str(x) if x is not None else None
    if request.method == "POST":
        shown = set(request.POST.getlist("shown"))
        mine["ticks"] = sorted((set(mine["ticks"]) - shown) | (set(request.POST.getlist("seen")) & shown))[:MOST * 2]
    look = {**_look(w, request.GET.get("days", ""), mine, today), "bad": bad}
    if request.method != "POST":
        if given is not None:
            _keep(request, w, box, mine)
        return render(request, "wallets/match.html", look)
    known = {e.pk for e in look["entries"]}
    mine["ticks"] = [t for t in mine["ticks"] if t in known or t not in shown]     # only what is really a record here
    _keep(request, w, box, mine)
    if look["diff"] == 0:
        before = keep(w, today)
        if "base" not in mine:                               # today's list goes on from the match before this one (None: never)
            mine["base"] = before
            _keep(request, w, box, mine)
    if request.headers.get("HX-Request"):
        return render(request, "wallets/_match_result.html", look)
    if bad:
        messages.error(request, _("That isn't an amount. Type only the figure, like 12500."))
    return redirect(look["here"])
