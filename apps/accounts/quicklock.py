"""The quick lock: a short PIN after some minutes away, so nobody who picks up an open phone sees the money.

  * Each person turns it on for themselves (Account & security → Quick lock): 4–6 digits, how long, and on phones only or on
    every device. A row in QuickLock = on.
  * The server decides, not only the page: a sign-in (SignIn) that hasn't been used by hand for that long gets no page at
    all until its PIN (QuickLockMiddleware). "By hand" = opening a page, a search, or the page saying someone is touching it
    (static/js/lock.js). A page asking for news by itself (the bell) doesn't count.
  * The page covers itself at the same moment (lock.js), without leaving: what was being typed is still there after the PIN.
    It covers pages kept for no signal too, and with no signal the PIN is checked on the phone.
  * The admin's number of wrong PINs (limit_pin) signs that device out: then it's the password again. Forgot the PIN: the same.
  * The PIN is kept as a hash keyed with SECRET_KEY: 4 digits are quickly guessed from a plain hash. On a server with another
    SECRET_KEY it can't be read, so the lock counts as off there and the account page asks for a new PIN.
"""
import re
import secrets
from datetime import timedelta

from django.db.models import F, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import LockWhere, QuickLock, SignIn
from .totp import only_digits

SALT = "fintrack-quick-lock"
MIN_DIGITS, MAX_DIGITS = 4, 6
GRACE = timedelta(seconds=60)         # the page tells the server about touches at most every 40 seconds
TOUCH = timedelta(seconds=20)
COMMON = {"2580", "0852", "1004", "1212", "1313", "6969", "1122", "2000", "7777", "4321", "121212", "112233", "123123", "102030", "159753"}


# ── The PIN ───────────────────────────────────────────────────────────────
def _hash(value, algorithm="sha256"):
    return salted_hmac(SALT, value, algorithm=algorithm).hexdigest()


def _this_server():
    return _hash("server")[:10]


def keep_pin(pin):
    salt = secrets.token_hex(8)
    return f"{_this_server()}${salt}${_hash(f'{salt}:{pin}')}"


def readable(lock):
    return lock.pin.startswith(_this_server() + "$")


def is_pin(lock, pin):
    try:
        _server, salt, digest = lock.pin.split("$")
    except ValueError:
        return False
    return readable(lock) and constant_time_compare(digest, _hash(f"{salt}:{only_digits(pin)}"))


def too_easy(pin):
    """1111, 1234, 9876, 2580…: the first ones anyone tries."""
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    return pin in COMMON or steps in ({0}, {1}, {9})


# ── Is it on, and is it locked? ───────────────────────────────────────────
def of(user):
    return QuickLock.objects.filter(user=user).first()


def handheld(user_agent):
    return bool(re.search(r"iPhone|iPad|iPod|Android|Mobile", user_agent or ""))


def applies(lock, row):
    """By the browser it signed in with: "Desktop site" in a phone's menu must not switch the lock off."""
    return lock is not None and readable(lock) and (lock.where == LockWhere.ALL or handheld(row.user_agent))


def row_of(request):
    from .signins import SESSION_KEY

    pk = request.session.get(SESSION_KEY)
    return SignIn.objects.filter(pk=pk, user=request.user).first() if pk else None


def is_locked(lock, row, now=None):
    now = now or timezone.now()
    return row.locked_at is not None or now - (row.hand_at or row.last_seen) > timedelta(minutes=lock.after) + GRACE


def used(row):
    """Touched just now. Never opens a locked one: the row is changed only while it isn't."""
    now = timezone.now()
    SignIn.objects.filter(Q(hand_at__isnull=True) | Q(hand_at__lt=now - TOUCH), pk=row.pk, locked_at__isnull=True).update(hand_at=now)


def lock_now(row):
    SignIn.objects.filter(pk=row.pk, locked_at__isnull=True).update(locked_at=timezone.now())


def unlock(row):
    SignIn.objects.filter(pk=row.pk).update(locked_at=None, pin_tries=0, hand_at=timezone.now())


def tries_allowed():
    from apps.core.ratelimit import conf

    return conf()["limit_pin"] or 5


def try_pin(lock, row, pin):
    """(is it right, tries left). Counted before it's looked at, so many at once don't get more tries."""
    most = tries_allowed()
    if not SignIn.objects.filter(pk=row.pk, pin_tries__lt=most).update(pin_tries=F("pin_tries") + 1):
        return False, 0
    if is_pin(lock, pin):
        unlock(row)
        return True, most
    row.refresh_from_db(fields=["pin_tries"])
    return False, max(most - row.pin_tries, 0)


def save(user, row, *, pin="", after, where, big=True):
    """On, or changed. This device is in use now; the others start from when they were last seen."""
    values = {"after": after, "where": where, "big": big}
    if pin:
        values |= {"pin": keep_pin(pin), "digits": len(pin)}
    lock, _new = QuickLock.objects.update_or_create(user=user, defaults=values)
    SignIn.objects.filter(user=user, ended_at__isnull=True).exclude(pk=row.pk if row else None).update(hand_at=None)
    if row:
        unlock(row)
    return lock


def off(user):
    QuickLock.objects.filter(user=user).delete()
    SignIn.objects.filter(user=user).update(locked_at=None, pin_tries=0, hand_at=None)
