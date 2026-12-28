"""Is the money there? How much can leave your wallets on each of the next days, with everything known to be due still covered.

`free[n]`: n days from now, the least your wallets hold from that day until ServerSettings.room_days later, by the forecast
(overview/upcoming.py): regular income and spending, dues, installments, card bills, days people gave. So a sum up to it can be paid
that day without running short in the days after.

Used by the box where you give a creditor or a shop a day (which days can you keep?) and under the amount when you lend, pay back or
pay a card bill.
Only a word of advice: nothing is ever refused. No wallets kept: nothing is said.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

ZERO = Decimal(0)
AHEAD = 60                # days a day can be picked for


def room(user, today=None, but=""):
    """{"free": [taka per day from today], "now", "after", "why"}, or None without wallets. `but`: the page of the person it's about: what's
    due to (or from) them is left out of `free`, as this takes its place; `line`: [what the wallets hold without it, what's due to them by then]
    for each day looked at, so paying only a part leaves the rest due. `why`: the biggest other thing to pay in the days after today."""
    from apps.accounts.models import ServerSettings

    from .upcoming import forecast

    today = today or timezone.localdate()
    after = ServerSettings.current().room_days
    f = forecast(user, today, AHEAD + after)
    if not f.tracked:
        return None
    moves, own = [ZERO] * (AHEAD + after + 1), [ZERO] * (after + 1)
    big = None
    for d in f.days:
        for i in d.items:
            if but and i.url == but:
                if i.amount < 0 and d.offset <= after:
                    own[d.offset] -= i.amount
                continue
            moves[d.offset] += i.amount
            if i.amount < 0 and d.offset <= after and (big is None or i.amount < big[0]):
                big = (i.amount, i.title, max(i.date, today))
    held, run = [], f.now
    for m in moves:
        run += m
        held.append(run)
    free = [min(held[n:n + after + 1]) for n in range(AHEAD + 1)]
    line = [[held[n], sum(own[:n + 1], ZERO)] for n in range(after + 1)]
    return {"free": free, "line": line, "now": f.now, "after": after, "why": big and {"amount": -big[0], "name": big[1], "day": big[2]}}


@login_required
def room_view(request):
    """The same as JSON, asked for when it's needed (partials/room_js.html). ?kind=creditor&pk=5: who it's about."""
    from apps.core.promises import KINDS

    kind, pk = request.GET.get("kind", ""), request.GET.get("pk", "")
    page = "card_detail" if kind == "card" else KINDS[kind].page if kind in KINDS else ""
    today = timezone.localdate()
    r = room(request.user, today, reverse(page, args=[int(pk)]) if page and pk.isdecimal() and len(pk) < 12 else "")
    if r is None:
        return JsonResponse({"tracked": False})
    days = [today + timedelta(days=n) for n in range(AHEAD + 1)]
    why = r["why"]
    return JsonResponse({
        "tracked": True, "now": float(r["now"]), "after": r["after"], "free": [float(x) for x in r["free"]], "line": [[float(a), float(b)] for a, b in r["line"]],
        "days": [d.isoformat() for d in days], "names": [date_format(d, "D, j M") for d in days],
        "why": {"amount": float(why["amount"]), "name": why["name"], "day": date_format(why["day"], "j M")} if why else None,
    })
