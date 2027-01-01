"""Choosing a card: the best one for each day of the month (best_day.py), and the banks' offers on them (offers.py)."""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, get_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.nav import back_to
from apps.core.templatetags.ui import money
from apps.trash.undo import delete_with_undo

from . import best_day as bd
from . import offer_sms as osm
from . import offers as of
from . import refunds as rf
from . import services as sv
from . import sms as sm
from . import travel as tv
from .forms import OfferForm, RefundWaitForm
from .models import Card, CardEntry, CardOffer, EntryKind, OfferKind, RefundWait, RefundWhy


@login_required
def best_day_view(request):
    """A month's calendar: each day in the colour of the card that gives the longest time to pay back."""
    today = timezone.localdate()
    month, need = bd.month_of(request.GET.get("month"), today), bd.amount(request.GET.get("amount"))
    states = [s for s in sv.states(request.user, today) if s.card.usable]
    rows = bd.days(states, month, today, need)
    known = {r.day: r for r in rows}
    first = int(get_format("FIRST_DAY_OF_WEEK")) % 7                  # 0 Sunday … 6 Saturday
    d, grid = month - timedelta(days=(month.isoweekday() % 7 - first) % 7), []
    while d < month or d.month == month.month:
        for _n in range(7):
            grid.append({"day": d, "in": d.month == month.month, "row": known.get(d), "today": d == today})
            d += timedelta(days=1)
        if grid[-1]["day"] < today:                               # a week that's over: nothing to show
            del grid[-7:]
    runs = bd.stretches(rows)
    used = {x.card.pk: x.card for x in runs}
    this = today.replace(day=1)
    after = (month + timedelta(days=32)).replace(day=1)
    return render(request, "cards/best_day.html", {
        "month": month, "today": today, "grid": grid, "weekdays": [c["day"] for c in grid[:7]], "runs": runs, "cards": list(used.values()), "need": need,
        "card_count": len(states), "never": [s.card for s in states if s.card.pk not in used] if runs else [],
        "alike": len({c.color for c in used.values()}) < len(used),
        "js": {r.day.isoformat(): r.js() for r in rows}, "open": (today if month == this else month).isoformat(),
        "prev": (month - timedelta(days=1)).replace(day=1) if month > this else None,
        "next": after if bd.month_of(f"{after:%Y-%m}", today) == after else None,
        "back": back_to(request, request.GET.get("next"), reverse("card_dates"))})


# ── Offers on the cards (offers.py) ──

@login_required
def offers_view(request):
    today = timezone.localdate()
    on = of.live(request.user, today)
    of.ask(request.user, on, today)
    on.sort(key=lambda x: x.used_up)                         # what's used up comes last
    return render(request, "cards/offers.html", {
        "on": on, "over": of.over(request.user, today, on), "today": today, "has_cards": Card.objects.filter(user=request.user, is_active=True).exists(),
        "back": reverse("card_dashboard") + "?tab=use"})


@login_required
def offer_form_view(request, pk=None):
    obj = get_object_or_404(CardOffer.objects.select_related("card", "bank"), pk=pk, user=request.user) if pk else None
    if obj is None and not Card.objects.filter(user=request.user, is_active=True).exists():
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    if obj is None and request.method == "POST" and request.POST.get("action") == "read":
        return offer_read(request, request.POST.get("sms", ""))
    card = request.GET.get("card", "")
    form = OfferForm(request.POST or None, instance=obj, user=request.user, initial={"who": f"c-{card}"} if card.isdecimal() else None)
    if request.method == "POST" and form.is_valid():
        o = form.save()
        messages.success(request, _("Saved: %(what)s at %(shop)s. The app reminds you when you write down a purchase there.") % {
            "what": of.Live(o, [], timezone.localdate()).what, "shop": o.shop})
        return redirect("card_offers")
    return render(request, "cards/offer_form.html", {"form": form, "obj": obj, "back": reverse("card_offers"),
                                                      "title": _("Edit the offer") if obj else _("Save an offer")})


def offer_read(request, text):
    """The bank's message → the form filled in, to look over and save (offer_sms.py). Also where the SMS reader and what the
    phone shared bring an offer (views.sms_view)."""
    parts = [t for t in sm.split(text) if sm.is_offer(t)]
    raw = (parts[0] if parts else text)[:osm.LONGEST]
    got = osm.read_for(request.user, raw, timezone.localdate())
    return render(request, "cards/offer_form.html", {
        "form": OfferForm(user=request.user, initial=got.initial()), "obj": None, "back": reverse("card_offers"), "title": _("Save an offer"),
        "got": got, "raw": raw, "more": max(len(parts) - 1, 0), "one_card": Card.objects.filter(user=request.user, is_active=True).count() == 1})


@login_required
@require_POST
def offer_delete_view(request, pk):
    o = get_object_or_404(CardOffer, pk=pk, user=request.user)
    delete_with_undo(request, o, _("Deleted: the offer at %(shop)s.") % {"shop": o.shop}, back_url=reverse("card_offers"))
    return redirect("card_offers")


@login_required
@require_POST
def offer_use_view(request, pk):
    """Was this purchase made with the offer? `offer`: its number, or "no" (none of them; not asked again)."""
    e = get_object_or_404(CardEntry.objects.select_related("card"), pk=pk, card__user=request.user, kind=EntryKind.SPEND)
    raw = request.POST.get("offer", "")
    o = CardOffer.objects.filter(pk=raw, user=request.user).first() if raw.isdecimal() else None
    if o is not None:
        of.use(e, o)
        x = of.of_entry(request.user, e, timezone.localdate())[0]
        messages.success(request, _("Counted: bought with the offer at %(shop)s.") % {"shop": o.shop} + (f" {x.used_text}." if x.used_text else ""))
    elif raw == "no":
        of.use(e, None)
        messages.success(request, _("All right: it wasn't with an offer."))
    return redirect(back_to(request, request.POST.get("next"), reverse("card_entry_detail", args=[e.pk])))


