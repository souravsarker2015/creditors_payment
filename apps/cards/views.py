import dataclasses
import json
import math
import re
from copy import copy as clone
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db.models import Count, Exists, Max, Q, Sum, prefetch_related_objects
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language, gettext as _
from django.utils.translation import gettext_lazy, ngettext, pgettext
from django.views.decorators.http import require_POST

from apps.core import mywords, serials, theirs
from apps.core.ledger_views import _build_pagination_window
from apps.core.nav import back_to
from apps.core.templatetags.ui import dollars, money, signed_money
from apps.trash.undo import delete_with_undo
from apps.wallets.models import Wallet, WalletKind
from apps.wallets.services import warn_if_short

from . import again as ag
from . import alerts as al
from . import care, guard
from . import charges as chg
from . import choice as ch
from . import claims as clm
from . import closing as cl
from . import check as ck
from . import from_sms as fs
from . import held as hd
from . import offers as of
from . import plan as pl
from . import ready
from . import rules
from . import report_card as rc
from . import bill_change as bc
from . import refunds as rf
from . import review as rv
from . import salary as sl
from . import many, match
from . import emi_compare as ec
from . import open_money as om
from . import plan_tour as pt
from . import promise as pr
from . import shop_limit as sh
from . import turnaround as tr
from . import usual as us
from . import lower_cut as lc
from . import month_review as mr
from . import risk as rk
from . import services as sv
from . import sms as sm
from . import usdfix as uf
from . import watch as wt
from .bankdays import Days
from .money import where as where_now
from .forms import (ADDS_TO_CARD, AddonCapForm, AddonForm, AddonSettleForm, BillCheckForm, BlockForm, CardCapForm, CardForm, CloseForm, CorrectForm, DisputeForm, EmiForm, EntryForm, LoungeForm, MerchantForm, MerchantReturnForm, MfsFeesForm, NewCardForm, PayOffForm, RepeatForm,
                    PointsMoveForm, UsdMoveForm, UsdQuotaForm)
from .models import AddonCap, AddonCard, AddonSettle, BillCheck, Card, CardCap, CardColor, ChargeType, CardChange, CardEntry, CardRepeat, CardSplit, DisputeResult, EmiPlan, EntryKind, LoungeVisit, Merchant, MerchantClaim, MerchantReturn, MfsFees, MfsLink, MoveFee, PayRoute, PointsMove, RefundWait, UsdMove, UsdQuota

ZERO = Decimal(0)

def _texts():
    """(title, subtitle, button) for each kind of entry."""
    return {
        EntryKind.CASH: (_("Take money to bKash / Nagad"), _("Money sent from the card to a mobile banking wallet (or bank). The card owes it plus its fee."), _("Save")),
        EntryKind.MERCHANT: (_("Cash through a merchant"), _("You paid a shop or agent by card (QR / POS) and they give you the money back, less their cut. The card owes the full amount; the merchant owes you the rest until they hand it over or pay a bill."), _("Save")),
        EntryKind.SPEND: (_("Bought with the card"), _("Something paid for with the card — it counts as spending, and goes on the next bill."), _("Save")),
        EntryKind.CHARGE: (_("Bank charge"), _("Interest, a late fee, the annual fee or VAT the bank put on the bill."), _("Save")),
        EntryKind.PAY: (_("Pay the card bill"), _("Money paid to the card — from a wallet, bank or debit card, with another credit card, or by a merchant who owes you."), _("Save payment")),
        EntryKind.REFUND: (_("Refund / cashback"), _("Money the shop or bank put back on the card."), _("Save")),
    }


def _today():
    return timezone.localdate()


def _make_repeats(request, today, page=False):
    """Repeating purchases that are due: entered now, with a word about each (and about one that didn't fit).
    `page`: only opening a page — with Celery on the worker enters them each hour, so the page doesn't."""
    from apps.core import jobs

    from .repeats import Made, make_due

    if page and not jobs.pages_do_it():
        return Made([], [], [])
    if page:                                      # no worker: the bank's auto-debits are written down here
        for e in care.record_auto_pay(request.user, today):
            messages.info(request, _("Auto-debit entered: %(amount)s to %(card)s, from %(wallet)s on %(d)s. Check it against the bank's SMS.") % {
                "amount": money(e.amount), "card": e.card, "wallet": e.wallet, "d": date_format(e.date, "j M")})
    done = make_due(request.user, today)
    by_rep = {}
    for e in done.made:
        by_rep.setdefault(e.repeat_id, []).append(e)
    for rows in by_rep.values():
        e = rows[0]
        if len(rows) > 2:                         # months caught up at once (an earlier "From"): one word, not one each
            messages.info(request, _("Entered for you: %(name)s, %(n)s times from %(a)s to %(b)s — %(amount)s in all on %(card)s.") % {
                "name": e.repeat.label if e.repeat else e.note, "n": len(rows), "a": date_format(rows[0].date, "j M"),
                "b": date_format(rows[-1].date, "j M"), "amount": money(sum((x.amount for x in rows), ZERO)), "card": e.card.name})
            continue
        for e in rows:
            messages.info(request, _("Entered for you: %(name)s, %(amount)s on %(card)s (%(d)s).") % {
                "name": e.note, "amount": money(e.amount), "card": e.card.name, "d": date_format(e.date, "j M")})
    for rep in done.missed:
        if rep.new_miss:
            messages.warning(request, _("%(name)s couldn't be entered on %(card)s: %(why)s") % {"name": rep.label, "card": rep.card.name, "why": rep.why})
    for rep in done.ended:
        messages.info(request, _("%(name)s has stopped, as you set — it's paused now. Make sure it's cancelled with the provider too.") % {"name": rep.label})
    return done


def _coming(user, today):
    """Repeating purchases still to come this month, each with its taka: [(CardRepeat, day)]."""
    from .repeats import coming, taka

    rows = coming(user, today)
    for r, _d in rows:
        r.taka = taka(r)
    return rows


def _likely(user, today):
    """The purchase that most looks like a monthly subscription not set up yet, with its "Add it" link — or None."""
    from .repeats import likely

    profile = getattr(user, "profile", None)
    found = likely(user, today, getattr(profile, "card_not_repeats", None) or ())
    return (found[0], found[0].add_url(today)) if found else None


def _recent(states, today):
    """The last eight records of every card, with their categories (_entry_row.html), in one question for all of them."""
    rows = sorted((e for s in states for e in s.events if e.entry is not None and e.date <= today and e.kind != "pay_other"),
                  key=lambda e: (e.date, e.entry.pk), reverse=True)[:8]
    prefetch_related_objects([e.entry for e in rows], "splits__category")
    return rows


def _steps(user):
    """The first five things to do, each ticked by itself once it's done (the dashboard and the guide show them)."""
    from django.contrib.auth.models import User

    cards, entries = Card.objects.filter(user=user), CardEntry.objects.filter(card__user=user)
    has = User.objects.filter(pk=user.pk).values_list(                      # asked in one go
        Exists(cards), Exists(Wallet.objects.filter(user=user, kind=WalletKind.MOBILE)), Exists(MoveFee.objects.filter(user=user)), Exists(MfsFees.objects.filter(wallet__user=user)),
        Exists(entries.filter(kind__in=[EntryKind.CASH, EntryKind.SPEND])), Exists(entries.filter(kind=EntryKind.PAY))).get()
    a_card, mobile, move_fee, mfs_fee, used, paid = has
    first_card = None if paid else cards.filter(is_active=True).first()
    steps = [
        {"done": a_card, "title": _("Add your credit card"),
         "text": _("Its name and two dates from the card bill: the bill day and the pay-by day. Add each card you have — UCB, EBL, DBBL…"),
         "url": reverse("card_create"), "button": _("Add a card")},
        {"done": mobile, "title": _("Add your mobile banking"),
         "text": _("bKash, Nagad, Rocket — whichever you use, with what each holds today."),
         "url": reverse("card_mfs_add"), "button": _("Add mobile banking")},
        {"done": move_fee or mfs_fee, "title": _("Set each one's charges"),
         "text": _("What each bank takes to send money to bKash or Nagad, and what they take to pay a card bill. The app then shows the cheapest way."),
         "url": reverse("card_charges"), "button": _("Set charges")},
        {"done": used, "title": _("Record money taken from a card"),
         "text": _("Sent money from a card to bKash or Nagad? Record it with the card's fee (1%, 1.5%…). Bought something with the card? Record that too."),
         "url": reverse("card_entry_new", args=["cash"]), "button": _("Take money to bKash / Nagad")},
        {"done": paid, "title": _("Pay a bill"),
         "text": _("When the bill comes, record what you paid and from which wallet — in full, the minimum, or any part."),
         "url": reverse("card_entry_add", args=[first_card.pk, "pay"]) if first_card else reverse("card_entry_new", args=["pay"]), "button": _("Pay a bill")},
    ]
    nxt = next((s for s in steps if not s["done"]), None)
    if nxt:
        nxt["next"] = True
    done = sum(1 for s in steps if s["done"])
    return {"rows": steps, "done": done, "total": len(steps), "pct": done * 100 // len(steps), "all": done == len(steps)}


def _next(request, fallback):
    """Where to go after saving or deleting: the page it was opened from (?next=), else `fallback`."""
    return back_to(request, request.POST.get("next") or request.GET.get("next"), fallback)


@login_required
def review_view(request):
    """The yearly card review: what each card cost and gave back, and which are worth keeping."""
    today = _today()
    years = rv.years(request.user, today)
    try:
        year = int(request.GET.get("year") or rv.first_shown(years, today))
    except ValueError:
        year = today.year
    if year not in years:
        year = years[0]
    states = sv.states(request.user, today)
    journey = pl.year_journey(request.user, year, today, states)
    goal = None
    if journey and not journey.empty and year == today.year and today.month == 12 and states:   # December: a goal for next year
        from apps.accounts.models import UserProfile

        profile, _created = UserProfile.objects.get_or_create(user=request.user)
        goal = al.next_year_goal(request.user, pl.simulate_kept(pl.prepare(request.user, today, states), *pl.saved(profile, today)), today)
    return render(request, "cards/review.html", {"r": rv.review(request.user, year, today), "today": today,
                                                 "j": journey if journey and not journey.empty else None, "next_goal": goal})


@login_required
def guide_view(request):
    """How the credit card pages work, for someone who has never used them."""
    return render(request, "cards/guide.html", {"steps": _steps(request.user), "has_cards": Card.objects.filter(user=request.user).exists()})


def _card(request, pk):
    return get_object_or_404(Card, pk=pk, user=request.user)


# ── The dashboard ────────────────────────────────────────────────────────────

def _subs_tile(user, today):
    """The dashboard's subscriptions tile: what the repeating purchases come to a month (yearly ones spread out), how
    many, and the free trials running. None without any."""
    from . import repeats as rp

    reps = list(CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card"))
    if not reps:
        return None
    return {"month": sum((rp.per_month(r) for r in reps), ZERO).quantize(Decimal("1")), "n": len(reps),   # whole taka: a glance
            "trials": sum(1 for r in reps if r.trial_until and r.trial_until >= today),
            "breaks": sum(1 for r in reps if rp.on_hold(r, today))}


DASH_TABS = ("now", "use", "money", "spend", "year")


class _Later:
    """A number for one tab of the overview, worked out when that tab is drawn, once (a template calls what it's given)."""

    def __init__(self, make):
        self.make = make

    def __call__(self):
        if not hasattr(self, "value"):
            self.value = self.make()
        return self.value


@login_required
def dashboard_view(request):
    """The overview: what every tab needs, "To do" (its numbers are at the top too) and the open tab (?tab=). The other tabs are asked for right after the page shows
    (?part=rest, by htmx). ?part=all, or a page kept for use without internet (X-FT-Warm): everything at once."""
    part = request.GET.get("part") if request.GET.get("part") in ("rest", "all") else "all" if request.META.get("HTTP_X_FT_WARM") == "1" else ""
    tab = request.GET.get("tab") if request.GET.get("tab") in DASH_TABS else "now"
    today = _today()
    if part != "rest":
        _make_repeats(request, today, page=True)
    states = sv.states(request.user, today)
    active = [s for s in states if s.card.is_active]
    if part == "rest" and not states:
        return HttpResponse("")
    owed = sum((max(s.owed, ZERO) for s in states), ZERO)
    limit = sum((s.card.limit or ZERO for s in active), ZERO)
    to_pay = sorted([s for s in states if s.to_pay], key=lambda s: s.to_pay.due)
    month_start = today.replace(day=1)
    merchants = sv.merchant_rows(request.user, today)
    owing = [r for r in merchants if r.owed > 0]
    profile = getattr(request.user, "profile", None)
    setup = pl.prepare(request.user, today, states, merchants) if states else None
    plan = pl.simulate_kept(setup, *pl.saved(profile, today)) if states else None
    if plan and plan.bills and part != "rest":
        mr.remember(request.user, today, plan, states=states)    # what the plan says for this month, once (month_review.py)
    plan_set = "monthly" in (getattr(profile, "card_plan", None) or {})
    context = {
        "tab": tab, "part": part, "dash_panel": f"cards/_dash_{tab}.html", "today": today, "states": states, "active": active,
        "plan": plan, "plan_set": plan_set, "emi_left": sum((s.emi_left for s in states), ZERO),
        "where": where_now(request.user, states, merchants, plan) if states else None,     # cards, merchants, wallets in one look
        "use": sv.use_total(active),                                    # healthy use: each card against its level
        # how far you've come since you started counting (the plan page has the details and the picker)
        "prog": _Later(lambda: pl.progress(request.user, today, states, pl.since_from(profile.card_plan, today)) if plan_set and states else None),
        **_dash_tabs(request, today, month_start, states, active, merchants, owing, profile),
    }
    if part == "all":
        context = {k: v() if isinstance(v, _Later) else v for k, v in context.items()}
    if part == "rest":
        request.META["QUERY_STRING"] = ""          # links back ("next") go to the overview, not to this piece of it
        return render(request, "cards/_dash_rest.html", {**context, "skip": tab, "tab": ""})
    soon = sv.coming_dates(states, today, merchants, days=13) if active else []
    shown = tuple(f"bill:{s.card.pk}:" for s in to_pay if not s.card.auto_pay)          # told once: "Pay next" says it, late ones too
    tips = [a for a in _tips(states, today, merchants, request.user, plan) if not a.key.startswith(shown)]
    urgent = [a for a in tips if a.level in ("critical", "warn")]
    prog = context["prog"]() if part != "all" else context["prog"]
    context.update({
        "todo_count": len(to_pay) + sum(1 for a in urgent if not a.key.startswith("bill:")) + len(om.waiting(merchants, today, getattr(profile, "card_plan", None))),    # bills waiting, and what else needs you
        "strip": _strip(soon, today, 14) if active else [], "latest": ck.LATEST,
        # what the rest of this page doesn't already show: bills to pay and merchant money have their own lists
        "soon": [x for x in soon if x.kind in ("bill", "best", "annual", "expiry") or (x.kind == "due" and not x.known)][:3],
        "record": sv.pay_record(states, today),
        "owed": owed, "limit": limit, "available": sum((max(s.available, ZERO) for s in active if s.card.limit), ZERO) if limit else None,   # what you can still use
        "used_pct": max(0, min(100, int(sum((s.used for s in active if s.card.limit), ZERO) * 100 / limit))) if limit else None,
        "billed": sum((s.to_pay.left for s in to_pay), ZERO),
        "to_pay": to_pay,
        # no bill waiting: the one coming next (what's on it so far)
        "next_bill": None if to_pay else min((s for s in active if s.next_new > 0), key=lambda s: (s.next_due, -s.next_new), default=None),
        # the bills to pay have their own panel right above: only the other warnings (and what the bank will take by itself)
        "urgent": urgent, "notes": [a for a in tips if a.level not in ("critical", "warn")],
        "same_colour": len({s.card.color for s in active}) < min(len(active), len(CardColor.values)),
        "ready": (ready := al.ready(request.user, today, states, merchants, plan)),
        "cover": (pl.cover_text(c, ready.wallets) if ready.short > 0 and plan and plan.monthly > 0 and (c := pl.cover(plan, ready.by)) else ""),
        "cheers": pl.cheers(prog, profile.card_plan) if prog else [],
        "asks": pl.merchant_asks(request.user, today, profile.card_plan) if states else [],   # "Did Rahim pay it?"
        **_said(request, request.user, today, getattr(profile, "card_plan", None), merchants, plan),       # "Did they give you the money?"
        "came": sl.ask(request.user, today, profile, setup, plan) if states else None,      # the salary came: how much for the cards?
        "ended": mr.last_month(request.user, today, states, lambda: plan) if states else None,          # the month just ended: the plan and what you did
        "remind": _remind(request),                                       # …and "Not yet": a WhatsApp nudge, once
        "guard": pl.guard(states, today, plan) if plan_set and states else None,   # cleared once, owed again: keep them clear
        "fresh": pl.fresh_bills(states, plan, today) if plan_set and plan else [],   # statement day: the new bill, and how it's paid
        "refund_waits": (waits := rf.waiting(request.user, today)), "refund_total": rf.total(waits),      # a shop's refund, a cashback: on its way
        "fixes": uf.fixes(request.user, today, states) if states else [],   # a dollar bill paid in taka: call the bank
        "told": pl.told_from(profile.card_plan),
        "goal": _goal_offer(request.user, plan, today) if plan_set and plan else None,   # cards clear: the monthly money to savings
        "alerts_on": getattr(profile, "card_alerts", True),
        "summary_on": getattr(profile, "card_summary_email", True),
        "steps": _steps(request.user),
        "card_count": Card.objects.filter(user=request.user).count(),     # stopped ones too: "My cards" lists them all
    })
    return render(request, "cards/dashboard.html", context)


def _dash_tabs(request, today, month_start, states, active, merchants, owing, profile):
    """What only the tabs Which card, Money, Spending and Costs show: each worked out if its tab is drawn."""
    user = request.user
    year_start = today.replace(month=1, day=1)
    whose = {"card__user": user}

    def costs(start=None):
        out = sv.Costs()
        for s in states:
            out.add(sv.costs(s.events, start, today) if start else s.costs)
        return out

    use_today = _Later(lambda: sv.use_today(states, today)[:4])
    deals = _Later(lambda: of.live(user, today))
    waivers = _Later(lambda: sv.waivers(user, today))
    waive = _Later(lambda: sv.waive_totals(waivers()))
    series = _Later(lambda: sv.series(states, today))
    lines = ("taken", "spent", "paid", "fees")
    merchant_count = len(merchants)
    later = {
        # Which card
        "use_today": use_today, "buy_js": lambda: [u.js() for u in use_today()],
        "offers": lambda: deals()[:4], "offers_more": lambda: max(len(deals()) - 4, 0),
        # Money
        "emis": lambda: [(s.card, e) for s in states for e in s.emis if not e.done],
        "mfs": lambda: _mfs_rows(user, today),
        # Spending
        "shop": lambda: _shop(user, today, getattr(profile, "card_plan", None), states) if active else None,     # this month's shopping against the usual
        "recent": lambda: _recent(states, today),
        "record_count": lambda: CardEntry.objects.filter(**whose).count(),
        "trends": lambda: wt.cat_trends(user, today) if active else None,  # card spending by category, vs last month
        "coming": lambda: _coming(user, today) if active else [],          # repeating purchases still to come this month
        "likely": lambda: _likely(user, today) if active else None,       # one that looks monthly, not set up yet
        "has_repeats": lambda: CardRepeat.objects.filter(**whose).exists(),
        "waivers": waivers, "waive_won": lambda: waive()[0], "waive_left": lambda: waive()[1],
        "quota": lambda: _quota_panel(user, today, active),
        "points": lambda: sv.points_states(user, today),
        "family": lambda: wt.all_addon_rows(user, today, states),          # family members' add-on cards: their month
        # Costs
        "cost_all": lambda: costs(), "cost_month": lambda: costs(month_start), "cost_year": lambda: costs(year_start),
        "taken_month": lambda: sum((x.amount for s in states for x in (e.entry for e in s.events if e.entry is not None and e.kind != "pay_other")
                                    if x.kind in (EntryKind.CASH, EntryKind.MERCHANT) and month_start <= x.date <= today), ZERO),
        "subs": lambda: _subs_tile(user, today) if active else None,     # "৳X a month in subscriptions"
        "chart": lambda: {"labels": [date_format(m, "M y") for m in series()["months"]], **{k: series()[k] for k in lines}},
        "has_chart": lambda: any(any(series()[k]) for k in lines),
        "cost": lambda: sv.borrowing_cost(states, today),
    }
    return {"merchants": owing[:6], "merchant_count": merchant_count, "merchants_owed": sum((r.owed for r in owing), ZERO),
            **{k: v if isinstance(v, _Later) else _Later(v) for k, v in later.items()}}


@login_required
def card_list_view(request):
    """Every card, stopped ones too — each with where it stands, to find one fast and open it."""
    today = _today()
    rows = []
    for c in sv.user_cards(request.user):
        st = sv.card_state(c, today)
        used, left = sv.cash_used(c, today, st=st) if c.is_active else (None, None)
        b = st.to_pay
        # most urgent first: late, due soon, over the limit … paid up; stopped cards last
        rank = 0 if (b and b.overdue) or st.over else 1 if b and b.days <= sv.SOON_DAYS else 2 if b else 3
        rows.append({"st": st, "c": c, "rank": rank if c.is_active else 4, "cash_left": left,
                     "expiry_soon": _expiry_soon(c, today)})
    far = date.max.toordinal()
    rows.sort(key=lambda r: (r["rank"], r["st"].to_pay.due if r["st"].to_pay else r["st"].next_due, r["c"].name.lower()))
    for i, r in enumerate(rows):               # for the search and sort on the page (urgent is the order above)
        st, c = r["st"], r["c"]
        r["js"] = {"id": c.pk, "i": i, "on": c.is_active, "owed": float(max(st.owed, ZERO)),
                   "free": float(st.available) if st.available is not None else -1.0,
                   "name": c.name.lower(), "find": " ".join(str(x) for x in (c.name, c.bank or "", c.network or "", c.last4 or "")).lower(),
                   "due": st.to_pay.due.toordinal() if st.to_pay else far, "n": c.serial or 99999}
    from apps.core.exports import respond, wanted

    numbered = any(r["c"].serial for r in rows)            # your own order (core/serials.py): the page can show it, the files follow it
    if wanted(request):
        from .statements import cards_report

        if numbered:
            rows.sort(key=lambda r: (not r["c"].is_active, *serials.order_key(r["c"])))
        return respond(cards_report(request.user, rows, today), wanted(request), request)
    active = [r for r in rows if r["c"].is_active]
    limit = sum((r["c"].limit or ZERO for r in active), ZERO)
    return render(request, "cards/list.html", {
        "rows": rows, "today": today, "js": [r["js"] for r in rows], "numbered": numbered,
        "n_active": len(active), "n_stopped": len(rows) - len(active),
        "owed": sum((max(r["st"].owed, ZERO) for r in rows), ZERO),
        "limit": limit,
        "available": sum((max(r["st"].available, ZERO) for r in active if r["c"].limit), ZERO) if limit else None,
        "billed": sum((r["st"].to_pay.left for r in rows if r["st"].to_pay), ZERO),
    })


def _expiry_soon(c, today):
    """Months until the card runs out, when that's 2 or fewer (None otherwise) — "MM/YY" on the card."""
    try:
        mm, yy = (int(x) for x in (c.expiry or "").split("/"))
    except ValueError:
        return None
    left = (2000 + yy - today.year) * 12 + mm - today.month
    return left if 0 <= left <= 2 else None


def _strip(items, today, n):
    """n days from today, each with its things (DateItems) — for the little calendars."""
    by_day = {}
    for x in items:
        by_day.setdefault(x.day, []).append(x)
    out = []
    for i in range(n):
        d = today + timedelta(days=i)
        xs = by_day.get(d, [])
        out.append({"day": d, "today": i == 0, "items": xs, "dots": [x for x in xs if x.kind != "paid"][:4],
                    "pay": any(x.kind in ("due", "late") for x in xs)})
    return out


def _tips(states, today, merchants=(), user=None, plan=None):
    """The warnings for the dashboard (alerts.py — the same ones the email sends), most urgent first."""
    return [a for a in al.build(user, today, states, list(merchants), plan) if a.dashboard]


@login_required
@require_POST
def card_alerts_view(request):
    """Credit card warnings by email: on, off, or send one now to see it."""
    from apps.accounts.models import UserProfile

    from .email import send

    action = request.POST.get("action")
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    if not request.user.email:
        messages.error(request, _("Add your email first, under Account & security."))
    elif action == "on":
        profile.card_alerts = True
        profile.save(update_fields=["card_alerts"])
        messages.success(request, _("Card warnings are on. They go to %(email)s when something new needs you — never the same thing twice.") % {
            "email": request.user.email})
    elif action == "off":
        profile.card_alerts = False
        profile.save(update_fields=["card_alerts"])
        messages.success(request, _("Card warnings by email are off. The warnings still show here."))
    elif action == "send":
        from apps.core.ratelimit import mail_blocked

        if mail_blocked(request):
            pass
        elif send(request.user, request=request, force=True) == "sent":
            messages.success(request, _("Sent to %(email)s.") % {"email": request.user.email})
        else:
            messages.error(request, _("The email couldn't be sent just now. Try again later."))
    return redirect(reverse("card_dashboard") + "#email-warnings")


# ── The pay plan ─────────────────────────────────────────────────────────────

def _ics_text(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fold(line):
    """Lines of a calendar file are at most 75 bytes; longer ones go on with a space (RFC 5545)."""
    raw, out = line.encode(), []
    while len(raw) > 75:
        cut = 75 if not out else 74
        while (raw[cut] & 0xC0) == 0x80:      # not inside a Bangla letter
            cut -= 1
        out.append(raw[:cut].decode())
        raw = raw[cut:]
    out.append(raw.decode())
    return "\r\n ".join(out)


@login_required
def calendar_view(request):
    """Every pay-by date of the next 12 months as a calendar file, for the phone's calendar: a reminder 3 days
    before and on the morning of the day — and the repeating purchases (`?only=bills`: not those). The same date always has the same id, so adding the file again
    updates the dates instead of doubling them."""
    today = _today()
    stamp = timezone.now().strftime("%Y%m%dT%H%M%SZ")
    host = request.get_host().split(":")[0] or "fintrack"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//FinTrack//Credit cards//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             "X-WR-CALNAME:" + _ics_text(_("Card bills"))]
    for st in sv.states(request.user, today):
        c = st.card
        if not c.is_active:
            continue
        url = request.build_absolute_uri(reverse("card_detail", args=[c.pk]))
        b = st.to_pay
        dues = [(b.date, b.due, b.left)] if b and b.due >= today else []
        s = st.next_bill
        while len(dues) < 12:
            dues.append((s, sv.due_for(c, s), None))         # not made yet: its amount can still change
            s = sv.bill_after(c, s)
        for bill, due, amount in dues:
            title = (_("Pay the %(card)s bill: %(amount)s") % {"card": c.name, "amount": money(amount)} if amount
                     else _("Pay the %(card)s bill") % {"card": c.name})
            text = _("Bill of %(bill)s. Pay all of it today to pay no interest — at least the minimum to avoid a late fee.") % {
                "bill": date_format(bill, "j M Y")}
            lines += ["BEGIN:VEVENT", f"UID:card-{c.pk}-{due:%Y%m%d}@{host}", f"DTSTAMP:{stamp}",
                      f"DTSTART;VALUE=DATE:{due:%Y%m%d}", f"DTEND;VALUE=DATE:{due + timedelta(days=1):%Y%m%d}",
                      "SUMMARY:" + _ics_text(title), "DESCRIPTION:" + _ics_text(text + "\n" + url), "URL:" + url,
                      "TRANSP:TRANSPARENT"]
            for trigger, say in (("-P3D", _("in 3 days")), ("PT9H", _("today"))):
                lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"TRIGGER:{trigger}", "DESCRIPTION:" + _ics_text(f"{title} — {say}"), "END:VALARM"]
            lines.append("END:VEVENT")
    lines += _ics_plan(request, today, stamp, host)
    if request.GET.get("only") != "bills":
        lines += _ics_repeats(request, today, stamp, host)
    lines.append("END:VCALENDAR")
    resp = HttpResponse("\r\n".join(_ics_fold(x) for x in lines) + "\r\n", content_type="text/calendar; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="card-bills.ics"'
    return resp


def _ics_plan(request, today, stamp, host):
    """The pay plan's steps through another card, this month and next, as events over the days they're safe to do —
    a reminder on the morning the days begin and on the last one. As planned today: the app has the latest."""
    from apps.accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=request.user).first()
    if profile is None:
        return []
    plan = pl.simulate_kept(pl.prepare(request.user, today), *pl.saved(profile, today))
    url = request.build_absolute_uri(reverse("card_plan") + "#glance")
    lines = []
    for m in plan.months[:2]:
        for g in m.glance:
            if g.kind != "roll" or g.on < today:
                continue
            bills = ", ".join(_("the %(c)s bill %(a)s") % {"c": c.name, "a": money(a)} for c, a in g.bills)
            if g.route == "card":
                title = _("%(c)s: pay %(a)s of your bills from it") % {"c": g.card.name, "a": money(g.amount)}
            elif g.route == "wallet":
                title = _("%(c)s: send %(t)s to %(w)s") % {"c": g.card.name, "t": money(g.sent), "w": g.wallet.name}
            else:
                title = _("%(c)s: pay %(m)s %(t)s by card") % {"c": g.card.name, "m": g.merchant.name if g.merchant else _("a merchant"),
                                                                "t": money(g.charge)}
            text = " ".join([*([g.piece_text + "."] if g.piece else []), _("It pays %(bills)s.") % {"bills": bills},
                             _("Clear it with the %(c)s bill by %(d)s.") % {"c": g.card.name, "d": date_format(g.back_by, "j M")},
                             _("As planned on %(d)s — the pay plan in the app has the latest.") % {"d": date_format(today, "j M")}])
            start = max(g.start, today)
            days = (g.on - start).days
            lines += ["BEGIN:VEVENT", f"UID:plan-{g.card.pk}-{'-'.join(str(c.pk) for c, _a in g.bills)}-{g.on:%Y%m%d}@{host}", f"DTSTAMP:{stamp}",
                      f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{g.on + timedelta(days=1):%Y%m%d}",
                      "SUMMARY:" + _ics_text(title), "DESCRIPTION:" + _ics_text(text + "\n" + url), "URL:" + url, "TRANSP:TRANSPARENT"]
            alarms = [("PT9H", _("any day until %(d)s") % {"d": date_format(g.on, "j M")} if days else _("today"))]
            if days:
                alarms.append((f"P{days}DT9H", _("today is the last day")))
            for trigger, say in alarms:
                lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"TRIGGER:{trigger}", "DESCRIPTION:" + _ics_text(f"{title} — {say}"), "END:VALARM"]
            lines.append("END:VEVENT")
    if plan.payday:                                  # the next payday: what to pay from the money that comes
        pd = pl.payday_in(today, plan.payday)
        if pd < today:
            pd = pl.payday_in(pl._add_months(today, 1), plan.payday)
        for a in al.payday_step(pd, plan):
            lines += ["BEGIN:VEVENT", f"UID:plan-payday-{pd:%Y%m%d}@{host}", f"DTSTAMP:{stamp}",
                      f"DTSTART;VALUE=DATE:{pd:%Y%m%d}", f"DTEND;VALUE=DATE:{pd + timedelta(days=1):%Y%m%d}",
                      "SUMMARY:" + _ics_text(a.title),
                      "DESCRIPTION:" + _ics_text(a.text + " " + _("As planned on %(d)s — the pay plan in the app has the latest.") % {
                          "d": date_format(today, "j M")} + "\n" + url),
                      "URL:" + url, "TRANSP:TRANSPARENT",
                      "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:PT9H", "DESCRIPTION:" + _ics_text(a.title), "END:VALARM", "END:VEVENT"]
    return lines


def _ics_repeats(request, today, stamp, host):
    """Repeating purchases in the calendar file: each charge of the next 12 months (no reminder — it's entered for
    you) with the bill it lands on, and a reminder before a free trial ends or a plan you're stopping comes again."""
    from . import repeats as rp

    url = request.build_absolute_uri(reverse("card_repeats"))
    lines = []

    def event(uid, day, title, text, alarms=()):
        out = ["BEGIN:VEVENT", f"UID:{uid}@{host}", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
               f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}", "SUMMARY:" + _ics_text(title),
               "DESCRIPTION:" + _ics_text(text + "\n" + url), "URL:" + url, "TRANSP:TRANSPARENT"]
        for trigger, say in alarms:
            out += ["BEGIN:VALARM", "ACTION:DISPLAY", f"TRIGGER:{trigger}", "DESCRIPTION:" + _ics_text(f"{title} — {say}"), "END:VALARM"]
        return out + ["END:VEVENT"]

    for r, d in rp.coming_charges(request.user, today):
        bill = sv.bill_for(r.card, d)
        a = dollars(r.usd) if r.usd else money(r.amount)
        text = _("Repeating purchase — entered for you that day. It's on the bill of %(bill)s: pay by %(due)s.") % {
            "bill": date_format(bill, "j M"), "due": date_format(sv.due_for(r.card, bill), "j M Y")}
        alarms = ()
        if (r.every or 1) >= 6:                  # renews: a word two weeks before, while there's time to cancel
            link = rp.cancel_link(r)
            text += ("\n" + _("Where to cancel it: %(url)s") % {"url": link}) if link else ""
            alarms = (("-P14D", _("renews in 2 weeks")),)
        lines += event(f"rep-{r.pk}-{d:%Y%m%d}", d, _("%(name)s: %(amount)s on %(card)s") % {"name": r.label, "amount": a, "card": r.card.name},
                       text, alarms)
    warn = (("-P2D", _("in 2 days")), ("PT9H", _("today")))
    for r in CardRepeat.objects.filter(card__user=request.user, card__is_active=True, is_active=True).select_related("card"):
        link = rp.cancel_link(r)
        how = ("\n" + _("Where to cancel it: %(url)s") % {"url": link}) if link else ""
        if r.trial_until and r.trial_until > today:
            day = r.trial_until - timedelta(days=1)
            lines += event(f"rep-{r.pk}-trial-{r.trial_until:%Y%m%d}", day, _("Free %(name)s ends tomorrow") % {"name": r.label},
                           _("From %(d)s it's charged to %(card)s. Don't want it? Cancel it with the provider today.") % {
                               "d": date_format(r.trial_until, "j M"), "card": r.card.name} + how, warn)
        stop = rp.cutoff(r)
        if stop and stop > today:
            day = stop - timedelta(days=1)
            lines += event(f"rep-{r.pk}-stop-{stop:%Y%m%d}", day, _("Cancel %(name)s with the provider") % {"name": r.label},
                           _("You set it to stop. Cancel it before %(d)s, or %(card)s is charged again.") % {
                               "d": date_format(stop, "j M"), "card": r.card.name} + how, warn)
    return lines


DATE_WEEKS = (8, 16)


@login_required
def dates_view(request):
    """The next weeks on all your cards, day by day: when each bill is made, when to pay it, the best day to start
    using each card, merchant money you need back — and a small calendar of it all."""
    from django.utils.formats import get_format

    today = _today()
    weeks = DATE_WEEKS[1] if request.GET.get("weeks") == str(DATE_WEEKS[1]) else DATE_WEEKS[0]
    states = sv.states(request.user, today)
    merchants = sv.merchant_rows(request.user, today)
    items = sv.coming_dates(states, today, merchants, days=weeks * 7)
    end = today + timedelta(days=weeks * 7)
    by_day = {}
    for x in items:
        by_day.setdefault(x.day, []).append(x)
    days = [{"day": d, "items": xs, "groups": " ".join(sorted({x.group for x in xs})), "gap": (d - today).days} for d, xs in sorted(by_day.items())]
    first = int(get_format("FIRST_DAY_OF_WEEK")) % 7                  # 0 Sunday … 6 Saturday
    start = today - timedelta(days=(today.isoweekday() % 7 - first) % 7)
    grid, d = [], start
    while d <= end:
        week = []
        for _i in range(7):
            xs = by_day.get(d, [])
            week.append({"day": d, "in": today <= d <= end, "today": d == today, "items": xs,
                         "dots": [x for x in xs if x.kind != "paid"][:4], "pay": any(x.kind in ("due", "late") for x in xs),
                         "new_month": d.day == 1 or d == start})
            d += timedelta(days=1)
        grid.append(week)
    pay = [x for x in items if x.kind in ("due", "late")]
    best = [x for x in items if x.kind == "best"]
    return render(request, "cards/dates.html", {
        "today": today, "end": end, "weeks": weeks, "more": DATE_WEEKS[1], "days": days, "grid": grid, "latest": ck.LATEST,
        "weekdays": [grid[0][i]["day"] for i in range(7)] if grid else [],
        "has_cards": any(s.card.is_active for s in states),
        "counts": {g: sum(1 for x in items if x.group == g) for g in ("pay", "use", "money")},
        "pay_known": sum((x.amount for x in pay if x.amount and x.known), ZERO),
        "pay_so_far": sum((x.amount for x in pay if x.amount and not x.known), ZERO),
        "pay_count": len(pay),
        "best": max(best, key=lambda x: (x.days, -(x.day - today).days)) if best else None,
        "next_best": best[0] if best else None,
        "owed": sum((x.amount for x in items if x.kind == "merchant"), ZERO),
    })


def _amount(raw):
    """A taka amount typed in a box ("30,000", "৩০০০০", "30000.50"); None if it isn't one."""
    text = str(raw or "").replace(",", "").replace("৳", "").strip()      # Bangla digits are fine: Decimal reads them
    if not text:
        return ZERO
    try:
        v = Decimal(text)
    except Exception:
        return None
    return v if v.is_finite() and 0 <= v < Decimal("1e10") else None


