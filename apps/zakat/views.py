from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from apps.core.templatetags.ui import money
from apps.wallets.services import warn_if_short

from . import services
from .forms import ZakatForm, ZakatPaidForm
from .models import GOLD_NISAB_G, SILVER_NISAB_G, ZakatSettings

FINISH_DAYS = 30         # from this many days before the zakat day it can be marked as given


def _next_year(request, settings, today):
    ZakatSettings.objects.filter(pk=settings.pk).update(zakat_on=services.next_day(settings.zakat_on, today))
    settings.refresh_from_db()
    messages.success(request, _("Your next zakat day is %(d)s — you'll be reminded before it.") % {"d": date_format(settings.zakat_on, "j M Y")})


@login_required
def zakat_view(request):
    from apps.overview.views import inactive_open

    settings, _created = ZakatSettings.objects.get_or_create(user=request.user)
    today = timezone.localdate()
    rows = services.given(request.user)
    days = services.days_to_choose(settings.zakat_on, rows)
    day_left = (settings.zakat_on - today).days if settings.zakat_on else None
    can_finish = day_left is not None and day_left <= FINISH_DAYS
    action = request.POST.get("action") if request.method == "POST" else ""
    if action == "moved":                                # given, but not to be written down here: only the day moves
        if can_finish:
            _next_year(request, settings, today)
        return redirect("zakat")
    if action == "listed":                               # zakat already in the expenses: into the list
        added = services.add_listed(request.user, [int(x) for x in request.POST.getlist("expense")[:500] if x.isdecimal()])
        if added:
            messages.success(request, ngettext("%(n)s payment is in the list now: %(a)s.", "%(n)s payments are in the list now: %(a)s.", len(added)) % {
                "n": len(added), "a": money(sum(e.amount for e in added))})
        else:
            messages.info(request, _("Tick the ones to add."))
        return redirect(reverse("zakat") + "#given")
    paid_form = None
    if action == "paid":
        paid_form = ZakatPaidForm(request.POST, user=request.user, days=days, can_finish=can_finish)
        if paid_form.is_valid():
            d = paid_form.cleaned_data
            day = date.fromisoformat(d["day"]) if d.get("day") else None
            first = not any(g.day == day and g.due for g in rows)
            due = services.sheet(request, settings).due if first and day in (None, settings.zakat_on) else 0
            p = services.give(request.user, d["amount"], d["date"], d.get("wallet"), d["note"], day, due)
            messages.success(request, _("%(a)s of zakat is written down, and in your expenses. May it be accepted.") % {"a": money(p.expense.amount)})
            warn_if_short(request, p.expense.wallet_id)
            if d.get("done") and day == settings.zakat_on:
                _next_year(request, settings, today)
            return redirect(reverse("zakat") + "#given")
    if request.method == "POST" and paid_form is None:
        form = ZakatForm(request.POST, instance=settings)
        if form.is_valid():
            obj = form.save(commit=False)
            sheet = services.sheet(request, obj)
            obj.skip = [l.key for l in sheet.lines if l.auto and request.POST.get(f"count_{l.key}") != "1"]
            obj.save()
            messages.success(request, _("Saved. The helper remembers your prices and choices for next time."))
            return redirect("zakat")
    else:
        form = ZakatForm(instance=settings)
    sheet = services.sheet(request, settings)
    now = next((g for g in rows if days and g.day == days[0]), None)           # some of this one is given already
    if paid_form is None:
        amount = now.left if now and now.due else sheet.due if not now and (not days or days[0] == settings.zakat_on) else 0
        paid_form = ZakatPaidForm(user=request.user, days=days, can_finish=can_finish, initial={
            "amount": f"{amount:.0f}" if amount else "", "date": today, "done": True})
    return render(request, "zakat/zakat.html", {
        "older": services.not_listed(request.user)[:100], "given": rows, "paid_form": paid_form, "paid_open": bool(paid_form.errors) or can_finish, "can_finish": can_finish,
        "form": form, "sheet": sheet, "day": settings.zakat_on, "day_left": day_left, "has_farm": any(l.key.startswith("farm_") for l in sheet.lines),
        "gold_nisab_g": GOLD_NISAB_G, "silver_nisab_g": SILVER_NISAB_G,
        "inactive_open": inactive_open(request.user),       # left out of the lines: said, so it can be weighed by hand
        "auto_lines": [{"key": l.key, "amount": float(l.full if l.full is not None else l.amount), "side": l.side,
                        "on": l.key not in settings.skip, "farm": l.full is not None}
                       for l in sheet.lines if l.auto],
    })
