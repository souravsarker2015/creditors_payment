"""The PIN again before the big actions: deleting a card, restoring a backup, taking a copy of all the data, changing who may
come in. For people with a quick lock who keep "Ask for the PIN before big actions" ticked (QuickLock.big), on every device.

  * BIG is the one list: the server checks it for every request (QuickLockMiddleware.process_view), and the page gets it as
    patterns (`patterns`), so static/js/pin.js asks for the PIN over the page before anything is sent. What was typed or
    chosen in a form is sent after it, untouched.
  * Without that script (or when the page is old) the server's own page asks, and they do it again after it (`stop`).
  * A right PIN counts for the admin's number of minutes (SecuritySettings.pin_minutes; 0: for one action).
  * Wrong ones count together with the quick lock's: too many sign the device out.
  * The same list tells the security history (history.py) which downloads were copies of the data.
"""
import time
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlencode, urlsplit

from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _

from . import quicklock

OK = "pin_ok"              # session: {"at": when the PIN was typed, "once": good for one action}
ONCE_FOR = 120             # "Every time": seconds between the PIN and the action it was typed for


@dataclass(frozen=True)
class Big:
    name: str              # the address's name
    why: object            # "To delete this card": said over the keypad
    methods: tuple = ("POST",)
    args: int = 0
    data: str = ""         # a copy of the data: whose (history.text)


BIG = [
    Big("card_delete", _("To delete this card"), args=1),
    Big("card_merchant_delete", _("To delete this merchant"), args=1),
    Big("wallet_delete", _("To delete this wallet"), args=1),
    Big("trash_empty", _("To delete everything here for good")),
    Big("my_data", _("To download all your records"), ("GET", "POST"), data="mine"),
    Big("my_data_copy", _("To open this copy of your records"), ("GET", "POST"), args=1, data="mine"),
    Big("my_data_restore", _("To replace your records with the backup's")),
    Big("backup_download", _("To download everyone's records"), data="all"),
    Big("backup_file", _("To download everyone's records"), ("GET",), args=1, data="all"),
    Big("backup_restore", _("To replace everyone's records with the backup's")),
    Big("backup_delete", _("To delete this backup"), args=1),
    Big("work:export", _("To download all your notes and tasks"), ("GET",), data="work"),
    Big("business:export", _("To download the farm's records"), ("GET",), data="farm"),
    Big("user_create", _("To let someone else in")),
    Big("user_edit", _("To change what someone can do"), args=1),
]
BY_NAME = {b.name: b for b in BIG}


def of(request):
    """The big action this request is, or None."""
    match = getattr(request, "resolver_match", None)
    b = BY_NAME.get(match.view_name) if match else None
    return b if b is not None and ("GET" if request.method == "HEAD" else request.method) in b.methods else None


@lru_cache(maxsize=1)
def _paths():
    return [(b, "^" + reverse(b.name, args=[987654321] * b.args).replace("987654321", "[^/]+").replace(".", r"\.") + "$") for b in BIG]


def patterns():
    """For the page (static/js/pin.js): [[methods, address pattern, why]]."""
    return [[" ".join(b.methods), path, str(b.why)] for b, path in _paths()]


def wanted(lock):
    return lock is not None and lock.big and quicklock.readable(lock)


def _minutes():
    from .models import SecuritySettings

    row = SecuritySettings.objects.filter(pk=1).only("pin_minutes").first()
    return row.pin_minutes if row else 5


def given(request):
    """The PIN was right just now. How many seconds the page may count on it (0: this one action)."""
    minutes = _minutes()
    request.session[OK] = {"at": time.time(), "once": not minutes}
    return minutes * 60


def ok(request):
    """Was the PIN typed lately enough? One typed for a single action is used up."""
    said = request.session.get(OK)
    if not said:
        return False
    if said["once"]:
        request.session.pop(OK, None)
        return time.time() - said["at"] < ONCE_FOR
    return time.time() - said["at"] < _minutes() * 60


def stop(request, big):
    """No PIN yet: a script is told so, a person gets the PIN page and comes back to the page they were on."""
    if request.META.get("HTTP_X_FT_REPLAY") == "1":          # kept with no signal: it needs a person
        return _not_done(JsonResponse({"ok": False, "why": "fix", "location": ""}))
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.headers.get("HX-Request"):
        return _not_done(HttpResponse(status=428))
    if "prefetch" in (request.META.get("HTTP_SEC_PURPOSE", "") + request.META.get("HTTP_PURPOSE", "")).lower():
        return HttpResponse(status=503)
    back = request.META.get("HTTP_REFERER", "")
    safe = url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    parts = urlsplit(back)
    nxt = parts.path + ("?" + parts.query if parts.query else "") if safe else reverse("home")
    return _not_done(redirect(reverse("pin_page") + "?" + urlencode({"next": nxt, "for": big.name})))


def _not_done(response):
    """A redirect here doesn't mean "saved" (core/offline.py keeps the key of what was saved)."""
    response.ft_not_done = True
    return response
