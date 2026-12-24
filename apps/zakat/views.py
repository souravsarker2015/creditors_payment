from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from . import services
from .forms import ZakatForm
from .models import GOLD_NISAB_G, SILVER_NISAB_G, ZakatSettings


@login_required
def zakat_view(request):
    from apps.overview.views import inactive_open

    settings, _created = ZakatSettings.objects.get_or_create(user=request.user)
    today = timezone.localdate()
    if request.method == "POST" and request.POST.get("action") == "paid":
        if settings.zakat_on:
            ZakatSettings.objects.filter(pk=settings.pk).update(zakat_on=services.next_day(settings.zakat_on, today))
            settings.refresh_from_db()
            messages.success(request, _("May it be accepted. Your next zakat day is %(d)s — you'll be reminded before it.") % {
                "d": date_format(settings.zakat_on, "j M Y")})
        return redirect("zakat")
    if request.method == "POST":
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
    return render(request, "zakat/zakat.html", {
        "form": form, "sheet": sheet, "day": settings.zakat_on, "day_left": (settings.zakat_on - today).days if settings.zakat_on else None, "has_farm": any(l.key.startswith("farm_") for l in sheet.lines),
        "gold_nisab_g": GOLD_NISAB_G, "silver_nisab_g": SILVER_NISAB_G,
        "inactive_open": inactive_open(request.user),       # left out of the lines: said, so it can be weighed by hand
        "auto_lines": [{"key": l.key, "amount": float(l.full if l.full is not None else l.amount), "side": l.side,
                        "on": l.key not in settings.skip, "farm": l.full is not None}
                       for l in sheet.lines if l.auto],
    })