# ── Before you travel (travel.py) ──

@login_required
def travel_view(request):
    """?from=&to=&in=bd: what the cards need before a trip. Nothing is saved."""
    today, g = timezone.localdate(), request.GET
    first, last, wrong = tv.read_dates(g, today)
    ready = bool(first and last and not wrong)
    return render(request, "cards/travel.html", {
        "trip": tv.plan(request.user, today, first, last, g.get("in") != "bd") if ready else None, "first": first, "last": last, "wrong": wrong,
        "abroad": g.get("in") != "bd", "today": today, "longest": tv.LONGEST, "has_cards": Card.objects.filter(user=request.user, is_active=True).exists()})


# ── Refunds to come (refunds.py) ──

@login_required
def refunds_view(request):
    today = timezone.localdate()
    rows = rf.waiting(request.user, today)
    return render(request, "cards/refunds.html", {
        "rows": rows, "total": rf.total(rows), "late": sum(1 for w in rows if w.late), "over": rf.over(request.user), "today": today,
        "has_cards": Card.objects.filter(user=request.user, is_active=True).exists(), "here": request.get_full_path(), "back": reverse("card_dashboard")})


def _wait(request, pk):
    return get_object_or_404(RefundWait.objects.select_related("card", "got"), pk=pk, card__user=request.user)


@login_required
def refund_form_view(request, pk=None):
    """?entry= the purchase that was taken back; ?offer= an offer whose cashback should come; ?card="""
    obj, today = _wait(request, pk) if pk else None, timezone.localdate()
    if obj is None and not Card.objects.filter(user=request.user, is_active=True).exists():
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    get = {k: request.GET.get(k, "") for k in ("entry", "offer", "card")}
    of_ = CardEntry.objects.filter(pk=get["entry"], card__user=request.user, kind=EntryKind.SPEND).first() if get["entry"].isdecimal() else None
    offer = CardOffer.objects.filter(pk=get["offer"], user=request.user).first() if get["offer"].isdecimal() else None
    initial = {"asked_on": today, "by": today + timedelta(days=rf.usual_days())}
    if of_ and offer:                                        # the cashback of an offer, for this purchase
        initial.update({"why": RefundWhy.CASHBACK, "card": of_.card_id, "who": offer.shop, "amount": of.saved(offer, of_.amount) or None, "asked_on": of_.date})
    elif of_:
        initial.update(rf.from_entry(of_))
    elif offer:
        initial.update({"why": RefundWhy.CASHBACK if offer.kind == OfferKind.BACK else RefundWhy.OTHER, "who": offer.shop, "card": offer.card_id, "amount": offer.fixed})
    elif get["card"].isdecimal():
        initial["card"] = int(get["card"])
    form = RefundWaitForm(request.POST or None, instance=obj, user=request.user, initial=None if obj else {k: v for k, v in initial.items() if v is not None})
    back = back_to(request, request.GET.get("next"), reverse("card_refunds"))
    if request.method == "POST" and form.is_valid():
        x = form.save(commit=False)
        if of_ and obj is None:
            x.of = of_
        x.save()
        messages.success(request, _("Saved. The app reminds you if %(a)s from %(who)s hasn't come by %(d)s.") % {
            "a": money(x.amount), "who": x.who, "d": date_format(x.by, "j M")} if x.by else _("Saved: %(a)s to come from %(who)s.") % {"a": money(x.amount), "who": x.who})
        return redirect(reverse("card_refunds") + f"#rw-{x.pk}")
    return render(request, "cards/refund_form.html", {"form": form, "obj": obj, "of": of_ or (obj.of if obj else None), "back": back,
                                                       "title": _("Change it") if obj else _("A refund to come")})


@login_required
@require_POST
def refund_found_view(request, pk):
    """The refund is on the card already, written down some other way (an SMS, by hand): that's the one."""
    w = _wait(request, pk)
    e = CardEntry.objects.filter(pk=request.POST.get("entry") if request.POST.get("entry", "").isdecimal() else 0, card=w.card, kind=EntryKind.REFUND, refund_wait__isnull=True).first()
    if e is None or w.got_id:
        messages.error(request, _("That record isn't there any more."))
    else:
        rf.settle(w, e)
        messages.success(request, _("Good: %(a)s from %(who)s is back.") % {"a": money(e.amount), "who": w.who})
    return redirect("card_refunds")


@login_required
@require_POST
def refund_stop_view(request, pk):
    """It isn't coming: stop waiting. Again: wait for it after all."""
    w = _wait(request, pk)
    if w.got_id is None:
        w.stopped_on = None if w.stopped_on else timezone.localdate()
        w.save(update_fields=["stopped_on"])
        messages.success(request, (_("You're not waiting for %(a)s from %(who)s any more.") if w.stopped_on else _("Waiting for %(a)s from %(who)s again.")) % {
            "a": money(w.amount), "who": w.who})
    return redirect("card_refunds")


@login_required
@require_POST
def refund_delete_view(request, pk):
    w = _wait(request, pk)
    delete_with_undo(request, w, _("Deleted: %(a)s to come from %(who)s.") % {"a": money(w.amount), "who": w.who}, back_url=reverse("card_refunds"))
    return redirect("card_refunds")
