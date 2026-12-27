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

from . import bigstep, history, quicklock, signins, twofactor
from .forms import QuickLockForm
from .models import EventKind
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
    return _wrong_pin(request, row, left, nxt, "quick_lock_page")


def _wrong_pin(request, row, left, nxt, page):
    """One more wrong PIN, on the lock or before a big action: the tries left, or signed out."""
    js = _wants_json(request)
    history.add(request, request.user, EventKind.WRONG_PIN)
    if left <= 0:
        history.add(request, request.user, EventKind.PIN_OUT)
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
    return redirect(_with_next(page, nxt))


@never_cache
@login_required
def pin_view(request):
    """The PIN before a big action (bigstep.py): asked by the page's own box (static/js/pin.js), or on a page of its own when the
    box couldn't. After it they do the thing again: it was never sent."""
    nxt = _safe_next(request) or reverse("home")
    lock, row = quicklock.of(request.user), quicklock.row_of(request)
    if not bigstep.wanted(lock) or row is None:
        return JsonResponse({"ok": True, "for": 60}) if _wants_json(request) else redirect(nxt)
    if request.method == "POST":
        right, left = quicklock.try_pin(lock, row, request.POST.get("pin", ""))
        if not right:
            return _wrong_pin(request, row, left, nxt, "pin_page")
        seconds = bigstep.given(request)
        if _wants_json(request):
            return JsonResponse({"ok": True, "for": seconds})
        messages.success(request, _("Thank you. Now do it once more."))
        return redirect(nxt)
    big = bigstep.BY_NAME.get(request.GET.get("for", ""))
    return render(request, "accounts/pin.html", {"next": nxt, "lock": lock, "why": big.why if big else ""})


@_is_it_you
def quick_lock_view(request):
    """Turn it on, change it, or off."""
    user, row = request.user, quicklock.row_of(request)
    lock = quicklock.of(user)
    if lock is not None and not quicklock.readable(lock):      # the server was moved: a new PIN is needed
        lock = None
    if request.method == "POST" and request.POST.get("action") == "off":
        quicklock.off(user)
        history.add(request, user, EventKind.LOCK_OFF)
        messages.success(request, _("The quick lock is off."))
        return redirect(reverse("account_settings") + "#quick-lock")
    form = QuickLockForm(request.POST or None, lock=lock)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        saved = quicklock.save(user, row, pin=d["pin"], after=d["after"], where=d["where"], big=d["big"])
        history.add(request, user, EventKind.LOCK_ON if lock is None else EventKind.LOCK_SET, **({"pin": True} if lock is not None and d["pin"] else {}))
        if row is not None and not quicklock.applies(saved, row):
            messages.success(request, _("Saved. It works on your phones; this computer isn't locked."))
        else:
            messages.success(request, _("The quick lock is on. After %(time)s away, this device asks for your PIN.") % {"time": saved.get_after_display()} if lock is None
                             else _("Saved."))
        return redirect(reverse("account_settings") + "#quick-lock")
    return render(request, "accounts/quick_lock.html", {"form": form, "lock": lock, "tries": quicklock.tries_allowed(), "bigs": [b.why for b in bigstep.BIG]})

