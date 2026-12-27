"""The quick lock's pages (quicklock.py): the lock itself, "Lock now", and turning it on, changed or off."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import quicklock, signins, twofactor
from .forms import QuickLockForm
from .views import _is_it_you, _safe_next


def _with_next(name, nxt):
    return reverse(name) + ("?" + urlencode({"next": nxt}) if nxt else "")


def _wants_json(request):
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def _here(request):
    """(the lock, this sign-in) when the lock is on for this device."""
    if not request.user.is_authenticated:
        return None, None
    lock, row = quicklock.of(request.user), quicklock.row_of(request)
    return (lock, row) if row is not None and quicklock.applies(lock, row) else (None, row)


@never_cache
def lock_view(request):
    """What a locked sign-in gets instead of any page. Nothing on it but the PIN."""
    nxt = _safe_next(request)
    if not request.user.is_authenticated:
        return redirect(_with_next("login", nxt))
    lock, row = _here(request)
    if lock is None or not quicklock.is_locked(lock, row):
        return redirect(nxt or "home")
    return render(request, "accounts/lock.html", {"next": nxt or reverse("home")})


@require_POST
def lock_now_view(request):
    lock, row = _here(request)
    if lock is not None:
        quicklock.lock_now(row)
    return HttpResponse(status=204) if _wants_json(request) else redirect("quick_lock_page")


@require_POST
def lock_here_view(request):
    """The page says someone is using it (static/js/lock.js)."""
    lock, row = _here(request)
    if lock is not None:
        if quicklock.is_locked(lock, row):
            return JsonResponse({"locked": True}, status=423)
        quicklock.used(row)
    return HttpResponse(status=204)


@never_cache
@require_POST
def lock_open_view(request):
    """The PIN. Too many wrong ones sign this device out."""
    nxt, js = _safe_next(request), _wants_json(request)
    lock, row = _here(request)
    if lock is None:                                    # signed out, or turned off from another device
        url = nxt or reverse("home")
        return JsonResponse({"ok": request.user.is_authenticated, "out": "" if request.user.is_authenticated else reverse("login")}) if js else redirect(url)
    right, left = quicklock.try_pin(lock, row, request.POST.get("pin", ""))
    if right:
        return JsonResponse({"ok": True}) if js else redirect(nxt or "home")
    if left <= 0:
        user, label = request.user, row.name or signins.describe(row.user_agent)
        twofactor.notify(request, user, _("Too many wrong PINs on your FinTrack"),
                         _("On %(when)s the wrong PIN was typed too many times on %(device)s, so it was signed out. If it wasn't you, someone has that device in their hands.")
                         % {"when": twofactor.when_text(), "device": label}, sign_in=row)
        signins.sign_out(user, row.pk)
        logout(request)
        messages.error(request, _("Too many wrong PINs, so you were signed out here. Sign in with your password."))
        url = _with_next("login", nxt)
        response = JsonResponse({"ok": False, "left": 0, "out": url}) if js else redirect(url)
        response["Clear-Site-Data"] = '"cache"'          # the pages kept for no signal, as when signing out
        return response
    text = ngettext("That PIN isn't right. %(n)s try left.", "That PIN isn't right. %(n)s tries left.", left) % {"n": left}
    if js:
        return JsonResponse({"ok": False, "left": left, "text": text})
    messages.error(request, text)
    return redirect(_with_next("quick_lock_page", nxt))


@_is_it_you
def quick_lock_view(request):
    """Turn it on, change it, or off."""
    user, row = request.user, quicklock.row_of(request)
    lock = quicklock.of(user)
    if lock is not None and not quicklock.readable(lock):      # the server was moved: a new PIN is needed
        lock = None
    if request.method == "POST" and request.POST.get("action") == "off":
        quicklock.off(user)
        messages.success(request, _("The quick lock is off."))
        return redirect(reverse("account_settings") + "#quick-lock")
    form = QuickLockForm(request.POST or None, lock=lock)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        saved = quicklock.save(user, row, pin=d["pin"], after=d["after"], where=d["where"])
        if row is not None and not quicklock.applies(saved, row):
            messages.success(request, _("Saved. It works on your phones; this computer isn't locked."))
        else:
            messages.success(request, _("The quick lock is on. After %(time)s away, this device asks for your PIN.") % {"time": saved.get_after_display()} if lock is None
                             else _("Saved."))
        return redirect(reverse("account_settings") + "#quick-lock")
    return render(request, "accounts/quick_lock.html", {"form": form, "lock": lock, "tries": quicklock.tries_allowed()})

