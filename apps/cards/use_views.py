"""Choosing a card: the best one for each day of the month (best_day.py), and the banks' offers on them (offers.py)."""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import get_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.nav import back_to
from apps.trash.undo import delete_with_undo

from . import best_day as bd
from . import offer_sms as osm
from . import offers as of
from . import services as sv
from . import sms as sm
from .forms import OfferForm
from .models import Card, CardOffer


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
