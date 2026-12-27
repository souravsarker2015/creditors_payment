"""When an admin has made two-step sign-in required (Account & security →
Security settings), someone signed in without it is sent to set it up before
anything else."""
import logging
from urllib.parse import urlencode

from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .models import SecuritySettings

EXEMPT = ("/accounts/", "/static/", "/media/", "/i18n/", "/sw.js", "/manifest.webmanifest", "/offline/", "/favicon.ico", "/__debug__/")


class TwoFactorPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not request.path.startswith(EXEMPT):
            policy = SecuritySettings.objects.filter(pk=1).only("two_factor").first()
            if policy is not None and policy.requires_two_factor(user):
                from .twofactor import enabled_for

                if not enabled_for(user):
                    return redirect(reverse("two_factor_setup") + "?required=1")
        return self.get_response(request)


class SignInMiddleware:
    """Keeps "last active" on Where you're signed in up to date, and when the app was last used by hand. A copy of the data taken,
    or something big deleted, goes into the security history."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not request.path.startswith(("/static/", "/media/")):
            from .signins import touch

            try:
                touch(request)
            except Exception:  # noqa: BLE001 — never stop a page over this
                pass
            response = self.get_response(request)
            self.after(request, response, user)
            return response
        return self.get_response(request)

    def after(self, request, response, user):
        from . import bigstep, history, signins
        from .models import EventKind

        try:
            if response.status_code < 400:
                signins.mark_used(request, response)
            big = bigstep.of(request)
            if big is None:
                return
            if big.data and response.status_code == 200 and "attachment" in response.get("Content-Disposition", ""):
                history.add(request, user, EventKind.DATA_OUT, what=big.data)
            elif getattr(request, "deleted_label", ""):
                history.add(request, user, EventKind.DELETED, name=str(request.deleted_label)[:120])
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("after the page")


# Never behind the lock: the lock itself, signing out, the app's own files, and the page behind "This wasn't me".
UNLOCKED = ("/accounts/lock/", "/accounts/passkey/", "/accounts/logout/", "/accounts/login/", "/accounts/not-me/", "/accounts/trusted/", "/static/", "/i18n/", "/sw.js",
            "/manifest.webmanifest", "/offline/", "/favicon.ico", "/__debug__/")


def _opens_a_page(request):
    """A person going to a page, not a script asking for something."""
    mode = request.META.get("HTTP_SEC_FETCH_MODE")
    if mode:
        return mode == "navigate"
    meta = request.META
    return "text/html" in meta.get("HTTP_ACCEPT", "") and "HTTP_X_REQUESTED_WITH" not in meta and "HTTP_HX_REQUEST" not in meta


class QuickLockMiddleware:
    """Away too long: nothing but the PIN page (quicklock.py)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated or request.path.startswith(("/static/", "/sw.js", "/manifest.webmanifest")):
            return self.get_response(request)
        from . import bigstep, quicklock

        lock = quicklock.of(user)
        if bigstep.wanted(lock):                               # the PIN before big actions: on every device, computers too
            request.pin_lock = lock
        row = quicklock.row_of(request) if lock is not None else None
        if row is None or not quicklock.applies(lock, row):
            return self.get_response(request)
        request.quick_lock, request.locked_row = lock, row
        if request.path.startswith(UNLOCKED):
            return self.get_response(request)
        page = _opens_a_page(request)
        ahead = "prefetch" in (request.META.get("HTTP_SEC_PURPOSE", "") + request.META.get("HTTP_PURPOSE", "")).lower() or "HTTP_X_FT_WARM" in request.META
        if not quicklock.is_locked(lock, row):
            if (page or "HTTP_HX_REQUEST" in request.META) and not ahead:
                quicklock.used(row)
            return self.get_response(request)
        if request.method == "POST" and request.path == reverse("share_in"):
            # Something shared from another app (a bank's SMS): it can't be asked for again. The page only holds what was
            # shared, and covers itself until the PIN (static/js/lock.js).
            return self.get_response(request)
        return self.shut(request, page and not ahead)

    def process_view(self, request, view, args, kwargs):
        """The PIN again before a big action (bigstep.py)."""
        if getattr(request, "pin_lock", None) is None:
            return None
        from . import bigstep

        big = bigstep.of(request)
        return bigstep.stop(request, big) if big is not None and not bigstep.ok(request) else None

    def shut(self, request, page):
        if page:
            back = request.get_full_path() if request.method == "GET" else request.POST.get("_ft_page", "")
            response = redirect(reverse("quick_lock_page") + ("?" + urlencode({"next": back}) if back else ""))
        elif request.META.get("HTTP_X_FT_REPLAY") == "1":
            response = JsonResponse({"ok": False, "why": "busy", "location": ""})       # an entry kept with no signal: sent again after the PIN
        else:
            response = HttpResponse(status=423)
        response["Cache-Control"] = "no-store"
        return response
