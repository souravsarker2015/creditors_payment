"""Passkeys (passkeys.py): the question and the answer for the browser's fingerprint box, and the list on the account page."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import bigstep, history, passkeys, quicklock, signins, twofactor
from .models import EventKind, Passkey, SignInHow
from .views import _safe_next


def _no(text, status=400):
    return JsonResponse({"ok": False, "text": text}, status=status)


def _refused(request, purpose):
    """Why this can't be asked here now, or None."""
    if purpose not in passkeys.PURPOSES or not passkeys.possible(request):
        return _no(_("Fingerprint and face sign-in don't work at this address."))
    if purpose == "login":
        return None
    if not request.user.is_authenticated:
        return _no(_("Please sign in again."), 401)
    if purpose in ("add", "fresh", "big"):
        lock, row = quicklock.of(request.user), quicklock.row_of(request)
        if row is not None and quicklock.applies(lock, row) and quicklock.is_locked(lock, row):
            return _no(_("Open the lock first."), 423)
    if purpose == "add" and not twofactor.fresh(request):
        return JsonResponse({"ok": False, "go": reverse("two_factor_confirm") + "?next=" + reverse("account_settings") + "%23passkeys"})
    return None


@never_cache
@require_POST
def passkey_ask_view(request):
    purpose = request.POST.get("for", "")
    no = _refused(request, purpose)
    if no:
        return no
    if purpose == "add" and request.user.passkeys.count() >= passkeys.MOST:
        return _no(_("You have %(n)s already. Remove one you don't use first.") % {"n": passkeys.MOST})
    return JsonResponse({"ok": True, "options": passkeys.ask(request, purpose, None if purpose == "login" else request.user)})


@never_cache
@require_POST
def passkey_done_view(request):
    purpose = request.POST.get("for", "")
    no = _refused(request, purpose)
    if no:
        return no
    try:
        answer = json.loads(request.POST.get("answer", ""))
    except ValueError:
        return _no(_("That didn't work. Try again."))
    if purpose == "add":
        return _add(request, answer)
    found = passkeys.check(request, purpose, answer, None if purpose == "login" else request.user)
    if found is None:
        return _no(_("That fingerprint or face isn't set up for this account. Use your password.") if purpose == "login" else _("That didn't work. Try again."),
                   404 if purpose == "login" else 400)
    if purpose == "open":
        quicklock.unlock(quicklock.row_of(request))
        return JsonResponse({"ok": True})
    if purpose == "big":
        return JsonResponse({"ok": True, "for": bigstep.given(request)})
    if purpose == "fresh":
        twofactor.make_fresh(request)
        twofactor.right_code(request.user)
        return JsonResponse({"ok": True, "go": _safe_next(request) or reverse("account_settings")})
    user, nxt = found.user, _safe_next(request) or reverse("home")
    messages.success(request, _("Welcome back, %(username)s!") % {"username": user.first_name or user.username})
    return twofactor.finish_login(request, user, bool(request.POST.get("remember")), lambda: JsonResponse({"ok": True, "go": nxt}), how=SignInHow.PASSKEY)


def _add(request, answer):
    row = quicklock.row_of(request)
    label = (row.name if row and row.name else "") or signins.describe(request.META.get("HTTP_USER_AGENT", ""))
    made = passkeys.add(request, request.user, answer, label, row.device if row else "")
    if made is None:
        return _no(_("That didn't work. Try again."))
    history.add(request, request.user, EventKind.PASSKEY_ON, name=made.name)
    twofactor.notify(request, request.user, _("Fingerprint or face sign-in was added to your FinTrack account"),
                     _("On %(when)s a fingerprint, face or screen lock was added for signing in to your FinTrack account: %(name)s.")
                     % {"when": twofactor.when_text(), "name": made.name}, kind="passkey")
    messages.success(request, _("Done. Next time, sign in with your fingerprint, face or screen lock."))
    return JsonResponse({"ok": True, "go": reverse("account_settings") + "#passkeys"})


@login_required
@require_POST
def passkey_remove_view(request, pk):
    found = get_object_or_404(Passkey, pk=pk, user=request.user)
    found.delete()
    history.add(request, request.user, EventKind.PASSKEY_OFF, name=found.name)
    messages.success(request, _("Removed. It can't sign in here any more."))
    return redirect(reverse("account_settings") + "#passkeys")