def _plan_now(user, today):
    from apps.accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    return pl.simulate_kept(pl.prepare(user, today), *pl.saved(profile, today)) if profile else None


@login_required
def plan_view(request):
    """Which money pays which card bill, month by month: your own money, what merchants owe you, and the rest
    through another card — never over its limit — and when the cards are clear."""
    import re

    from apps.accounts.models import UserProfile
    from apps.wallets.services import balances

    today = _today()
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    if request.method == "POST":
        data = dict(profile.card_plan or {})
        months = {k: v for k, v in (data.get("months") or {}).items() if k >= pl.month_key(today)}
        action, key = request.POST.get("action"), request.POST.get("month", "")
        to = request.POST.get("to", "")
        # what's kept from before is written down first: the months it came from may change or go
        setup = pl.prepare(request.user, today)
        before = pl.saved(profile, today)
        was = pl.simulate(setup, *before)
        if action == "kept":
            return _kept_setting(request, profile, data, setup, before, was, today)
        if action in ("payday", "since", "cheered", "told", "healthy", "wallets", "aside", "split", "usual", "shop", "tour", "via", "cant", "can"):
            return _plan_setting(request, profile, data, action, today, to)
        amount = _amount(request.POST.get("amount"))
        if action in ("month", "reset") and (not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", key) or key < pl.month_key(today)):
            messages.error(request, _("That month is over — change this month or a later one."))
            return redirect("card_plan")
        if action == "reset":
            months.pop(key, None)
            messages.success(request, _("Back to your usual amount for that month."))
        elif amount is None:
            messages.error(request, _("Enter an amount in taka, like 30000."))
        elif action == "month":
            # typed as what's still to put in: with what's paid already, it's the whole month's
            if key == pl.month_key(today):
                setup = dataclasses.replace(setup, pot=pl.pot_now(setup, *before))
                amount += setup.paid_now
            months[key] = str(amount)
            messages.success(request, _("Saved for that month. The plan below is worked out again."))
        else:
            if "monthly" not in data:
                data.setdefault("since", today.isoformat())       # the first amount: progress is counted from today
            data["monthly"] = str(amount)
            messages.success(request, _("Saved: %(amount)s of your own money each month.") % {"amount": money(amount)})
            data["tour"] = today.isoformat()
        data["months"] = months
        pl.set_kept(data, today, setup.pot)
        profile.card_plan = data
        profile.save(update_fields=["card_plan"])
        if action in ("month", "reset", "monthly") and (action == "reset" or amount is not None):
            now = pl.simulate(setup, *pl.saved(profile, today))
            change = _impact(was, now)
            if change:
                messages.info(request, change)
            mr.remember(request.user, today, now, was)
        if to == "tour":                               # from the first-time walk: on to its next step
            return redirect(reverse("card_plan") + ("?tour=card#tour" if amount is not None else "?tour=own#tour"))
        return redirect(reverse("card_plan") + (f"#{to}" if to in ("glance", "own", "sooner") else f"#m-{key}" if key else ""))
    monthly, overrides = pl.saved(profile, today)
    states = sv.states(request.user, today)
    merchants = sv.merchant_rows(request.user, today)
    setup = pl.prepare(request.user, today, states, merchants)
    plan = pl.simulate_kept(setup, monthly, overrides)
    mr.remember(request.user, today, plan, states=states)       # what it says for this month, once: to look back on (month_review.py)
    held = balances(request.user)
    wallets = _in_wallets(request.user, held)
    ans = plan_answers(request.user, setup, plan, monthly, overrides, today, states, profile.card_plan or {}, wallets)
    pl.own_sources(request.user, plan.soon + (plan.months[0].bills if plan.months else []), pl.balances_of(request.user, setup, held) if setup.held else held)
    own_paid = setup.paid_now
    active = [st for st in states if st.card.is_active]
    whatif, try_card, try_amount, try_emi = _try(request, setup, monthly, overrides, active, today)
    data = profile.card_plan or {}
    since = pl.since_from(data, today)
    prog = pl.progress(request.user, today, states, since)
    picks = ans["picks"]
    return render(request, "cards/plan.html", {
        "plan": plan, "today": today, "monthly": monthly, "overrides": overrides, "set": "monthly" in data,
        "prog": prog, "cheers": pl.cheers(prog, data), "since_opts": _since_opts(since, today),
        "wins": pl.wins(states, prog, today) if prog else [], "pace": pl.pace(plan, today) if "monthly" in data else None,
        "payday": setup.payday, "payday_hint": _payday_hint(request.user, setup.payday),
        "told": pl.told_from(data), "nos": pl.refusals(plan),
        "days": range(1, 32),
        "targets": ans["targets"], "sooner": ans["sooner"],
        "own_paid": own_paid, "wallets": wallets, "aside": _aside(request.user, data, today),
        "wallet_hint": ans["wallet_hint"],
        "overs": [st for st in active if st.over > 0],
        "whatif": whatif, "try_card": try_card, "try_amount": try_amount, "try_emi": try_emi,
        "emi_tip": ec.tip(plan, today, 31),
        "try_cards": _try_cards(active), "asks": pl.merchant_asks(request.user, today, data), "remind": _remind(request),
        "came": sl.ask(request.user, today, profile, setup, plan), "quiet": sl.stopped(data),
        **_said(request, request.user, today, data, merchants, plan),
        "usual": ans["usual"],
        "picks": picks, "tour": _tour(request, plan, data, picks),
        "shop": _shop(request.user, today, data, states),
        "tab": _plan_tab(request, "monthly" in data),
        "goal": _goal_offer(request.user, plan, today) if "monthly" in data else None,
        "has_cards": bool(states), "here": request.get_full_path(), "ai": _ai_box(request) if states else None,
        "health": ans["health"], "purse": ans["purse"],
    })


def _in_wallets(user, held):
    return sum((held.get(w.pk, w.opening_balance) for w in Wallet.objects.filter(user=user, is_active=True)), ZERO)


def plan_answers(user, setup, plan, monthly, overrides, today, states, data, wallets=None):
    """Everything on the plan page that takes the plan being made again and again. Each is kept ready (ready.keep), and the worker
    makes them before they're asked for (ready.warm)."""
    from apps.wallets.services import balances

    at = (monthly, overrides)
    spare = _spare(setup, plan, _in_wallets(user, balances(user)) if wallets is None else wallets, today)
    return {
        "targets": pl.targets(setup, overrides) if setup.bills else [],
        "sooner": ready.keep(setup, "sooner", at, lambda: _sooner(pl.sooner(setup, *at), pl.slower(setup, *at, plan))),
        "wallet_hint": ready.keep(setup, "wallet hint", (*at, spare), lambda: _wallet_hint(setup, plan, *at, spare, today)),
        "picks": ready.keep(setup, "first picks", (overrides,), lambda: _first_picks(setup, overrides)) if "monthly" not in data and setup.bills else [],
        "usual": _usual_box(states, today, data, setup, plan, *at),
        "health": _health_offer(setup, plan, *at),
        "purse": _purse_offer(user, setup, plan, *at, today, states),
    }


def _tour(request, plan, data, picks):
    """The first-time walk (plan_tour.py): {"steps", "at"} — or None."""
    asked = request.GET.get("tour", "")
    if not pt.wanted(data, asked):
        return None
    rows = pt.steps(plan, "monthly" in data, picks)
    kinds = [x["kind"] for x in rows]
    return {"steps": rows, "at": kinds.index(asked) if asked in kinds else 0} if rows else None


def _shop(user, today, data, states):
    """This month's card shopping (shop_limit.Shop) for the pages: {"s": Shop or None, "own": your limit, "off"} — None without a purchase to talk about."""
    s, (own, off) = sh.month(user, states, today, data), sh.setting(data)
    if s is None and not any(e.kind == EntryKind.SPEND for st in states for e in st.events):
        return None
    return {"s": s, "own": own, "off": off}


PLAN_TABS = ("do", "money", "months", "ask")


def _plan_tab(request, is_set):
    """The plan's part to open: the one in the address, the one an answer is on, else what to do."""
    tab = request.GET.get("tab")
    if tab in PLAN_TABS:
        return tab
    return "ask" if any(request.GET.get(k) for k in ("ai", "q", "try_card", "try_amount")) else "do"


def _first_picks(setup, overrides):
    """No monthly amount yet: some to pick from, with what each does — [{"amount", "plan"}]. From what ends the need for a merchant
    in a year, half a year and three months (plan.targets), in round figures."""
    out = []
    for _n, need in reversed(pl.targets(setup, overrides)):
        step = 500 if need < 10_000 else 1000 if need < 50_000 else 5000
        a = Decimal(-(-int(need) // step) * step)
        if a > 0 and all(x["amount"] != a for x in out):
            out.append({"amount": a, "plan": pl.simulate(setup, a, overrides)})
    return out


def _usual_box(states, today, data, setup, plan, monthly, overrides):
    """Everyday card shopping on the plan page: what's counted, or what could be (usual.Habit) and what it would change."""
    if not setup.bills:
        return None
    now, habit = us.amount_from(data), us.habit(states, today)
    names = {st.card.pk: st.card.name for st in states}
    out = {"now": now, "habit": habit, "quiet": us.quiet(data, today), "cards": [(names[pk], a) for pk, a in setup.usual.items()],
           "differs": bool(now and habit and abs(habit.month - now) > max(now / 5, Decimal(500)))}
    if habit and not now:
        end = pl._add_months(today, pl.HORIZON)
        each = us.shares(states, today, habit.month)
        rows, keep = us.bills(states, today, end, each)
        out["after"] = ready.keep(setup, "with shopping", (monthly, overrides, habit.month, each), lambda: _alone(pl.simulate(dataclasses.replace(
            setup, usual=each, usual_bills=rows, rooms={k: v - keep.get(k, ZERO) for k, v in setup.rooms.items()}), monthly, overrides)))
    return out


def _kept_setting(request, profile, data, setup, before, was, today):
    """"Money kept from before": what's really there of the own money the plan told you to keep (plan.kept_from_before)."""
    amount = _amount(request.POST.get("amount") or "0")
    if amount is None:
        messages.error(request, _("Enter an amount in taka, like 30000."))
        return redirect(reverse("card_plan") + "#glance")
    # typed as what's there now: what you've paid this month past the month's own money came out of it already
    pot = amount + max(setup.paid_now - pl.budget_for(pl.month_key(today), *before)[0], ZERO) if amount else ZERO
    pl.set_kept(data, today, pot)
    profile.card_plan = data
    profile.save(update_fields=["card_plan"])
    messages.success(request, _("Saved: %(a)s kept from before. The plan uses it for the next bill.") % {"a": money(amount)} if amount
                     else _("Saved: nothing kept from before. The plan counts only each month's money."))
    now = pl.simulate(dataclasses.replace(setup, pot=pot), *before)
    change = _impact(was, now)
    if change:
        messages.info(request, change)
    mr.remember(request.user, today, now, was)
    return redirect(reverse("card_plan") + "#glance")


@login_required
@require_POST
def plan_ai_view(request):
    """Ask the AI helper about the cards (cards/ai.py) — then back to the pay plan, where the answer shows (#ai)."""
    from apps.core.ai import AiError

    from . import ai

    question = request.POST.get("question", "")
    back = reverse("card_plan")
    try:
        a = ai.ask(request.user, question, _today())
    except AiError as e:
        messages.error(request, str(e))
        return redirect(back + "?" + urlencode({"q": " ".join(question.split())[:500]}) + "#ai")
    return redirect(back + "?" + urlencode({"ai": a.ask.pk, **({"saved": 1} if a.saved else {})}) + "#ai")


def _ai_box(request):
    """The AI helper's card on the pay plan: None when it's off (for an admin, a word on where to turn it on)."""
    from apps.core import ai as core_ai

    from . import ai
    from .models import CardAsk

    s = core_ai.server()
    if not core_ai.ready(s):
        return {"off": True} if request.user.is_superuser else None
    shown = None
    if request.GET.get("ai", "").isdigit():
        shown = CardAsk.objects.filter(user=request.user, pk=int(request.GET["ai"])).first()
    past = [a for a in ai.recent(request.user) if shown is None or a.pk != shown.pk]
    return {"answer": shown, "saved": request.GET.get("saved") == "1", "past": past[:5], "presets": ai.presets(),
            "q": request.GET.get("q", "")[:500], "why": core_ai.room(request.user, s)}


def _try(request, setup, monthly, overrides, active, today):
    """Thinking of buying something? — ?try_card=…&try_amount=…: (plan.WhatIf or None, the card asked, the amount asked,
    how it would be paid: _try_emi). In installments it's an emi_compare.Buy."""
    whatif, try_card, try_amount = None, request.GET.get("try_card", ""), request.GET.get("try_amount", "")
    how = _try_emi(request)
    if try_card or try_amount:
        card = next((st.card for st in active if str(st.card.pk) == try_card), None)
        amt = _amount(try_amount)
        if card is None:
            messages.error(request, _("Pick the card you'd buy it with."))
        elif not amt:
            messages.error(request, _("Enter an amount in taka, like 30000."))
        elif not how["wrong"]:                       # a rate mistyped: no answer worked out from 0% instead
            free = sv.free_limit(card, today)
            if how["months"]:
                whatif = ec.buy(setup, (monthly, overrides), card, amt, free, how["months"], how["rate"], how["flat"], ec.fee_of(amt, how["fee"], 0))
            else:
                whatif = pl.what_if(setup, monthly, overrides, card, amt, free)
    return whatif, try_card, try_amount, how


TRY_MONTHS = (3, 6, 9, 12, 18, 24, 36)


def _try_emi(request):
    """How it would be paid: ?try_months=6&try_rate=&try_flat=1&try_fee= — `months` 0: at once. A shop's EMI is mostly 0%."""
    g = request.GET
    months = int(g["try_months"]) if g.get("try_months", "").isdecimal() and int(g["try_months"]) in TRY_MONTHS else 0
    out = {"months": months, "flat": g.get("try_flat") == "1", "lengths": TRY_MONTHS, "rate": ZERO, "fee": ZERO, "wrong": False}
    for name, most, wrong in (("rate", ec.RATE_MOST, _("Enter a yearly rate from 0 to 60, like 12.")), ("fee", 20, _("Enter a %% from 0 to 20, like 1.") % {})):
        raw = g.get(f"try_{name}", "").replace("%", "").strip()
        v = _amount(raw)
        if months and (v is None or v > most):
            messages.error(request, wrong)
            out["wrong"] = True
        elif v is not None:
            out[name] = v
        out[f"{name}_typed"] = raw
    return out


def _try_cards(active):
    return [(st.card, None if st.available is None else max(st.available, ZERO)) for st in active]


@login_required
def check_view(request):
    """Before paying a merchant by card: type the amount, and every card's free limit and next month's bills are
    checked — can you pay it back without trouble, and with which card."""
    today = _today()
    user = request.user
    states = sv.states(user, today)
    active = [st for st in states if st.card.is_active]
    merchants = []
    for m in Merchant.objects.filter(user=user, is_active=True):
        merchants.append((m, sv.merchant_rate(m)))
    from apps.accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    # who pays on time: never late first, then new ones, then late ones — the cheapest first in each
    board = pl.merchant_board(user, merchants, states, profile.card_plan if profile else None, today) if merchants else []
    g = request.GET
    mode = "hand" if g.get("mode") == "hand" else "card"
    merchant = next((m for m, _r in merchants if str(m.pk) == g.get("merchant")), None)
    if merchant is None and "merchant" not in g and board:
        merchant = board[0].merchant
    rate = _amount(g.get("rate")) if g.get("rate", "").strip() else None
    if rate is None or rate >= 100:
        if g.get("rate", "").strip():
            messages.error(request, _("Their cut should be a percent below 100, like 1.5."))
        rate = dict(merchants).get(merchant, ZERO) if merchant else ZERO
    card_pk = int(g["card"]) if g.get("card", "").isdigit() and any(str(st.card.pk) == g["card"] for st in active) else None
    from datetime import date as _date

    saved_monthly = pl.saved(profile, today)[0]
    on = None                                        # optional: the day you'll pay (today if not given)
    try:
        on = _date.fromisoformat(g.get("on", "").strip()) if g.get("on", "").strip() else None
    except ValueError:
        messages.error(request, _("Pick the day from the calendar."))
    if on is not None and not today <= on <= today + timedelta(days=ck.LATEST):
        messages.error(request, _("Pick a day from today up to %(n)s days ahead.") % {"n": ck.LATEST})
        on = None
    own = _amount(g.get("own")) if g.get("own", "").strip() else None   # optional: own money a month, for this check only
    if g.get("own", "").strip() and own is None:
        messages.error(request, _("Enter an amount in taka, like 30000."))
    keep = g.get("keep") == "1" and merchant is not None
    raw = g.get("amount", "")
    amount = _amount(raw)
    result = None
    opts = {"states": states, "on": on, "monthly": own, "keep": keep}
    if raw.strip() and not amount:
        messages.error(request, _("Enter an amount in taka, like 30000."))
    elif amount and active:
        result = ck.check(user, today, None if mode == "hand" else amount, rate, merchant, card_pk,
                          in_hand=amount if mode == "hand" else None, **opts)
    safe = None
    if active and result is None:                    # before an amount: how much each card can take safely
        safe = ck.check(user, today, ZERO, rate, merchant, None, **opts)
    days = []                                        # quick picks for the day: today, and the day after each bill day
    for st in active:
        d = sv.cutoff(st.card, sv.bill_for(st.card, today)) + timedelta(days=1)
        if d <= today + timedelta(days=31) and d not in [x[0] for x in days]:
            days.append((d, st.card.name, sv.due_for(st.card, sv.bill_for(st.card, d))))
    days.sort()
    return render(request, "cards/check.html", {
        "today": today, "active": active, "merchants": merchants, "merchant": merchant,
        "board": board if len(board) > 1 or any(b.tone != "muted" for b in board) else [], "rate": rate, "mode": mode,
        "amount": raw.strip(), "card_pk": card_pk, "ck": result, "safe": safe,
        "card_opts": [(st.card, sv.free_limit(st.card, today, today=today)) for st in active],
        "plan_set": "monthly" in ((profile.card_plan if profile else None) or {}), "monthly": saved_monthly if own is None else own,
        "saved_monthly": saved_monthly, "own": g.get("own", "").strip() if own is not None else "", "keep": keep,
        "on": on, "days": days, "latest": today + timedelta(days=ck.LATEST),
        "more": bool(on or own is not None or keep),
        "keepq": "".join(f"&{k}={v}" for k, v in (("on", on.isoformat() if on else ""), ("own", g.get("own", "").strip() if own is not None else ""),
                                                   ("keep", "1" if keep else "")) if v),   # carried on the page's own links
        "init": {"mode": mode, "amount": raw.strip(), "merchant": str(merchant.pk) if merchant else "", "on": on.isoformat() if on else "",
                 "rate": format(rate.normalize(), "f") if rate else "0", "rates": {str(m.pk): format(Decimal(r).normalize(), "f") for m, r in merchants},
                 "keep": keep, "t_card": _("You get {a} in hand · their cut {c}"), "t_keep": _("{a} kept for your bills · their cut {c}"), "t_hand": _("Pay {a} by card · their cut {c}")},
    })


@login_required
def today_view(request):
    """Today on your cards, at a glance — the one step to do now from the pay plan (a missed one first, then one whose
    days are open, then this month's own money), what comes after it, and how far you've come. Small and quick: made
    to be a shortcut on the phone's home screen (long-press the app icon → "Card step today")."""
    from apps.accounts.models import UserProfile

    today = _today()
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    states = sv.states(request.user, today)
    merchants = sv.merchant_rows(request.user, today)
    monthly, overrides = pl.saved(profile, today)
    setup = pl.prepare(request.user, today, states, merchants) if states else None
    plan = pl.simulate_kept(setup, monthly, overrides) if states else None
    data = profile.card_plan or {}
    prog = pl.progress(request.user, today, states, pl.since_from(data, today)) if plan and "monthly" in data else None
    steps, nxt = _today_steps(plan, today) if plan else ([], [])
    active = [st for st in states if st.card.is_active]
    whatif, try_card, try_amount, try_emi = _try(request, setup, monthly, overrides, active, today) if plan else (None, "", "", None)
    from apps.core import ai as core_ai

    return render(request, "cards/today.html", {
        "today": today, "plan": plan, "has_cards": bool(states), "set": "monthly" in data, "ai_ready": core_ai.ready(),
        "goal": _goal_offer(request.user, plan, today) if plan and "monthly" in data else None,
        "whatif": whatif, "try_card": try_card, "try_amount": try_amount, "try_cards": _try_cards(active), "try_emi": try_emi,
        "try_action": reverse("card_today"),
        "first": steps[0] if steps else None, "also": steps[1:4], "next": nxt[:3],
        "ahead": min((b for b in plan.bills if b.amount > 0), key=lambda b: b.due, default=None) if plan and not steps and not nxt else None,
        "prog": prog, "pace": pl.pace(plan, today) if plan and "monthly" in data else None,
        "asks": pl.merchant_asks(request.user, today, data), "remind": _remind(request),
        **_said(request, request.user, today, data, merchants, plan),
        "came": sl.ask(request.user, today, profile, setup, plan) if plan else None,
        "own": _own_enough(request.user, today, states, merchants) if steps and steps[0][1].kind in ("roll", "short") else None,
        "guard": pl.guard(states, today, plan) if plan and "monthly" in data else None,
        "fresh": pl.fresh_bills(states, plan, today) if plan else [],          # statement day: the new bill, and how it's paid
        "fixes": uf.fixes(request.user, today, states),                     # a dollar bill paid in taka: call the bank
        "nos": pl.refusals(plan) if plan else [],
        "told": pl.told_from(data),                                          # heads-ups sent to merchants
        "here": request.get_full_path(), "tips": [a for a in al.build(request.user, today, states, merchants, plan) if a.level == "critical" and not a.key.startswith("plan:")][:2],
    })


def _own_enough(user, today, states, merchants):
    """A bill is late and your own wallets hold enough for every one that is: the alerts.Ready of it, to say so before the merchant's step
    (paid by yourself, nobody keeps a cut). None: nothing is late, or it isn't enough."""
    late = [s for s in states if s.card.is_active and s.to_pay and s.to_pay.overdue and not (s.to_pay.last_day and s.to_pay.last_day >= today)]
    if not late:
        return None
    r = al.ready(user, today, late, merchants)
    return r if r.wallets >= r.due > 0 else None


def _today_steps(plan, today):
    """(steps to do now, steps coming) from this month's and next month's plan: [(PlanMonth, Glance, act)] — a missed
    step first, then the ones whose days are open, this month's own money and merchants' money, what can't be paid;
    coming: the ones whose days haven't begun, soonest first."""
    m0 = plan.months[0] if plan.months else None
    now, coming = [], []
    for m in plan.months[:2]:
        for g in m.glance:
            this = m is m0
            if g.kind == "held":
                # the money is there: any bill it pays can be paid today. What you kept for a bill waits for its week
                (coming if g.kept and g.on and (g.on - today).days > 7 else now).append((m, g, True))
            elif g.kind == "roll":
                (coming if g.start > today else now).append((m, g, this))
            elif this:
                now.append((m, g, True))
            else:
                coming.append((m, g, False))
    rank = {"held": 0, "roll": 1, "merchant": 2, "own": 3, "short": 4}
    now.sort(key=lambda x: (not x[1].missed, rank[x[1].kind], x[1].on or date.max))
    coming.sort(key=lambda x: (x[1].start or x[1].on or date.max))
    return now, coming


@login_required
@require_POST
def merchant_ask_view(request, pk):
    """The answer to "Did Rahim pay it?" (plan.merchant_asks): yes, on time (kept as it is) · yes, later (the payment
    moves to the day they paid, so their record learns it) · not yet (the payment comes off — the bill shows unpaid
    again and the merchant owes you the money; Undo puts it back)."""
    e = get_object_or_404(CardEntry.objects.select_related("card", "merchant"), pk=pk, card__user=request.user,
                          kind=EntryKind.PAY, route=PayRoute.MERCHANT)
    return _ask_answer(request, e)


@login_required
@require_POST
def merchant_ask_back_view(request, pk):
    """The answer to "Did Rahim hand you the ৳2,10,000?" — the same three answers for cash a merchant was to hand back:
    later moves it to that day (the wallet sees it then) and is kept in their record; not yet takes it off (they owe
    it again; Undo puts it back)."""
    r = get_object_or_404(MerchantReturn.objects.select_related("merchant", "wallet"), pk=pk, merchant__user=request.user)
    return _ask_answer(request, r)


def _remind_text(m, amount, card="", due=None):
    """What to send a merchant who hasn't done it yet — a bill to pay (`card`, `due`) or money to hand back — in their language."""
    with theirs.on(m):
        return _ask_text(m, amount, card, due)


def _ask_text(m, amount, card, due):
    if card:
        return _("Hi %(m)s, the %(card)s bill (%(a)s) is due %(d)s and it hasn't reached the bank yet. Please pay it by then. Thanks!") % {
            "m": m.name, "card": card, "a": money(amount), "d": date_format(due, "j M")}
    own = mywords.text_for(m, "merchant", name=m.name, amount=money(amount), date=date_format(due, "j F") if due else "")
    if own:
        return own
    if due and due < _today():
        return _("Hi %(m)s, you still have %(a)s of mine. I needed it by %(d)s. Please send it today. Thanks!") % {"m": m.name, "a": money(amount), "d": date_format(due, "j M")}
    if due:
        return _("Hi %(m)s, you still have %(a)s of mine. Please send it by %(d)s. Thanks!") % {"m": m.name, "a": money(amount), "d": date_format(due, "j M")}
    return _("Hi %(m)s, I haven't got the %(a)s yet. Please send it when you can. Thanks!") % {"m": m.name, "a": money(amount)}


def _with_link(request, m, text):
    """…and their own page (claims.py), to say it's given."""
    url = clm.link(m, request.build_absolute_uri("/"))
    with theirs.on(m):
        return text + " " + _("Given it already? Tap here: %(url)s") % {"url": url} if url else text


def _nudge(request, row):
    """A WhatsApp message asking for what a merchant still holds, ready to send: {"text", "link"} — or None when they hold nothing."""
    if row.owed < 1:
        return None
    text = _with_link(request, row.merchant, _remind_text(row.merchant, row.owed, due=row.needed_by))
    return {"text": text, "link": wt.wa_link(text, row.merchant.phone)}


def _remind(request):
    """The WhatsApp nudge after a "Not yet" (once): {"m": Merchant, "text", "link"} — or None."""
    r = request.session.pop("card_remind", None)
    if not r:
        return None
    m = Merchant.objects.filter(pk=r.get("m"), user=request.user).first()
    if m is None:
        return None
    try:
        amount, due = Decimal(r["a"]), date.fromisoformat(r["due"]) if r.get("due") else None
    except (KeyError, ValueError, ArithmeticError):
        return None
    text = _with_link(request, m, _remind_text(m, amount, r.get("card", ""), due))
    return {"m": m, "text": text, "link": wt.wa_link(text, m.phone), "bill": bool(r.get("card"))}


def _ask_answer(request, x):
    from apps.accounts.models import UserProfile

    today = _today()
    back = _next(request, reverse("card_today") + "#asks")
    bill = isinstance(x, CardEntry)
    who = x.merchant.name if x.merchant else _("The merchant")
    answer = request.POST.get("answer")
    late, was = 0, x.date
    if answer == "notyet":
        if bill and (err := guard.without(x)):          # you've used the room it made: then it was paid, or something is missing
            _refused(request, err)
            return redirect(back)
        if bill:
            text = _("Taken off: the %(card)s bill shows %(a)s unpaid again, and %(m)s owes you that. Record it when they pay.") % {
                "card": x.card.name, "a": money(x.amount), "m": who}
            label = f"{x.card} · {x.title} · {money(x.amount)}"
        else:
            text = _("Taken off: %(m)s owes you %(a)s again. Record it when they hand it over.") % {"m": who, "a": money(x.amount)}
            label = f"{x.merchant} · {money(x.amount)}"
        delete_with_undo(request, x, text, label=label, back_url=back)
        if x.merchant:                           # a WhatsApp nudge, ready to send, on the next page
            request.session["card_remind"] = {"m": x.merchant.pk, "a": f"{x.amount:f}", "card": x.card.name if bill else "",
                                              "due": sv.due_for(x.card, sv.bill_before(x.card, sv.bill_for(x.card, was))).isoformat() if bill else ""}
        return redirect(back)
    if answer == "late":
        try:
            d = date.fromisoformat(request.POST.get("date") or "")
        except ValueError:
            d = None
        if d is None or d <= x.date or d > today:
            messages.error(request, _("Pick the day they paid: after %(d)s and not after today.") % {"d": date_format(x.date, "j M")})
            return redirect(back)
        try:
            with guard.within([x.card_id] if bill else [], was):
                type(x).objects.filter(pk=x.pk).update(date=d)
        except guard.OverLimit as err:
            _refused(request, err)
            return redirect(back)
        x.date = d                                   # the answer is kept under the day it shows on now
        text = _("Got it — the payment now shows on %(d)s.") % {"d": date_format(d, "j M")}
        if bill:
            due = sv.due_for(x.card, sv.bill_before(x.card, sv.bill_for(x.card, was)))
            if d > due:
                text += " " + _("That's after the pay-by date (%(due)s): from now on the plan asks %(m)s a few days earlier.") % {
                    "due": date_format(due, "j M"), "m": who}
        else:
            late = (d - was).days
            text += " " + ngettext("%(m)s's record shows the cash came %(n)s day late.", "%(m)s's record shows the cash came %(n)s days late.",
                                   late) % {"m": who, "n": late}
        messages.success(request, text)
    elif answer == "ontime":
        messages.success(request, (_("Good — %(m)s paid on time. Their record is updated.") if bill else
                                   _("Good — %(m)s handed it over on time. Their record is updated.")) % {"m": who})
    else:
        return redirect(back)
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    UserProfile.objects.filter(pk=profile.pk).update(card_plan=pl.remember_ask(profile.card_plan, x, late, was))
    return redirect(back)


@login_required
@require_POST
def money_back_view(request, merchant):
    """The answer to "Did Rahim give you the ৳1,40,000?" (open_money.py): got it — into a wallet, or already used — not yet, or
    they keep it for the bill."""
    from apps.accounts.models import ServerSettings, UserProfile

    m = get_object_or_404(Merchant, pk=merchant, user=request.user)
    today = _today()
    back = _next(request, reverse("card_today") + "#back")
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    row = next((r for r in sv.merchant_rows(request.user, today, only=m) if r.owed >= 1), None)
    ask = next(iter(om.waiting([row], today, profile.card_plan)), None) if row else None
    if ask is None:                                  # answered already (a second tap), or written down meanwhile
        messages.info(request, _("%(m)s: nothing to answer now.") % {"m": m.name})
        return redirect(back)
    answer = request.POST.get("answer")
    if answer in ("notyet", "hold"):
        until = (ask.needed_by - timedelta(days=om.HOLD_DAYS) if answer == "hold" and ask.can_hold
                 else today + timedelta(days=ServerSettings.current().merchant_ask_again))
        data = om.keep_quiet(profile.card_plan, ask, until)
        if answer == "hold":                         # not their usual time: you let them keep it (turnaround.py)
            pr.set_time([o.entry for o in sv.merchant_open(row) if o.entry.date <= ask.last], None)       # …and no other time counts
            data = tr.let_hold(data, ask)
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
        if answer == "hold":
            messages.success(request, _("OK: %(m)s keeps %(a)s for the %(c)s bill. You're asked again on %(d)s if nothing is written by then.") % {
                "m": m.name, "a": money(ask.amount), "c": ask.card.name, "d": date_format(until, "j M")})
        else:
            messages.success(request, _("OK: %(m)s still has %(a)s of yours. You're asked again on %(d)s.") % {
                "m": m.name, "a": money(ask.amount), "d": date_format(until, "j M")})
            request.session["card_remind"] = {"m": m.pk, "a": f"{ask.amount:f}", "card": "", "due": ask.needed_by.isoformat()}
        return redirect(back)
    if answer != "got":
        return redirect(back)
    amount, where = _amount(request.POST.get("amount")), request.POST.get("where", "")
    try:
        day = date.fromisoformat(request.POST.get("date") or "")
    except ValueError:
        day = None
    wallet = Wallet.objects.filter(user=request.user, is_active=True, pk=where).first() if where.isdecimal() else None
    err = (_("Enter how much you got.") if not amount else
           _("That's more than %(m)s owes you (%(a)s).") % {"m": m.name, "a": money(row.owed)} if amount > row.owed else
           _("Pick the day you got it: from %(a)s to today.") % {"a": date_format(ask.first, "j M")} if day is None or not ask.first <= day <= today else
           _("Say where the money is now.") if wallet is None and where != "used" else "")
    if err:
        messages.error(request, err)
        return redirect(back)
    _take_back(request, m, amount, day, wallet, wallet is not None and request.POST.get("keep") == "1")
    return redirect(back)


def _take_back(request, m, amount, day, wallet, keep=False, ask_rest=True):
    """Money a merchant gave you, written down: into `wallet` (None: given at home, used), kept (`keep`) for whichever bill
    comes first — like the plan counted on it while they held it; with what it changes in the plan, and when only a part came,
    the question when the rest does."""
    from apps.accounts.models import UserProfile

    today = _today()
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    monthly, overrides = pl.saved(profile, today)
    before = pl.simulate(pl.prepare(request.user, today), monthly, overrides)
    r = MerchantReturn.objects.create(merchant=m, wallet=wallet, amount=amount, date=day, for_bills=keep)
    hd.count_again(request.user, r)
    sv.keep_paisa(m, today)
    v = {"a": money(amount), "m": m.name, "w": wallet.name if wallet else ""}
    text = _("%(a)s from %(m)s into %(w)s.") % v if wallet else _("Written down: %(a)s from %(m)s, used already.") % v
    left = sv.merchant_owed(m, today)
    text += " " + (_("They still owe you %(left)s.") % {"left": money(left)} if left >= 1 else _("All settled — they owe you nothing now."))
    messages.success(request, text + _kept_word(r))
    change = _impact(before, pl.simulate(pl.prepare(request.user, today), monthly, overrides))
    if change:
        messages.info(request, _("The plan now:") + " " + change)
    if ask_rest:
        _ask_rest(request, m)


def _rest_of(m, today):
    """What to ask a new time for once a part has come: the payment only partly back, and those whose time is over. [OpenMoney]"""
    row = sv.merchant_rows(m.user, today, only=m)[0]
    if row.owed < 1:
        return []
    now = timezone.now()
    return [o for o in sv.merchant_open(row) if o.left < o.entry.amount - o.entry.fee or o.entry.back_at and o.entry.back_at <= now]


def _ask_rest(request, m):
    if _rest_of(m, _today()):
        request.session["card_rest"] = m.pk


def _rest(request):
    """"Rahim still has ৳20,000. When do they give the rest?" — once, on the next card page after a part came back. None: nothing to ask."""
    from apps.accounts.models import ServerSettings

    pk = request.session.pop("card_rest", None)
    m = Merchant.objects.filter(pk=pk, user=request.user).first() if pk else None
    items = _rest_of(m, _today()) if m else []
    if not items:
        return None
    need = min(items, key=lambda o: o.needed_by)
    at = next((o.entry.back_at for o in items if o.entry.back_at and o.entry.back_at > timezone.now()), None)
    others = len(sv.merchant_open(sv.merchant_rows(m.user, _today(), only=m)[0])) > len(items)       # money of other payments too, with their own times
    return {"m": m, "amount": sum((o.left for o in items), ZERO), "of": items[0].entry.date if others and len(items) == 1 else None, "entries": [o.entry for o in items], "at": at, "card": need.card, "needed_by": need.needed_by,
            "today": _today(), "usual_time": f"{ServerSettings.current().promise_hour:02d}:00"}


def _claims(user, rows):
    """What merchants say on their own page that waits for your answer (claims.py): {"rows": [claims.Waiting], "wallets": […]} or None."""
    items = clm.waiting(rows)
    if not items:
        return None
    wallets = _wallets_by_kind(user)
    return {"rows": clm.place(items, wallets), "wallets": wallets, "ids": {w.merchant.pk for w in items}}


def _wallets_by_kind(user):
    order = {WalletKind.CASH: 0, WalletKind.BANK: 1, WalletKind.MOBILE: 2}
    return sorted(Wallet.objects.filter(user=user, is_active=True), key=lambda w: (*serials.order_key(w), order.get(w.kind, 3), w.name.lower()))


def _said(request, user, today, data, rows, plan=None):
    """The merchants' money, for the dashboard, the plan and the today page: what they say (claims), "Did they give you the money?",
    what's coming, and the rest of one that came in part. Each merchant's money is asked about once."""
    said = _claims(user, rows)
    others = [r for r in rows if not said or r.merchant.pk not in said["ids"]]
    asked = _money_back(user, today, data, others, plan)
    return {"claims": said, "money_back": asked, "promises": _promises(others, asked), "rest": _rest(request)}


def _promises(rows, money_back):
    """What merchants said they'd give back, and when — but for those asked about already (_money_back)."""
    asked = {b.merchant.pk for b in money_back["rows"]} if money_back else set()
    return [p for p in pr.promises(rows) if p.merchant.pk not in asked]


def _money_back(user, today, data, rows, plan=None):
    """What the pages need for "Did they give you the money?": {"rows": [open_money.Back], "wallets": […]} — or None."""
    rows = om.with_effect(om.waiting(rows, today, data), plan)
    if not rows:
        return None
    from apps.accounts.models import ServerSettings

    return {"rows": rows, "usual_time": f"{ServerSettings.current().promise_hour:02d}:00", "wallets": _wallets_by_kind(user)}


GOAL_SOON = 92           # the cards clear within this many days: offer to keep the monthly money going — to savings
GOAL_CHEER_DAYS = 60     # a savings goal reached within this many days gets a cheer, and "what next?"


SAVE_MILESTONES = (25, 50, 75)      # a savings goal's cheers on the way (reaching it has its own)


def _goal_offer(user, plan, today):
    """Once the cards are clear (or clear within GOAL_SOON days): send the monthly own money to a savings goal instead.
    {"auto": the AutoSave already running, "p": its goal's progress (goals.services.progress)} — or {"start": first
    deposit day, "amount", "target", "goals": goals to pick}. With the AutoSave, once a quarter, half, three-quarters of
    the goal is saved: "milestone" (25/50/75) and its "key" in card_plan["cheered"] — until "Thanks!". None while the cards still need it for longer, or with no
    monthly amount."""
    from apps.goals.models import AutoSave, SavingsGoal
    from apps.goals.services import progress

    monthly = plan.monthly
    if monthly < 1 or plan.bills and (not plan.free_by or plan.free_by > today + timedelta(days=GOAL_SOON)):
        return None
    auto = AutoSave.objects.filter(goal__user=user, goal__is_active=True, is_active=True).select_related("goal").first()
    if auto:
        out = {"auto": auto, "p": progress(auto.goal, today)}
        pct = out["p"]["pct"]
        if out["p"]["state"] != "reached" and pct >= SAVE_MILESTONES[0]:
            ms = max(x for x in SAVE_MILESTONES if pct >= x)
            key = f"save:{auto.goal.name}:{auto.goal.target_amount:f}@{ms}"
            if key not in set((getattr(getattr(user, "profile", None), "card_plan", None) or {}).get("cheered") or []):
                out.update(milestone=ms, key=key)
        return out
    spare = monthly - plan.usual                 # everyday shopping counted in the plan still has to be paid from it
    if spare < 1:
        return None
    out = {}
    done = SavingsGoal.objects.filter(user=user, is_active=True, reached_at__gte=today - timedelta(days=GOAL_CHEER_DAYS)) \
        .order_by("-reached_at").first()
    if done:                                     # just reached: a cheer, and what next — more, or a new goal
        key = f"goal:{done.name}@{done.reached_at.isoformat()}"
        if key not in set((getattr(getattr(user, "profile", None), "card_plan", None) or {}).get("cheered") or []):
            out = {"reached": done, "p": progress(done, today), "key": key, "more": done.target_amount + spare * 6}
    after = max(today, plan.free_by or today) + timedelta(days=1)
    if plan.payday:
        start = pl.payday_in(after, plan.payday)
        if start < after:
            nm = (after.replace(day=1) + timedelta(days=32)).replace(day=1)
            start = pl.payday_in(nm, plan.payday)
    else:
        start = after if after.day == 1 else (after.replace(day=1) + timedelta(days=32)).replace(day=1)
    return {**out, "start": start, "amount": spare, "target": spare * 6, "free_by": plan.free_by if plan.bills else None,
            "goals": list(SavingsGoal.objects.filter(user=user, is_active=True, reached_at__isnull=True).order_by("name"))}


@login_required
@require_POST
def plan_goal_more_view(request, pk):
    """A savings goal reached: raise its target, and its monthly auto-save goes on (from its next day, never back-filled)."""
    from apps.goals.models import AutoSave, SavingsGoal
    from apps.goals.services import saved_amount, sync_reached
    from apps.income.models import RecurringFrequency

    goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user, is_active=True)
    today = _today()
    target = _amount(request.POST.get("target"))
    saved = saved_amount(goal)
    if not target or target <= saved:
        messages.error(request, _("The new target should be more than what's saved: %(a)s.") % {"a": money(saved)})
        return redirect(reverse("card_plan") + "#goal")
    goal.target_amount = target
    goal.save(update_fields=["target_amount", "updated_at"])
    sync_reached(goal, today)
    a = AutoSave.objects.filter(goal=goal).first()
    if a is None:
        from apps.accounts.models import UserProfile

        monthly = pl.saved(UserProfile.objects.get_or_create(user=request.user)[0], today)[0]
        a = AutoSave(goal=goal, amount=monthly if monthly >= 1 else target - saved, frequency=RecurringFrequency.MONTHLY,
                     next_run_date=today, start_date=today)
    while a.next_run_date and a.effective_date(a.next_run_date) < today:
        a.next_run_date = a.advance(a.next_run_date)
    a.is_active = True
    a.save()
    messages.success(request, _("Raised: “%(g)s” now aims for %(t)s — %(a)s goes in every month from %(d)s.") % {
        "g": goal.name, "t": money(target), "a": money(a.amount), "d": date_format(a.next_effective_date, "j M")})
    return redirect("goal_detail", pk=goal.pk)


@login_required
@require_POST
def plan_goal_view(request):
    """The cards are clear: keep putting the monthly money aside — into a new savings goal (an emergency fund…) or one
    you have — with a monthly auto-save from the day given."""
    from apps.accounts.models import UserProfile
    from apps.goals.models import AutoSave, SavingsGoal
    from apps.goals.views import catch_up_autosaves
    from apps.income.models import RecurringFrequency

    today = _today()
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    monthly, _overrides = pl.saved(profile, today)
    back = reverse("card_plan") + "#goal"
    amount = _amount(request.POST.get("amount")) or monthly
    try:
        start = date.fromisoformat(request.POST.get("start") or "")
    except ValueError:
        start = None
    if not amount or amount < 1:
        messages.error(request, _("Enter an amount in taka, like 30000."))
        return redirect(back)
    if start is None or start < today:
        messages.error(request, _("Pick the day of the first deposit: today or later."))
        return redirect(back)
    pick = request.POST.get("goal") or ""
    if pick:
        goal = get_object_or_404(SavingsGoal, pk=pick, user=request.user, is_active=True)
    else:
        name = (request.POST.get("name") or "").strip()[:120] or _("Emergency fund")
        target = _amount(request.POST.get("target"))
        if not target or target < 1:
            messages.error(request, _("Enter how much you want to save, like 180000."))
            return redirect(back)
        goal = SavingsGoal.objects.create(user=request.user, name=name, target_amount=target)
    AutoSave.objects.update_or_create(goal=goal, defaults={
        "amount": amount, "frequency": RecurringFrequency.MONTHLY, "next_run_date": start, "start_date": start, "is_active": True})
    messages.success(request, _("Done: %(a)s goes to “%(g)s” every month from %(d)s. The money that paid your cards now builds your savings.") % {
        "a": money(amount), "g": goal.name, "d": date_format(start, "j M Y")})
    catch_up_autosaves(request)
    return redirect("goal_detail", pk=goal.pk)


def _cant(request, profile, data, out, today):
    """"Rahim can't do it" on a step of the plan: they're left out for those bills, the plan is made again, and what it does instead is said."""
    from apps.accounts.models import UserProfile

    p = request.POST
    back = _next(request, reverse("card_plan") + "#glance")
    m = Merchant.objects.filter(user=request.user, pk=p.get("merchant")).first() if p.get("merchant", "").isdecimal() else None
    names = set(Card.objects.filter(user=request.user).values_list("name", flat=True))
    keys = [k for k in p.getlist("key")[:12] if k.rpartition("|")[0] in names and _iso(k.rpartition("|")[2])]
    if m is None or not keys:
        messages.error(request, _("That step has changed. Look at the plan again."))
        return redirect(back)
    why = (ch.LATE if p.get("why") == ch.LATE else ch.NO) if out else ""
    monthly, overrides = pl.saved(profile, today)
    old = pl.simulate_kept(pl.prepare(request.user, today), monthly, overrides)
    UserProfile.objects.filter(pk=profile.pk).update(card_plan=ch.set_no(data, keys, m.name, why, today))
    new = pl.simulate_kept(pl.prepare(request.user, today), monthly, overrides)
    if not out:
        messages.success(request, _("Done: the plan can use %(m)s for this bill again.") % {"m": m.name})
    for b in [b for b in new.bills if ch.via_key(b.card, b.date) in keys] if out else ():
        how = ", ".join(mr.say(k, Decimal(a).quantize(Decimal(1)), who) for k, a, who in mr.how(b) if k != "short")
        if b.short >= 1:
            messages.warning(request, _("Nobody else can do all of it in time: %(a)s of the %(c)s bill has no way yet. Put in more of your own money, or add another merchant.") % {
                "a": money(b.short), "c": b.card.name})
        if how:
            messages.success(request, _("Moved: the plan now pays the %(c)s bill with %(how)s.") % {"c": b.card.name, "how": how})
    if (change := _impact(old, new)):
        messages.info(request, change)
    return redirect(back)


PAYDAY_TO = ("own", "glance", "progress", "goal", "healthy", "usual")


def _aside(user, data, today):
    """The wallets whose card money you said is for something else, while it would still count."""
    names = [n for n, at in hd.set_aside(data).items() if (today - timezone.localdate(at)).days <= hd.KEEP]
    return list(Wallet.objects.filter(user=user, name__in=names).order_by(*serials.first("name"))) if names else []


def _plan_setting(request, profile, data, action, today, to):
    """The pay plan's other settings, kept with it in card_plan: the day your money comes ("payday"), the day progress
    is counted from ("since"), and a cheer you've seen ("cheered")."""
    from apps.accounts.models import UserProfile

    p = request.POST
    if action == "payday":
        before = pl.payday_from(data)
        day = p.get("payday", "").strip()
        if day in ("", "0"):
            data.pop("payday", None)
            if before:
                messages.success(request, _("Payday removed. Your own money counts from the first of each month."))
        elif not day.isdigit() or not 1 <= int(day) <= 31:
            messages.error(request, _("Pick a day from 1 to 31."))
            return redirect(reverse("card_plan") + "#own")
        else:
            data["payday"] = int(day)
            messages.success(request, _("Saved: your money comes on day %(d)s. On that day you get a reminder of what to pay from it.") % {
                "d": int(day)})
        if pl.payday_from(data) != before:
            monthly, overrides = pl.saved(profile, today)
            setup = pl.prepare(request.user, today)
            old = pl.simulate(dataclasses.replace(setup, payday=before), monthly, overrides)
            change = _impact(old, pl.simulate(dataclasses.replace(setup, payday=pl.payday_from(data)), monthly, overrides))
            if change:
                messages.info(request, change)
    elif action == "healthy":                   # keep the cards healthy on their bill days (plan.Setup.healthy)
        on = p.get("on") == "1"
        if on != pl.healthy_from(data):
            monthly, overrides = pl.saved(profile, today)
            setup = pl.prepare(request.user, today)
            old = pl.simulate(dataclasses.replace(setup, healthy=not on), monthly, overrides)
            new = pl.simulate(dataclasses.replace(setup, healthy=on), monthly, overrides)
            data["healthy"] = on
            messages.success(request, _("Done: the plan keeps your cards healthy on their bill days where it can.") if on else
                             _("Done: the plan no longer plans around the bill days."))
            change = _health_impact(old, new)
            if change:
                messages.info(request, change)
    elif action == "via":                       # another merchant for one bill (choice.py); none: the plan picks again
        m = Merchant.objects.filter(user=request.user, is_active=True, pk=p.get("merchant")).first() if p.get("merchant", "").isdecimal() else None
        names = set(Card.objects.filter(user=request.user).values_list("name", flat=True))
        keys = [k for k in p.getlist("key")[:12] if k.rpartition("|")[0] in names and _iso(k.rpartition("|")[2])]
        if not keys or (m is None and p.get("merchant")):
            messages.error(request, _("That step has changed. Pick again."))
            return redirect(_next(request, reverse("card_plan") + "#glance"))
        monthly, overrides = pl.saved(profile, today)
        old = pl.simulate(pl.prepare(request.user, today), monthly, overrides)
        data = ch.set_via(data, keys, m.name if m else "", today)
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
        messages.success(request, _("Done: %(m)s for this bill. The plan is worked out again.") % {"m": m.name} if m else _("Done: the plan picks the merchant for this bill."))
        change = _impact(old, pl.simulate(pl.prepare(request.user, today), monthly, overrides))
        if change:
            messages.info(request, change)
        return redirect(_next(request, reverse("card_plan") + "#glance"))
    elif action in ("cant", "can"):             # a merchant can't do a bill, or is late with the money for it: the next best one (choice.set_no) — or they can after all
        return _cant(request, profile, data, action == "cant", today)
    elif action == "wallets":                   # may it send money through bKash, Nagad… (plan.wallets_from)
        data["wallets"] = p.get("on") == "1"
        messages.success(request, _("Done: the plan counts the wallets too, when they're cheaper.") if data["wallets"] else
                         _("Done: the plan leaves your mobile wallets out."))
    elif action == "split":                     # over how many days a big amount may go through a wallet (plan.split_from)
        n = int(p.get("days")) if p.get("days", "").isdecimal() else 0
        if n not in pl.SPLIT_DAYS:
            messages.error(request, _("Pick a number of days from the list."))
            return redirect(reverse("card_plan") + "#wallets")
        if n != pl.split_from(data) or "split" not in data:
            monthly, overrides = pl.saved(profile, today)
            setup = pl.prepare(request.user, today)
            old = pl.simulate(setup, monthly, overrides)
            data["split"] = n
            messages.success(request, _("Done: a big amount may go through a wallet over %(n)s days.") % {"n": n} if n > 1 else
                             _("Done: the plan sends an amount through a wallet in one day, or not at all."))
            if setup.purses is not None:
                change = _impact(old, pl.simulate(dataclasses.replace(setup, purses=dataclasses.replace(setup.purses, days=n)), monthly, overrides))
                if change:
                    messages.info(request, change)
    elif action == "usual":                     # everyday card shopping counted in the plan (usual.py)
        amount = _amount(p.get("amount") or "0")
        if p.get("on") == "0":
            had = us.amount_from(data)
            data["usual"] = {"no": today.isoformat()}
            messages.success(request, _("Done: the plan no longer counts everyday shopping.") if had else _("OK. You can still add it under “My money”."))
        elif not amount or amount > 10_000_000:
            messages.error(request, _("Enter an amount in taka, like 30000."))
            return redirect(reverse("card_plan") + "#usual")
        else:
            monthly, overrides = pl.saved(profile, today)
            old = pl.simulate(pl.prepare(request.user, today), monthly, overrides)
            data["usual"] = {"amount": f"{amount:f}"}
            UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
            messages.success(request, _("Saved: the plan counts %(a)s of everyday shopping on your cards each month.") % {"a": money(amount)})
            change = _impact(old, pl.simulate(pl.prepare(request.user, today), monthly, overrides))
            if change:
                messages.info(request, change)
        to = to or "usual"
    elif action == "shop":                      # this month's card shopping: your own limit, or no words about it (shop_limit.py)
        back = _next(request, reverse("card_dashboard") + "?tab=spend#shop")
        amount = _amount(p.get("amount") or "0")
        if p.get("on") == "0":
            data["shop"] = {**({"limit": f"{own:f}"} if (own := sh.setting(data)[0]) else {}), "off": True}
            messages.success(request, _("OK. No more messages about your card shopping."))
        elif p.get("on") == "1":
            data["shop"] = {k: x for k, x in (data.get("shop") or {}).items() if k != "off"}
            messages.success(request, _("Done: you get a message when your card shopping goes over."))
        elif p.get("usual") == "1":
            data["shop"] = {}
            messages.success(request, _("Done: this month is held against what you usually buy."))
        elif not amount or amount > sh.MOST:
            messages.error(request, _("Enter an amount in taka, like 30000."))
            return redirect(back)
        else:
            data["shop"] = {"limit": f"{amount:f}"}
            messages.success(request, _("Saved: you get a message when card shopping goes over %(a)s in a month.") % {"a": money(amount)})
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
        return redirect(back)
    elif action == "tour":                      # the first-time walk: seen, or closed
        data["tour"] = today.isoformat()
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
        return redirect(reverse("card_plan") + "#glance")
    elif action == "aside":                     # the card money in a wallet is for something else (held.py) — or for the bills after all
        w = Wallet.objects.filter(user=request.user, pk=p.get("wallet") if p.get("wallet", "").isdigit() else None).first()
        if w is None:
            return redirect("card_plan")
        aside = {k: v.isoformat() for k, v in hd.set_aside(data).items() if (today - timezone.localdate(v)).days <= hd.KEEP}
        if p.get("on") == "1":
            aside[w.name] = timezone.now().isoformat()
            messages.success(request, _("Done: the plan leaves the card money in %(w)s out. You can count it again below.") % {"w": w.name})
        else:
            aside.pop(w.name, None)
            messages.success(request, _("Done: the plan counts the card money in %(w)s again.") % {"w": w.name})
        data["aside"] = aside
    elif action == "since":
        try:
            d = date.fromisoformat(p.get("since", ""))
        except ValueError:
            d = None
        if d is None or d > today or d.year < 2000:
            messages.error(request, _("Pick a day from the list."))
            return redirect(reverse("card_plan") + "#progress")
        data["since"] = d.isoformat()
        messages.success(request, _("Counting your progress from %(d)s.") % {"d": date_format(d, "j M Y")})
    elif action == "told":                      # the WhatsApp heads-up to a merchant: sent (pl.Glance.tell_key)
        key = p.get("key", "")[:120]
        keep = (today - timedelta(days=pl.TOLD_KEEP_DAYS)).isoformat()
        told = {k: v for k, v in (data.get("told") or {}).items() if isinstance(v, str) and v >= keep}
        if key:
            told[key] = today.isoformat()
        data["told"] = told
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
        if request.headers.get("X-FT-Told"):
            return HttpResponse(status=204)
        return redirect(_next(request, reverse("card_today")))
    else:
        key = p.get("key", "")[:120]
        cheered = [k for k in (data.get("cheered") or []) if k != key][-40:]
        data["cheered"] = cheered + [key] if key else cheered
    profile.card_plan = data
    UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
    return redirect(_next(request, reverse("card_plan") + (f"#{to}" if to in PAYDAY_TO else "#own" if action == "payday" else "#progress")))


def _since_opts(since, today):
    """The days progress can be counted from: the first of this month and the five before it, the day it's counted
    from now (if it's another), and today — [(iso, label)] newest first."""
    days = {today}
    y, m = today.year, today.month
    for k in range(6):
        yy, mm = sv._step(y, m, -k)
        days.add(date(yy, mm, 1))
    days.add(since)
    return [(d.isoformat(), _("Today") if d == today else date_format(d, "j M Y")) for d in sorted(days, reverse=True)]


def _payday_hint(user, payday):
    """A monthly income schedule (Income › Recurring) whose day could be the payday: {"day", "name", "amount"}."""
    from apps.income.models import RecurringFrequency, RecurringIncome

    r = (RecurringIncome.objects.filter(source__user=user, is_active=True, frequency=RecurringFrequency.MONTHLY)
         .select_related("source").order_by("-amount").first())
    if r is None:
        return None
    day = (r.start_date or r.next_run_date).day
    if day == payday:
        return None
    return {"day": day, "name": r.source.name, "amount": r.amount}


def _sooner(steps, less=()):
    """"What if I pay more, or less?": each step of the slider (plan.slower, then plan.sooner), worked out here in words and taka
    so the page only swaps text — the bars are what's still on the cards at the end of each month, as % of the tallest. `at`:
    the step it's on now."""
    if not steps or len(steps) + len(less) < 2:
        return None
    base, at = steps[0][1], len(less)
    rows = [(-x, p) for x, p in less] + list(steps)

    def until_clear(p):
        return max((k for k, m in enumerate(p.months) if m.left_after > 0), default=-1) + 2

    # as many months as the longest one needs — but not a chart of years because of "nothing at all"
    n = max(2, min(24, until_clear(base) + 6, max(until_clear(p) for _x, p in rows)))
    longest = max((p for _x, p in rows), key=lambda p: len(p.months)).months
    n = min(n, max(len(longest), 2))
    top = max((m.left_after for _x, p in rows for m in p.months[:n]), default=ZERO) or 1
    out = []
    for x, p in rows:
        last, last0 = p.last_roll, base.last_roll
        until_w = free_w = False
        if last is None:
            until, until_d = _("Not needed"), (_("no merchant at all") if last0 else "")
        else:
            until = date_format(last.start, "M Y")
            until_d, until_w = mr.apart(last.start, last0.start) if last0 else (_("needed now"), True)
        if p.free_by is None:
            free, free_d, free_w = _("3+ years"), _("much later") if base.free_by else "", base.free_by is not None
        else:
            free = date_format(p.free_by, "j M Y")
            free_d, free_w = mr.apart(p.free_by, base.free_by) if base.free_by else (_("within 3 years"), False)
        save, total = base.cost - p.cost, p.monthly
        out.append({
            "monthly": f"{total:f}",
            "label": _("+%(a)s a month") % {"a": money(x)} if x > 0 else _("−%(a)s a month") % {"a": money(-x)} if x else _("As now"),
            "end": f"+{money(x)}" if x > 0 else f"−{money(-x)}" if x else _("As now"),
            "total": _("%(a)s a month in all") % {"a": money(total)} if total else _("nothing of your own"),
            "use": _("Use %(a)s a month") % {"a": money(total)},
            "until": until, "until_d": until_d, "until_w": until_w, "free": free, "free_d": free_d, "free_w": free_w,
            "cost": money(p.cost), "cost_d": _("%(a)s less") % {"a": money(save)} if save >= 1 else _("%(a)s more") % {"a": money(-save)} if save <= -1 else "",
            "cost_w": save <= -1,
            "short": _("%(a)s of the bills still can't be paid") % {"a": money(p.unpaid)} if p.unpaid >= 1 else "",
            # a plan that's clear sooner has fewer months: nothing left on the cards in the rest
            "bars": [round(float(m.left_after * 100 / top), 1) for m in p.months[:n]] + [0.0] * (n - len(p.months[:n])),
            "tips": [money(m.left_after) for m in p.months[:n]] + [money(ZERO)] * (n - len(p.months[:n])),
        })
    stride = max(1, math.ceil(n / 6))
    now = out[at]
    return {"steps": out, "at": at, "now": now, "first": out[0], "last": out[-1],
            "months": [{"name": date_format(m.start, "F Y"), "short": date_format(m.start, "M y"), "show": k % stride == 0,
                        "tip": now["tips"][k], "h": now["bars"][k]} for k, m in enumerate(longest[:n])]}


def _impact(before, after):
    """What a new amount changes, in a sentence or two: "Cards clear by 25 Jun 2027 — was 10 Aug 2027." """
    def clear(p):
        return date_format(p.free_by, "j M Y") if p.free_by else _("3+ years")

    def until(p):
        return date_format(p.last_roll.start, "M Y") if p.last_roll else _("not needed")

    out = []
    if until(before) != until(after):
        out.append(_("Merchants needed until %(new)s — was %(old)s.") % {"new": until(after), "old": until(before)})
    if clear(before) != clear(after):
        out.append(_("Cards clear by %(new)s — was %(old)s.") % {"new": clear(after), "old": clear(before)})
    if abs(before.cost - after.cost) >= 1:
        out.append(_("%(what)s %(new)s — was %(old)s.") % {"what": after.cost_name, "new": money(after.cost), "old": money(before.cost)})
    if after.unpaid >= 1 and after.unpaid > before.unpaid:
        out.append(_("At this amount %(a)s of the bills can't be paid — see the red note.") % {"a": money(after.unpaid)})
    return " ".join(out)


def _health_impact(before, after):
    """What keeping the cards healthy changes, in a sentence: "Healthy bill days: 5 of 6 — was 2. Merchants' cut
    ৳3,290 — was ৳3,274." """
    out = []
    n = len(after.bill_days)
    if n and before.days_ok != after.days_ok:
        out.append(_("Healthy bill days: %(new)s of %(n)s — was %(old)s.") % {"new": after.days_ok, "n": n, "old": before.days_ok})
    if abs(before.cost - after.cost) >= 1:
        out.append(_("%(what)s %(new)s — was %(old)s.") % {"what": after.cost_name, "new": money(after.cost), "old": money(before.cost)})
    return " ".join(out)


def _alone(plan):
    """A plan made from a changed setup, to look at only: without that setup, so it can be kept (ready.py)."""
    return dataclasses.replace(plan, setup=None)


def _health_offer(setup, plan, monthly, overrides):
    """The plan's bill days, and what the other choice (healthy on / off) would make of them: {"other": Plan, "more":
    healthy bill days it gains, "cost": what it adds to the cut (− saves)}. None without bill days to show."""
    if not plan.bill_days:
        return None
    other = ready.keep(setup, "healthy", (monthly, overrides), lambda: _alone(pl.simulate(dataclasses.replace(setup, healthy=not setup.healthy), monthly, overrides)))
    on, off = (plan, other) if setup.healthy else (other, plan)
    return {"other": other, "on": on, "off": off, "more": on.days_ok - off.days_ok, "same": len(on.bill_days) == len(off.bill_days), "cost": on.cost - off.cost,
            "early": on.early_total}


def _purse_offer(user, setup, plan, monthly, overrides, today, states):
    """Sending money through bKash, Nagad… in the plan: is it on, which wallets it uses, and what that changes against
    leaving them out. None without two cards and a wallet. `known`: there are charges to count with."""
    from apps.accounts.models import UserProfile

    data = UserProfile.objects.filter(user=user).values_list("card_plan", flat=True).first() or {}
    purses = setup.purses or (pl.purses(user, today, states, pl.split_from(data)) if len(setup.rooms) > 1 else None)
    if purses is None:
        return None
    on = setup.purses is not None
    known = any(purses._known(setup.cards[a], setup.cards[b], w) for a in setup.rooms for b in setup.rooms if a != b for w in purses.wallets)
    make = lambda: _alone(pl.simulate(dataclasses.replace(setup, purses=None if on else purses), monthly, overrides))
    other = plan if not known else ready.keep(setup, "without wallets", (monthly, overrides), make) if on else make()      # (off: the setup has no wallets in its fingerprint)
    with_it, without = (plan, other) if on else (other, plan)
    used = []
    for p in with_it.through:
        if p.wallet not in used:
            used.append(p.wallet)
    split = lambda: _split_offer(setup, purses, with_it, monthly, overrides)
    return {"split": (ready.keep(setup, "split", (monthly, overrides), split) if on else split()) if known else None,
            "on": on, "known": known, "names": ", ".join(w.name for w in used), "save": without.cost - with_it.cost, "times": len(with_it.through),
            "wallets": ", ".join(w.name for w in purses.wallets), "short": without.unpaid - with_it.unpaid}


def _split_offer(setup, purses, plan, monthly, overrides):
    """A big amount through a wallet over some days: what each choice of days costs in all, the least one that is as cheap
    as any marked. None when no bill is more than a wallet takes in a day. `plan`: the one with the wallets, as it's set now."""
    a_day = [min((x.day for x in purses.limits[w.pk].values() if x.day), default=None) for w in purses.wallets]
    if None in a_day or not any(b.amount > min(a_day) for b in setup.bills):
        return None
    at = {n: plan if n == purses.days else pl.simulate(dataclasses.replace(setup, purses=dataclasses.replace(purses, days=n)), monthly, overrides)
          for n in {*pl.SPLIT_DAYS, purses.days}}
    least = min((round(p.short), round(p.cost)) for p in at.values())
    best = min(n for n, p in at.items() if (round(p.short), round(p.cost)) <= (least[0], least[1] + pl.BOTHER))
    rows, low = [], None
    for n, p in sorted(at.items()):             # a choice of more days is worth a button when it's better than fewer (or it's the one in use)
        x = round(p.short), round(p.cost)
        if n == purses.days or n == best or low is None or (n < best and x < low):
            rows.append({"n": n, "cost": round(p.cost), "on": n == purses.days, "best": n == best})
        low = x if low is None else min(low, x)
    return {"days": purses.days, "best": best, "rows": rows,
            "save": round(at[1].cost - plan.cost), "more": round(plan.cost - at[best].cost) if at[best].short <= plan.short else ZERO, "fits": at[1].short - plan.short}


def _spare(setup, plan, wallets, today):
    """What's in the wallets besides what the plan counts on already: card money waiting there, what you kept from
    before, and this month's own money once it has come."""
    out = wallets - sum((p.left for p in setup.held), ZERO)
    if plan.months:
        m = plan.months[0]
        out -= m.kept_before + (m.budget if m.payday is None or m.payday <= today else ZERO)
    return max(out, ZERO)


def _wallet_hint(setup, plan, monthly, overrides, wallets, today):
    """Money sitting in your wallets could save the merchants' cut: the least of it, in hundreds, that saves the most
    if it goes to the cards this month. None when it saves nothing."""
    import math

    if plan.cost < 1 or wallets < 100:
        return None
    rolled = sum((b.rolled for b in plan.bills), ZERO)
    hi = Decimal(min(math.floor(wallets / 100), math.ceil(rolled / 100)) * 100)
    if hi <= 0:
        return None
    key = pl.month_key(today)
    # what's left of this month's own money, after what's paid already
    budget = plan.months[0].budget if plan.months else pl.budget_for(key, monthly, overrides)[0]
    setup = dataclasses.replace(setup, pot=pl.pot_now(setup, monthly, overrides))

    def cost(extra):
        return pl.simulate(setup, monthly, {**overrides, key: setup.paid_now + budget + extra}).cost

    best = cost(hi)
    if plan.cost - best < 1:
        return None
    lo = ZERO                                          # cost(lo) > best; find the least extra in hundreds with cost == best
    while hi - lo > 100:
        mid = Decimal(math.floor((lo + hi) / 200) * 100)
        if mid <= lo:
            break
        if cost(mid) <= best:
            hi = mid
        else:
            lo = mid
    after = cost(hi)                                   # exactly what this amount gives
    return {"extra": hi, "amount": budget + hi, "save": plan.cost - after, "after": after, "key": key, "month": today}


# ── A card ───────────────────────────────────────────────────────────────────

# What's usually the same on every card of a bank: its fees, interest, dollar and points rules (not the limit or the dates).
BANK_WIDE = ("interest_rate", "min_due_rate", "min_due_floor", "late_fee", "transfer_fee_rate", "fee_vat",
             "usd_convert", "usd_rate", "usd_fee_rate", "points_per", "points_value", "points_expire_months", "points_on_qr")


def _same_bank(user):
    """{bank id: {"name": a card of that bank, "fields": {field: value}}} — the newest card of each bank (one in use if
    there is), for "Same bank as your EBL Visa — fill in its rules?" on a new card."""
    out = {}
    for c in Card.objects.filter(user=user, bank__isnull=False).order_by("-is_active", "-pk"):
        if str(c.bank_id) in out:
            continue
        fields = {}
        for name in BANK_WIDE:
            v = getattr(c, name)
            if name == "usd_convert" and not c.usd_rate or name == "points_on_qr" and c.points_per is None:
                continue                      # only with the dollar part / points they belong to
            if isinstance(v, bool):
                fields[name] = v
            elif v is not None:
                fields[name] = format(v.normalize(), "f") if isinstance(v, Decimal) else str(v)
        if fields:
            out[str(c.bank_id)] = {"name": c.name, "fields": fields}
    return out


def _send_fees(user, c, today):
    """This card → each mobile banking wallet: the charge in words, and where to change it."""
    book = chg.Book(user)
    return [{"name": w.name, "text": (x := book.charge(w, "in", c)).text(today), "known": x.known, "url": chg.edit_url(w, "in", c.bank_id, x.rule.network_id if x.rule else None)}
            for w in Wallet.objects.filter(user=user, is_active=True, kind=WalletKind.MOBILE).order_by(*serials.first("name"))]


def _limit_note(request, c, old):
    """The limit changed: what you owe, and your biggest recent bill, as a share of the new limit against the old."""
    st = sv.card_state(c, _today())
    pct = lambda x, lim: int(x * 100 / lim)
    raised = c.limit > old
    head = (_("%(card)s's limit raised from %(old)s to %(new)s — well done!") if raised else
            _("%(card)s's limit changed from %(old)s to %(new)s.")) % {"card": c.name, "old": money(old), "new": money(c.limit)}
    parts = [head]
    used = max(st.used, ZERO)
    if used > 0:
        parts.append(_("What you owe now, %(a)s, is %(now)s%% of it (it was %(was)s%%).") % {
            "a": money(used), "now": pct(used, c.limit), "was": pct(used, old)})
    recent = [b.closing for b in st.bills[-6:] if b.closing > 0]
    if recent:
        big = max(recent)
        parts.append(_("Your biggest recent bill, %(a)s, would be %(now)s%% (it was %(was)s%%).") % {
            "a": money(big), "now": pct(big, c.limit), "was": pct(big, old)})
    if raised:
        top = max([pct(used, c.limit)] + [pct(b, c.limit) for b in recent])
        parts.append(_("Keep spending as before and it stays under 30%% — best for your credit record.") if top < 30 else
                     _("Under 30%% is best for your credit record — the higher limit isn't more money to spend."))
        messages.success(request, " ".join(parts))
    else:
        if st.over:
            parts.append(_("That's %(over)s over the new limit — pay it down before using the card.") % {"over": money(st.over)})
        (messages.warning if st.over else messages.info)(request, " ".join(parts))


@login_required
def card_form_view(request, pk=None):
    obj = _card(request, pk) if pk else None
    old_limit = obj.limit if obj else None       # (the form changes obj in place while checking it)
    old_terms = rules.terms_of(obj) if obj else {}
    old_auto = bool(obj and obj.auto_pay and obj.auto_pay_wallet_id and obj.auto_pay_write)
    sv.ensure_networks(request.user)
    form = CardForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        c.user = request.user
        raised = bool(old_limit and c.limit and c.limit > old_limit)
        if raised:
            c.limit_nudged = _today()          # just raised: no "ask for a higher limit" for six months
        c.save()
        care.limit_changed(c, old_limit, _today())
        _terms_note(request, rules.note_terms(c, old_terms, _today()) if old_terms else [])
        if c.auto_pay and c.auto_pay_write and not old_auto:
            care.start_auto_pay(c, _today())      # an older bill wasn't taken by it: never written down
        if old_limit and c.limit and c.limit != old_limit:
            _limit_note(request, c, old_limit)
        else:
            messages.success(request, _("Saved: %(name)s.") % {"name": c.name})
        return redirect(_next(request, reverse("card_detail", args=[c.pk])))
    return render(request, "cards/form.html", {
        "form": form, "obj": obj, "same_bank": {} if obj else _same_bank(request.user),
        "title": _("Edit card") if obj else _("Add a credit card"),
        "back": _next(request, reverse("card_detail", args=[obj.pk]) if obj else reverse("card_dashboard")),
    })


def _terms_note(request, changed):
    """The bank put a rate or fee up: what it was, and that they had to say so a month before."""
    worse = [t for t in changed if t.worse]
    if worse:
        messages.info(request, _("%(what)s. Kept in the card's history. The bank has to tell you %(n)s days before a change like this — "
                                 "if it didn't, call and ask.") % {"what": ", ".join(t.text for t in worse), "n": rules.NOTICE_DAYS})


@login_required
def rights_view(request):
    """Your rights as a cardholder: your own cards against the rules, then the rules in plain words and what to do with each."""
    c = rules.caps()
    rows = [(card, rules.checks(card, c)) for card in Card.objects.filter(user=request.user, is_active=True).select_related("bank")]
    return render(request, "cards/rights.html", {
        "rows": rows, "rate_cap": rules.pct(c.rate) if c.rate else "", "cash_cap": rules.pct(c.cash) if c.cash else "", "notice": rules.NOTICE_DAYS,
        "tel": rules.CENTRAL_TEL, "mail": rules.CENTRAL_MAIL, "over": sum(1 for _c, ch in rows for x in ch if x.ok is False),
        "blank": not any(x.ok is not None for _c, ch in rows for x in ch if x.what == "rate"),
        "source": rules.SOURCE, "bill_days": rules.BILL_DAYS, "refund_days": rules.REFUND_DAYS, "close_days": rules.CLOSE_DAYS, "answer_days": care.answer_days(),
        "credit_cap": rules.pct(c.credit) if c.credit else ""})


@login_required
def card_detail_view(request, pk):
    c = _card(request, pk)
    today = _today()
    _make_repeats(request, today, page=True)
    st = sv.card_state(c, today)
    pay_amount = st.to_pay.left if st.to_pay else (st.billable if st.billable > 0 else ZERO)
    rows = sv.ledger(st, today)
    groups = {"cash": ("cash", "merchant", "pay_other"), "spend": ("spend",), "pay": ("pay", "refund"), "charge": ("charge", "emi_fee", "adjust", "open"),
              "emi": ("emi_move", "emi_inst", "emi_close")}
    for e in rows:
        e.group = next((g for g, kinds in groups.items() if e.kind in kinds), "charge")
    tab = request.GET.get("tab", "")
    show = request.GET.get("show", "")
    show = show if show in groups else "all"
    # Records and bills: a page at a time, the next added as you scroll (static/js/infinite.js)
    page = Paginator([e for e in rows if show == "all" or e.group == show], 40).get_page(request.GET.get("page"))
    bills = Paginator(list(reversed(st.bills)), 12).get_page(request.GET.get("bpage"))
    checks = sv.last_checks(c)                 # bills checked against the bank's statement: matched or not
    for b in bills.object_list:
        chk = checks.get(b.date)
        b.check = chk
        b.check_ok = chk is not None and all(r.ok for r in sv.check_bill(c, b, chk))
        b.change = bc.change(st.bills, b)      # what it's made of, beside the bill before it
    to_check = sv.bill_to_check(st, today, checks)      # the newest bill, not checked yet: a nudge to check it
    here = reverse("card_detail", args=[c.pk]) + "?tab=records" + (f"&show={show}" if show != "all" else "")
    routes = sv.pay_routes(request.user, pay_amount, card=c) if pay_amount > 0 else []
    card_routes = sv.card_routes(request.user, c, pay_amount, today)[:3] if pay_amount > 0 and c.is_active else []
    merchant_routes = [r for r in sv.merchant_rows(request.user, today) if r.owed > 0 and r.merchant.is_active][:3] if pay_amount > 0 else []
    return render(request, "cards/detail.html", {
        "fixes": [f] if (f := uf.fix_for(st, today)) else [],
        "use_hist": sv.use_history(st) if c.limit else None,           # the last bills against the healthy level
        "c": c, "st": st, "today": today, "record": sv.pay_record([st], today), "next_covers": sv.covers(c, st.next_bill),
        "tab": tab if tab in ("overview", "bills", "records", "emis", "details") else "overview",
        "bills": bills.object_list, "bills_page": bills, "bills_window": _build_pagination_window(bills),
        "bills_count": bills.paginator.count, "bills_q": "tab=bills",
        "rows": page.object_list, "page_obj": page, "pagination_window": _build_pagination_window(page),
        "base_query_string": "tab=records" + (f"&show={show}" if show != "all" else ""),
        "row_count": len(rows), "show": show,
        "row_groups": [(g, label, sum(1 for e in rows if e.group == g)) for g, label in (
            ("cash", _("Taken out")), ("spend", _("Bought")), ("pay", _("Paid")), ("charge", _("Charges")), ("emi", _("EMI")))],
        "here": here,
        "send_fees": _send_fees(request.user, c, today),
        "routes": routes, "card_routes": card_routes, "merchant_routes": merchant_routes,
        "ways": len(routes) + len(card_routes) + len(merchant_routes),
        # nothing pays it all by itself: the plan splits it across several
        "no_one_way": bool(routes or card_routes or merchant_routes) and not (
            any(r.enough for r in routes) or any(r.enough for r in card_routes) or any(r.owed >= pay_amount for r in merchant_routes)),
        "pay_amount": pay_amount,
        "correct_form": CorrectForm(initial={"actual": format(st.owed, "f")}),
        "cost_rows": st.costs.rows(),
        "emis": st.emis,
        "waiver": sv.waiver(c, today) if c.is_active else None,
        "addon_waivers": [w for w in sv.card_waivers(c, today) if sv.fee_for(w.card)] if c.is_active else [],
        "fee_total": sum((f.annual_due for f in sv.fee_cards(c)), ZERO),
        # Currency conversion (the menu by Refund): dollars that can go back to taka, and the rate to show
        "usd_free": max(st.usd.free or ZERO, ZERO) if st.usd and c.usd_convert else ZERO,
        "idle": sv.idle_usd(c, today, st.usd) if st.usd else None,      # converted dollars sitting unused
        "quota": sv.quota_state(request.user, today) if st.usd else None,
        "fx_rate": c.usd_rate or sv.rate_hint(request.user),
        "points": sv.points_state(c, today) if c.points_per is not None else None,
        "to_check": to_check,
        "disputes": list(care.open_disputes(card=c)),
        "refund_waits": rf.on_card(request.user, today, c),
        "why": bc.change(st.bills, st.to_pay) if st.to_pay else None,      # more or less than the last one, and what did it
        "changes": (changes := list(c.changes.all())), "limit_story": care.limit_story(c, changes),
        "subs": care.subscriptions(c),
        "lounge": (lg := care.lounge(c, today)), "lounge_form": LoungeForm(initial={"date": today}) if lg else None,
        "block_form": BlockForm(initial={"on": today}, card=c) if c.is_active and not c.lost_on else None,
        "new_card_form": NewCardForm(initial={"on": today, "expiry": c.expiry}, card=c) if c.lost_on else None,
        "new_number": care.new_number(c, today) if c.is_active else None,
        "fee_flags": wt.fee_flags(st, today),               # bank charges that look wrong
        "limit_nudge": wt.limit_nudge(st, today),           # 6 bills in a row paid on time: ask for a higher limit
        "addons": (addons := wt.addon_rows(c, today, st)),  # family members' add-on cards
        "addons_on": [r for r in addons if r.addon.is_active],
    })


@login_required
@require_POST
def card_toggle_view(request, pk):
    c = _card(request, pk)
    c.is_active = not c.is_active
    c.save(update_fields=["is_active"])
    if c.is_active and (c.closed_on or c.close_asked):
        cl.reopen(c)
    messages.success(request, (_("%(name)s is in use again.") if c.is_active else _("%(name)s is no longer offered for new entries.")) % {"name": c.name})
    return redirect(_next(request, reverse("card_detail", args=[c.pk])))


@login_required
@require_POST
def card_delete_view(request, pk):
    c = _card(request, pk)
    delete_with_undo(request, c, _("Card deleted: %(name)s, with its entries and EMIs.") % {"name": c.name},
                     label=c.name, back_url=reverse("card_detail", args=[c.pk]))
    return redirect(_next(request, reverse("card_dashboard")))


@login_required
@require_POST
def card_correct_view(request, pk):
    c = _card(request, pk)
    form = CorrectForm(request.POST)
    if form.is_valid():
        Card.objects.filter(pk=c.pk).update(checked_on=_today())
        st = sv.card_state(c, _today())
        diff = form.cleaned_data["actual"] - st.owed
        if diff:
            CardEntry.objects.create(card=c, kind=EntryKind.ADJUST, amount=diff, date=_today(),
                                     note=form.cleaned_data["note"] or _("Matched to the bank"))
            messages.success(request, _("Corrected by %(amount)s. %(name)s now shows %(owed)s owed.") % {
                "amount": signed_money(diff), "name": c.name, "owed": money(form.cleaned_data["actual"])})
            _over_warning(request, c)
        else:
            messages.info(request, _("That's what the app shows already — nothing to correct."))
        match.keep(c, _today(), diff)
    else:
        messages.error(request, _("Enter what you really owe on the card."))
    return redirect("card_detail", pk=c.pk)


# ── Reward points ────────────────────────────────────────────────────────────

@login_required
def points_move_view(request, pk, kind):
    """Points used (for a bill credit, a voucher…), bonus points, or the balance matched to the bank's."""
    c = _card(request, pk)
    if kind not in dict(PointsMove.KINDS) or not c.points_per:
        return redirect("card_detail", pk=c.pk)
    ps = sv.points_state(c, _today())
    initial = {"date": _today()}
    if kind == PointsMove.USE and (request.GET.get("points") or "").isdigit():      # "Use points" from a warning
        initial["points"] = min(int(request.GET["points"]), max(ps.balance, 0)) or None
    form = PointsMoveForm(request.POST or None, card=c, kind=kind, balance=ps.balance, initial=initial)
    back = _next(request, reverse("card_detail", args=[c.pk]) + "#cc-points-title")
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            m = form.save()
            credit = None
            if kind == PointsMove.USE and form.cleaned_data.get("how") == "bill" and m.value:
                credit = CardEntry.objects.create(card=c, kind=EntryKind.REFUND, amount=m.value, date=m.date,
                                                  note=_("Reward points: %(n)s points") % {"n": f"{m.points:,}"})
                m.credit = credit
                m.save(update_fields=["credit"])
        left = sv.points_state(c, _today()).balance
        if kind == PointsMove.USE:
            text = _("%(n)s points used.") % {"n": f"{m.points:,}"}
            if credit:
                text += " " + _("%(v)s came off the bill — recorded on the card as a refund.") % {"v": money(credit.amount)}
        elif kind == PointsMove.BONUS:
            text = _("%(n)s bonus points added.") % {"n": f"{m.points:,}"}
        else:
            text = _("Matched to the bank: %(d)s points.") % {"d": f"{m.points:+,}"}
        messages.success(request, text + " " + _("%(n)s points on %(card)s now.") % {"n": f"{left:,}", "card": c.name})
        return redirect(back)
    titles = {PointsMove.USE: _("Use reward points"), PointsMove.BONUS: _("Add bonus points"), PointsMove.FIX: _("Match the bank's points")}
    return render(request, "cards/points_form.html", {
        "form": form, "c": c, "ps": ps, "kind": kind, "title": titles[kind], "back": back,
        "next": back_to(request, request.POST.get("next") or request.GET.get("next"), ""),
        "guide": {"value": float(c.points_value or 0), "balance": ps.balance,
                  "soon": ps.soon["points"] if ps.soon and kind == PointsMove.USE else 0},
        "soon": ps.soon if kind == PointsMove.USE else None,
    })


@login_required
@require_POST
def points_move_delete_view(request, move):
    m = get_object_or_404(PointsMove, pk=move, card__user=request.user)
    c = m.card
    if m.credit and (err := guard.without(m.credit)):
        _refused(request, err)
        return redirect(reverse("card_detail", args=[c.pk]) + "#cc-points-title")
    text = _("Deleted: %(what)s, %(n)s points.") % {"what": m.get_kind_display(), "n": f"{m.points:,}"}
    if m.credit:        # its bill credit goes with it (deleting the credit takes the record along) — one Undo brings both back
        text += " " + _("Its %(v)s bill credit is taken off the card too.") % {"v": money(m.credit.amount)}
    delete_with_undo(request, m.credit or m, text,
                     label=f"{c.name} · {m.get_kind_display()} · {m.points}", back_url=reverse("card_detail", args=[c.pk]))
    return redirect(reverse("card_detail", args=[c.pk]) + "#cc-points-title")


# ── A bill against the bank's statement ──────────────────────────────────────

def _bill(request, pk, day):
    c = _card(request, pk)
    try:
        d = date.fromisoformat(day)
    except ValueError:
        d = None
    st = sv.card_state(c, _today())
    b = next((b for b in st.bills if b.date == d), None)
    return c, st, b


@login_required
def bill_check_view(request, pk, day):
    """Type in the figures on the bank's statement; the app shows what matches, what doesn't, and how to fix it."""
    c, st, b = _bill(request, pk, day)
    if b is None:
        messages.info(request, _("That bill isn't made yet."))
        return redirect(reverse("card_detail", args=[c.pk]) + "?tab=bills")
    last = sv.last_checks(c).get(b.date)
    form = BillCheckForm(request.POST or None, card=c, instance=BillCheck(card=c, bill_date=b.date),
                         initial={"total": last.total, "min_due": last.min_due, "due": last.due, "usd": last.usd} if last and not request.POST else None)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect(reverse("card_bill_check", args=[c.pk, b.date.isoformat()]) + "?done=1")
    rows = sv.check_bill(c, b, last) if last and request.GET.get("done") else None
    first, end = sv.covers(c, b.date)
    total = next((r for r in rows if r.key == "total"), None) if rows else None
    from . import repeats as rp

    subs = rp.on_bill(c, first, end)                       # repeating purchases on this bill: tick them off
    profile = getattr(request.user, "profile", None)
    return render(request, "cards/bill_check.html", {
        "subs": subs, "subs_ticked": sum(1 for e in subs if e.on_statement),
        "subs_missing": [e for e in subs if not e.on_statement] if request.GET.get("subs") else [],
        "not_set": [(x, x.add_url(_today())) for x in rp.likely(request.user, _today(), getattr(profile, "card_not_repeats", None) or ())
                    if x.card.pk == c.pk][:4],
        "new_repeat": reverse("card_repeats") + f"?card={c.pk}#add",
        "form": form, "c": c, "b": b, "rows": rows, "ok": rows is not None and all(r.ok for r in rows), "total": total,
        "less": -total.diff if total and total.diff and total.diff < 0 else None,
        "last": last, "first": first, "end": end, "back": reverse("card_detail", args=[c.pk]) + "?tab=bills",
        "charge_url": reverse("card_entry_add", args=[c.pk, "charge"]), "refund_url": reverse("card_entry_add", args=[c.pk, "refund"]),
        "min_rate": q_rate(last.min_due, b.closing) if last and last.min_due and b.closing > 0 else None,
        "guide": {"total": float(b.closing), "minDue": float(b.min_due), "due": b.due.isoformat(), "usd": float(b.usd)},
    })


@login_required
def bill_pdf_view(request, pk):
    """The bank's statement PDF: its figures and lines beside the app's (bank_pdf.py). Only read here; saved by bill_pdf_save_view."""
    from . import bank_pdf as bp

    c = _card(request, pk)
    today = _today()
    latest = sv.card_state(c, today).bill
    if latest is None:
        messages.info(request, _("That bill isn't made yet."))
        return redirect(reverse("card_detail", args=[c.pk]) + "?tab=bills")
    back = reverse("card_bill_check", args=[c.pk, latest.date.isoformat()]) + "#pdf"
    up = request.FILES.get("file") if request.method == "POST" else None
    if up is None:
        return redirect(back)
    try:
        if up.size > bp.MAX_BYTES:
            raise bp.Unreadable(_("The file is too big: up to 5 MB."))
        stmt = bp.read(up.read(), request.POST.get("password", ""), c.bank.pdf_labels if c.bank else None)
    except bp.Locked as err:
        messages.warning(request, _("That password didn't open it. Choose the file again and check the password.") if err.args[0] else
                         _("The file has a password. Choose it again and type the password too: the bank's email says what it is."))
        return redirect(back)
    except bp.Unreadable as err:
        if err.layout:                                     # read, but in a layout the app doesn't know: the person shows it where they are
            form = _pdf_form(c, latest, {}) if err.picks else None
            return render(request, "cards/pdf_unread.html", {"c": c, "b": latest, "why": str(err), "layout": err.layout, "back": back, "form": form,
                                                             "figs": _pdf_figs(form, err.picks) if form else [], "made_picks": [p for p in err.picks if p.is_date]})
        messages.error(request, str(err))
        return redirect(back)
    wrong = ""
    if stmt.last4 and c.last4 and c.last4 not in stmt.last4:
        mine = [x for x in Card.objects.filter(user=request.user, is_active=True) if x.last4 and x.last4 in stmt.last4]
        if len(mine) == 1:                                 # another of your cards: its bill is the one to check
            c = mine[0]
            messages.info(request, _("The statement is of %(card)s, so that card is shown.") % {"card": c})
        else:
            wrong = stmt.last4[0]
    day = bp.bill_date(c, stmt, today)
    if day is None:
        messages.warning(request, _("The statement is of %(d)s, and %(card)s has no bill near that day in the app. Check its bill day under Edit card.") % {
            "d": date_format(stmt.made, "j M Y") if stmt.made else "—", "card": c})
        return redirect(back)
    c, _st, b = _bill(request, c.pk, day.isoformat())
    form = _pdf_form(c, b, {"total": stmt.total, "min_due": stmt.min_due, "due": stmt.due, "usd": stmt.usd})
    return render(request, "cards/bank_pdf.html", {
        "figs": _pdf_figs(form, stmt.picks), "made_picks": [] if stmt.made else [p for p in stmt.picks if p.is_date],
        "c": c, "b": b, "stmt": stmt, "sum": bp.adds_up(stmt), "layout": stmt.layout, "cmp": bp.compare(request.user, c, stmt, b.date, today), "form": form, "wrong_card": wrong,
        "pick": many.choices(request.user), "today": today, "back": reverse("card_bill_check", args=[c.pk, b.date.isoformat()])})


def _learn_bank(bank, post):
    from . import bank_pdf as bp

    return bp.learn(bank, {k: post.get(f"where_{k}", "") for k in bp.KINDS})


def _pdf_form(c, b, initial):
    form = BillCheckForm(card=c, instance=BillCheck(card=c, bill_date=b.date), initial=initial)
    form.fields["total"].widget.attrs.pop("autofocus", None)
    for f in form.fields.values():
        f.widget.attrs.pop("x-model", None)
    return form


def _pdf_figs(form, picks):
    """The bill's figures, each with what the statement has that could be it (bank_pdf.Pick), to point out one that was read wrong."""
    return [(f, [p for p in picks if p.is_date == (f.name == "due") and (f.name != "usd" or p.usd or not any(x.usd for x in picks))]) for f in form]


@login_required
@require_POST
def bill_pdf_save_view(request, pk, day):
    """What was looked over on the PDF's page: the figures, the ticked records, and a tick on those the bank has too."""
    c, _st, b = _bill(request, pk, day)
    if b is None:
        return redirect(reverse("card_detail", args=[c.pk]) + "?tab=bills")
    today = _today()
    check = reverse("card_bill_check", args=[c.pk, b.date.isoformat()])
    both = [int(x) for x in request.POST.getlist("both")[:1000] if x.isdigit()]
    CardEntry.objects.filter(card=c, pk__in=both).update(on_statement=True)
    if c.bank and _learn_bank(c.bank, request.POST):
        messages.success(request, _("Learned. Next month the app finds it on %(b)s's statement by itself.") % {"b": c.bank.name})
    form = BillCheckForm(request.POST, card=c, instance=BillCheck(card=c, bill_date=b.date))
    if form.is_valid():
        form.save()
        check += "?done=1"
    else:
        messages.warning(request, _("The bill's figures weren't saved: %(why)s") % {"why": _first_error(form)})
    rows = many.posted(request.user, request.POST, today)
    made, left = many.save(request.user, rows, today, fee=False, on_statement=True) if rows else ([], [])
    if made:
        messages.success(request, ngettext("%(n)s record saved.", "%(n)s records saved.", len(made)) % {"n": len(made)})
    if left:
        messages.warning(request, ngettext("%(n)s couldn't be saved. The reason is beside it.", "%(n)s couldn't be saved. The reason is beside each.", len(left)) % {"n": len(left)})
        return _many_page(request, left, again=True, next_url=check, bank=True)
    return redirect(check)


def q_rate(part, whole):
    return (part * 100 / whole).quantize(Decimal("0.01"))


@login_required
@require_POST
def bill_check_fix_view(request, pk, day):
    """Match the bill to the bank: the difference as a correction on the bill's last day, so that bill (and what's owed
    now) shows the bank's figure."""
    c, st, b = _bill(request, pk, day)
    last = sv.last_checks(c).get(b.date) if b else None
    if b is None or last is None:
        return redirect(reverse("card_detail", args=[c.pk]) + "?tab=bills")
    diff = last.total - b.closing
    if diff:
        _first, end = sv.covers(c, b.date)
        CardEntry.objects.create(card=c, kind=EntryKind.ADJUST, amount=diff, date=min(end, _today()),
                                 note=_("Matched to the bank's statement of %(d)s") % {"d": date_format(b.date, "j M Y")})
        messages.success(request, _("Corrected by %(amount)s — the %(d)s bill now shows %(total)s, as the bank's statement does.") % {
            "amount": signed_money(diff), "d": date_format(b.date, "j M"), "total": money(last.total)})
        _over_warning(request, c)
    return redirect(reverse("card_bill_check", args=[c.pk, b.date.isoformat()]) + "?done=1")


# ── Converting the limit: taka ⇄ dollars ─────────────────────────────────────

@login_required
def usd_move_view(request, pk=None, move=None):
    """Currency conversion: part of the card's limit to dollars (BDT → USD), or back (USD → BDT). Any card can: the
    first conversion makes it a card you convert on yourself (Card.usd_convert)."""
    obj = get_object_or_404(UsdMove, pk=move, card__user=request.user) if move else None
    c = obj.card if obj else _card(request, pk)
    detail = reverse("card_detail", args=[c.pk])
    # A card's first conversion needs no setting up: it's treated as a card you convert on from here, and saving
    # turns that on (with the rate used, if the card had none). own_limit: it had its own fixed dollar limit until now.
    first, own_limit, had_rate = not c.usd_convert and not obj, c.has_usd and not c.usd_convert, c.usd_rate
    if first and not c.is_active:
        messages.info(request, _("This card isn't in use. Use it again first."))
        return redirect(detail)
    if not c.usd_convert:                       # counted as a card you convert on, in memory only until a first save
        c.usd_convert, c.usd_rate = True, sv.rate_hint(request.user, c)
    initial = {}
    if not obj:
        d = request.GET.get("direction")
        initial["direction"] = d if d in dict(UsdMove.DIRECTIONS) else UsdMove.TO_USD
        amt = _amount(request.GET.get("usd"))
        if amt:
            initial["usd"] = amt
    form = UsdMoveForm(request.POST or None, instance=obj or UsdMove(card=c), card=c, initial=initial)
    if request.method == "POST" and form.is_valid():
        m = form.save()
        if first:
            c.usd_rate = had_rate or m.rate or c.usd_rate
            c.save(update_fields=["usd_convert", "usd_rate"])
        u = sv.usd_state(c, _today())
        taka = sv.move_taka(c, m)
        if m.to_usd:
            text = _("%(usd)s converted to dollars — %(taka)s came off the taka part. %(free)s is free on the dollar part.")
        else:
            text = _("%(usd)s back to taka — %(taka)s is free on the taka part again. %(free)s is left on the dollar part.")
        messages.success(request, text % {"usd": dollars(m.usd), "taka": money(taka), "free": dollars(max(u.free or ZERO, ZERO))}
                         + (" " + _("The card now shows its limit in two parts — taka and dollars.") if first else ""))
        return redirect(_next(request, detail + "#cc-usd-title"))
    today = _today()
    st = sv.card_state(c, today)
    u = st.usd
    skip = obj.pk if obj else None
    taka_free = sv.free_limit(c, today, skip_move=skip)
    room = sv.usd_room(c, today, skip_move=skip)
    have, held = sv.move_walk(sv._moves(c, skip), today)
    return render(request, "cards/usd_move_form.html", {
        "form": form, "c": c, "obj": obj, "u": u, "st": st,
        "title": _("Edit conversion") if obj else _("Currency conversion"),
        "first": first, "own_limit": own_limit, "no_rate": not c.usd_rate,
        "back": _next(request, detail),
        "next": back_to(request, request.POST.get("next") or request.GET.get("next"), ""),
        "guide": {"rate": float(c.usd_rate or 0), "have": float(have), "room": float(room or 0),
                  "takaFree": float(taka_free) if taka_free is not None else None,
                  "heldRate": float(held / have) if have > 0 else float(c.usd_rate or 0),
                  "capLeft": float(max(c.usd_limit - have, ZERO)) if c.usd_limit is not None else None,
                  "dir": str(form["direction"].value() or UsdMove.TO_USD), "usd": str(form["usd"].value() or ""),
                  "usdRate": str(form["rate"].value() or c.usd_rate or "")},
    })


@login_required
@require_POST
def usd_move_delete_view(request, move):
    m = get_object_or_404(UsdMove, pk=move, card__user=request.user)
    c = m.card
    err = sv.unconvert_error(c, m)
    if err:
        messages.error(request, err)
        return redirect(reverse("card_usd_move_edit", args=[m.pk]))
    delete_with_undo(request, m, _("Conversion deleted: %(usd)s.") % {"usd": dollars(m.usd)},
                     label=f"{c.name} · {m.get_direction_display()} · {dollars(m.usd)}", back_url=reverse("card_detail", args=[c.pk]))
    return redirect(reverse("card_detail", args=[c.pk]) + "#cc-usd-title")


def _quota_panel(user, today, active):
    """The yearly dollar quota panel on the dashboard: once a quota is set, or when a card in use has a dollar part."""
    q = sv.quota_state(user, today)
    return q if q.limit is not None or any(s.card.has_usd for s in active) else None


@login_required
def usd_quota_view(request):
    """The yearly dollar quota on the passport: set it, change it, or take it away."""
    obj = UsdQuota.objects.filter(user=request.user).first()
    back = _next(request, reverse("card_dashboard"))
    if request.method == "POST" and "remove" in request.POST:
        if obj:
            obj.delete()
            messages.success(request, _("The yearly dollar quota is taken off. Dollar spending isn't counted against one now."))
        return redirect(back)
    form = UsdQuotaForm(request.POST or None, instance=obj or UsdQuota(user=request.user))
    if request.method == "POST" and form.is_valid():
        form.save()
        q = sv.quota_state(request.user, _today())
        messages.success(request, _("Yearly dollar quota: %(limit)s. %(spent)s spent in %(year)s — %(left)s left.") % {
            "limit": dollars(q.limit), "spent": dollars(q.spent), "year": q.year, "left": dollars(q.left)})
        return redirect(back)
    return render(request, "cards/usd_quota_form.html", {
        "form": form, "obj": obj, "q": sv.quota_state(request.user, _today()), "back": back,
        "next": back_to(request, request.POST.get("next") or request.GET.get("next"), ""),
    })


# ── Entries ──────────────────────────────────────────────────────────────────

def _entry_page(request, form, kind, card, obj=None):
    title, subtitle, button = _texts()[kind]
    user = request.user
    cards = Card.objects.filter(user=user)
    owed, merchants, card_rates, rates, lims, fresh, pairs, first = {}, {}, {}, {}, {}, {}, [], 0
    skip = obj.pk if obj else None             # editing: the numbers as they'd be without this record, so it isn't counted twice
    if kind in (EntryKind.CASH, EntryKind.PAY):
        from apps.wallets.services import balances

        book, held = chg.Book(user, exclude=skip), balances(user)
        rates = {str(c.pk): sv.rate_guide(c, user, book, held) for c in cards}
        if kind == EntryKind.CASH:
            for (cp, wp), x in chg.new_links(user, exclude=skip).items():
                fresh.setdefault(str(cp), {})[str(wp)] = x.js()
            pairs = [f"{cp}-{wp}" for cp, wp in chg.used_pairs(user)]
            first = float(chg._link_rules()[0]) if chg._link_rules()[1] else 0
        lims = {str(k): v["in" if kind == EntryKind.CASH else "out"].js() for k, v in chg.limits(user, _today(), exclude=skip).items()}
    if "merchant" in form.fields:
        rows = sv.merchant_rows(user, _today(), exclude=skip)
        from apps.overview.on_time import of_merchant

        turned, most = tr.turns(rows, _today(), getattr(getattr(user, "profile", None), "card_plan", None)), rk.usual()[0]
        for r in rows:
            score = of_merchant(r, _today()) if kind == EntryKind.MERCHANT else None      # how they've paid until now, before you give them more
            merchants[str(r.merchant.pk)] = {"past": score.known if score else "", "pastTone": score.tone if score else "", "owed": float(r.owed), "rate": float(sv.merchant_rate(r.merchant)),
                                             "turn": turned[r.merchant.pk].text if r.merchant.pk in turned else "",
                                             # …and the days, for the "give it back" shortcuts; what happens if it isn't back by then
                                             "days": turned[r.merchant.pk].safe if r.merchant.pk in turned else None,
                                             # the cut agreed with them, and the most they should hold (a word under the amount)
                                             "agreed": float(r.merchant.cut_now) if r.merchant.agreed()[1] else None, "most": float(rk.limit_of(r.merchant, most)),
                                             "told": pr.told_text(user, r.merchant) if "back_day" in form.fields else ""}
    if "from_card" in form.fields:
        card_rates = {str(c.pk): float(sv.card_rate(c)) for c in cards.filter(is_active=True)}
    if kind == EntryKind.PAY:
        pay_cards = cards.filter(is_active=True)
        if obj:
            pay_cards = (pay_cards | cards.filter(pk=obj.card_id)).distinct()
        for c in pay_cards:
            st = sv.card_state(c, _today(), exclude=skip)
            b = st.to_pay
            owed[str(c.pk)] = {"bill": float(b.left) if b else 0.0, "min": float(b.min_due) if b else 0.0,
                               "all": float(max(st.billable, ZERO)), "emi": float(st.emi_left),
                               # for "does this pay it in full?" under the amount
                               "due": date_format(b.due, "j M") if b else "", "rate": float(c.interest_rate or 0),
                               "late": float(c.late_fee or 0)}
    initial_amount = form["amount"].value() or ""
    cash = {}
    if kind == EntryKind.CASH:                 # the cash / transfer limit: what's left of it until the next bill
        for c in cards.filter(is_active=True, cash_limit__isnull=False):
            used, left = sv.cash_used(c, _today(), exclude=skip)
            if used is not None:
                cash[str(c.pk)] = {"limit": float(c.cash_limit), "left": float(left)}
    health = {}
    if kind in (EntryKind.SPEND, EntryKind.CASH, EntryKind.MERCHANT, EntryKind.PAY):   # "after this: 34% of the limit used"
        target = sv.use_default()
        for c in cards.filter(is_active=True, limit__gt=0):
            st = sv.card_state(c, _today(), exclude=skip, target=target)
            health[str(c.pk)] = {"limit": float(c.limit), "used": float(st.used), "target": st.target,
                                 "bill": date_format(st.next_bill, "j M"), "coming": float(st.coming_sum)}
    usd = {}
    if "currency" in form.fields:              # dual-currency cards: the rate, and the dollars owed and free on each
        for c in cards.filter(usd_rate__isnull=False):
            u = sv.usd_state(c, _today(), exclude=skip)
            room = sv.usd_room(c, _today(), skip)
            usd[str(c.pk)] = {"rate": float(c.usd_rate), "owed": float(max(u.owed, ZERO)), "limit": float(u.limit) if u.limit is not None else None,
                              "room": float(room) if room is not None else None,
                              # a card you convert on yourself: dollars only from what's converted — and the way to convert more
                              "convert": c.usd_convert, "move": reverse("card_usd_move", args=[c.pk]) if c.usd_convert else "",
                              "fee": float(c.usd_fee_rate or 0),           # the bank's % on dollar purchases (Card.usd_fee_rate)
                              # for "which card for this dollar purchase?": its name, in use, and days to pay back if bought today
                              "name": c.name, "active": c.is_active,
                              "days": (sv.due_for(c, sv.bill_for(c, _today())) - _today()).days}
        qs = sv.quota_state(request.user, _today(), exclude=skip) if kind == EntryKind.SPEND else None
        usd = {"usd": usd, "cur": str(form["currency"].value() or "bdt"), "usdAmount": str(form["usd"].value() or ""),
               "usdRate": str(form["usd_rate"].value() or ""),
               "addFee": bool(form["add_fee"].value()) if "add_fee" in form.fields else False,
               # the yearly dollar quota on the passport (all cards): what's left of it this year
               "quotaLeft": float(qs.left) if qs and qs.left is not None else None}
    if kind == EntryKind.SPEND and obj is None:      # a purchase today: days to pay on each card, a card giving more, waiting
        usd["buy"] = {str(u.state.card.pk): u.js() for u in sv.use_today(sv.states(user, _today()), _today())}
        usd["today"] = _today().isoformat()
        usd["offers"] = [o.js() for o in of.live(user, _today())]
    if kind in (EntryKind.SPEND, EntryKind.MERCHANT, EntryKind.REFUND):     # reward points each card gives for ৳100
        usd["points"] = {str(c.pk): {"per": float(c.points_per), "qr": c.points_on_qr} for c in cards.filter(points_per__isnull=False)}
    if "holder" in form.fields:                # family add-on cards on each card: "Who used it?"
        hs = {}
        for a in form.fields["holder"].queryset.select_related("card"):
            r = wt.AddonRow(a)
            r.month, r.count = wt.month_spent(a, _today(), exclude=skip)
            r.cats = wt.cap_rows(a, _today(), exclude=skip)
            hs.setdefault(str(a.card_id), []).append(r.js())
        usd["holders"] = hs
        usd["holder"] = str(form["holder"].value() or "")
    if "category" in form.fields:
        usd["category"] = str(form["category"].value() or "")
        usd["myCats"] = {str(c.cap.category_id): c.js() for c in wt.card_cap_rows(user, _today(), exclude=skip)}   # your caps
        if obj is None:       # a new purchase: "What for?" from its note, as your past purchases with that note had it
            usd["catHints"] = wt.category_hints(user)
    then, keeps = {}, []
    if "then" in form.fields:                  # through a merchant: the bill on each card they could pay
        bills, sts = {}, sv.states(user, _today())
        keeps = hd.keep_rows(sts)
        for c, st in ((st.card, st) for st in sts if st.card.is_active):
            b = st.to_pay
            bills[str(c.pk)] = {"bill": float(b.left) if b else 0.0, "next": float(st.next_new) if not b else 0.0}
        then = {"then": str(form["then"].value() or "later"), "thenCard": str(form["then_card"].value() or ""),
                "thenWallet": str(form["then_wallet"].value() or ""),
                "thenAmount": str(form["then_amount"].value() or ""), "bills": bills}
    if "back_day" in form.fields:              # the time they took it, and when they'll give it back (promise.py)
        from apps.accounts.models import ServerSettings

        def clock(name):
            v = form[name].value()
            return v.strftime("%H:%M") if hasattr(v, "strftime") else str(v or "")[:5]

        then |= {"takenAt": clock("taken_at"), "backTime": clock("back_time"), "backDay": str(form["back_day"].value() or ""),
                 "usualTime": f"{ServerSettings.current().promise_hour:02d}:00", "lang": get_language() or "en",
                 # each card's pay-by date for money paid today: "that's after the bill's last day"
                 "needBy": {str(c.pk): sv.due_for(c, sv.bill_for(c, _today())).isoformat() for c in cards.filter(is_active=True)}}
    if kind == EntryKind.CASH:
        keeps = hd.keep_rows(sv.states(user, _today()), obj.for_card_id if obj else None)
        then = {"keep": str(form["keep"].value() or "") if obj is None or obj.for_bills is not None or form.is_bound else ""}
    return render(request, "cards/entry_form.html", {
        "form": form, "kind": kind, "obj": obj, "card": card, "keeps": keeps,
        "pick": _card_picks(form, kind, skip), "from_sms": _sms_others(request, kind) if obj is None else None,
        "title": _("Edit") + " · " + title if obj else title, "subtitle": subtitle, "submit_label": button,
        "back": _next(request, reverse("card_entry_detail", args=[obj.pk]) if obj else reverse("card_detail", args=[card.pk]) if card else reverse("card_dashboard")),
        "next": back_to(request, request.POST.get("next") or request.GET.get("next"), ""),
        "steps": _pay_after(request, kind, obj),
        # the same as before, one tap to fill it in (again.py): on a form nothing was handed to yet
        "same": ag.same(user, kind, _today(), card if request.resolver_match.kwargs.get("pk") else None)
                if obj is None and request.method == "GET" and not set(request.GET) - {"copy", "next"} else [],
        "copied": request.GET.get("copy", ""),
        "guide": ({"rates": rates, "limits": lims, "links": fresh, "pairs": pairs, "linkLimit": first, "linkHours": chg._link_rules()[1] if first else 0, "isToday": _today().isoformat(), "remember": bool(request.POST.get("remember")),
                   "names": {str(c.pk): c.name for c in cards.filter(is_active=True, close_asked__isnull=True, lost_on__isnull=True)}, "bankOf": {str(c.pk): c.bank.name if c.bank_id else "" for c in cards.select_related("bank")},
                   "owed": owed, "merchants": merchants, "card_rates": card_rates, "cash": cash, "health": health,
                   "free": {str(k): (float(v) if v is not None else None) for k, v in getattr(form, "free", {}).items()},
                   "more": [x for x in str(form["more"].value() or "").split(",") if x.strip()] if "more" in form.fields else [],
                   "src": str(form["source"].value() or "wallet") if "source" in form.fields else "",
                   "fromCard": str(form["from_card"].value() or "") if "from_card" in form.fields else "",
                   "merchant": str(form["merchant"].value() or "") if "merchant" in form.fields else "",
                   "card": str(form["card"].value() or ""), "wallet": str(form["wallet"].value() or "") if "wallet" in form.fields else "",
                             "route": form["route"].value() or "" if "route" in form.fields else "", "amount": str(initial_amount),
                             "rate": str(form["fee_rate"].value() or "") if "fee_rate" in form.fields else "",
                             "fee": str(form["fee"].value() or "") if "fee" in form.fields else "", "typed": bool(obj), "editing": bool(obj), "feeSaid": bool(obj is None and request.GET.get("took") and form.initial.get("fee") is not None),
                             **then, **usd}),
        "has_wallets": Wallet.objects.filter(user=user, is_active=True).exists(),
        "has_mobile": Wallet.objects.filter(user=user, is_active=True, kind=WalletKind.MOBILE).exists(),
        "other_cards": cards.filter(is_active=True).count() > 1,
        "has_merchants": Merchant.objects.filter(user=user, is_active=True).exists(),
    })


def _pay_after(request, kind, obj=None):
    """A plan step through a wallet has two halves (plan.wallet_done): on the first form, the bill that comes next —
    {"n": 1, "card", "route", "amount"}; on the second, {"n": 2}. None for any other record."""
    if obj is not None:
        return None
    if kind == EntryKind.PAY and request.GET.get("step") == "2":
        return {"n": 2}
    raw, route, amount = request.GET.get("paycard", ""), request.GET.get("payroute", ""), _amount(request.GET.get("payamount"))
    if kind != EntryKind.CASH or not raw.isdigit() or route not in chg.WAY_OF or not amount:
        return None
    card = Card.objects.filter(pk=raw, user=request.user).first()
    return {"n": 1, "card": card, "route": route, "amount": amount} if card else None


def _card_picks(form, kind, skip=None):
    """The cards of the form's list, to pick by tapping: the colour, the number, and what matters here — what's free on it, or its bill."""
    out, today = [], _today()
    for c in form.fields["card"].queryset:
        st = sv.card_state(c, today, exclude=skip)
        b = st.to_pay
        free = form.free.get(c.pk)
        note, tone = "", ""
        if kind == EntryKind.PAY:
            note = _("%(a)s by %(d)s") % {"a": money(b.left), "d": date_format(b.due, "j M")} if b else _("%(a)s owed") % {"a": money(max(st.owed, ZERO))}
            tone = "critical" if b and b.overdue else "warn" if b and b.days <= sv.SOON_DAYS else ""
        elif kind in ADDS_TO_CARD and free is not None:
            note = _("%(a)s free") % {"a": money(max(free, ZERO))}
            tone = "off" if free <= 0 else ""
        elif kind not in ADDS_TO_CARD:
            note = _("%(a)s owed") % {"a": money(max(st.owed, ZERO))}
        out.append({"c": c, "note": note, "tone": tone})
    return out


def _sms_others(request, kind):
    """Opened from a bank SMS: the other things it could have been, with the same amount and day (None: not from an SMS)."""
    if request.GET.get("sms") != "1":
        return None
    card = request.resolver_match.kwargs.get("pk")
    if not card:
        return None
    q = {k: request.GET[k] for k in ("sms", "amount", "date", "note", "holder", "currency", "usd") if request.GET.get(k)}
    out = []
    for k in fs.KINDS:
        if k != kind:
            keep = {a: b for a, b in q.items() if not (k in (EntryKind.CASH, EntryKind.MERCHANT) and a in ("currency", "usd"))}
            out.append((fs.kind_label(k), reverse("card_entry_add", args=[card, k]) + "?" + urlencode(keep)))
    return out


def _kept_word(back):
    """" It's kept for the City Amex bill." — or nothing."""
    if not back.for_bills:
        return ""
    return " " + (_("It's kept for the %(c)s bill.") % {"c": back.for_card.name} if back.for_card else _("It's kept for your next card bill."))


def _after_then(request, e, then):
    """Through a merchant, with what they did with it, in one message."""
    base = _("%(amount)s paid to %(merchant)s from %(card)s.") % {"amount": money(e.amount), "merchant": e.merchant, "card": e.card}
    if isinstance(then, CardEntry):
        base += " " + _("They paid %(paid)s of the %(card)s bill.") % {"paid": money(then.amount), "card": then.card}
    else:
        base += " " + (_("They gave you %(paid)s, into %(wallet)s.") % {"paid": money(then.amount), "wallet": then.wallet} if then.wallet else
                       _("They gave you %(paid)s, used already.") % {"paid": money(then.amount)}) + _kept_word(then)
    left = sv.merchant_owed(e.merchant, _today())
    if left > 0:
        base += " " + _("%(merchant)s still owes you %(left)s.") % {"merchant": e.merchant, "left": money(left)}
    elif left == 0:
        base += " " + _("%(merchant)s owes you nothing now.") % {"merchant": e.merchant}
    messages.success(request, base)
    if isinstance(then, CardEntry):
        st = sv.card_state(then.card, _today())
        if st.bill and st.bill.closing > 0 and st.bill.status in (sv.PAID, sv.LATE) and then.date > st.bill.date:
            messages.info(request, _("The bill of %(date)s is paid in full.") % {"date": st.bill.date.strftime("%d %b")})


def _after_save(request, e, created):
    c = e.card
    if e.kind == EntryKind.CASH:
        msg = _("%(amount)s to %(wallet)s from %(card)s.") % {"amount": money(e.amount), "wallet": e.wallet, "card": c}
        if e.fee:
            msg += " " + _("The card owes %(total)s with the fee.") % {"total": money(e.amount + e.fee)}
        msg += _kept_word(e)
        hd.count_again(request.user, e)
        messages.success(request, msg)
        st = sv.card_state(c, _today())
        if st.available is not None and st.available < 0:
            messages.warning(request, _("That's %(over)s over the card's limit. Check the amount, or the limit on the card.") % {"over": money(-st.available)})
        elif c.cash_limit and sv.cash_used(c, _today(), st=st)[1] < 0:
            messages.warning(request, _("More than the card's cash / transfer limit since the last bill — the bank may refuse the next one."))
    elif e.kind == EntryKind.MERCHANT:
        owed = sv.merchant_owed(e.merchant, _today()) if e.merchant_id else e.amount - e.fee
        messages.success(request, _("%(amount)s paid to %(merchant)s from %(card)s. They owe you %(owed)s — record it when they give it back or pay a bill.") % {
            "amount": money(e.amount), "merchant": e.merchant or _("the merchant"), "card": c, "owed": money(owed)})
    elif e.kind == EntryKind.PAY:
        msg = _("%(amount)s paid to %(card)s.") % {"amount": money(e.amount), "card": c}
        if e.from_other_card and e.from_card_id:
            msg += " " + _("%(total)s is now on %(other)s.") % {"total": money(e.amount + e.fee), "other": e.from_card}
        elif e.route == PayRoute.MERCHANT and e.merchant_id:
            left = sv.merchant_owed(e.merchant, _today())
            msg += " " + (_("%(merchant)s now owes you %(left)s.") % {"merchant": e.merchant, "left": money(left)} if left > 0 else
                          _("%(merchant)s owes you nothing now.") % {"merchant": e.merchant} if left == 0 else
                          _("%(merchant)s paid %(extra)s more than they owed — you owe them that now.") % {"merchant": e.merchant, "extra": money(-left)})
        elif e.fee:
            msg += " " + _("Fee %(fee)s, from %(wallet)s.") % {"fee": money(e.fee), "wallet": e.wallet or _("the wallet")}
        st = sv.card_state(c, _today())
        if st.bill and st.bill.closing > 0 and st.bill.status in (sv.PAID, sv.LATE) and e.date > st.bill.date:
            msg += " " + _("The bill of %(date)s is paid in full.") % {"date": st.bill.date.strftime("%d %b")}
        elif st.to_pay:
            msg += " " + _("%(left)s of the bill is still to pay.") % {"left": money(st.to_pay.left)}
        messages.success(request, msg)
        fix = None if e.in_usd else uf.fix_for(st, _today())
        if fix:                                  # a dollar bill paid in taka: the bank has to be told
            messages.warning(request, _uf_said(fix))
        elif st.owed < 0:
            messages.info(request, _("You've paid %(extra)s more than you owe — the bank keeps it as credit for your next bill.") % {"extra": money(-st.owed)})
            if rules.credit_over(st) >= 1:       # more of your own money than a card may hold
                messages.warning(request, _("A card may hold %(m)s of your own money at most. The bank can charge a fee for more, so ask it to send the rest back.") % {
                    "m": money(rules.credit_most(c))})
        warn_if_short(request, e.wallet_id)
    else:
        messages.success(request, _("Saved: %(what)s, %(amount)s on %(card)s.") % {"what": e.title, "amount": money(e.amount), "card": c})
        if e.kind == EntryKind.CHARGE:           # the bank takes it whether there's room or not
            _over_warning(request, c)


def _over_warning(request, c):
    """The bank itself put the card over its limit: how much to pay now."""
    over = guard.over_now(c)
    if over:
        messages.warning(request, _("%(card)s is now %(over)s over its limit. Pay at least that much before you use it again.") % {
            "card": c, "over": money(over)}, extra_tags="go:" + reverse("card_entry_add", args=[c.pk, "pay"]) + f"?amount={over:f}")


def _refused(request, err):
    """guard.OverLimit: nothing was changed, and where to look."""
    messages.error(request, str(err), extra_tags="go:" + reverse("card_detail", args=[err.card.pk]) + "?tab=records")


def _uf_said(fix):
    who = _("%(bank)s's customer care") % {"bank": fix.bank} if fix.bank else _("your bank's customer care")
    return _("%(u)s of %(c)s's bill is in dollars. Call %(who)s and ask them to move %(t)s of your payment to the dollar part — "
             "until then the bank counts the dollars as unpaid. You'll get reminders until you tick it off on the card's page.") % {
        "u": dollars(fix.usd), "c": fix.card, "who": who, "t": money(fix.taka)}


def _dec(raw):
    try:
        x = Decimal((raw or "").strip().replace(",", ""))
    except ArithmeticError:
        return None
    return x if x.is_finite() and Decimal("0.01") <= x < Decimal("1e9") else None


@login_required
@require_POST
def usd_fix_view(request, pk):
    """"Customer care moved it": that much of the taka payment becomes a dollar payment (usdfix.apply)."""
    c = _card(request, pk)
    back = _next(request, reverse("card_detail", args=[c.pk]))
    today = _today()
    fix = uf.fix_for(sv.card_state(c, today), today)
    if fix is None:
        messages.info(request, _("Nothing to move on %(c)s — its dollar part is paid.") % {"c": c})
        return redirect(back)
    usd, taka = _dec(request.POST.get("usd")), _dec(request.POST.get("taka"))
    if usd and usd > fix.usd:
        usd = fix.usd
    entry, moved = uf.apply(fix, usd=usd, taka=taka if usd else None)
    messages.success(request, _("Done: %(u)s of your %(d)s payment now pays %(c)s's dollar part. What you paid and owe in taka stay the same.") % {
        "u": dollars(moved), "d": date_format(entry.date, "j M"), "c": c})
    rest = uf.fix_for(sv.card_state(c, today), today)
    if rest:
        messages.info(request, _("%(u)s more is still to move — tick it off again when the bank has moved it too.") % {"u": dollars(rest.usd)})
    return redirect(back)


@login_required
@require_POST
def usd_fix_sms_view(request, pk):
    """The bank's SMS about the move, pasted on the card's page: the dollars and the taka in it. Read only, never kept."""
    c = _card(request, pk)
    today = _today()
    fix = uf.fix_for(sv.card_state(c, today), today)
    text = request.POST.get("sms", "")[:2000]
    mv = sm.read_move(text, fix.rate, today) if fix else None
    if mv is None:
        return JsonResponse({"ok": False, "text": _("No dollars or taka found in it. Paste the whole message, or type the two amounts.")})
    notes = []
    if mv.worked == "taka":
        notes.append(_("The message gives only the dollars; the taka is worked out from the rate."))
    elif mv.worked == "usd":
        notes.append(_("The message gives only the taka; the dollars are worked out at the card's rate."))
    if mv.usd > fix.usd:
        notes.append(_("That's more than the %(u)s still unpaid, so %(u)s is ticked off.") % {"u": dollars(fix.usd)})
        mv.taka, mv.usd = sv.q(mv.taka * fix.usd / mv.usd), fix.usd
    other = bool(c.last4 and mv.last4 and c.last4 not in mv.last4)
    if other:
        notes.insert(0, _("Careful: the message is about a card ending in %(n)s, not this one.") % {"n": mv.last4[0]})
    return JsonResponse({"ok": True, "usd": str(mv.usd), "taka": str(mv.taka), "warn": other,
                         "text": " ".join([_("Read: %(t)s for %(u)s.") % {"t": money(mv.taka), "u": dollars(mv.usd)}] + notes)})


@login_required
@require_POST
def usd_unfix_view(request, pk):
    """A dollar payment back in taka: it was really paid in taka, or ticked off by mistake (usdfix.unapply)."""
    e = get_object_or_404(CardEntry, pk=pk, card__user=request.user, kind=EntryKind.PAY, usd__isnull=False)
    amount = e.amount
    try:
        with guard.within([e.card_id], e.date):
            back = uf.unapply(e)
    except guard.OverLimit as err:
        _refused(request, err)
        return redirect(reverse("card_entry_detail", args=[pk]))
    messages.success(request, _("Back in taka: %(a)s. The dollar part shows it as unpaid again.") % {"a": money(amount)})
    return redirect(_next(request, reverse("card_entry_detail", args=[back.pk])))


def _waiver_note(request, e):
    """A new purchase on a card with a target for skipping its annual fee: how far there is still to go — or that
    this one reached it."""
    if e.kind not in sv.WAIVER_KINDS or e.amount <= 0:
        return
    own = e.holder is not None and e.holder.own_target            # the bank counts that add-on card by itself
    w = sv.waiver(sv.addon_fee_card(e.holder, e.card) if own else e.card, _today()) if not own or e.holder.fee_month else None
    if not w or not (w.start <= e.date <= min(w.end, w.today)):
        return
    if e.card.waive_min and e.amount < e.card.waive_min:
        if not w.done:
            messages.info(request, _("This one doesn't count towards skipping the annual fee: the bank counts purchases of %(m)s or more.")
                          % {"m": money(e.card.waive_min)})
        return
    if not w.done:
        messages.info(request, w.text)
    elif not dataclasses.replace(w, count=w.count - 1, spent=w.spent - e.amount).done:
        messages.success(request, _("That reaches the bank's target on %(card)s — it should skip the %(fee)s annual fee.") % {
            "card": w.card, "fee": w.fee_text})


@login_required
def entry_add_view(request, kind, pk=None):
    if kind not in sv_kinds():
        return redirect("card_dashboard")
    card = _card(request, pk) if pk else None
    cards = Card.objects.filter(user=request.user, is_active=True)
    if not cards.exists():
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    if card is None and cards.count() == 1:
        card = cards.first()
    initial = {"date": _today()}
    if card is None and request.method == "GET":          # not said which: the one most likely, and free to change
        initial["card"] = _likely_card(request.user, kind, cards)
    try:                                         # a day passed in (the statement check: a missing charge, on the bill's last day)
        d = date.fromisoformat(request.GET.get("date", ""))
        if d <= _today():
            initial["date"] = d
    except ValueError:
        pass
    if request.method == "GET" and request.GET.get("card", "").isdigit() and cards.filter(pk=request.GET["card"]).exists():
        initial["card"] = int(request.GET["card"])
    if card:
        initial["card"] = card.pk
    if request.GET.get("wallet", "").isdigit():
        initial["wallet"] = request.GET["wallet"]
    if request.GET.get("amount"):
        initial["amount"] = request.GET["amount"]
    if request.GET.get("route"):
        initial["route"] = request.GET["route"]
    if request.GET.get("note"):                       # the shop's name, from a bank SMS
        initial["note"] = request.GET["note"][:200]
    if kind == EntryKind.CHARGE and request.GET.get("charge_type") in ChargeType.values:
        initial["charge_type"] = request.GET["charge_type"]
    if _amount(request.GET.get("fee_rate")) is not None and request.GET.get("fee_rate", "").strip():
        initial["fee_rate"] = _amount(request.GET["fee_rate"])          # the cut typed on the check page
    for key in ("from_card", "merchant"):
        if request.GET.get(key, "").isdigit():
            initial[key] = request.GET[key]
    if request.GET.get("source") in ("wallet", "card", "merchant"):
        initial["source"] = request.GET["source"]
    if request.GET.get("currency") == "usd":         # "Pay the dollar part", "Bought in dollars"
        initial["currency"] = "usd"
        if _amount(request.GET.get("usd")):
            initial["usd"] = _amount(request.GET["usd"])
    if kind in (EntryKind.CASH, EntryKind.PAY) and re.fullmatch(r"\d{1,9}(\.\d{1,2})?", request.GET.get("took", "")):
        initial["fee"] = request.GET["took"]                     # the charge itself, as an SMS said it (fee_sms.py)
    if kind == EntryKind.CASH and ((keep := request.GET.get("keep", "")).isdecimal() or keep in ("any", "no")):
        initial["keep"] = keep
    if kind == EntryKind.MERCHANT:                 # what the merchant did with it (from the pay plan's "Record it")
        if request.method == "GET" and initial["date"] == _today():
            initial["taken_at"] = timezone.localtime().time().replace(second=0, microsecond=0)       # most likely just now
        if request.GET.get("then") in ("later", "bill", "back"):
            initial["then"] = request.GET["then"]
        for key in ("then_card", "then_wallet"):
            if request.GET.get(key, "").isdigit() or key == "then_wallet" and request.GET.get(key) == "used":
                initial[key] = request.GET[key]
        if request.GET.get("then_amount"):
            initial["then_amount"] = request.GET["then_amount"]
        if (keep := request.GET.get("keep", "")).isdecimal() or keep == "any":
            initial["then_keep"] = keep
    back_for = None
    if kind == EntryKind.REFUND and request.GET.get("fee", "").isdigit():      # "Got it back" on a charge that looked wrong
        back_for = CardEntry.objects.filter(Q(kind=EntryKind.CHARGE) | Q(disputed_on__isnull=False), pk=request.GET["fee"],
                                            card__user=request.user).select_related("card").first()
        if back_for:
            flag = wt.flag_for(back_for, _today())
            card = back_for.card
            initial.update({"card": card.pk, "amount": flag.back if flag else back_for.amount,
                            "note": (_("Back: %(what)s of %(d)s") % {"what": back_for.title, "d": date_format(back_for.date, "j M")})[:200]})
    if request.GET.get("holder", "").isdigit():
        h = AddonCard.objects.filter(pk=request.GET["holder"], card__user=request.user).first()
        if h:
            initial["holder"] = h.pk
            card = card or h.card
            initial["card"] = h.card_id
    copy = CardEntry.objects.filter(pk=request.GET.get("copy"), card__user=request.user, kind=kind).first() \
        if request.GET.get("copy", "").isdigit() else None
    if copy:                                     # "Record again": the same card, wallet, way and amount, dated today
        card = copy.card if copy.card.is_active else card
        initial.update({"card": card.pk if card else None, "wallet": copy.wallet_id, "route": copy.route, "amount": copy.amount,
                        "fee_rate": copy.fee_rate, "charge_type": copy.charge_type, "note": copy.note, "holder": copy.holder_id,
                        "category": copy.category_id,
                        "from_card": copy.from_card_id, "merchant": copy.merchant_id,
                        "currency": "usd" if copy.in_usd else "bdt", "usd": copy.usd, "usd_rate": None,
                        "source": {PayRoute.CARD: "card", PayRoute.MERCHANT: "merchant"}.get(copy.route, "wallet")})
        if kind == EntryKind.SPEND:
            from .forms import other_parts
            initial["splits"] = json.dumps(other_parts(copy))         # split the same way
        if copy.fee_rate is None:                                     # no % on it: the cut agreed, or the usual charge
            del initial["fee_rate"]
        if copy.for_bills is not None:
            initial["keep"] = str(copy.for_card_id or "any") if copy.for_bills else "no"
    refund_of = CardEntry.objects.filter(pk=request.GET.get("refund_of"), card__user=request.user, kind=EntryKind.SPEND).first() \
        if kind == EntryKind.REFUND and request.GET.get("refund_of", "").isdigit() else None
    if refund_of:                                # "Money back for this": the same card, person and categories, split the same way
        from .forms import other_parts
        card = refund_of.card
        initial.update({"card": card.pk, "holder": refund_of.holder_id, "category": refund_of.category_id,
                        "amount": refund_of.amount, "splits": json.dumps(other_parts(refund_of)),
                        "note": (_("Back: %(what)s") % {"what": refund_of.note or refund_of.title})[:200]})
        if refund_of.in_usd:
            initial.update({"currency": "usd", "usd": refund_of.usd})
    wait = RefundWait.objects.filter(pk=request.GET.get("refund_wait"), card__user=request.user, got__isnull=True).select_related("card", "of").first() \
        if kind == EntryKind.REFUND and request.GET.get("refund_wait", "").isdigit() else None
    if wait:                                     # "It came": a refund that was waited for (refunds.py), as the purchase it's for was
        refund_of, card = wait.of if wait.of and wait.of.card_id == wait.card_id else None, wait.card
        initial.update({"card": card.pk, "amount": wait.amount, "note": (_("Back: %(what)s") % {"what": wait.who})[:200]})
        if refund_of:
            from .forms import other_parts
            initial.update({"holder": refund_of.holder_id, "category": refund_of.category_id})
            if refund_of.amount == wait.amount:
                initial["splits"] = json.dumps(other_parts(refund_of))
                if refund_of.in_usd:
                    initial.update({"currency": "usd", "usd": refund_of.usd})
    rep = None
    if kind == EntryKind.SPEND and request.GET.get("repeat", "").isdigit():
        rep = CardRepeat.objects.filter(pk=request.GET["repeat"], card__user=request.user).select_related("card").first()
    if rep:                                      # a repeating purchase that couldn't be entered on its day: record it by hand
        from .repeats import entry_data
        card = rep.card                          # dated today: on its day there was no room on the card
        data = entry_data(rep, _today())
        initial.update({k: v for k, v in data.items() if k not in ("splits", "add_fee") and v != ""})
        initial["date"] = _today()
        if rep.missed_on:
            from .repeats import due_note
            initial["note"] = due_note(rep, rep.missed_on)
    if kind == EntryKind.MERCHANT and request.method == "GET" and not initial.get("merchant"):
        initial["merchant"] = _likely_merchant(request.user)
    if kind == EntryKind.MERCHANT and initial.get("merchant"):
        m = Merchant.objects.filter(pk=initial["merchant"], user=request.user).first()
        if m:
            initial.setdefault("fee_rate", sv.merchant_rate(m))
    form = EntryForm(request.POST or None, user=request.user, kind=kind, initial=initial,
                     instance=CardEntry(repeat=rep) if rep else None)
    saved = False
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:                                     # the bank's own charges go on whatever room there is
            with guard.within([] if kind == EntryKind.CHARGE else [d.get("card"), d.get("from_card")], d["date"]):
                e = form.save()
                others = form.save_others(e)     # paid them more than once that day: each its own record
                then = form.save_then(e) if "then" in form.fields else None
                if e.merchant_id:                # paisa they kept: their cut, not money owed
                    sv.keep_paisa(e.merchant, _today())
            saved = True
        except guard.OverLimit as err:           # another save took the room since the form was checked
            form = EntryForm(request.POST, user=request.user, kind=kind, initial=initial, instance=CardEntry(repeat=rep) if rep else None)
            if form.is_valid():
                form.add_error(form.money_field, str(err))
    if saved:
        if rep:                                  # the missed one is dealt with: it goes on from here
            from .repeats import share_entry
            share_entry(e)
            done = max(d for d in (rep.missed_on, rep.last_made, e.date if not rep.missed_on else None) if d)
            CardRepeat.objects.filter(pk=rep.pk).update(missed_on=None, last_made=done)
            messages.success(request, _("%(name)s is recorded — it's entered for you again from its next day.") % {"name": rep.label})
        whole = e
        if others:                               # said together: the amounts and the cuts added up
            whole = clone(e)
            whole.amount, whole.fee = e.amount + sum(x.amount for x in others), e.fee + sum(x.fee for x in others)
        if then is None:
            _after_save(request, whole, True)
        else:
            _after_then(request, whole, then)
        if others:
            messages.info(request, ngettext("%(n)s payment is recorded.", "%(n)s payments are recorded, each on its own as the bank lists them.", len(others) + 1) % {
                "n": len(others) + 1})
        if form.fee_entry:                       # the bank's fee on a dollar purchase, recorded with it
            f = form.fee_entry
            messages.info(request, _("The bank's %(rate)s%% fee, %(fee)s, is recorded with it as a bank charge.") % {
                "rate": f"{e.card.usd_fee_rate.normalize():f}", "fee": dollars(f.usd)})
        _remember_charge(request, e)
        if request.POST.get("just_linked") and e.kind == EntryKind.CASH and e.wallet and e.wallet.kind == WalletKind.MOBILE \
                and not MfsLink.objects.filter(card=e.card, wallet=e.wallet).exists():
            _link(request, e.card, e.wallet, timezone.now())
        _quota_note(request, e)
        _waiver_note(request, e)
        _watch_notes(request, e, back_for)
        if (told := back_for or refund_of) is not None and care.got_back(told, e.date):
            messages.success(request, _("Your complaint about it is settled — well done for asking."))
        if wait:
            less = rf.settle(wait, e)
            if less > 0:
                messages.warning(request, _("That's %(a)s less than %(who)s said. Ask them about the rest.") % {"a": money(less), "who": wait.who})
        if "another" in request.POST:            # "Save and add another": the same form again, for the same card
            return redirect(reverse("card_entry_add", args=[e.card_id, kind]))
        if (after := _pay_after(request, kind)) and after["n"] == 1 and e.wallet:   # the plan's step through a wallet: now the bill from there
            messages.info(request, _("Now the second half: pay the %(c)s bill from %(w)s.") % {"c": after["card"].name, "w": e.wallet.name})
            return redirect(reverse("card_entry_add", args=[after["card"].pk, "pay"]) + "?" + urlencode(
                {"wallet": e.wallet_id, "route": after["route"], "amount": f"{after['amount']:f}", "step": 2, "next": _next(request, reverse("card_plan"))}))
        if isinstance(then, CardEntry):          # they paid a bill: that card's bill is what to look at next
            return redirect(_next(request, reverse("card_detail", args=[then.card_id])))
        if kind == EntryKind.MERCHANT and e.merchant_id:   # next comes the money back: the merchant's page has the button
            return redirect(_next(request, reverse("card_merchant_detail", args=[e.merchant_id])))
        return redirect(_next(request, reverse("card_detail", args=[e.card_id])))
    return _entry_page(request, form, kind, card)


def _remember_charge(request, e):
    """"Remember this charge" was ticked: the % it was charged is there next time."""
    if request.POST.get("remember") and e.kind in (EntryKind.CASH, EntryKind.PAY):
        rule = chg.remember(e)
        if rule:
            messages.info(request, _("Remembered: %(name)s · %(charge)s.") % {"name": rule, "charge": chg.Charge(rule.rate, "rule", rule).text()})


def _likely_card(user, kind, cards):
    """The card a new record is most likely on: the bill to pay first; for spending, the one with room and the longest to pay back."""
    states = [s for s in sv.states(user, _today()) if s.card.is_active]
    if kind == EntryKind.PAY:
        due = min((s for s in states if s.to_pay), key=lambda s: s.to_pay.due, default=None)
        return due.card.pk if due else None
    if kind in ADDS_TO_CARD and kind != EntryKind.CHARGE:
        best = next((u for u in sv.use_today(states, _today()) if not u.late and (u.free is None or u.free > 0) and not u.state.card.lost_on), None)
        return best.state.card.pk if best else None
    return None


def _likely_merchant(user):
    """The only merchant in use, or the one paid today already: filled in, and free to change. None: they're asked."""
    ms = list(Merchant.objects.filter(user=user, is_active=True).values_list("pk", flat=True)[:2])
    if len(ms) == 1:
        return ms[0]
    return CardEntry.objects.filter(card__user=user, kind=EntryKind.MERCHANT, merchant__is_active=True, date=_today()).order_by("-pk").values_list("merchant_id", flat=True).first()


def _entry_promise(e, today):
    """The Promise of one payment (promise.py), while they still hold its money. None: back already, or no time given."""
    if e.kind != EntryKind.MERCHANT or not e.back_at or e.merchant is None:
        return None
    rows = sv.merchant_rows(e.card.user, today, only=e.merchant)
    return next((p for p in pr.promises(rows) if any(x.pk == e.pk for x in p.entries)), None)


def _promise_note(request, e):
    """After a payment through a merchant with a give-back time: what happens then — and a word when it's too late for the bill."""
    if e.kind != EntryKind.MERCHANT or not e.back_at or e.back_at <= timezone.now() or e.merchant is None:
        return
    p = _entry_promise(e, _today())
    if p is None:
        return
    messages.info(request, (_("%(m)s gives the money back on %(t)s.") % {"m": e.merchant.name, "t": pr.when_text(e.back_at)} + " " + pr.told_text(request.user, e.merchant)).strip())
    _too_late_word(request, p)


def _too_late_word(request, p):
    if p.too_late:
        messages.warning(request, _("That's too late for the %(c)s bill, due %(d)s. The pay plan pays that bill another way: ask %(m)s for an earlier time if you can.") % {
            "c": p.card.name, "d": date_format(p.needed_by, "j M"), "m": p.merchant.name})


def _shop_note(request, e):
    """After a purchase: this month's card shopping has just gone over with it, or is nearly used up (shop_limit.py)."""
    from apps.accounts.models import UserProfile

    today = _today()
    if e.kind != EntryKind.SPEND or (e.date.year, e.date.month) != (today.year, today.month):
        return
    data = UserProfile.objects.filter(user=request.user).values_list("card_plan", flat=True).first()
    s = None if sh.setting(data)[1] else sh.month(request.user, sv.states(request.user, today), today, data)
    if s is None or not s.state or any(x.pk == e.pk for x in s.big) or dataclasses.replace(s, spent=s.spent - e.amount).state == s.state:
        return                                       # nothing to say, or said with an earlier purchase
    title, text = sh.words(s)
    (messages.warning if s.state == "over" else messages.info)(request, f"{title}. {text}")


def _watch_notes(request, e, back_for=None):
    """After saving: a bank charge that looks wrong, money back for one, or a family member's monthly cap."""
    if back_for is not None and back_for.kind == EntryKind.CHARGE and not back_for.fee_checked:
        flag = wt.flag_for(back_for, _today())
        ids = [back_for.pk] + ([flag.vat.pk] if flag and flag.vat else [])
        CardEntry.objects.filter(pk__in=ids).update(fee_checked=True)
        messages.info(request, _("Good — the %(what)s of %(d)s is marked as given back.") % {
            "what": back_for.title, "d": date_format(back_for.date, "j M")})
    flag = wt.flag_for(e, _today())
    if flag:
        messages.warning(request, f"{flag.title}. {flag.text}")
    this_month = e.date.year == _today().year and e.date.month == _today().month
    if e.holder_id and e.holder.month_cap and e.kind in wt.ADDON_KINDS and this_month:
        row = wt.AddonRow(e.holder)
        row.month, row.count = wt.month_spent(e.holder, _today())
        text = f"{e.holder.name}: " + wt.cap_text(row)
        (messages.warning if row.own_tone == "critical" else messages.info)(request, text)
    cats = wt.entry_categories(e)                # a split purchase: each of its categories
    if e.holder_id and cats and e.kind in wt.ADDON_KINDS and this_month:
        for cap in wt.cap_rows(e.holder, _today()):
            if cap.cap.category_id in cats:      # their cap on this kind of spending
                (messages.warning if cap.tone == "critical" else messages.info)(request, f"{e.holder.name} · " + wt.cat_cap_text(cap))
    if cats and e.kind in wt.ADDON_KINDS and this_month:
        for mine in wt.card_cap_rows(e.card.user, _today()):
            if mine.cap.category_id in cats:     # your own cap on this kind of spending, over all your cards
                (messages.warning if mine.tone == "critical" else messages.info)(request, _("Your cap · %(text)s") % {"text": wt.cat_cap_text(mine)})
    _shop_note(request, e)
    _promise_note(request, e)
    _merchant_note(request, e)


def _merchant_note(request, e):
    """After a payment through a merchant: they took more than agreed (lower_cut.over), or hold more than you want them to (risk.py)."""
    if e.kind != EntryKind.MERCHANT or e.merchant is None:
        return
    x = lc.over(e.merchant)
    if x is not None and x.last.pk == e.pk:
        messages.warning(request, _("%(m)s took %(r)s%%, but you agreed on %(to)s%%: %(x)s too much. Open their page to ask for it back.") % {
            "m": e.merchant.name, "r": lc.pct(x.taken), "to": lc.pct(x.rate), "x": money(x.rows[0][2])})
    held = rk.level(sv.merchant_rows(request.user, _today(), only=e.merchant)[0])
    if held is not None and held.tone != "good":
        (messages.warning if held.over >= 1 else messages.info)(request, held.words)


def _quota_note(request, e):
    """Bought in dollars: how the yearly dollar quota stands now — a word when it's nearly or quite used up."""
    if not (e.in_usd and e.kind in (EntryKind.SPEND, EntryKind.CHARGE)):
        return
    q = sv.quota_state(request.user, _today())
    if q.left is None or (q.used_pct or 0) < 80:
        return
    if q.left <= 0:
        messages.warning(request, _("Your yearly dollar quota of %(limit)s is used up (%(spent)s this year). The bank may decline more "
                                    "dollar spending until January.") % {"limit": dollars(q.limit), "spent": dollars(q.spent)})
    else:
        messages.info(request, _("%(left)s of your yearly dollar quota is left for %(year)s.") % {"left": dollars(q.left), "year": q.year})


def sv_kinds():
    return {EntryKind.CASH, EntryKind.MERCHANT, EntryKind.SPEND, EntryKind.CHARGE, EntryKind.PAY, EntryKind.REFUND}


@login_required
def entry_edit_view(request, pk):
    e = get_object_or_404(CardEntry, pk=pk, card__user=request.user)
    if e.linked:                                     # written down as bazar / an expense: changed there, and this follows
        messages.info(request, _("This purchase is in your %(where)s. Change it there — the card's record follows.") % {"where": _where(e)})
        return redirect(e.source_url + "?" + urlencode({"next": reverse("card_entry_detail", args=[e.pk])}))
    if e.kind == EntryKind.ADJUST:
        messages.info(request, _("A correction can't be edited — delete it and correct the balance again."))
        return redirect("card_detail", pk=e.card_id)
    was, was_cards = e.date, [e.card_id, e.from_card_id]       # (the form changes e in place while checking it)
    form = EntryForm(request.POST or None, user=request.user, kind=e.kind, instance=e)
    saved = False
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:                                         # a payment made smaller, later or moved: the card it paid must still fit its limit
            with guard.within([] if e.kind == EntryKind.CHARGE else [*was_cards, d.get("card"), d.get("from_card")], min(was, d["date"])):
                e = form.save()
                if e.merchant_id:                    # paisa they kept: their cut, not money owed
                    sv.keep_paisa(e.merchant, _today())
                if e.repeat_id and e.shares.exists():        # a family plan's purchase: each one's part of the new amount
                    from .repeats import share_entry
                    share_entry(e)
            saved = True
        except guard.OverLimit as err:
            form.add_error(form.money_field, str(err))
    if saved:
        _after_save(request, e, False)
        _remember_charge(request, e)
        _watch_notes(request, e)
        if e.repeat_id and e.kind == EntryKind.SPEND:      # a repeat's purchase at a new price: say so (its page offers the change)
            from .repeats import new_price, price_text
            latest = e.repeat.entries.filter(kind=EntryKind.SPEND).order_by("-date", "-id").first()
            if latest and latest.pk == e.pk and new_price(e.repeat, last=e):
                messages.info(request, price_text(e.repeat, e) + " " + _("If the price went up, change it on this purchase's page or under Repeating purchases."))
        return redirect(_next(request, reverse("card_entry_detail", args=[e.pk])))
    return _entry_page(request, form, e.kind, e.card, obj=e)


@login_required
@require_POST
def entry_delete_view(request, pk):
    e = get_object_or_404(CardEntry, pk=pk, card__user=request.user)
    card_id = e.card_id
    if e.linked:                                     # one purchase: the bazar / expense goes, and this with it (Undo brings both)
        record = e.bazar or e.expense
        what = _("bazar purchase") if e.bazar_id else _("expense")
        delete_with_undo(request, record, _("Deleted the %(what)s of %(amount)s, and its record on %(card)s.") % {
            "what": what, "amount": money(e.amount), "card": e.card},
            label=f"{e.card} · {e.source_label} · {money(e.amount)}", back_url=reverse("card_detail", args=[card_id]))
        back = _next(request, reverse("card_detail", args=[card_id]) + "?tab=records")
        return redirect(reverse("card_detail", args=[card_id]) + "?tab=records" if f"/entry/{pk}/" in back else back)
    if err := guard.without(e):                      # what was bought later only fits because of this payment
        _refused(request, err)
        return redirect(_next(request, reverse("card_entry_detail", args=[e.pk])))
    text = _("Deleted: %(what)s of %(amount)s.") % {"what": e.title, "amount": money(e.amount)}
    pm = PointsMove.objects.filter(credit=e).first()
    if pm:                                       # a bill credit paid with points: the points come back with it
        text += " " + _("The %(n)s reward points it used are back.") % {"n": f"{pm.points:,}"}
    delete_with_undo(request, e, text,
                     label=f"{e.card} · {e.title} · {money(e.amount)}", back_url=reverse("card_detail", args=[card_id]))
    back = _next(request, reverse("card_detail", args=[card_id]) + "?tab=records")
    if f"/entry/{pk}/" in back:                  # not back to the page of the record that's gone
        back = reverse("card_detail", args=[card_id]) + "?tab=records"
    return redirect(back)


def pbc_twins(e):
    from .paid_by_card import twins

    return twins(e)


def _where(e):
    return _("bazar log") if e.bazar_id else _("expenses")


@login_required
@require_POST
def entry_link_view(request, pk):
    """“Yes, the same purchase”: this card record and a bazar purchase / expense written down for it are one — linked,
    counted once (paid_by_card.link)."""
    from apps.expense.models import Expense
    from apps.household.models import Purchase

    from . import paid_by_card as pbc

    e = get_object_or_404(CardEntry, pk=pk, card__user=request.user, kind=EntryKind.SPEND)
    kind, _sep, rid = (request.POST.get("record") or "").partition(":")
    model = {"bazar": Purchase, "expense": Expense}.get(kind)
    record = get_object_or_404(model, pk=rid, user=request.user) if model and rid.isdigit() else None
    if record is None or e.linked or not any(r.pk == record.pk and k == kind for k, r in pbc.twins(e)):
        messages.error(request, _("Those two can't be linked any more — one of them changed. Look again."))
        return redirect("card_entry_detail", pk=e.pk)
    had_wallet = record.wallet
    pbc.link(e, record)
    text = _("Linked: it's one purchase now, counted once — as %(what)s, and on %(card)s.") % {
        "what": _("bazar") if kind == "bazar" else _("an expense"), "card": e.card}
    if had_wallet:
        text += " " + _("It no longer comes out of %(wallet)s: the card paid it.") % {"wallet": had_wallet}
    messages.success(request, text)
    return redirect("card_entry_detail", pk=e.pk)


def _emi_url(e, st, on_bill, today):
    """The EMI form filled in from this purchase: while it's still to be paid, and not on an EMI already."""
    if e.kind != EntryKind.SPEND or e.in_usd or not e.card.is_active or e.date > today or e.amount < 1000 \
            or any(p.amount == e.amount and p.start >= e.date for p in e.card.emis.all()):
        return ""
    due = st.to_pay
    if on_bill and (due is None or due.date != on_bill.date):          # that bill is paid
        return ""
    amount = min(e.amount, due.left) if on_bill else e.amount
    return reverse("card_emi_add", args=[e.card_id]) + "?" + urlencode({"amount": f"{amount.normalize():f}", "title": (e.note or str(e.title))[:120], "new": "" if on_bill else "1"})


@login_required
def entry_detail_view(request, pk, sms=None):
    """Everything about one record: what it was, what it did to the card and the wallet, and which bill it's on."""
    e = get_object_or_404(CardEntry.objects.select_related("card", "card__bank", "wallet", "merchant", "from_card", "holder", "category",
                                                           "bazar", "bazar__category", "expense", "expense__category"), pk=pk, card__user=request.user)
    today = _today()
    st = sv.card_state(e.card, today)
    on_bill = next((b for b in st.bills if any(x.entry is not None and x.entry.pk == e.pk for x in b.events)), None)
    paid_bill = None
    if e.kind in (EntryKind.PAY, EntryKind.REFUND):
        paid_bill = next((b for b in reversed(st.bills) if sv.cutoff(e.card, b.date) < e.date), None)
    after = next((x.balance for x in sv.ledger(st, today) if x.entry is not None and x.entry.pk == e.pk), None)
    card_change = e.debt
    wallet_change = None
    if e.wallet_id and e.kind == EntryKind.CASH:
        wallet_change = e.amount
    elif e.wallet_id and e.kind == EntryKind.PAY:
        wallet_change = -(e.amount + e.fee)
    from . import repeats as rp

    rep_price = None
    if e.repeat_id and e.kind == EntryKind.SPEND:        # the latest it entered, at another price: change the repeat?
        latest = e.repeat.entries.filter(kind=EntryKind.SPEND).order_by("-date", "-id").first()
        if latest and latest.pk == e.pk and rp.new_price(e.repeat, last=e):
            rep_price = rp.price_text(e.repeat, e)
    repeat_url = ""
    if e.kind == EntryKind.SPEND and not e.repeat_id and not e.linked and e.card.is_active:       # "Repeat every month" from this one
        hint = rp.Likely(e.card, "", (e.note or str(e.title))[:60], e.amount, e.date.day, 1, e.category_id, e.holder_id,
                         (e.date.year, e.date.month) == (today.year, today.month), e.usd if e.in_usd else None)
        repeat_url = hint.add_url(today)
    shares = list(e.shares.select_related("addon"))
    share_mine = (e.amount - sum((x.amount for x in shares), ZERO)) if shares else None
    share_mine = share_mine if share_mine and share_mine >= 1 else None     # all of it is theirs (a paisa of rounding left): no "You" line
    return render(request, "cards/entry_detail.html", {
        "shares": shares, "share_mine": share_mine,
        "rep_price": rep_price, "repeat_url": repeat_url, "emi_url": _emi_url(e, st, on_bill, today),
        "refund_wait": next((w for w in rf.waiting(request.user, today) if w.obj.of_id == e.pk), None) if e.kind == EntryKind.SPEND else None,
        "refund_url": reverse("card_entry_add", args=[e.card_id, "refund"]) + f"?refund_of={e.pk}"
        if e.kind == EntryKind.SPEND and e.card.is_active else "",
        "promise": _entry_promise(e, today), "promise_at": timezone.localtime(e.back_at) if e.back_at else None,
        "e": e, "c": e.card, "parts": list(e.splits.select_related("category")) if e.splits.count() > 1 else [], "today": today, "on_bill": on_bill, "paid_bill": paid_bill,
        "over_charge": chg.over_saved(e),
        "later": None if on_bill or paid_bill or e.date > today else (st.next_bill, st.next_due),
        "future": e.date > today, "after": after,
        "card_change": card_change, "wallet_change": wallet_change,
        # dollars paid back at another rate than they were spent at: the difference, added on its own
        "fx": next((x for x in st.events if x.kind == "fx" and x.ref is not None and x.ref.pk == e.pk), None),
        "usd_now": st.usd.owed if st.usd and e.in_usd else None,
        "other_change": e.amount + e.fee if e.from_other_card and e.from_card_id else None,
        "merchant_change": (e.amount - e.fee if e.kind == EntryKind.MERCHANT else -e.amount if e.route == PayRoute.MERCHANT else None) if e.merchant_id else None,
        "fee_flags": [f] if (f := wt.flag_for(e, today, st)) else [],    # a bank charge that looks wrong: what's odd, what to do
        "can_edit": e.kind != EntryKind.ADJUST,
        "can_sms": can_sms(e), "sms": sms, "sms_open": e.kind == EntryKind.PAY and e.card.auto_pay_done and e.date == sv.due_for(e.card, e.card.auto_pay_done)
        and (today - e.date).days <= 7,                             # the auto-debit just written down: the box is open
        "can_dispute": care.can_dispute(e), "back_url": care.back_url(e) if e.disputing else "",
        "dispute_form": DisputeForm(initial={"on": e.disputed_on or today, "ref": e.dispute_ref}, entry=e),
        "dispute_days": (today - e.disputed_on).days if e.disputing else 0, "dispute_every": care.dispute_days(),
        "answer_by": care.answer_by(e), "today": today, "after_loss": care.after_loss(e) if not e.dispute_closed else None, "refund_days": rules.REFUND_DAYS,
        "copy_url": reverse("card_entry_new", args=[e.kind]) + f"?copy={e.pk}" if e.kind in sv_kinds() and not e.linked else "",
        "source": e.bazar or e.expense, "where": _where(e) if e.linked else "",
        "twins": [{"kind": k, "r": r, "key": f"{k}:{r.pk}"} for k, r in pbc_twins(e)],
        "back": _next(request, reverse("card_detail", args=[e.card_id]) + "?tab=records"),
    })


@login_required
@require_POST
def fee_ok_view(request, pk):
    """“It's right”: a bank charge that looked wrong is what you owe after all — no more warnings about it."""
    e = get_object_or_404(CardEntry, pk=pk, card__user=request.user, kind=EntryKind.CHARGE)
    e.fee_checked = True
    e.save(update_fields=["fee_checked"])
    messages.success(request, _("Marked as right: the %(what)s of %(a)s. The app won't ask about it again.") % {
        "what": e.title, "a": money(e.amount)})
    return redirect(_next(request, reverse("card_detail", args=[e.card_id])))


@login_required
def sms_view(request):
    """Paste a bank SMS: the record form opens filled in. What isn't certain is asked first (from_sms.py)."""
    today = _today()
    if not Card.objects.filter(user=request.user, is_active=True).exists():
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    f, raw, move, fix = None, "", None, None
    if request.method == "POST" and request.POST.get("action") == "go":
        url = _sms_go(request, today)
        if url:
            return redirect(url)
        messages.error(request, _("Pick the card, what happened and the amount."))
        return redirect("card_sms")
    if request.method == "POST":
        raw = request.POST.get("sms", "")[:sm.MANY_CHARS]
        texts = sm.split(raw)
        waiting = uf.fixes(request.user, today) if sm.MOVED.search(raw) else []
        if len(texts) > 1:
            return _many_page(request, *many.from_messages(request.user, texts, today, moves=bool(waiting)), found=len(texts))
        raw = raw[:2000]
        f = fs.find(request.user, raw, today)
        if f.sms.nothing == "offer":                              # the bank advertising: the offer form, filled in
            from .use_views import offer_read

            return offer_read(request, raw)
        if waiting and not f.sms.shop and not f.sms.nothing:      # "moved to your dollar part": finish the move that's waiting
            fix = next((x for x in waiting if x.card.last4 and x.card.last4 in f.sms.last4), None)
            if fix is None and len(waiting) == 1 and not (f.sms.last4 and waiting[0].card.last4):
                fix = waiting[0]
            move = sm.read_move(raw, fix.rate, today) if fix else None
        if not move and f.sure and not f.sms.nothing:
            return redirect(f.url())
    bill = sv.card_state(f.card, today).bill if f and f.sms.nothing == "bill" and f.card else None
    return render(request, "cards/sms.html", {
        "f": f, "raw": raw, "today": today, "bill": bill, "move": move, "fix": fix,
        "kinds": [(k, fs.kind_label(k)) for k in fs.KINDS], "readable": f and not f.sms.nothing and (f.sms.amounts or f.sms.usd),
        "back": _next(request, reverse("card_dashboard")),
    })


def _many_page(request, rows, skips=(), found=0, again=False, next_url="", bank=False):
    """Records to look over and save together (many.py)."""
    today = _today()
    for s in skips:
        if s.why == "bill" and s.card and (b := sv.card_state(s.card, today).bill):
            s.url = reverse("card_bill_check", args=[s.card.pk, b.date.isoformat()])
    return render(request, "cards/many.html", {
        "rows": rows, "skips": skips, "found": found, "again": again, "next_url": next_url, "bank": bank, "pick": many.choices(request.user),
        "today": today, "back": reverse("card_sms") if not next_url else next_url})


@login_required
@require_POST
def sms_save_view(request):
    """Save the ticked rows: from a paste of many SMS, or what a statement PDF had and the app didn't (`bank`)."""
    today, bank = _today(), bool(request.POST.get("bank"))
    rows = many.posted(request.user, request.POST, today)
    if not rows:
        messages.info(request, _("Nothing was ticked, so nothing was saved."))
        return redirect(_next(request, reverse("card_sms")))
    made, left = many.save(request.user, rows, today, fee=not bank, on_statement=bank)
    if made:
        messages.success(request, ngettext("%(n)s record saved.", "%(n)s records saved.", len(made)) % {"n": len(made)})
        for e in made:
            if e.kind == EntryKind.CHARGE and (flag := wt.flag_for(e, today)):
                messages.warning(request, f"{flag.title}. {flag.text}")
    if left:
        messages.warning(request, ngettext("%(n)s couldn't be saved. The reason is beside it.", "%(n)s couldn't be saved. The reason is beside each.", len(left)) % {"n": len(left)})
        return _many_page(request, left, again=True, next_url=_next(request, ""), bank=bank)
    cards = {e.card_id for e in made}
    return redirect(_next(request, reverse("card_detail", args=[cards.pop()]) + "?tab=records" if len(cards) == 1 else reverse("card_records")))


def _sms_go(request, today):
    """What was picked on the page → the filled-in form's address; None when something is missing."""
    p = request.POST
    card = Card.objects.filter(user=request.user, is_active=True, pk=p.get("card")).first() if p.get("card", "").isdigit() else None
    kind, amount, usd = p.get("kind"), None, None
    picked = p.get("amount", "")
    if picked.startswith("$"):
        usd = fs.number(picked[1:])
    else:
        amount = fs.number(picked)
    if card is None or kind not in fs.KINDS or not (amount or usd):
        return None
    digits = p.get("digits", "")
    if p.get("remember") and len(digits) == 4 and digits.isascii() and digits.isdigit() and not card.last4:
        card.last4 = digits
        card.save(update_fields=["last4"])
        messages.success(request, _("%(card)s ends in %(n)s: the app knows its messages from now on.") % {"card": card, "n": digits})
    try:
        day = date.fromisoformat(p.get("date", ""))
    except ValueError:
        day = None
    shop = " ".join(p.get("shop", "").split())[:60]
    holder = AddonCard.objects.filter(pk=p["holder"], card=card).first() if p.get("holder", "").isdigit() else None
    return fs.form_url(card, kind, amount, usd, day if day and day <= today else None, shop, holder,
                       fs.merchant_for(request.user, shop) if kind == EntryKind.MERCHANT else None,
                       p.get("charge", "") if p.get("charge") in ChargeType.values else "")


@login_required
@require_POST
def colours_view(request):
    """Cards in the same colour look the same everywhere (the dates, the lists): give each its own. The first keeps its colour."""
    cards = list(Card.objects.filter(user=request.user).order_by("-is_active", "created_at", "pk"))
    taken, changed = set(), 0
    order = [CardColor.BLUE, CardColor.GREEN, CardColor.PURPLE, CardColor.GOLD, CardColor.RED, CardColor.TEAL, CardColor.BLACK, CardColor.SLATE]
    keep = {}
    for c in cards:                                   # whoever has a colour first keeps it
        keep.setdefault(c.color, c.pk)
    taken = set(keep)
    for c in cards:
        if keep[c.color] == c.pk:
            continue
        free = next((x for x in order if x not in taken), None)
        if free is None:
            break
        taken.add(free)
        c.color = free
        c.save(update_fields=["color"])
        changed += 1
    if changed:
        messages.success(request, _("Each card has its own colour now. Change any of them with “Edit card”."))
    else:
        messages.info(request, _("Nothing changed."))
    return redirect(_next(request, reverse("card_dashboard")))


def can_sms(e):
    """A payment in taka, checked against the bank's SMS."""
    return e.kind == EntryKind.PAY and not e.in_usd


def _sms_result(e, raw, today):
    """What the pasted SMS says beside what's written down, and the ways to put it right."""
    from . import sms as sm

    x = sm.read(raw, today)
    out = {"raw": raw, "tone": "warn", "title": "", "text": "", "fixes": [], "failed": False}
    if x.failed:
        return {**out, "tone": "critical", "failed": True, "title": _("The bank says it couldn't take the money"),
                "text": _("Then the bill isn't paid. Delete this payment, and pay it another way before the last day.")}
    if x.amount is None:
        return {**out, "title": _("No amount found in it"), "text": _("Paste the whole SMS, with “BDT” or “Tk” beside the amount.")}
    day = x.day if x.day and abs((x.day - e.date).days) <= SMS_DAYS else e.date        # another month's date: not this payment's
    other = e.card.last4 and x.last4 and e.card.last4 not in x.last4 and len(x.last4) > 1
    note = _("The SMS doesn't have this card's last 4 digits (%(n)s) — is it about another card?") % {"n": e.card.last4} if other else ""
    if e.amount in x.amounts and day == e.date:
        return {**out, "tone": "good", "title": _("It matches: %(a)s on %(d)s") % {"a": money(e.amount), "d": date_format(e.date, "j M")}, "text": note}
    if e.amount in x.amounts:
        out["title"] = _("The amount matches, but the day is %(d)s") % {"d": date_format(day, "j M Y")}
        amounts = [e.amount]
    else:
        out["title"] = _("The bank took %(b)s, not %(a)s") % {"b": money(x.amount), "a": money(e.amount)}
        amounts = x.amounts[:3]
    out["text"] = note
    out["fixes"] = [{"amount": a, "date": day, "label": _("Make it %(a)s on %(d)s") % {"a": money(a), "d": date_format(day, "j M")}} for a in amounts]
    return out


SMS_DAYS = 10


@login_required
def entry_sms_view(request, pk):
    """The bank's SMS about a payment (`action` read: compare; fix: the amount and day it says)."""
    e = get_object_or_404(CardEntry.objects.select_related("card"), pk=pk, card__user=request.user)
    here = reverse("card_entry_detail", args=[pk])
    if request.method != "POST" or not can_sms(e):
        return redirect(here + "#sms")
    today = _today()
    if request.POST.get("action") != "fix":
        return entry_detail_view(request, pk, sms=_sms_result(e, request.POST.get("sms", "")[:2000], today))
    amount = _dec(request.POST.get("amount"))
    try:
        day = date.fromisoformat(request.POST.get("date", ""))
    except ValueError:
        day = None
    if not amount or amount <= 0 or amount >= 10 ** 10 or day is None or day > today:
        messages.error(request, _("That amount or day can't be used. Edit the payment by hand."))
        return redirect(here + "#sms")
    was, was_day = e.amount, e.date
    try:                                             # smaller or later than written: what was bought since must still fit
        with guard.within([e.card_id, e.from_card_id], min(was_day, day)):
            e.amount, e.date = amount.quantize(Decimal("0.01")), day
            e.save(update_fields=["amount", "date"])
    except guard.OverLimit as err:
        _refused(request, err)
        return redirect(here)
    messages.success(request, _("Put right: %(b)s on %(d)s (it was %(a)s).") % {"b": money(e.amount), "a": money(was), "d": date_format(day, "j M")})
    warn_if_short(request, e.wallet_id)
    return redirect(here)


@login_required
def letter_view(request, pk):
    """The complaint letter about a wrong charge: shown to look over; POST: the text as it stands now, as a PDF."""
    from . import letter as lt

    e = get_object_or_404(CardEntry.objects.select_related("card", "card__bank", "card__user", "merchant"), pk=pk, card__user=request.user)
    if not care.can_dispute(e):
        raise Http404
    ask = request.POST if request.method == "POST" else request.GET
    lang = ask.get("lang") if ask.get("lang") in dict(lt.LANGS) else (request.LANGUAGE_CODE if request.LANGUAGE_CODE in dict(lt.LANGS) else "en")
    if request.method == "POST" and request.POST.get("text", "").strip():
        return lt.as_pdf(request.POST["text"][:6000], request.POST.get("subject", "")[:200], lang, f"complaint-{e.date:%Y-%m-%d}-{e.pk}")
    flag, lost = wt.flag_for(e, _today(), told=True), care.after_loss(e)
    options = lt.reasons(e, flag.why if flag else "", lost)
    why = ask.get("why") if ask.get("why") in dict(options) else ""
    if not why:                                  # what the app found odd about it, when that's a reason too
        found = ("rule" if flag.rule else "twice" if flag.why == "twice" else "fee") if flag else ""
        why = found if found in dict(options) else options[0][0]
    central = ask.get("to") == lt.BB and bool(e.disputed_on)
    right = _dec(ask.get("right"))
    right = right if right and 0 < right < 10 ** 10 else None
    subject, text = (lt.to_central if central else lt.write)(e, why, lang, _today(), right, flag.rule if flag else "", lost)
    return render(request, "cards/letter.html", {
        "e": e, "reasons": options, "why": why, "langs": lt.LANGS, "lang": lang, "right": right, "subject": subject, "text": text,
        "central": central, "tel": rules.CENTRAL_TEL, "answer_by": care.answer_by(e), "today": _today(),
        "mail_to": rules.CENTRAL_MAIL if central else e.card.bank.email if e.card.bank_id else ""})


@login_required
def card_close_view(request, pk):
    """Closing a card for good (closing.py): what to settle first, the letter, the day the bank was asked and its deadline, then closed."""
    from . import letter as lt

    c, today = _card(request, pk), _today()
    here = reverse("card_close", args=[c.pk])
    form = CloseForm(initial={"on": c.close_asked or today, "ref": c.close_ref})
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "pdf" and request.POST.get("text", "").strip():
            return lt.as_pdf(request.POST["text"][:6000], request.POST.get("subject", "")[:200], request.POST.get("lang", "en"), f"close-card-{c.pk}")
        if action == "ask" and not c.closed_on:
            form = CloseForm(request.POST)
            if form.is_valid():
                cl.ask(c, form.cleaned_data["on"], form.cleaned_data["ref"])
                messages.success(request, _("Noted. If it isn't closed by %(d)s, you'll be told to ask again.") % {"d": date_format(cl.due(c), "j M Y")})
                return redirect(here)
        elif action == "forget" and not c.closed_on:
            cl.forget(c)
            messages.success(request, _("Taken back. The card is in use as before."))
            return redirect(here)
        elif action == "done" and not c.closed_on:
            cl.done(c, today)
            messages.success(request, _("%(card)s is closed. Its records and totals stay here.") % {"card": c})
            return redirect("card_list")
        else:
            return redirect(here)
    st = sv.card_state(c, today)
    steps = cl.steps(st, today)
    lang = request.GET.get("lang") if request.GET.get("lang") in dict(lt.LANGS) else (request.LANGUAGE_CODE if request.LANGUAGE_CODE in dict(lt.LANGS) else "en")
    subject, text = lt.closing(c, lang, today, -st.owed if st.owed < 0 else None)
    due = cl.due(c)
    return render(request, "cards/close.html", {
        "c": c, "st": st, "steps": steps, "ready": cl.ready(steps), "form": form, "due": due, "today": today,
        "left": Days().left(today, due) if due else 0, "late": bool(due and today > due), "close_days": rules.CLOSE_DAYS,
        "settled": sum(1 for s in steps if s.ok), "to_settle": sum(1 for s in steps if s.ok is not None),
        "langs": lt.LANGS, "lang": lang, "subject": subject, "text": text, "mail_to": c.bank.email if c.bank_id else ""})


def _first_error(form):
    return next((str(errs[0]) for errs in form.errors.values()), "")


@login_required
@require_POST
def dispute_view(request, pk):
    """A charge the bank has wrong (`action`): told them (`on`, `ref`), they said it's right, or never told them."""
    e = get_object_or_404(CardEntry.objects.select_related("card"), pk=pk, card__user=request.user)
    back = _next(request, reverse("card_entry_detail", args=[e.pk]) + "#dispute")
    action = request.POST.get("action")
    if action == "forget":
        care.forget_dispute(e)
        messages.success(request, _("Taken back — nothing is waiting on the bank for this."))
    elif action == "kept" and e.disputing:
        care.settle(e, DisputeResult.KEPT, _today())
        if e.kind == EntryKind.CHARGE and not e.fee_checked:      # settled as right: no more "looks wrong" about it either
            CardEntry.objects.filter(pk=e.pk).update(fee_checked=True)
        messages.success(request, _("Closed: the bank says it's right. It stays on the card as it is."))
    elif action == "told" and care.can_dispute(e):
        form = DisputeForm(request.POST, entry=e)
        if form.is_valid():
            was = e.disputing
            care.told_bank(e, form.cleaned_data["on"], form.cleaned_data["ref"])
            every = care.dispute_days()
            messages.success(request, _("Saved.") if was else (
                ngettext("Noted. If the money isn't back in %(n)s day, you'll be reminded to ask again.",
                         "Noted. If the money isn't back in %(n)s days, you'll be reminded to ask again.", every) % {"n": every}
                if every else _("Noted — you'll find it on the card's page until it's settled.")))
        else:
            messages.error(request, _first_error(form))
    return redirect(back)


@login_required
@require_POST
def card_lost_view(request, pk):
    """The card is lost or stolen (`action`): blocked at the bank, found again, or the new one came with its number."""
    c = _card(request, pk)
    here = reverse("card_detail", args=[c.pk])
    action, today = request.POST.get("action"), _today()
    if action == "found" and care.found(c):
        messages.success(request, _("Good that it turned up. %(card)s is in use again.") % {"card": c})
        _make_repeats(request, today)
    elif action == "new" and c.lost_on:
        form = NewCardForm(request.POST, card=c)
        if not form.is_valid():
            messages.error(request, _first_error(form))
            return redirect(here + "?tab=details#lost")
        d = form.cleaned_data
        care.replaced(c, d["last4"], d["expiry"], d["on"])
        subs = care.subscriptions(c)
        messages.success(request, _("The new card is in. Everything recorded, the limit and the bills stay as they were.") + (
            " " + ngettext("%(n)s subscription still has the old number — see below.", "%(n)s subscriptions still have the old number — see below.",
                           len(subs)) % {"n": len(subs)} if subs else ""))
        _make_repeats(request, today)
    elif action == "block" and c.is_active and not c.lost_on:
        form = BlockForm(request.POST, card=c)
        if not form.is_valid():
            messages.error(request, _first_error(form))
            return redirect(here + "?tab=details#lost")
        care.block(c, form.cleaned_data["on"])
        messages.success(request, _("%(card)s is marked as blocked. It isn't suggested for anything until the new one comes — keep paying its bill.") % {"card": c})
    return redirect(here + "#lost")


@login_required
@require_POST
def card_change_delete_view(request, change):
    """A line in a card's history that's wrong (a limit typed by mistake): taken out. The card itself doesn't change."""
    x = get_object_or_404(CardChange.objects.select_related("card"), pk=change, card__user=request.user)
    card = x.card
    if x.kind == CardChange.LOST and card.lost_on == x.date:
        messages.info(request, _("The card is still blocked. Found it? Say so at the top of its page."))
    else:
        delete_with_undo(request, x, _("Taken out of the card's history."), label=str(x), back_url=reverse("card_detail", args=[card.pk]) + "?tab=details")
    return redirect(reverse("card_detail", args=[card.pk]) + "?tab=details#history")


@login_required
@require_POST
def lounge_view(request, pk):
    """An airport lounge visit on the card."""
    c = _card(request, pk)
    back = reverse("card_detail", args=[c.pk]) + "#lounge"
    form = LoungeForm(request.POST)
    if not form.is_valid():
        messages.error(request, _first_error(form))
        return redirect(back)
    v = form.save(commit=False)
    v.card = c
    v.save()
    lg = care.lounge(c, _today())
    if lg is None or v.date.year != lg.year or lg.any:
        messages.success(request, _("Lounge visit noted."))
    elif lg.extra:
        messages.warning(request, ngettext("Lounge visit noted. That's %(n)s past this year's free ones, so look for its charge on the next bill.",
                                           "Lounge visit noted. That's %(n)s past this year's free ones, so look for their charge on the next bill.", lg.extra) % {"n": lg.extra})
    else:
        messages.success(request, ngettext("Lounge visit noted. %(n)s free visit left this year.", "Lounge visit noted. %(n)s free visits left this year.", lg.left) % {"n": lg.left})
    return redirect(back)


@login_required
@require_POST
def lounge_delete_view(request, visit):
    v = get_object_or_404(LoungeVisit, pk=visit, card__user=request.user)
    back = reverse("card_detail", args=[v.card_id]) + "#lounge"
    delete_with_undo(request, v, _("Lounge visit of %(d)s deleted.") % {"d": date_format(v.date, "j M Y")},
                     label=f"{v.card.name} · {date_format(v.date, 'j M Y')}", back_url=back)
    return redirect(back)


@login_required
@require_POST
def limit_nudge_view(request, pk):
    """“I asked” or “Not now” on asking for a higher limit: either way, not again for six months."""
    c = _card(request, pk)
    c.limit_nudged = _today()
    c.save(update_fields=["limit_nudged"])
    if request.POST.get("did") == "asked":
        messages.success(request, _("Good. When the bank raises it, change the limit under Edit card — the app then shows "
                                    "how much of the new limit you use."))
    else:
        messages.info(request, _("All right — the app will remind you again in six months if the bills are still paid on time."))
    return redirect(_next(request, reverse("card_detail", args=[c.pk])))


@login_required
def addon_form_view(request, pk=None, addon=None):
    """Add (or edit) a family member's add-on card on one of your cards."""
    a = get_object_or_404(AddonCard, pk=addon, card__user=request.user) if addon else None
    c = a.card if a else _card(request, pk)
    form = AddonForm(request.POST or None, instance=a, card=c)
    if request.method == "POST" and form.is_valid():
        x = form.save(commit=False)
        x.card = c
        x.save()
        messages.success(request, (_("Saved: %(name)s's add-on card.") if a else
                                   _("Added %(name)s's add-on card. When they buy something, pick them under “Who used it?”.")) % {"name": x.name})
        return redirect(reverse("card_detail", args=[c.pk]) + "#addons")
    return render(request, "cards/addon_form.html", {
        "form": form, "obj": a, "c": c,
        "title": _("Edit add-on card") if a else _("Add a family member's card"),
        "back": reverse("card_detail", args=[c.pk]) + "#addons",
        "used": a.entries.count() if a else 0,
        "paybacks": a.settles.count() if a else 0,
        # caps on one kind of spending: “groceries up to ৳8,000 a month”
        "caps": wt.cap_rows(a, _today()) if a else [],
        "cap_form": AddonCapForm(addon=a) if a else None,
    })


@login_required
@require_POST
def addon_month_cap_view(request, addon):
    """One tap from "Keep them clear": a monthly cap on a family member's add-on card (AddonCard.month_cap)."""
    a = get_object_or_404(AddonCard, pk=addon, card__user=request.user)
    cap = _dec(request.POST.get("month_cap"))
    back = _next(request, reverse("card_addon_edit", args=[a.pk]))
    if cap is None or cap < 1:
        messages.error(request, _("Type a cap of ৳1 or more."))
        return redirect(back)
    a.month_cap = cap.quantize(Decimal("0.01"))
    a.save(update_fields=["month_cap"])
    messages.success(request, _("%(name)s's add-on card: up to %(cap)s a month. You'll get a word when they come near it.") % {
        "name": a.name, "cap": money(a.month_cap)})
    return redirect(back)


@login_required
@require_POST
def addon_cap_add_view(request, addon):
    a = get_object_or_404(AddonCard, pk=addon, card__user=request.user)
    form = AddonCapForm(request.POST, addon=a)
    if form.is_valid():
        cap = form.save()
        messages.success(request, _("%(name)s: %(cat)s up to %(cap)s a month.") % {
            "name": a.name, "cat": cap.category.name, "cap": money(cap.month_cap)})
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect(reverse("card_addon_edit", args=[a.pk]) + "#caps")


@login_required
@require_POST
def addon_cap_delete_view(request, cap):
    x = get_object_or_404(AddonCap.objects.select_related("addon", "category"), pk=cap, addon__card__user=request.user)
    back = reverse("card_addon_edit", args=[x.addon_id]) + "#caps"
    delete_with_undo(request, x, _("Removed the %(cat)s cap for %(name)s.") % {"cat": x.category.name, "name": x.addon.name},
                     label=f"{x.addon.name} · {x.category.name}", back_url=back)
    return redirect(back)


@login_required
def categories_view(request):
    """Card spending by category this month against the same days last month, and your monthly caps."""
    today = _today()
    _make_repeats(request, today, page=True)
    user = request.user
    raw = request.GET.get("category", "")
    existing = CardCap.objects.filter(user=user, category_id=raw).first() if raw.isdigit() else None
    form = CardCapForm(user=user, instance=existing, initial={"category": raw} if raw.isdigit() else None)
    from .summary import months_with_entries

    month = _month(request.GET.get("month", ""), today) if request.GET.get("month") else today
    t = wt.cat_trends(user, today, month)
    first = months_with_entries(user)
    return render(request, "cards/categories.html", {
        "prev": t.prev_start if first and t.prev_start >= first else None, "next": wt.next_month(t.start) if t.whole else None,
        "t": t, "today": today, "form": form, "editing": existing,
        "has_categories": form.fields["category"].queryset.exists(),
        "family_caps": AddonCap.objects.filter(addon__card__user=user).exists(),
        "back": _next(request, reverse("card_dashboard")),
    })


@login_required
@require_POST
def card_cap_save_view(request):
    """Set a cap on a category — or change it, if that category has one."""
    raw = request.POST.get("category", "")
    existing = CardCap.objects.filter(user=request.user, category_id=raw).first() if raw.isdigit() else None
    form = CardCapForm(request.POST, user=request.user, instance=existing)
    if form.is_valid():
        cap = form.save()
        messages.success(request, (_("%(cat)s: cap changed to %(cap)s a month.") if existing else _("%(cat)s: up to %(cap)s a month on your cards.")) % {
            "cat": cap.category.name, "cap": money(cap.month_cap)})
        row = next((c for c in wt.card_cap_rows(request.user, _today()) if c.cap.pk == cap.pk), None)
        if row and row.spent:
            (messages.warning if row.tone == "critical" else messages.info)(request, wt.cat_cap_text(row))
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect(reverse("card_categories") + "#caps")


@login_required
@require_POST
def card_cap_delete_view(request, cap):
    x = get_object_or_404(CardCap.objects.select_related("category"), pk=cap, user=request.user)
    back = reverse("card_categories") + "#caps"
    delete_with_undo(request, x, _("Removed your %(cat)s cap.") % {"cat": x.category.name}, label=x.category.name, back_url=back)
    return redirect(back)


# ── A month in short ─────────────────────────────────────────────────────────

@login_required
def summary_view(request):
    """A month on your cards in short: each card by category, your caps, the family, who owes — and what repeats."""
    from . import summary as sm

    today = _today()
    _make_repeats(request, today, page=True)
    raw = request.GET.get("month", "")
    month = _month(raw, today) if raw else sm.default_month(today)
    s = sm.month_summary(request.user, month, today)
    first = sm.months_with_entries(request.user)
    return render(request, "cards/summary.html", {
        "back_on": mr.review(request.user, month, today, plan=lambda: _plan_now(request.user, today)),
        "s": s, "today": today,
        "prev": wt.prev_month(month) if first and wt.prev_month(month) >= first else None,
        "next": wt.next_month(month) if wt.next_month(month) <= today else None,
        "summary_on": getattr(getattr(request.user, "profile", None), "card_summary_email", True),
        "back": _next(request, reverse("card_dashboard")),
    })


@login_required
@require_POST
def summary_email_view(request):
    """The month in short by email: on, off — or this month's (the one on the page) sent now."""
    from apps.accounts.models import UserProfile

    from .email import send_summary

    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    action = request.POST.get("action")
    raw = request.POST.get("month", "")
    month = _month(raw, _today()) if raw else None
    back = reverse("card_summary") + (f"?month={month:%Y-%m}" if month else "") + "#sm-mail"
    if not request.user.email:
        messages.error(request, _("Add your email first, under Account & security."))
    elif action in ("on", "off"):
        profile.card_summary_email = action == "on"
        profile.save(update_fields=["card_summary_email"])
        messages.success(request, _("The monthly summary is on: it comes to %(email)s in the first days of each month.") % {"email": request.user.email}
                         if profile.card_summary_email else _("The monthly summary email is off. The summary is still here any time."))
    elif action == "send":
        from apps.core.ratelimit import mail_blocked

        if mail_blocked(request):
            pass
        elif send_summary(request.user, _today(), request=request, force=True, month=month) == "sent":
            messages.success(request, _("Sent to %(email)s.") % {"email": request.user.email})
        else:
            messages.error(request, _("The email couldn't be sent just now. Try again later."))
    return redirect(_next(request, back))


# ── Repeating purchases (Netflix, a mobile package…) ─────────────────────────

@login_required
def repeats_view(request, rep=None):
    """Every repeating purchase, with what's coming this month; add one — or change one (`rep`)."""
    from . import repeats as rp

    today = _today()
    user = request.user
    obj = get_object_or_404(CardRepeat, pk=rep, card__user=user) if rep else None
    copy = None
    if request.method == "POST":
        form = RepeatForm(request.POST, user=user, instance=obj)
        if form.is_valid():
            x = form.save()
            messages.success(request, (_("%(name)s is changed.") if obj else _("%(name)s will be entered for you on day %(day)s of each month.")) % {
                "name": x.label, "day": x.day})
            _make_repeats(request, today)
            return redirect(reverse("card_repeats") + f"#rep-{x.pk}")
    else:
        _make_repeats(request, today, page=True)
        initial = {}
        if not obj:
            src = request.GET.get("copy", "")
            copy = CardRepeat.objects.filter(pk=src, card__user=user).first() if src.isdigit() else None
            if copy:                              # another account of the same thing: all but the account
                initial = {"name": copy.name, "card": copy.card_id, "amount": copy.amount, "usd": copy.usd, "day": copy.day,
                           "every": copy.every, "category": copy.category_id, "holder": copy.holder_id}
            for key in ("card", "category", "holder"):
                if request.GET.get(key, "").isdigit():
                    initial[key] = request.GET[key]
            for key in ("name", "account"):
                if request.GET.get(key):
                    initial[key] = request.GET[key][:60]
            for key in ("amount", "usd"):
                if _amount(request.GET.get(key)):
                    initial[key] = _amount(request.GET[key])
            if request.GET.get("day", "").isdigit():
                initial["day"] = request.GET["day"]
            try:
                initial["start"] = date.fromisoformat(request.GET.get("start", ""))
            except ValueError:
                pass
        form = RepeatForm(user=user, instance=obj, initial=initial)
        if copy:
            form.fields["account"].widget.attrs["autofocus"] = True
    reps = list(CardRepeat.objects.filter(card__user=user).select_related("card", "category", "holder").prefetch_related("share_with", "parts")
                .annotate(n_entries=Count("entries")).order_by("day", "name", "id"))
    hist = rp.price_histories([r for r in reps if r.n_entries > 1], today)
    seen = dict(CardEntry.objects.filter(repeat__in=[r.pk for r in reps], on_statement=True).order_by()
                .values("repeat").annotate(d=Max("date")).values_list("repeat", "d"))
    soon = dict((r.pk, d) for r, d in rp.coming(user, today))
    for r in reps:
        r.taka = rp.taka(r)
        r.next_on = None if not r.is_active or r.missed_on else soon.get(r.pk) or rp.next_day(r, today)
        r.coming = r.pk in soon
        r.new_price = rp.new_price(r) if r.n_entries else None
        r.after_next = rp.next_day(r, r.next_on + timedelta(days=1)) if r.next_on else None      # after "Skip the next one"
        r.cutoff = rp.cutoff(r)                                   # set to stop: cancel with the provider before this
        # its last one is past (or the next is near): cancel with the provider before the next
        r.stop_soon = bool(r.is_active and r.cutoff and (r.until < today or (r.cutoff - today).days <= rp.STOP_DAYS))
        r.on_trial = bool(r.trial_until and r.trial_until >= today)
        r.trial_soon = r.is_active and r.on_trial and (r.trial_until - today).days <= rp.TRIAL_DAYS
        r.plan = rp.share_amounts(r, r.taka)                     # a family plan: [(Part, taka)]
        r.shared = [p.addon.name for p, _a in r.plan if p.addon]
        r.by_pct = bool(r.shared) and rp.by_pct(r)
        r.share_each = r.plan[0][1] if r.shared and not r.by_pct else None
        r.hist = hist.get(r.pk)
        r.cancel_url = rp.cancel_link(r)
        r.price = dollars(r.usd) if r.usd else money(r.amount or ZERO)
        r.seen = seen.get(r.pk)                                   # last ticked off on the bank's statement
        r.on_hold = rp.on_hold(r, today)                          # on a break: back by itself on hold_until
        r.holds = [(n, plan) for n in rp.HOLD_MONTHS for plan in [rp.hold_plan(r, today, n)] if plan]
    profile = getattr(user, "profile", None)
    live = [r for r in reps if r.is_active]
    month_total = sum((rp.per_month(r) for r in live if r.card.is_active), ZERO)
    went_up = [r for r in live if r.hist and r.hist.up]
    people = rp.per_person(reps)
    renew = rp.renewals(reps, today)
    for r, on in renew:
        r.renews = on
    plans = [] if obj else rp.family_plans(reps, today)
    trials = rp.trials(reps, today)
    return render(request, "cards/repeats.html", {
        "reps": reps, "form": form, "obj": obj, "today": today, "copy": copy,
        "quick": ["Netflix", "YouTube Premium", "Spotify", _("Mobile package"), _("Home internet"), _("Gym"), _("Insurance")],
        "ai": [] if obj else _ai_presets(user),
        "groups": rp.groups(reps), "chart": {} if obj else rp.by_month(user, today),
        "dollars": rp.dollar_check(user, reps, today),
        "accounts": sorted({r.account for r in reps if r.account}, key=str.lower),
        "month_total": month_total, "year_total": month_total * 12,
        "coming_total": sum((r.taka for r in live if r.coming), ZERO),
        "coming_count": sum(1 for r in live if r.coming),
        "missed": [r for r in live if r.missed_on],
        "trials": trials, "trial_month": sum((rp.per_month(t.rep) for t in trials), ZERO).quantize(Decimal("1")),
        "spread": any(r.every != 1 for r in live),
        "checks": [] if obj else rp.to_check(reps, today)[:4],
        "savings": rp.savings(reps),
        "went_up": went_up, "up_year": sum((r.hist.year_more for r in went_up), ZERO),
        "people": people if any(p.addon for p in people) else [],
        "stores": rp.STORE_LINKS,
        "renewals": [r for r, _on in renew],
        "day_tips": [] if obj else rp.better_days(reps, today)[:3],
        "plans": plans, "asks": _plan_asks(request, plans),
        "likely": [] if obj else [(x, x.add_url(today)) for x in rp.likely(user, today, getattr(profile, "card_not_repeats", None) or ())][:5],
        "has_cards": Card.objects.filter(user=user, is_active=True).exists(),
        "back": _next(request, reverse("card_dashboard")),
    })


def _plan_asks(request, plans):
    """For each family member in a family plan: a WhatsApp message asking if they still use them, with their link.
    [(add-on card, WhatsApp link, the link itself)]"""
    from . import repeats as rp

    seen, out = set(), []
    for row in plans:
        for m in row.members:
            a = m.addon
            if a.pk in seen:
                continue
            seen.add(a.pk)
            mine = rp.plans_of(a)
            if mine:
                url = request.build_absolute_uri(reverse("card_plan_ask", args=[rp.ask_token(a)]))
                out.append((a, wt.wa_link(rp.ask_text(a, mine, url), a.phone), url))
    return out


def plan_ask_view(request, token):
    """No sign-in — a family member opens it from the message you sent: do they still use each family plan they pay
    a part of? The long signed code in the address is the key (it works for ASK_LINK_DAYS)."""
    from . import repeats as rp

    a = rp.addon_from(token)
    if a is None:
        return render(request, "cards/plan_ask.html", {"gone": True}, status=404)
    today = _today()
    plans = rp.plans_of(a)
    if request.method == "POST":
        r = next((r for r, _p in plans if str(r.pk) == request.POST.get("rep")), None)
        said = request.POST.get("uses")
        if r is not None and said in ("yes", "no"):
            rp.answer(r, a, said == "yes", today)
            return redirect(reverse("card_plan_ask", args=[token]) + f"?said={said}#plan-{r.pk}")
        return redirect(reverse("card_plan_ask", args=[token]))
    got = {x.repeat_id: x for x in a.plan_answers.filter(repeat__in=[r.pk for r, _p in plans])}
    resp = render(request, "cards/plan_ask.html", {
        "a": a, "today": today, "said": request.GET.get("said"),
        "plans": [(r, part, got.get(r.pk)) for r, part in plans],
    })
    resp["X-Robots-Tag"] = "noindex, nofollow"
    resp["Referrer-Policy"] = "same-origin"                 # the code in the address never goes to another site (a null Origin would fail the CSRF check)
    return resp


@login_required
@require_POST
def repeat_hold_view(request, rep):
    """A break: pause it for `months` (its next charges aren't entered, it's back on by itself) — or end the break now."""
    from . import repeats as rp

    x = get_object_or_404(CardRepeat.objects.select_related("card"), pk=rep, card__user=request.user)
    today = _today()
    back = _next(request, reverse("card_repeats") + f"#rep-{x.pk}")
    if request.POST.get("action") == "end":
        nxt = rp.end_hold(x, today)
        messages.success(request, (_("%(name)s is back on now. Next: %(d)s.") if nxt else _("%(name)s is back on now.")) % {
            "name": x.label, "d": date_format(nxt, "j M") if nxt else ""})
        _make_repeats(request, today)
        return redirect(back)
    raw = request.POST.get("months") or ""
    plan = rp.hold(x, today, int(raw)) if raw.isdigit() and int(raw) in rp.HOLD_MONTHS else None
    if plan is None:
        messages.error(request, _("%(name)s can't take a break like that — pause it instead.") % {"name": x.label})
    else:
        skip, on = plan
        messages.success(request, ngettext(
            "%(name)s is on a break: it isn't entered on %(days)s, and it's back on by itself on %(back)s.",
            "%(name)s is on a break: it isn't entered on %(days)s, and it's back on by itself on %(back)s.", len(skip)) % {
            "name": x.label, "days": ", ".join(date_format(d, "j M") for d in skip), "back": date_format(on, "j M Y")})
    return redirect(back)


@login_required
@require_POST
def bill_subs_view(request, pk, day):
    """The repeating purchases on a bill, ticked off against the bank's statement (`seen`: the ones it shows)."""
    from . import repeats as rp

    c, _st, b = _bill(request, pk, day)
    back = reverse("card_bill_check", args=[c.pk, day]) + "?subs=1#subs"
    if b is None:
        return redirect(reverse("card_detail", args=[c.pk]) + "?tab=bills")
    first, end = sv.covers(c, b.date)
    ids = [e.pk for e in rp.on_bill(c, first, end)]
    seen = {int(i) for i in request.POST.getlist("seen") if str(i).isdigit()} & set(ids)
    CardEntry.objects.filter(pk__in=seen).update(on_statement=True)            # write first (SQLite)
    CardEntry.objects.filter(pk__in=set(ids) - seen).update(on_statement=False)
    missing = len(ids) - len(seen)
    messages.success(request, (ngettext("All ticked off — on the bank's statement.", "All %(n)s ticked off — on the bank's statement.", len(ids))
                               if not missing else
                               ngettext("%(m)s isn't on the bank's statement — see below what to do.",
                                        "%(m)s aren't on the bank's statement — see below what to do.", missing)) % {"n": len(ids), "m": missing})
    return redirect(back)


@login_required
@require_POST
def addon_settle_many_view(request, addon):
    """A family member paid back several months at once (`month`: YYYY-MM, each still to settle — what's left of each),
    or paid their family plans ahead (`ahead`: how many months from next month, at their part of the plans)."""
    from apps.wallets.models import Wallet

    from . import repeats as rp

    a = get_object_or_404(AddonCard.objects.select_related("card"), pk=addon, card__user=request.user)
    today = _today()
    back = reverse("card_addon_statement", args=[a.pk]) + "#settle"
    wallet = Wallet.objects.filter(user=request.user, is_active=True, pk=request.POST.get("wallet") or 0).first()
    try:
        on = min(date.fromisoformat(request.POST.get("date") or ""), today)
    except ValueError:
        on = today
    rows = []                                                  # (month, amount)
    if not a.pays_back:                                        # theirs to pay — nothing to settle
        return redirect(back)
    if request.POST.get("ahead"):
        n = int(request.POST["ahead"]) if request.POST["ahead"].isdigit() else 0
        part = sum((p for _r, p in rp.plans_of(a)), ZERO)
        if 1 <= n <= 12 and part > 0:
            m = wt.ahead_from(a, today)
            for _i in range(n):
                rows.append((m, part))
                m = wt.next_month(m)
    else:
        left = dict(wt.unsettled(a, today))
        cur = wt.statement(a, today.replace(day=1), today)
        if cur.left:
            left[cur.month] = cur.left
        for raw in request.POST.getlist("month"):
            m = _month(raw, today)
            if m in left and raw[:7] == f"{m:%Y-%m}":
                rows.append((m, left.pop(m)))
    if not rows:
        messages.error(request, _("Pick at least one month."))
        return redirect(back)
    rows.sort()
    AddonSettle.objects.bulk_create([AddonSettle(addon=a, month=m, amount=amt, wallet=wallet, date=on,
                                                 note=_("Paid ahead for family plans") if request.POST.get("ahead") else "") for m, amt in rows])
    total = sum((amt for _m, amt in rows), ZERO)
    span = date_format(rows[0][0], "M Y") if len(rows) == 1 else f"{date_format(rows[0][0], 'M Y')} – {date_format(rows[-1][0], 'M Y')}"
    text = (_("%(name)s paid %(a)s ahead for family plans: %(span)s.") if request.POST.get("ahead") else
            ngettext("%(name)s paid back %(a)s for %(span)s.", "%(name)s paid back %(a)s for %(n)s months (%(span)s).", len(rows))) % {
        "name": a.name, "a": money(total), "span": span, "n": len(rows)}
    if wallet:
        text += " " + _("%(w)s goes up by %(a)s.") % {"w": wallet.name, "a": money(total)}
    messages.success(request, text)
    return redirect(back)


@login_required
@require_POST
def repeat_member_view(request, rep):
    """A family member said they don't use a family plan any more: take them off it (`off`) — or keep them on."""
    from .models import PlanAnswer, RepeatPart

    x = get_object_or_404(CardRepeat, pk=rep, card__user=request.user)
    a = get_object_or_404(AddonCard, pk=request.POST.get("addon") or 0, card__user=request.user)
    PlanAnswer.objects.filter(repeat=x, addon=a).delete()
    if request.POST.get("action") == "off":
        x.share_with.remove(a)
        RepeatPart.objects.filter(repeat=x, addon=a).delete()
        messages.success(request, _("%(who)s is off %(name)s. From its next charge, they don't pay a part.") % {"who": a.name, "name": x.label})
    else:
        messages.success(request, _("%(who)s stays on %(name)s.") % {"who": a.name, "name": x.label})
    return redirect(reverse("card_repeats") + "#rp-family")


@login_required
@require_POST
def repeat_day_view(request, rep):
    """More time to pay: you moved its billing date with the provider (`day`) — or it can't be moved (`fixed`)."""
    from . import repeats as rp

    x = get_object_or_404(CardRepeat.objects.select_related("card"), pk=rep, card__user=request.user, is_active=True)
    today = _today()
    if request.POST.get("action") == "fixed":
        CardRepeat.objects.filter(pk=x.pk).update(day_fixed=True)
        messages.success(request, _("Got it — %(name)s stays on day %(d)s, and won't be suggested again.") % {"name": x.label, "d": x.day})
        return redirect(reverse("card_repeats") + f"#rep-{x.pk}")
    raw = request.POST.get("day") or ""
    if not raw.isdigit() or not 1 <= int(raw) <= 31 or x.missed_on:
        return redirect(reverse("card_repeats") + f"#rep-{x.pk}")
    nxt = rp.move_day(x, int(raw), today)
    messages.success(request, (_("%(name)s is entered on day %(d)s from now on. Next: %(n)s.") if nxt else
                               _("%(name)s is entered on day %(d)s from now on.")) % {
        "name": x.label, "d": x.day, "n": date_format(nxt, "j M") if nxt else ""})
    return redirect(reverse("card_repeats") + f"#rep-{x.pk}")


def _ai_presets(user):
    """The AI subscriptions (Claude, ChatGPT, Gemini) as one-tap links: in dollars on a card that has a dollar part,
    under a subscriptions category when there is one. [(name, dollars or None, url)]"""
    from urllib.parse import urlencode

    from apps.expense.models import ExpenseCategory

    from .repeats import AI_PRESETS

    card = next((c for c in Card.objects.filter(user=user, is_active=True).order_by("id") if c.has_usd), None)
    cat = (ExpenseCategory.objects.filter(user=user, is_active=True)
           .filter(Q(name__icontains="subscri") | Q(name__icontains="সাবস্ক্রিপশন")).order_by("id").first())
    out = []
    for name, usd in AI_PRESETS:
        q = {"name": name}
        if card:
            q.update(card=card.pk, usd=usd)
        if cat:
            q["category"] = cat.pk
        out.append((name, Decimal(usd) if card else None, "?" + urlencode(q) + "#add"))
    return out


@login_required
@require_POST
def repeat_pause_view(request, rep):
    """Pause it (cancelled, or a break) — or resume it, from the next time it's due."""
    x = get_object_or_404(CardRepeat, pk=rep, card__user=request.user)
    ended = _set_on(x, not x.is_active, _today())
    if x.is_active:
        messages.success(request, (_("%(name)s is back on: entered for you from its next day. The stop date you set is gone.") if ended else
                                   _("%(name)s is back on: entered for you from its next day.")) % {"name": x.label})
        _make_repeats(request, _today())
    else:
        messages.success(request, _("%(name)s is paused. It stays in the list — resume it any time.") % {"name": x.label})
    return redirect(_next(request, reverse("card_repeats") + f"#rep-{x.pk}"))


@login_required
@require_POST
def repeat_check_view(request):
    """"Still using these?": yes (asked again in a quarter) — or pause the ones you don't. `rep`: one or more."""
    ids = [int(i) for i in request.POST.getlist("rep") if str(i).isdigit()]
    reps = list(CardRepeat.objects.filter(card__user=request.user, pk__in=ids))
    today = _today()
    if request.POST.get("action") == "pause":
        for x in reps:
            _set_on(x, False, today)
        if reps:
            messages.success(request, _("%(name)s is paused. It stays in the list — resume it any time.") % {"name": reps[0].label})
    else:
        CardRepeat.objects.filter(pk__in=[x.pk for x in reps]).update(checked_on=today)
        if reps:
            messages.success(request, ngettext("Good — %(name)s stays. You'll be asked again in three months.",
                                               "Good — all %(n)s stay. You'll be asked again in three months.", len(reps)) % {
                "name": reps[0].label, "n": len(reps)})
    return redirect(reverse("card_repeats") + "#rp-check")


@login_required
@require_POST
def repeat_yearly_view(request, rep):
    """Switch to paying yearly: its next charge is the yearly price, then once a year from that day."""
    from . import repeats as rp

    today = _today()
    x = get_object_or_404(CardRepeat.objects.select_related("card"), pk=rep, card__user=request.user, is_active=True)
    reps = list(CardRepeat.objects.filter(card__user=request.user).select_related("card"))
    offer, _other = rp.yearly_offer(x, reps)
    on = None if x.missed_on else rp.next_day(x, today)
    if not offer or x.every == 12 or on is None:
        return redirect(reverse("card_repeats") + f"#rep-{x.pk}")
    if x.usd:
        x.usd = offer
    else:
        x.amount = offer
    x.every, x.start, x.yearly_price = 12, on, None
    x.save(update_fields=["usd", "amount", "every", "start", "yearly_price"])
    messages.success(request, _("%(name)s is yearly now: %(a)s on %(d)s, then once a year. Switch the plan with the provider too.") % {
        "name": x.label, "a": dollars(offer) if x.usd else money(offer), "d": date_format(on, "j M Y")})
    return redirect(reverse("card_repeats") + f"#rep-{x.pk}")


@login_required
def repeats_calendar_view(request):
    """The month, day by day: which repeating purchase is charged when, each card's bill day, and where they bunch up
    just before a bill closes."""
    from . import repeats as rp

    today = _today()
    _make_repeats(request, today, page=True)
    first = today.replace(day=1)
    try:
        y, m = (int(v) for v in (request.GET.get("month") or "").split("-"))
        month = date(y, m, 1)
    except ValueError:
        month = first
    if not rp.month_ok(month, today):              # about a year back or ahead at most
        month = first
    plan = rp.month_plan(request.user, month, today)
    return render(request, "cards/repeats_calendar.html", {"plan": plan, "today": today,
                                                           "back": _next(request, reverse("card_repeats"))})


def _set_on(x, on, today):
    """Resume (`on`) or pause a repeating purchase. Back on: the months it was off aren't entered, and a stop date
    that's passed is dropped (else it would stop again at once). True when that stop date was dropped."""
    x.is_active, ended = on, False
    yesterday = today - timedelta(days=1)                # today, if it's its day, is entered
    if x.hold_until and x.last_made and x.last_made >= today:
        x.last_made = yesterday                          # it was on a break: that break is over (paused, or back on now)
    if on:
        x.last_made, x.missed_on = max(x.last_made or yesterday, yesterday), None
        if x.until and x.until < today:
            x.until, ended = None, True
    else:
        x.missed_on = None
    x.hold_until = None                                  # paused or back on: no timed break any more
    x.save(update_fields=["is_active", "last_made", "missed_on", "until", "hold_until"])
    return ended


@login_required
@require_POST
def repeat_group_view(request):
    """Pause — or resume — every account of one service at once (all the ChatGPT Plus ones)."""
    from .repeats import key_of

    key, on = (request.POST.get("key") or "").strip(), request.POST.get("action") == "resume"
    reps = [r for r in CardRepeat.objects.filter(card__user=request.user, card__is_active=True, is_active=not on) if key_of(r.name) == key]
    today = _today()
    for r in reps:
        _set_on(r, on, today)
    if reps:
        name = reps[0].name
        messages.success(request, (ngettext("%(name)s: %(n)s account is back on, entered for you from its next day.",
                                            "%(name)s: %(n)s accounts are back on, entered for you from their next day.", len(reps)) if on else
                                   ngettext("%(name)s: %(n)s account is paused. Resume it any time.",
                                            "%(name)s: all %(n)s accounts are paused. Resume them any time.", len(reps))) % {"name": name, "n": len(reps)})
        if on:
            _make_repeats(request, today)
    return redirect(reverse("card_repeats") + "#rp-groups")


@login_required
@require_POST
def repeat_trial_view(request, rep):
    """A free trial ending: keep it (it's charged from then on, no more word about the trial) — or you cancelled it (paused)."""
    x = get_object_or_404(CardRepeat, pk=rep, card__user=request.user)
    if request.POST.get("action") == "cancel":
        _set_on(x, False, _today())
        messages.success(request, _("%(name)s is paused — it won't be entered. Delete it if you won't use it again.") % {"name": x.label})
    else:
        when = x.trial_until
        CardRepeat.objects.filter(pk=x.pk).update(trial_until=None)
        messages.success(request, _("Keeping %(name)s: it's entered for you from %(d)s.") % {
            "name": x.label, "d": date_format(when or x.start, "j M")})
    return redirect(reverse("card_repeats") + f"#rep-{x.pk}")


@login_required
@require_POST
def repeat_move_view(request, rep):
    """Charge it to another card from now on — one with dollar room, when its own has too many dollar subscriptions."""
    from .repeats import key_of

    x = get_object_or_404(CardRepeat.objects.select_related("card", "holder"), pk=rep, card__user=request.user)
    to = Card.objects.filter(user=request.user, is_active=True, pk=request.POST.get("card") or 0).first()
    back = reverse("card_repeats") + f"#rep-{x.pk}"
    if to is None or to.pk == x.card_id:
        return redirect(back)
    if x.usd and not to.has_usd:
        messages.error(request, _("%(card)s has no dollar part. Put the amount in taka, or pick a dual-currency card.") % {"card": to})
        return redirect(back)
    if any(key_of(r.name) == key_of(x.name) and r.account.lower() == x.account.lower() for r in CardRepeat.objects.filter(card=to)):
        messages.error(request, _("%(name)s is already on %(card)s.") % {"name": x.label, "card": to})
        return redirect(back)
    old = x.card
    x.card = to
    if x.holder_id and x.holder.card_id != to.pk:          # a family member's add-on card is on the old card
        x.holder = None
    x.save(update_fields=["card", "holder"])
    messages.success(request, _("%(name)s is on %(to)s now, instead of %(old)s. Change the card in its billing settings with the provider too, so the bank charges %(to)s.") % {
        "name": x.label, "to": to.name, "old": old.name})
    return redirect(back)


@login_required
@require_POST
def repeat_skip_view(request, rep):
    """Skip one: the missed one (it wasn't charged after all), or else the next one (a month off) — on from the month after."""
    from .repeats import next_day

    x = get_object_or_404(CardRepeat, pk=rep, card__user=request.user, is_active=True)
    if x.missed_on:
        x.last_made, x.missed_on = x.missed_on, None
        x.save(update_fields=["last_made", "missed_on"])
        messages.success(request, _("Skipped %(name)s for %(m)s.") % {"name": x.label, "m": date_format(x.last_made, "F")})
        _make_repeats(request, _today())
    else:
        skip = next_day(x, _today())
        if skip:
            x.last_made = skip
            x.save(update_fields=["last_made"])
            messages.success(request, _("%(name)s won't be entered on %(d)s. Next: %(next)s.") % {
                "name": x.label, "d": date_format(skip, "j M"), "next": date_format(next_day(x, skip), "j M")})
    return redirect(_next(request, reverse("card_repeats") + f"#rep-{x.pk}"))


@login_required
@require_POST
def repeat_price_view(request, rep):
    """The price changed (Netflix went up): from now on, the amount of the purchase it last entered."""
    from .repeats import new_price

    x = get_object_or_404(CardRepeat.objects.select_related("card"), pk=rep, card__user=request.user)
    last = new_price(x)
    if last is not None:
        if x.usd:
            x.usd = last.usd
        else:
            x.amount = last.amount
        x.save(update_fields=["usd", "amount"])
        messages.success(request, _("%(name)s is %(a)s a month from now on.") % {"name": x.label, "a": dollars(x.usd) if x.usd else money(x.amount)})
    return redirect(_next(request, reverse("card_repeats") + f"#rep-{x.pk}"))


@login_required
@require_POST
def repeat_not_view(request):
    """“Not a subscription”: a purchase that came back a few months running, but isn't monthly — don't suggest it again."""
    from apps.accounts.models import UserProfile

    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    key = (request.POST.get("key") or "").strip()[:200]
    if key and ":" in key:
        no = list(profile.card_not_repeats or [])
        if key not in no:
            no.append(key)
            UserProfile.objects.filter(pk=profile.pk).update(card_not_repeats=no[-300:])
        messages.success(request, _("Got it — %(name)s won't be suggested again.") % {"name": (request.POST.get("name") or "")[:60]})
    return redirect(_next(request, reverse("card_repeats")))


@login_required
@require_POST
def repeat_delete_view(request, rep):
    x = get_object_or_404(CardRepeat, pk=rep, card__user=request.user)
    back = reverse("card_repeats")
    delete_with_undo(request, x, _("Deleted %(name)s. What it entered before stays on the card.") % {"name": x.label}, label=x.label, back_url=back)
    return redirect(back)


def _month(raw, today):
    try:
        y, m = (int(v) for v in (raw or "").split("-"))
        d = date(y, m, 1) if y >= 1990 else today.replace(day=1)          # (the month before year 1 is no date)
    except ValueError:
        return today.replace(day=1)
    return min(d, today.replace(day=1))


@login_required
def family_view(request):
    """Each family member's year on their add-on card: by category, month by month, paid back — to look at or send."""
    today = _today()
    raw = request.GET.get("year", "").strip()
    year = int(raw) if raw.isdigit() and 2000 <= int(raw) <= today.year else rv.first_shown(rv.years(request.user, today), today)
    from . import repeats as rp

    reps = CardRepeat.objects.filter(card__user=request.user, is_active=True).select_related("card", "holder").prefetch_related("share_with", "parts")
    people = rp.per_person(reps)
    return render(request, "cards/family_year.html", {
        "fy": wt.family_year(request.user, year, today), "today": today,
        "people": people if any(p.addon for p in people) else [],
        "has_addons": AddonCard.objects.filter(card__user=request.user).exists(),
        "back": _next(request, reverse("card_dashboard")),
    })


@login_required
def addon_statement_view(request, addon):
    """A family member's month on their add-on card: each purchase, by category, the caps, and settling up."""
    a = get_object_or_404(AddonCard.objects.select_related("card"), pk=addon, card__user=request.user)
    today = _today()
    st = wt.statement(a, _month(request.GET.get("month"), today), today)
    form = AddonSettleForm(user=request.user, initial={"amount": st.left or None, "date": today})
    rows = wt.unsettled(a, today)
    share = st.text()
    from apps.core import contact

    from . import repeats as rp

    plans = rp.plans_of(a) if a.is_active else []
    if plans:                     # their family plans: still using them? (they answer from the link)
        share += "\n\n" + rp.ask_text(a, plans, request.build_absolute_uri(reverse("card_plan_ask", args=[rp.ask_token(a)])))
    many = []                     # every month still to settle (this one too), to settle in one go
    if a.pays_back:
        cur = st if st.is_current else wt.statement(a, today.replace(day=1), today)
        many = sorted(rows + ([(cur.month, cur.left)] if cur.left else []))
    part = sum((p for _r, p in plans), ZERO)
    this = today.replace(day=1)
    from apps.core import promises
    from apps.overview.on_time import score_of

    open_now = max(wt.owed_by(a, today), ZERO) if a.pays_back else ZERO         # every month so far, this one too
    said = promises.open_for(request.user, "family", today).get(a.pk) if open_now else None      # the day they said they'd pay
    owes = wt.Owing(a, rows, said) if rows else None
    ask = min(said.left, open_now) if said and said.left else owes.total if owes else open_now
    return render(request, "cards/addon_statement.html", {
        "score": score_of(request.user, "family", a, today),
        "said": said, "ask": ask, "can_say": open_now > 0 and a.is_active,
        "paid_url": f"{reverse('card_addon_statement', args=[a.pk])}?month={(rows[-1][0] if rows else st.month):%Y-%m}{'#settle-many' if len(many) > 1 else '#settle'}",
        "many": many if len(many) > 1 else [], "many_total": sum((x for _m, x in many), ZERO),
        "plan_part": part if a.pays_back else ZERO, "plans": plans,
        "ahead": [(n, part * n, wt.month_add(first, n - 1)) for first in [wt.ahead_from(a, today)] for n in (1, 2, 3, 6, 12)] if a.pays_back and part else [],
        "ahead_first": wt.ahead_from(a, today),
        "paid_ahead": list(a.settles.filter(month__gt=this).select_related("wallet").order_by("month", "pk")),
        "a": a, "c": a.card, "st": st, "today": today, "form": form, "share": share, "wa": wt.wa_link(share, a.phone),
        "owes": owes if owes and not st.is_current and any(m == st.month for m, _l in rows) else None,
        "owed": wt.owed_by(a, today) if a.settles.exists() else None,      # they do settle up: what's still open, all months
        "back": _next(request, reverse("card_detail", args=[a.card_id]) + "#addons"),
        "here": request.get_full_path(),
        "history": contact.history(a, [(x.date, x.created_at, x.amount, x.note or date_format(x.month, "F Y")) for x in a.settles.all()], today, _("They paid you back")),
    })


@login_required
@require_POST
def addon_settle_view(request, addon):
    a = get_object_or_404(AddonCard.objects.select_related("card"), pk=addon, card__user=request.user)
    month = _month(request.POST.get("month"), _today())
    back = reverse("card_addon_statement", args=[a.pk]) + f"?month={month:%Y-%m}"
    form = AddonSettleForm(request.POST, user=request.user)
    if form.is_valid():
        x = form.save(commit=False)
        x.addon, x.month = a, month
        x.save()
        left = wt.statement(a, month, _today()).left
        text = _("%(name)s paid back %(a)s for %(m)s.") % {"name": a.name, "a": money(x.amount), "m": date_format(month, "F Y")}
        if x.wallet_id:
            text += " " + _("%(w)s goes up by %(a)s.") % {"w": x.wallet.name, "a": money(x.amount)}
        text += " " + (_("%(l)s is still to settle.") % {"l": money(left)} if left else _("All settled."))
        messages.success(request, text)
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect(back)


@login_required
@require_POST
def addon_settle_delete_view(request, settle):
    x = get_object_or_404(AddonSettle.objects.select_related("addon"), pk=settle, addon__card__user=request.user)
    back = reverse("card_addon_statement", args=[x.addon_id]) + f"?month={x.month:%Y-%m}"
    delete_with_undo(request, x, _("Deleted: %(name)s paid back %(a)s.") % {"name": x.addon.name, "a": money(x.amount)},
                     label=f"{x.addon.name} · {money(x.amount)}", back_url=back)
    return redirect(back)


@login_required
@require_POST
def addon_delete_view(request, addon):
    a = get_object_or_404(AddonCard, pk=addon, card__user=request.user)
    c = a.card
    text = _("Deleted %(name)s's add-on card. Their purchases stay on the card, as yours.") % {"name": a.name}
    if a.settles.exists():
        text += " " + _("What they paid back went with it — undo to bring it back.")
    delete_with_undo(request, a, text,
                     label=f"{c} · {a.name}", back_url=reverse("card_detail", args=[c.pk]))
    return redirect(reverse("card_detail", args=[c.pk]) + "#addons")


# ── Every record, on every card ──────────────────────────────────────────────

RECORD_KINDS = (EntryKind.CASH, EntryKind.MERCHANT, EntryKind.SPEND, EntryKind.PAY, EntryKind.CHARGE, EntryKind.REFUND, EntryKind.ADJUST)


def _used_categories(user):
    """The expense categories used on card records (for the filter)."""
    from apps.expense.models import ExpenseCategory

    ids = CardEntry.objects.filter(card__user=user, category__isnull=False).values("category")
    parts = CardSplit.objects.filter(entry__card__user=user, category__isnull=False).values("category")
    return ExpenseCategory.objects.filter(Q(pk__in=ids) | Q(pk__in=parts))


@login_required
def records_view(request):
    """Every record on every card, with filters: card, kind, wallet, dates and words in the note."""
    user = request.user
    _make_repeats(request, _today(), page=True)
    qs = CardEntry.objects.filter(card__user=user).select_related("card", "wallet", "merchant", "from_card", "holder", "category")
    f = {k: (request.GET.get(k) or "").strip() for k in ("card", "kind", "wallet", "start", "end", "q", "holder", "category", "cur")}
    if f["cur"] == "usd":                      # made or paid in dollars (the blue $ USD badge)
        qs = qs.filter(usd__isnull=False, usd_rate__isnull=False)
    elif f["cur"] == "bdt":
        qs = qs.filter(Q(usd__isnull=True) | Q(usd_rate__isnull=True))
    else:
        f["cur"] = ""
    if f["category"].isdigit():                # what it was for
        parts = CardSplit.objects.filter(category_id=f["category"]).values("entry")      # a split purchase with a part for it too
        qs = qs.filter(Q(category_id=f["category"]) | Q(pk__in=parts))
    if f["holder"].isdigit():                  # one family member's add-on card
        qs = qs.filter(holder_id=f["holder"])
    if f["card"].isdigit():
        qs = qs.filter(Q(card_id=f["card"]) | Q(from_card_id=f["card"]))     # bills it paid for another card too
    if f["kind"] in RECORD_KINDS:
        qs = qs.filter(kind=f["kind"])
    if f["wallet"].isdigit():
        qs = qs.filter(wallet_id=f["wallet"])
    from django.utils.dateparse import parse_date
    start, end = parse_date(f["start"]) if f["start"] else None, parse_date(f["end"]) if f["end"] else None
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    if f["q"]:
        qs = qs.filter(Q(note__icontains=f["q"]) | Q(card__name__icontains=f["q"]) | Q(wallet__name__icontains=f["q"]) | Q(merchant__name__icontains=f["q"]))
    own = qs.filter(card_id=f["card"]) if f["card"].isdigit() else qs
    sums = {k: v or ZERO for k, v in own.order_by().values("kind").annotate(t=Sum("amount")).values_list("kind", "t")}
    fees = qs.aggregate(t=Sum("fee"))["t"] or ZERO
    charges = sums.get(EntryKind.CHARGE, ZERO)
    # one card's view: another card's bill it paid is money taken out of it (its fee is in `fees`), not a payment to it
    paid_for_others = (qs.exclude(card_id=f["card"]).aggregate(t=Sum("amount"))["t"] or ZERO) if f["card"].isdigit() else ZERO
    page = Paginator(qs.order_by("-date", "-id").prefetch_related("splits__category"), 40).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    active = {k: v for k, v in f.items() if v}
    wallet_ids = set(CardEntry.objects.filter(card__user=user, wallet__isnull=False).values_list("wallet_id", flat=True))
    any_usd = CardEntry.objects.filter(card__user=user, usd__isnull=False, usd_rate__isnull=False)
    cur_links = []
    if any_usd.exists() or f["cur"]:
        for key, label in (("", _("All")), ("bdt", _("৳ Taka")), ("usd", _("$ Dollars"))):
            q2 = query.copy()
            q2.pop("cur", None)
            if key:
                q2["cur"] = key
            cur_links.append((key, label, "?" + q2.urlencode() if q2 else request.path, f["cur"] == key))
    usd_sums = None
    if f["cur"] == "usd":
        def by(kinds, rows):
            return rows.filter(kind__in=kinds).aggregate(t=Sum("usd"))["t"] or ZERO
        month = _today().replace(day=1)
        mine = any_usd.filter(card_id=f["card"]) if f["card"].isdigit() else any_usd
        usd_sums = {"bought": by((EntryKind.SPEND, EntryKind.CHARGE), own), "back": by((EntryKind.PAY, EntryKind.REFUND), own),
                    "month": by((EntryKind.SPEND, EntryKind.CHARGE), mine.filter(date__gte=month, date__lte=_today())), "month_on": month}
    return render(request, "cards/records.html", {
        "cur_links": cur_links, "usd_sums": usd_sums,
        "page_obj": page, "rows": page.object_list, "pagination_window": _build_pagination_window(page),
        "base_query_string": query.urlencode(), "f": f, "filtered": bool(active),
        "count": page.paginator.count,
        "totals": {"taken": sums.get(EntryKind.CASH, ZERO) + sums.get(EntryKind.MERCHANT, ZERO) + paid_for_others, "spent": sums.get(EntryKind.SPEND, ZERO),
                   "paid": sums.get(EntryKind.PAY, ZERO) + sums.get(EntryKind.REFUND, ZERO), "costs": fees + charges},
        "cards": Card.objects.filter(user=user),
        "wallets": Wallet.objects.filter(Q(pk__in=wallet_ids) | Q(user=user, kind=WalletKind.MOBILE), user=user).order_by(*serials.first("name")),
        "kinds": [(k, EntryKind(k).label) for k in RECORD_KINDS],
        "holders": AddonCard.objects.filter(card__user=user).select_related("card"),
        "categories": _used_categories(user),
        "here": request.get_full_path(),
        "has_any": CardEntry.objects.filter(card__user=user).exists(),
        "active_cards": Card.objects.filter(user=user, is_active=True).exists(),
    })


# ── EMI ──────────────────────────────────────────────────────────────────────

@login_required
def emi_form_view(request, pk=None, emi=None):
    obj = get_object_or_404(EmiPlan, pk=emi, card__user=request.user) if emi else None
    card = obj.card if obj else (_card(request, pk) if pk else None)
    initial = {}
    if not obj:
        initial = {"start": _today(), "months": 12}
        if card:
            initial["card"] = card.pk
            if request.GET.get("amount"):
                initial["amount"] = request.GET["amount"]
            initial["title"] = request.GET.get("title", "")
        for name in ("months", "rate", "fee"):       # from "Merchant or EMI?" (plan_views.emi_compare_view)
            v = _amount(request.GET[name]) if request.GET.get(name) else None
            if v is not None:
                initial[name] = f"{v.normalize():f}"
        initial["flat"] = request.GET.get("flat") == "1"
        initial["new_buy"] = request.GET.get("new") == "1"
    if not Card.objects.filter(user=request.user, is_active=True).exists() and not obj:
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    was, was_card = (obj.start, obj.card_id) if obj else (None, None)
    form = EmiForm(request.POST or None, instance=obj, user=request.user, initial=initial)
    p = None
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:                                         # its fee (and interest billed since) needs room too
            with guard.within([was_card, d["card"]], min(x for x in (was, d["start"]) if x)):
                p = form.save()
        except guard.OverLimit as err:
            p = None
            form.add_error("fee", _("With this EMI's fee and interest, %(card)s would go %(over)s over its limit of %(limit)s. Pay it down first.") % {
                "card": err.card, "over": err.amount, "limit": money(err.card.limit)})
    if p:
        st = sv.emi_state(p, _today())
        messages.success(request, _("EMI saved: %(each)s a month for %(n)s months, from the bill of %(first)s.") % {
            "each": money(st.each), "n": p.months, "first": st.rows[0].date.strftime("%d %b %Y")})
        return redirect("card_emi_detail", emi=p.pk)
    return render(request, "cards/emi_form.html", {
        "form": form, "obj": obj, "card": card,
        "title": _("Edit EMI") if obj else _("Turn into EMI"),
        "back": reverse("card_emi_detail", args=[obj.pk]) if obj else reverse("card_detail", args=[card.pk]) if card else reverse("card_dashboard"),
    })


@login_required
def emi_detail_view(request, emi):
    """One EMI: each month's installment, what's paid and left, whether paying it off early would save (?fee=: the bank's % for
    that, on what's left), and paying it off early."""
    from apps.accounts.models import UserProfile

    p = get_object_or_404(EmiPlan.objects.select_related("card"), pk=emi, card__user=request.user)
    today = _today()
    st, early, pct = sv.emi_state(p, today), None, request.GET.get("fee", "").replace("%", "").strip()
    if not st.done:
        rate = _amount(pct)
        if rate is None or rate > 20:
            messages.error(request, _("Enter a %% from 0 to 20, like 1.") % {})
            rate, pct = ZERO, ""
        profile, _created = UserProfile.objects.get_or_create(user=request.user)
        early = ec.pay_off(pl.prepare(request.user, today), pl.saved(profile, today), st, sv.q(st.left * rate / 100))
    return render(request, "cards/emi_detail.html", {
        "p": p, "c": p.card, "st": st, "early": early, "pct": pct,
        "payoff": PayOffForm(emi=p, initial={"closed_on": today, "close_fee": early.fee if early and early.fee else None}) if not p.closed_on else None,
        "paid": sum((r.total for r in st.billed), ZERO),
        "total": sum((r.total for r in st.rows), ZERO),
        "back": _next(request, reverse("card_detail", args=[p.card_id]) + "?tab=emis"),
    })


@login_required
@require_POST
def emi_payoff_view(request, emi):
    p = get_object_or_404(EmiPlan, pk=emi, card__user=request.user)
    if "reopen" in request.POST:
        try:                                         # the interest still to come needs its room again
            with guard.within([p.card_id], p.closed_on or p.start):
                p.closed_on, p.close_fee = None, 0
                p.save(update_fields=["closed_on", "close_fee"])
        except guard.OverLimit as err:
            messages.error(request, _("Not undone: with its interest back, %(card)s would go %(over)s over its limit.") % {"card": err.card, "over": err.amount})
            return redirect("card_emi_detail", emi=p.pk)
        messages.success(request, _("The EMI runs again."))
        return redirect("card_emi_detail", emi=p.pk)
    form = PayOffForm(request.POST, emi=p)
    if not form.is_valid():
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
        return redirect("card_emi_detail", emi=p.pk)
    try:
        with guard.within([p.card_id], form.cleaned_data["closed_on"]):
            p.closed_on, p.close_fee = form.cleaned_data["closed_on"], form.cleaned_data["close_fee"]
            p.save(update_fields=["closed_on", "close_fee"])
    except guard.OverLimit as err:
        messages.error(request, _("With that fee, %(card)s would go %(over)s over its limit of %(limit)s. Pay it down first.") % {
            "card": err.card, "over": err.amount, "limit": money(err.card.limit)})
        return redirect("card_emi_detail", emi=p.pk)
    st = sv.emi_state(p, _today())
    rest = p.amount - sum((r.principal for r in st.billed), ZERO)
    messages.success(request, _("EMI paid off early. The %(rest)s left goes on the next bill — pay it with the bill.") % {"rest": money(rest + p.close_fee)})
    return redirect("card_emi_detail", emi=p.pk)


@login_required
@require_POST
def emi_delete_view(request, emi):
    p = get_object_or_404(EmiPlan, pk=emi, card__user=request.user)
    card_id = p.card_id
    delete_with_undo(request, p, _("EMI deleted: %(title)s.") % {"title": p.title}, label=f"{p.card} · EMI · {p.title}",
                     back_url=reverse("card_detail", args=[card_id]))
    back = _next(request, reverse("card_detail", args=[card_id]) + "?tab=emis")
    if f"/emi/{emi}/" in back:
        back = reverse("card_detail", args=[card_id]) + "?tab=emis"
    return redirect(back)


# ── Mobile banking ───────────────────────────────────────────────────────────

def _mfs_rows(user, today):
    rows, book = sv.mfs_rows(user, today), chg.Book(user)
    for r in rows:
        r.set_charges(book, today)
    return rows


@login_required
def mfs_view(request):
    today = _today()
    rows = _mfs_rows(request.user, today)
    return render(request, "cards/mfs.html", {
        "rows": rows, "today": today,
        "received": sum((r.received for r in rows), ZERO), "paid": sum((r.paid for r in rows), ZERO),
        "fees": sum((r.fees_total for r in rows), ZERO),
    })


@login_required
def mfs_detail_view(request, wallet):
    w = get_object_or_404(Wallet, pk=wallet, user=request.user)
    today = _today()
    row = sv.mfs_rows(request.user, today, only=w)[0]
    fees = sv.fees_for(w)
    form = MfsFeesForm(request.POST or None, instance=fees)
    row.set_charges(chg.Book(request.user), today, chg.limits(request.user, today).get(w.pk))
    if request.method == "POST" and form.is_valid():
        f = form.save(commit=False)
        f.wallet = w
        f.save()
        chg.follow(f)
        messages.success(request, _("Charges saved for %(name)s.") % {"name": w.name})
        return redirect(_next(request, reverse("card_mfs_detail", args=[w.pk])))
    month = today.replace(day=1)
    entries = Paginator(sorted(row.entries, key=lambda x: (x.date, x.pk), reverse=True), 30).get_page(request.GET.get("page"))
    return render(request, "cards/mfs_detail.html", {
        "w": w, "row": row, "form": form, "today": today,
        "entries": entries.object_list, "page_obj": entries, "pagination_window": _build_pagination_window(entries), "base_query_string": "",
        "month_in": sum((x.amount for x in row.entries if x.kind == EntryKind.CASH and x.date >= month), ZERO),
        "month_out": sum((x.amount for x in row.entries if x.kind == EntryKind.PAY and x.date >= month), ZERO),
        "month_fees": sum((x.fee for x in row.entries if x.date >= month), ZERO),
        "cards": list(row.by_card.values()), "links": _links(request.user, w),
    })


def _links(user, w):
    """The person's cards against this wallet: linked just now (only a little goes at first), used before, or not yet."""
    if w.kind != WalletKind.MOBILE:
        return []
    fresh, pairs = chg.new_links(user), chg.used_pairs(user)
    return [{"card": c, "fresh": fresh.get((c.pk, w.pk)), "used": (c.pk, w.pk) in pairs}
            for c in Card.objects.filter(user=user, is_active=True, close_asked__isnull=True, lost_on__isnull=True).order_by(*serials.first("name"))]


@login_required
@require_POST
def mfs_link_view(request, wallet):
    """"I've just linked it": the moment a card was added to a wallet, now or a time you pick — or taken back."""
    w = get_object_or_404(Wallet, pk=wallet, user=request.user, kind=WalletKind.MOBILE)
    c = get_object_or_404(Card, pk=request.POST.get("card") if (request.POST.get("card") or "").isdigit() else 0, user=request.user)
    back = redirect(_next(request, reverse("card_mfs_detail", args=[w.pk]) + "#links"))
    if request.POST.get("action") == "remove":
        MfsLink.objects.filter(card=c, wallet=w).delete()
        messages.success(request, _("Taken back: %(c)s and %(w)s aren't marked as just linked.") % {"c": c.name, "w": w.name})
        return back
    at = timezone.now()
    if request.POST.get("at"):
        try:
            at = timezone.make_aware(datetime.fromisoformat(request.POST["at"][:16]))
        except ValueError:
            messages.error(request, _("Pick the day and time you linked it."))
            return back
        if at > timezone.now() or at.year < 2020:
            messages.error(request, _("That time is still to come. Pick when you linked it."))
            return back
    _link(request, c, w, at)
    return back


def _link(request, c, w, at):
    MfsLink.objects.update_or_create(card=c, wallet=w, defaults={"linked_at": at})
    now = chg.new_links(request.user).get((c.pk, w.pk))
    names = {"c": c.name, "w": w.name}
    if now:
        messages.success(request, _("Noted: up to %(a)s from %(c)s to %(w)s until %(t)s, then the full amount. You're told when it's time.") % {
            **names, "a": money(now.limit), "t": now.opens_text})
    else:
        messages.success(request, _("Noted: %(c)s is linked to %(w)s.") % names)


@login_required
def mfs_add_view(request):
    """A new mobile banking wallet (Upay, mCash…) and its charges in one go."""
    from apps.wallets.forms import WalletForm

    form = WalletForm(request.POST or None, user=request.user, initial={"kind": WalletKind.MOBILE})
    fees = MfsFeesForm(request.POST or None, prefix="fees")
    if request.method == "POST" and form.is_valid() and fees.is_valid():
        with transaction.atomic():
            w = form.save(commit=False)
            w.user = request.user
            w.save()
            f = fees.save(commit=False)
            f.wallet = w
            f.save()
        messages.success(request, _("Added %(name)s.") % {"name": w.name})
        return redirect("card_mfs_detail", wallet=w.pk)
    return render(request, "cards/mfs_add.html", {"form": form, "fees": fees, "back": reverse("card_mfs"),
                                                  "title": _("Add mobile banking")})


@login_required
def mfs_edit_view(request, wallet):
    """Change a mobile banking wallet — its name, number, what it held at the start — and its charges, in one form."""
    from apps.wallets.forms import WalletForm

    w = get_object_or_404(Wallet, pk=wallet, user=request.user)
    form = WalletForm(request.POST or None, instance=w, user=request.user)
    fees = MfsFeesForm(request.POST or None, instance=sv.fees_for(w), prefix="fees")
    if request.method == "POST" and form.is_valid() and fees.is_valid():
        with transaction.atomic():
            w = form.save()
            if w.is_default:
                Wallet.objects.filter(user=request.user, is_default=True).exclude(pk=w.pk).update(is_default=False)
            f = fees.save(commit=False)
            f.wallet = w
            f.save()
            chg.follow(f)
        messages.success(request, _("Saved: %(name)s.") % {"name": w.name})
        return redirect(_next(request, reverse("card_mfs_detail", args=[w.pk])))
    return render(request, "cards/mfs_add.html", {"form": form, "fees": fees, "obj": w, "title": _("Edit %(name)s") % {"name": w.name},
                                                  "back": _next(request, reverse("card_mfs_detail", args=[w.pk]))})


@login_required
@require_POST
def mfs_toggle_view(request, wallet):
    w = get_object_or_404(Wallet, pk=wallet, user=request.user)
    w.is_active = not w.is_active
    if not w.is_active:
        w.is_default = False
    w.save(update_fields=["is_active", "is_default"])
    messages.success(request, (_("%(name)s is in use again.") if w.is_active else _("%(name)s is no longer offered for new entries.")) % {"name": w.name})
    return redirect(_next(request, reverse("card_mfs_detail", args=[w.pk])))


@login_required
@require_POST
def mfs_delete_view(request, wallet):
    w = get_object_or_404(Wallet, pk=wallet, user=request.user)
    delete_with_undo(request, w, _("Deleted: %(name)s. Card records that used it are kept, without a wallet.") % {"name": w.name},
                     label=w.name, back_url=reverse("card_mfs_detail", args=[w.pk]))
    return redirect("card_mfs")


# ── Merchants: card → merchant (QR) → money back ────────────────────────────

def _merchant(request, pk):
    return get_object_or_404(Merchant, pk=pk, user=request.user)


MERCHANT_SORTS = {
    "owed": gettext_lazy("Owes the most"),
    "soon": gettext_lazy("Needed soonest"),
    "recent": gettext_lazy("Used last"),
    "name": gettext_lazy("Name, A to Z"),
}


def _merchant_filter(request, rows):
    """The merchant list as asked for: which ones, in what order, and a name or phone. Ones you stopped using are out of the way
    under their own tab — except while money is still between you: that must never be out of sight. The order is remembered."""
    def settled(r):
        return not r.merchant.is_active and abs(r.owed) < 1

    shows = {
        "": [r for r in rows if not settled(r)],
        "owes": [r for r in rows if r.owed >= 1],
        "late": [r for r in rows if r.late],
        "stopped": [r for r in rows if not r.merchant.is_active],
    }
    show = request.GET.get("show", "")
    show = show if show in shows else ""
    sorts = {**(dict([serials.BY_NUMBER]) if any(r.merchant.serial for r in rows) else {}), **MERCHANT_SORTS}
    usual = next(iter(sorts))
    sort = request.GET.get("sort") or request.session.get("merchant_sort")
    sort = sort if sort in sorts else usual
    if request.session.get("merchant_sort", usual) != sort:
        request.session["merchant_sort"] = sort
    q = " ".join(request.GET.get("q", "").split())
    out = shows[show]
    if q:                                         # a name or phone looks through all of them, stopped ones too
        low, digits = q.lower(), "".join(str(int(c)) for c in q if c.isdecimal())     # (০১৭ is 017)
        digits = digits[2:] if digits.startswith("880") else digits                   # (with or without the country code)
        out = [r for r in rows if low in r.merchant.name.lower() or low in (r.merchant.note or "").lower()
               or (len(digits) >= 3 and digits in "".join(c for c in r.merchant.phone if c.isdecimal()))]
    far, old = date.max, date.min
    keys = {"serial": lambda r: serials.order_key(r.merchant), "soon": lambda r: (r.owed < 1, r.needed_by or far, -r.owed), "name": lambda r: r.merchant.name.lower(),
            "recent": lambda r: (-(r.last or old).toordinal(), r.merchant.name.lower())}
    if sort in keys:                              # (they come sorted by what they owe)
        out = sorted(out, key=keys[sort])
    tabs = [{"key": k, "name": name, "n": len(shows[k]), "on": k == show and not q} for k, name in (
        ("", pgettext("card list", "In use")), ("owes", _("Owe you")), ("late", _("Late")), ("stopped", _("Stopped")))
        if not k or shows[k] or k == show]
    query = urlencode([(k, v) for k, v in (("show", "" if q else show), ("q", q)) if v])
    return {"rows": out, "show": show, "sort": sort, "q": q, "tabs": tabs, "sorts": list(sorts.items()), "query": query,
            "hidden": 0 if show or q else sum(1 for r in rows if settled(r)), "find": len(rows) > 5 or bool(q), "tools": len(rows) > 1}


@login_required
def merchants_view(request):
    today = _today()
    rows = sv.merchant_rows(request.user, today)
    turned = tr.turns(rows, today, getattr(getattr(request.user, "profile", None), "card_plan", None))
    said, levels = pr.promises(rows), rk.levels(rows)
    for r in rows:
        r.turn = turned.get(r.merchant.pk)           # how long they take to give the money back
        r.promise = next((p for p in said if p.merchant.pk == r.merchant.pk), None)      # …and when they said they would
        r.level = levels.get(r.merchant.pk)          # …and how near your limit for them (risk.py)
        r.late = r.owed >= 1 and ((r.days is not None and r.days < 0) or bool(r.promise and r.promise.over))
    f = _merchant_filter(request, rows)
    page = Paginator(f["rows"], 30).get_page(request.GET.get("page"))
    for r in page.object_list:
        r.nudge = _nudge(request, r)
        r.reminded_days = (today - r.merchant.reminded_on).days if r.merchant.reminded_on else None
    return render(request, "cards/merchants.html", {
        "owers": sum(1 for r in rows if r.owed >= 1),
        "rows": page.object_list, "today": today, "count": len(rows), "f": f,
        "page_obj": page, "pagination_window": _build_pagination_window(page), "base_query_string": f["query"],
        "owed": sum((max(r.owed, ZERO) for r in rows), ZERO),
        "given": sum((r.given for r in rows), ZERO), "cut": sum((r.cut for r in rows), ZERO), "overs": [x for x in levels.values() if x.over >= 1],
        "has_cards": Card.objects.filter(user=request.user, is_active=True).exists(),
    })


@login_required
def merchant_detail_view(request, merchant):
    from apps.accounts.models import ServerSettings

    m = _merchant(request, merchant)
    today = _today()
    row = sv.merchant_rows(request.user, today, only=m)[0]
    data = getattr(getattr(request.user, "profile", None), "card_plan", None)
    turned, records = tr.turns([row], today, data), pl.merchant_record(sv.states(request.user, today), today)
    words = ch.words([row], timezone.now(), records, data)
    option = next((o for o in pl.merchant_options(request.user, records, turned, words) if o.merchant.pk == m.pk), None)
    page = Paginator(row.moves, 30).get_page(request.GET.get("page"))
    card = next((c for c in rc.year(request.user, today.year, timezone.now(), records=records, data=data) if c.merchant.pk == m.pk), None)
    return render(request, "cards/merchant_detail.html", {
        "m": m, "row": row, "today": today,
        "record": records.get(m.pk),     # on time / late paying your bills
        "turn": turned.get(m.pk), "lead": pl.lead_of(m.pk, records, turned, words), "option": option, "told_you": clm.told(m),      # how long they take to give the money back, and what the plan makes of both
        "nudge": _nudge(request, row),
        "remind": _remind(request), "claims": _claims(request.user, [row]), "rest": _rest(request), "their_page": _their_page(request, m, row),
        "over": lc.over(m), "limit": _limit(request.user, m, row, today),
        "card": card, "ask": lc.lowers(request.user, [card], today).get(m.pk) if card else None,
        "cash_late": pl.cash_late(data, m.name, today),   # cash handed back late
        "moves": page.object_list, "page_obj": page, "pagination_window": _build_pagination_window(page), "base_query_string": "",
        "days": (row.needed_by - today).days if row.needed_by else None,
        "has_cards": Card.objects.filter(user=request.user, is_active=True).exists(),
        "here": reverse("card_merchant_detail", args=[m.pk]),
        "told": pr.told_text(request.user, m), "min_day": today, "usual_time": f"{ServerSettings.current().promise_hour:02d}:00",
        "history": _contacts(row, today),
        "open": _open_money(row, today), "mail": _merchant_mail(row, today), "txt": _merchant_text(row, today),
    })


def _contacts(row, today):
    """"Reminders and payments" for their page: yours, the ones the app sent by itself, and what came back."""
    from apps.core import contact

    m, extra = row.merchant, []
    for sent, icon, words in ((m.mail_sent, "mail", _("The app emailed them a reminder")), (m.text_sent, "chat", _("The app texted them a reminder"))):
        for key, day in (sent or {}).items():
            if day := _iso(day):
                extra.append(contact.Line(day, icon, "info", _("The app sent them the month's statement") if key.startswith("statement:") else words))
    paid = [(mv["date"], mv["obj"].created_at, -mv["amount"], _("Paid your %(c)s bill") % {"c": mv["obj"].card.name} if mv["kind"] == "bill" else mv["obj"].note)
            for mv in row.moves if mv["kind"] in ("back", "bill")]
    return contact.history(m, paid, today, _("They gave money back"), extra)


def _limit(user, m, row, today):
    """The most they should hold, for their page: what they hold against it, the most they've held in a year, and the most the plan would
    put with them."""
    if not m.is_active and row.owed < 1:
        return None
    most, since = rk.usual()[0], today - timedelta(days=365)
    plan = _plan_now(user, today) if m.is_active else None
    top = max((mv["balance"] for mv in row.moves if mv["date"] >= since), default=ZERO)
    peak = rk.peak(plan, m.pk)
    limit = rk.limit_of(m, most)
    return {"level": rk.level(row), "most": limit, "own": m.hold_most is not None, "usual": most, "top": top if top >= 1 else None,
            "peak": peak if peak and peak[0] >= max(row.owed, ZERO) + 1 else None, "peak_over": bool(peak and limit > 0 and peak[0] >= limit + 1)}


def _their_page(request, m, row):
    """Their own page (claims.py), to send them: None when the admin turned it off."""
    from apps.accounts.models import ServerSettings

    if not ServerSettings.current().claim_link or not m.is_active:
        return None
    url = clm.link(m, request.build_absolute_uri("/"))
    text = _("Hi %(m)s, here's a page for my money with you. Tap “I've given it” there when you've given it: %(url)s") % {"m": m.name, "url": url}
    return {"on": m.link_on, "url": url, "wa": wt.wa_link(text, m.phone) if url else ""}


@dataclasses.dataclass
class _Held:
    """Payments of one day on one card, given back at one time: one line on the merchant's page."""
    items: list                # [services.OpenMoney]

    def __getattr__(self, name):          # the card, the bill, the days: the same for all of them
        if name == "items":
            raise AttributeError(name)
        return getattr(self.items[0], name)

    @property
    def left(self):
        return sum((o.left for o in self.items), ZERO)


def _open_money(row, today):
    """The payments a merchant still holds money of, with how near each is ([_Held] + left_days, tone)."""
    together = {}
    for o in sv.merchant_open(row) if row.owed > 0 else []:
        together.setdefault((o.entry.date, o.entry.card_id, o.entry.back_at), []).append(o)
    out = [_Held(items) for items in together.values()]
    for o in out:
        o.left_days = (o.needed_by - today).days
        o.late_days = -o.left_days
        o.tone = "critical" if o.left_days < 0 else "warn" if o.left_days <= 3 else "info"
        o.missed = o.entry.back_at is not None and o.entry.back_at <= timezone.now()       # the time they said is over
    return out


def _merchant_mail(row, today):
    from . import merchant_mail as mm

    m = row.merchant
    statement = _iso(max([v for k, v in (m.mail_sent or {}).items() if k.startswith("statement:")], default=None))
    return {"on": mm.can_email(m), "plan": mm.plan_text(row, today), "last": _iso(mm.last_sent(m)),
            "monthly": mm.next_statement(today, m), "own_day": m.statement_day is not None, "statement_last": statement}


def _merchant_text(row, today):
    """Their reminders by SMS or WhatsApp, for the merchant's page. None: the admin hasn't turned either on."""
    from apps.core import texting

    from . import merchant_mail as mm
    from . import merchant_text as mt

    m, ways = row.merchant, texting.ways()
    if not ways:
        return None
    on = mt.can_text(m, ways)
    shown = mt.words(row.merchant.user, row, mm.Step("", "before", 1)) if on and m.text_via == texting.SMS and row.owed > 0 and row.needed_by else ""
    return {"on": on, "via": m.get_text_via_display(), "last": _iso(mt.last_sent(m)), "text": shown, "parts": texting.parts(shown) if shown else 0}


@login_required
@require_POST
def promise_view(request, merchant):
    """"They'll give it back on…": the day and time a merchant said (promise.py), for one payment (`entry`) or all they still hold.
    `clear`: no time any more."""
    m, today = _merchant(request, merchant), _today()
    back = _next(request, reverse("card_merchant_detail", args=[m.pk]) + "#reminders")
    row = sv.merchant_rows(request.user, today, only=m)[0]
    entries = [o.entry for o in sv.merchant_open(row)] if row.owed >= 1 else []
    picked = {int(x) for x in request.POST.getlist("entry") if x.isdecimal()}
    if picked:
        entries = [e for e in entries if e.pk in picked]
    if not entries:
        messages.info(request, _("%(m)s doesn't hold that money any more.") % {"m": m.name})
        return redirect(back)
    if request.POST.get("clear"):
        pr.set_time(entries, None)
        messages.success(request, _("OK: no give-back time for %(m)s now.") % {"m": m.name})
        return redirect(back)
    try:
        quick = request.POST.get("in", "")                       # "tomorrow", "in 2 days"
        day = today + timedelta(days=int(quick)) if quick in ("1", "2", "3", "7") else date.fromisoformat(request.POST.get("day") or "")
        clock = time.fromisoformat(request.POST["time"]) if request.POST.get("time") else None
        at = pr.moment(day, clock.replace(tzinfo=None) if clock else None)
    except (ValueError, OverflowError):
        messages.error(request, _("Pick the day they'll give it back."))
        return redirect(back)
    first = min(entries, key=lambda e: e.date)
    if why := pr.problem(at, first.date, first.taken_at):
        messages.error(request, why)
        return redirect(back)
    from apps.accounts.models import UserProfile

    pr.set_time(entries, at)
    MerchantClaim.objects.filter(merchant=m, status=MerchantClaim.OPEN, amount=0).update(status=MerchantClaim.YES, answered_at=timezone.now())      # they'd asked for more time
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    if m.name in ((profile.card_plan or {}).get("back_quiet") or {}):
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=om.asked_again(profile.card_plan, m))
    messages.success(request, (_("%(m)s gives the money back on %(t)s.") % {"m": m.name, "t": pr.when_text(at)} + " " + pr.told_text(request.user, m)).strip())
    for p in pr.promises(sv.merchant_rows(request.user, today, only=m)):
        if p.at == at:
            _too_late_word(request, p)
    return redirect(back)


@login_required
@require_POST
def merchant_text_view(request, merchant):
    """"Send it now" by SMS or WhatsApp: the message they get on the days before."""
    from apps.core.ratelimit import mail_blocked

    from . import merchant_text as mt

    m = _merchant(request, merchant)
    back = redirect(reverse("card_merchant_detail", args=[m.pk]) + "#reminders")
    if not mt.can_text(m) or mail_blocked(request):
        return back
    r = mt.send_now(request.user, sv.merchant_rows(request.user, _today(), only=m)[0], _today())
    if r is None:
        messages.info(request, _("%(m)s doesn't hold any of your money now — nothing to remind them of.") % {"m": m.name})
    elif r.ok:
        messages.success(request, _("%(via)s sent to %(m)s.") % {"via": m.get_text_via_display(), "m": m.name} if not r.unsure else r.error)
    else:
        messages.error(request, _("It didn't go: %(why)s") % {"why": r.error})
    return back


def _iso(s):
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


@login_required
@require_POST
def merchant_statement_sent_view(request, merchant):
    """"I've sent it": a merchant without an email got this month's statement by WhatsApp."""
    from . import merchant_mail as mm

    m = _merchant(request, merchant)
    mm.mark_sent(m, _today())
    messages.success(request, _("Noted: %(m)s has this month's statement.") % {"m": m.name})
    return redirect(_next(request, reverse("card_merchant_detail", args=[m.pk])))


@login_required
@require_POST
def merchant_mail_view(request, merchant):
    """"Email a reminder now": the same email the merchant gets on the days before, sent this minute."""
    from . import merchant_mail as mm

    from apps.core.ratelimit import mail_blocked

    m = _merchant(request, merchant)
    if mail_blocked(request):
        return redirect(reverse("card_merchant_detail", args=[m.pk]) + "#reminders")
    row = sv.merchant_rows(request.user, _today(), only=m)[0]
    result = mm.send_now(request.user, row, _today())
    if result == "sent":
        messages.success(request, _("Emailed %(m)s at %(e)s — you got a copy.") % {"m": m.name, "e": m.email})
    elif result == "nothing":
        messages.info(request, _("%(m)s doesn't hold any of your money now — nothing to remind them of.") % {"m": m.name})
    elif result == "no-email":
        messages.error(request, _("Add %(m)s's email first.") % {"m": m.name})
    else:
        messages.error(request, _("The email couldn't be sent just now. Try again in a little while."))
    return redirect(reverse("card_merchant_detail", args=[m.pk]) + "#reminders")


@login_required
def merchant_export_view(request, merchant):
    """The merchant's statement as a PDF or Excel file (?export=pdf|xlsx; ?sign=1… a place to sign)."""
    from apps.core.exports import respond, signature_from

    from . import statements

    m = _merchant(request, merchant)
    row = sv.merchant_rows(request.user, _today(), only=m)[0]
    report = statements.merchant_report(request.user, row, _today())
    report.signature = signature_from(request, report.prepared_for)
    return respond(report, "xlsx" if request.GET.get("export") == "xlsx" else "pdf", request)


@login_required
@require_POST
def merchant_statement_mail_view(request, merchant):
    """"Email the statement": the merchant gets their statement as a PDF (in Bangla), you get a copy."""
    from . import merchant_mail as mm

    from apps.core.ratelimit import mail_blocked

    m = _merchant(request, merchant)
    if mail_blocked(request):
        return redirect(reverse("card_merchant_detail", args=[m.pk]) + "#reminders")
    row = sv.merchant_rows(request.user, _today(), only=m)[0]
    result = mm.send_statement(request.user, row, _today())
    if result == "sent":
        messages.success(request, _("Statement emailed to %(m)s at %(e)s — you got a copy.") % {"m": m.name, "e": m.email})
    elif result == "no-email":
        messages.error(request, _("Add %(m)s's email first.") % {"m": m.name})
    else:
        messages.error(request, _("The email couldn't be sent just now. Try again in a little while."))
    return redirect(reverse("card_merchant_detail", args=[m.pk]) + "#reminders")


@login_required
def card_export_view(request, pk):
    """A card's bill (?bill=2027-01-06) or its whole history as a PDF or Excel file."""
    from apps.core.exports import respond, signature_from

    from . import statements

    c = _card(request, pk)
    today = _today()
    st = sv.card_state(c, today)
    bill = None
    if request.GET.get("bill"):
        try:
            day = date.fromisoformat(request.GET["bill"])
        except ValueError:
            raise Http404
        bill = next((b for b in st.bills if b.date == day), None)
        if bill is None:
            raise Http404
    report = statements.card_report(request.user, c, st, today, bill)
    report.signature = signature_from(request, report.prepared_for)
    return respond(report, "xlsx" if request.GET.get("export") == "xlsx" else "pdf", request)


MERCHANT_FIRST = ("name", "fee_rate", "phone")          # enough to begin with; the rest waits under "More"


@login_required
def merchant_form_view(request, merchant=None):
    obj = _merchant(request, merchant) if merchant else None
    form = MerchantForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        m = form.save(commit=False)
        m.user = request.user
        if obj and "fee_rate" in form.changed_data:
            m.cut_from = timezone.now()                      # a new cut: from now on it's this one, not the last one they took
            if not m.promised:
                m.cut_next = m.cut_next_from = None          # (one promised before, and begun, is over)
        m.save()
        messages.success(request, _("Saved: %(name)s.") % {"name": m.name})
        return redirect(_next(request, reverse("card_merchant_detail", args=[m.pk])))
    return render(request, "cards/merchant_form.html", {
        "form": form, "obj": obj,
        "title": _("Edit %(name)s") % {"name": obj.name} if obj else _("Add a merchant"),
        "back": _next(request, reverse("card_merchant_detail", args=[obj.pk]) if obj else reverse("card_merchants")),
        "first": [form[n] for n in MERCHANT_FIRST], "rest": (rest := [f for f in form if f.name not in MERCHANT_FIRST]),
        "rest_open": bool(obj) or any(f.errors for f in rest),
    })


@login_required
@require_POST
def merchant_toggle_view(request, merchant):
    m = _merchant(request, merchant)
    m.is_active = not m.is_active
    m.save(update_fields=["is_active"])
    messages.success(request, (_("%(name)s is in use again.") if m.is_active else _("%(name)s is no longer offered for new entries.")) % {"name": m.name})
    return redirect(_next(request, reverse("card_merchant_detail", args=[m.pk])))


@login_required
@require_POST
def merchant_delete_view(request, merchant):
    m = _merchant(request, merchant)
    delete_with_undo(request, m, _("Deleted: %(name)s, with the money they gave back. Card payments to them stay on the cards.") % {"name": m.name},
                     label=m.name, back_url=reverse("card_merchant_detail", args=[m.pk]))
    return redirect("card_merchants")


def _return_start(request, today):
    """What the "Money back" form opens with, for a new one: (initial, the merchant or None)."""
    initial = {"date": today}
    m = Merchant.objects.filter(pk=request.GET.get("merchant"), user=request.user).first() if request.GET.get("merchant", "").isdigit() else None
    if m is None:                                 # only one holds your money: it's them
        holding = [r for r in sv.merchant_rows(request.user, today) if r.owed > 0]
        if len(holding) == 1:
            m = holding[0].merchant
    if m:
        initial["merchant"] = m.pk
        owed = sv.merchant_owed(m, today)
        if owed > 0:
            part = _amount(request.GET.get("amount"))            # one payment's money, from the list of what's coming back
            initial["amount"] = part if part and part < owed else owed
    # Where it went the last time they gave some back, else the last time anyone did, else cash in hand, else the only wallet there is
    wallets = Wallet.objects.filter(user=request.user, is_active=True)
    before = MerchantReturn.objects.filter(merchant__user=request.user, wallet__in=wallets).order_by("-date", "-pk")
    last = (before.filter(merchant=m).first() if m else None) or before.first()
    into = last.wallet if last else wallets.filter(kind=WalletKind.CASH).first() or (wallets.first() if len(wallets) == 1 else None)
    if into:
        initial["wallet"] = into.pk
    if (keep := request.GET.get("keep", "")).isdecimal() or keep == "any":        # from a bill's step in the pay plan
        initial["keep"] = keep
    return initial, m


@login_required
def return_form_view(request, pk=None):
    """Money a merchant gave back: into cash in hand, a bank / debit card or bKash."""
    obj = get_object_or_404(MerchantReturn, pk=pk, merchant__user=request.user) if pk else None
    today = _today()
    initial, m = ({}, None) if obj else _return_start(request, today)         # changing one: what's saved stays as it is
    form = MerchantReturnForm(request.POST or None, instance=obj, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        b = form.save()
        hd.count_again(request.user, b)
        sv.keep_paisa(b.merchant, today)             # a round amount back: the paisa they kept are their cut
        left = sv.merchant_owed(b.merchant, today)
        msg = (_("%(amount)s from %(merchant)s into %(wallet)s.") % {"amount": money(b.amount), "merchant": b.merchant, "wallet": b.wallet} if b.wallet else
               _("Written down: %(a)s from %(m)s, used already.") % {"a": money(b.amount), "m": b.merchant})
        if left > 0:
            msg += " " + _("They still owe you %(left)s.") % {"left": money(left)}
        elif left == 0:
            msg += " " + _("All settled — they owe you nothing now.")
        else:
            msg += " " + _("That's %(extra)s more than they owed — you owe them that now.") % {"extra": money(-left)}
        messages.success(request, msg + _kept_word(b))
        if obj is None:
            _ask_rest(request, b.merchant)
        return redirect(_next(request, reverse("card_merchant_detail", args=[b.merchant_id])))
    owed = {str(r.merchant.pk): float(r.owed) for r in sv.merchant_rows(request.user, today)}
    if obj:                                     # editing: what they'd owe without this one
        owed[str(obj.merchant_id)] = owed.get(str(obj.merchant_id), 0.0) + float(obj.amount)
    return render(request, "cards/return_form.html", {
        "form": form, "obj": obj, "owed": owed, "keeps": hd.keep_rows(sv.states(request.user, today), obj.for_card_id if obj else None),
        "no_merchants": not Merchant.objects.filter(user=request.user, is_active=True).exists(),
        "title": _("Edit money back") if obj else _("Money back from a merchant"),
        "back": _next(request, reverse("card_merchant_detail", args=[obj.merchant_id]) if obj else (reverse("card_merchant_detail", args=[m.pk]) if m else reverse("card_merchants"))),
        "next": back_to(request, request.POST.get("next") or request.GET.get("next"), ""),
    })


@login_required
@require_POST
def return_delete_view(request, pk):
    b = get_object_or_404(MerchantReturn, pk=pk, merchant__user=request.user)
    mid = b.merchant_id
    delete_with_undo(request, b, _("Deleted: %(amount)s back from %(merchant)s.") % {"amount": money(b.amount), "merchant": b.merchant},
                     label=f"{b.merchant} · {money(b.amount)}", back_url=reverse("card_merchant_detail", args=[mid]))
    return redirect("card_merchant_detail", merchant=mid)


# ── Your lists: banks and card types ────────────────────────────────────────

@login_required
def lists_view(request):
    """Add, rename, hide or delete the banks and card types offered when adding a card."""
    sv.ensure_networks(request.user)
    if request.method == "POST":
        model = sv.LISTS.get(request.POST.get("list"))
        if model is None:
            return redirect("card_lists")
        mine = model.objects.filter(user=request.user)
        action, name = request.POST.get("action"), (request.POST.get("name") or "").strip()[:80]
        obj = mine.filter(pk=request.POST.get("pk")).first() if request.POST.get("pk", "").isdigit() else None
        # a bank's customer care number, sent with its name (banks only)
        hotline = " ".join((request.POST.get("hotline") or "").split())[:30] if model is sv.CardBank and "hotline" in request.POST else None
        email = (request.POST.get("email") or "").strip()[:254] if model is sv.CardBank and "email" in request.POST else None
        if email:
            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, _("“%(e)s” isn't an email address. Nothing was changed.") % {"e": email})
                action = ""
        if action == "add" and name:
            if mine.filter(name__iexact=name).exists():
                messages.info(request, _("“%(name)s” is already in the list.") % {"name": name})
            else:
                model.objects.create(user=request.user, name=name, **({"hotline": hotline} if hotline else {}),
                                     **({"email": email} if email else {}))
                messages.success(request, _("Added %(name)s.") % {"name": name})
        elif action == "rename" and obj and name:
            if mine.filter(name__iexact=name).exclude(pk=obj.pk).exists():
                messages.error(request, _("“%(name)s” is already in the list.") % {"name": name})
            else:
                renamed, fields = obj.name != name, ["name"]
                obj.name = name
                if hotline is not None and hotline != obj.hotline:
                    obj.hotline = hotline
                    fields.append("hotline")
                if email is not None and email != obj.email:
                    obj.email = email
                    fields.append("email")
                obj.save(update_fields=fields)
                if renamed:
                    messages.success(request, _("Renamed to %(name)s. Every card using it shows the new name.") % {"name": name})
                elif "hotline" in fields:
                    messages.success(request, (_("Saved %(name)s's number: %(n)s. “Call now” buttons use it.") if obj.hotline else
                                               _("Removed %(name)s's number.")) % {"name": name, "n": obj.hotline})
                if not renamed and "email" in fields:
                    messages.success(request, (_("Saved %(name)s's email: %(e)s. Letters to the bank open addressed to it.") if obj.email else
                                               _("Removed %(name)s's email.")) % {"name": name, "e": obj.email})
                if len(fields) == 1 and not renamed:
                    messages.info(request, _("Nothing changed."))
        elif action == "toggle" and obj:
            obj.is_active = not obj.is_active
            obj.save(update_fields=["is_active"])
            messages.success(request, (_("%(name)s is offered again.") if obj.is_active else _("%(name)s is hidden from the list. Cards using it keep it.")) % {"name": obj.name})
        elif action == "delete" and obj:
            if obj.cards.exists():
                messages.error(request, _("%(name)s is used by a card — hide it instead, or change that card first.") % {"name": obj.name})
            else:
                obj.delete()
                messages.success(request, _("Deleted %(name)s.") % {"name": obj.name})
        back = _next(request, "")
        return redirect(back or (reverse("card_lists") + (f"#bank-{obj.pk}" if obj and model is sv.CardBank else "")))
    from django.db.models import Count

    return render(request, "cards/lists.html", {
        "back": _next(request, ""),
        "lists": [
            ("bank", _("Banks"), _("e.g. UCB, EBL, DBBL, City Bank"), sv.CardBank.objects.filter(user=request.user).annotate(n=Count("cards")).prefetch_related("cards")),
            ("network", _("Card types"), _("e.g. Visa, Mastercard, Amex"), sv.CardNetwork.objects.filter(user=request.user).annotate(n=Count("cards")).prefetch_related("cards")),
        ],
    })
