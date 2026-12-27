"""The "If something happens" sheet (sheet.py): one page to write it, and the PDF to print."""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.trash.undo import delete_with_undo

from . import sheet as paper
from . import trusted
from .forms import SafetySheetForm, SheetLineForm
from .models import ServerSettings, SheetKind, SheetLine, SheetPhoto


def _to(kind):
    return redirect(reverse("safety_sheet") + f"#{kind}")


def _photos(request, line):
    """The photos that came with a form, kept with its line. What was wrong with any of them is said."""
    added, wrong = paper.add_photos(line, request.FILES.getlist("photos"))
    for text in wrong:
        messages.error(request, text)
    return added


@never_cache
@login_required
def sheet_view(request):
    user = request.user
    row = paper.of(user)
    action, bound = request.POST.get("action") if request.method == "POST" else "", None
    choose = SafetySheetForm(request.POST if action == "choose" else None, instance=row, auto_id="sheet_%s")
    if action == "choose" and choose.is_valid():
        choose.save()
        messages.success(request, _("Saved."))
        return _to("choose")
    if action == "right":
        paper.still_right(user)
        months = ServerSettings.current().sheet_check_months or 12
        messages.success(request, _("Good to know. We'll ask you again in %(month)s.") % {"month": date_format(timezone.localdate() + timedelta(days=round(months * 30.44)), "F Y")})
        return redirect("safety_sheet")
    if action == "line":
        kind = request.POST.get("kind")
        line = get_object_or_404(SheetLine, pk=request.POST["pk"], user=user) if request.POST.get("pk", "").isdigit() else None
        kind = line.kind if line else kind
        if kind not in SheetKind.values:
            return redirect("safety_sheet")
        if line is None and user.sheet_lines.count() >= paper.MOST:
            messages.error(request, _("The sheet is full: %(n)s lines at most.") % {"n": paper.MOST})
            return _to(kind)
        bound = SheetLineForm(request.POST, instance=line, kind=kind)
        if bound.is_valid():
            x = bound.save(commit=False)
            if line is None:
                x.user, x.kind, x.place = user, kind, paper.add_place(user, kind)
            x.save()
            if kind in paper.WITH_PHOTOS:
                _photos(request, x)
            messages.success(request, _("Saved.") if line else _("Added to your sheet."))
            return _to(kind)
        if request.FILES:
            messages.warning(request, _("Choose the photo again: it couldn't be kept with the mistake below."))
    parts = paper.sections(user, row, photos=True)
    for s in parts:
        s.kind = s.key in SheetKind.values
        if not s.kind:
            continue
        for x in s.lines:
            if x.own is not None:
                x.wrong = bound is not None and bound.instance.pk == x.own.pk
                x.form = bound if x.wrong else SheetLineForm(instance=x.own, kind=s.key)
        s.wrong = bound is not None and bound.instance.pk is None and bound.kind == s.key
        s.form = bound if s.wrong else SheetLineForm(kind=s.key)
        have = {x.name.casefold() for x in s.lines}
        s.ideas = [i for i in paper.IDEAS[s.key] if str(i).casefold() not in have]
        s.mine = sum(x.own is not None for x in s.lines)
        s.photos = s.key in paper.WITH_PHOTOS
        for x in s.lines:
            if s.photos and x.own is not None:
                x.photos = list(x.own.photos.all())
                x.room = len(x.photos) < paper.MOST_PHOTOS
    return render(request, "accounts/sheet.html", {
        "sheet": row, "parts": parts, "choose": choose, "own": paper.OWN, "picked": choose["shows"].value() or [], "empty": not any(s.lines for s in parts),
        "changed": paper.changed(user, row), "check": paper.check_due(user, row), "helpers": trusted.on() and user.trusted_people.all(), "trusted_on": trusted.on(),
        "sees": [t.name for t in user.trusted_people.all() if "sheet" in t.shows] if trusted.on() else [],
    })


@never_cache
@login_required
def sheet_pdf_view(request):
    """?open=1: shown in the browser, to print from there."""
    return paper.respond(request.user, inline=request.GET.get("open") == "1")


@login_required
@require_POST
def sheet_remove_view(request, pk):
    line = get_object_or_404(SheetLine, pk=pk, user=request.user)
    delete_with_undo(request, line, _("“%(name)s” is off your sheet.") % {"name": line.name}, label=line.name, back_url=reverse("safety_sheet"))
    return _to(line.kind)


@login_required
@require_POST
def sheet_photo_add_view(request, pk):
    """Photos for a bank or a paper that's already on the sheet."""
    line = get_object_or_404(SheetLine, pk=pk, user=request.user, kind__in=paper.WITH_PHOTOS)
    n = _photos(request, line)
    if n:
        messages.success(request, ngettext("Photo added to “%(name)s”.", "%(n)s photos added to “%(name)s”.", n) % {"n": n, "name": line.name})
    return redirect(reverse("safety_sheet") + f"#line-{line.pk}")


@login_required
@require_POST
def sheet_photo_remove_view(request, pk):
    photo = get_object_or_404(SheetPhoto.objects.select_related("line"), pk=pk, line__user=request.user)
    line = photo.line
    delete_with_undo(request, photo, _("Photo of “%(name)s” removed.") % {"name": line.name}, label=_("Photo of “%(name)s”") % {"name": line.name}, back_url=reverse("safety_sheet"))
    return redirect(reverse("safety_sheet") + f"#line-{line.pk}")


@login_required
@require_POST
def sheet_up_view(request, pk):
    line = get_object_or_404(SheetLine.objects.select_related("user"), pk=pk, user=request.user)
    paper.up(line)
    return _to(line.kind)
