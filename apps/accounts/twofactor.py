"""Two-step sign-in: the second step after the password.

  * The step is a 6-digit code from an authenticator app (Google, Microsoft…: totp.py) or one sent by email.
    With the app, a code by email can be kept as a backup, for when the phone isn't there.
  * Ten recovery codes, each good once, for when neither works. Only their hashes are kept.
  * A trusted device isn't asked again for the admin's number of days. Changing the password forgets them all.
  * The app's key is encrypted in the database (and so in every backup) with a key made from SECRET_KEY. On a server
    with another SECRET_KEY it can't be read: recovery codes and email codes still work there, or
    `manage.py two_step_off <username>` on the server.
  * Before a change to any of this it asks "is it you?": a code when two-step sign-in is on, else the password —
    unless they gave it just now (`fresh`). So an unlocked phone, even with the password, isn't enough to move the
    second step to someone else. A new email address is confirmed with a code sent there first.
"""
import logging
import re
import secrets
import time

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import F
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _

from . import totp
from .models import SecuritySettings, SignInHow, TwoFactor, TwoFactorMethod, UserProfile

logger = logging.getLogger(__name__)

PENDING = "2fa_pending"          # session: a password was right, the code is still to come
PENDING_MAX_AGE = 15 * 60        # seconds to type the code (an email can take a while)
ROUNDS = 3                       # times the codes ran out before signing in to the account pauses
TRUST_COOKIE = "ft_2fa_trust"
BACKEND = "apps.accounts.backends.UsernameOrEmailBackend"
FRESH = "2fa_fresh"              # session: when they last showed it's them
NEW_EMAIL = "2fa_new_email"      # session: the address waiting for its code
FRESH_FOR = 15 * 60
MAILED = "2fa_mailed"            # session: the codes emailed lately [{"uid", "to", "h", "at"}]
MAILED_KEEP = 3                  # a slow email's code still works after "Send again"
RESEND_WAIT = 45                 # seconds before "Send again"
LATER_DAYS = 30                  # "Not now" on Home
LOW_CODES = 3                    # fewer recovery codes left than this: time for new ones


# ── The admin's numbers ───────────────────────────────────────────────────
def _conf():
    from apps.core.ratelimit import conf

    return conf()


def max_tries():
    """Wrong codes before starting again from the password — the admin's number (limit_two_step)."""
    return _conf()["limit_two_step"] or 5


def conf_minutes():
    return _conf()["limit_login_minutes"] or 15


def policy():
    """The site's rules, without making the row (a page shouldn't write)."""
    return SecuritySettings.objects.filter(pk=1).first() or SecuritySettings(pk=1)


# ── Too many wrong codes ──────────────────────────────────────────────────
def _rounds_key(user):
    return f"2fa-rounds:{user.pk}"


def code_rounds_over(user):
    """The codes ran out ROUNDS times lately: signing in to this account pauses (the password alone isn't enough)."""
    return cache.get(_rounds_key(user), 0) >= ROUNDS


def codes_ran_out(request, user):
    """One more round of wrong codes; it lasts the admin's pause (limit_login_minutes) after the last one. Whoever it
    was knew the password, so the owner is told."""
    from apps.core.ratelimit import client_ip, note

    n = cache.get(_rounds_key(user), 0) + 1
    cache.set(_rounds_key(user), n, conf_minutes() * 60)
    note("two-step", client_ip(request), user.get_username())
    with translation.override(user.profile.language):       # the owner's, not that browser's
        notify(request, user, _("Someone typed your password but not the code"),
               _("On %(when)s someone typed the right password for your FinTrack account, then wrong codes, from internet address %(ip)s. "
                 "They did not get in. If it wasn't you, someone knows your password: change it now.")
               % {"when": when_text(), "ip": client_ip(request) or "?"}, kind="knows")
    return n >= ROUNDS


def _wrong_key(user):
    return f"2fa-wrong:{user.pk}"


def paused(user):
    """Signed in already, and too many wrong codes on the account pages (someone at an open screen): wait."""
    return cache.get(_wrong_key(user), 0) >= max_tries()


def wrong_code(user, request=None, password=False):
    from . import history
    from .models import EventKind

    if request is not None:
        history.add(request, user, EventKind.WRONG_PASSWORD if password or not enabled_for(user) else EventKind.WRONG_CODE)
    cache.set(_wrong_key(user), cache.get(_wrong_key(user), 0) + 1, conf_minutes() * 60)


def right_code(user):
    cache.delete(_wrong_key(user))


# ── The person's own settings ─────────────────────────────────────────────
def get_two_factor(user):
    try:
        return user.two_factor
    except TwoFactor.DoesNotExist:
        return None


def enabled_for(user):
    """The person's TwoFactor when two-step sign-in is on for them, else None."""
    tf = get_two_factor(user) if user.pk else None
    return tf if tf is not None and tf.enabled else None


def keep_secret(plain):
    """The app's key as stored."""
    from apps.core.mailer import lock

    return lock(plain)


def secret_of(tf):
    """The app's key; "" when there is none, None when this server can't read it (another SECRET_KEY)."""
    from apps.core.mailer import unlock

    if re.fullmatch(r"[A-Z2-7]{16,64}", tf.secret or ""):      # from before keys were encrypted
        return tf.secret
    return unlock(tf.secret)


def new_recovery_codes(tf):
    """Ten new ones, in plain text, to show once; the old ones stop working. The caller saves."""
    codes = totp.new_recovery_codes()
    tf.recovery_codes = [totp.hash_code(c) for c in codes]
    return codes


def forget_devices(user):
    TwoFactor.objects.filter(user=user).update(generation=F("generation") + 1)


# ── Codes by email ────────────────────────────────────────────────────────
def mail_works():
    """Is there a mail server? Without one a code would never arrive, so codes by email aren't offered."""
    from apps.core import mailer

    return not settings.EMAIL_BACKEND.endswith("mailer.Backend") or mailer.smtp_config() is not None


def email_offered(user, rules=None):
    """May this person choose codes by email (as the step, or as the backup)?"""
    return bool((rules or policy()).email_codes and mail_works())


def email_usable(user, tf, rules=None):
    """Does a code by email count for signing in to this account?"""
    if not user.email:
        return False
    if tf.method == TwoFactorMethod.EMAIL:
        return True                    # their only step: stays even when the admin has turned email off since
    return tf.email_backup and (rules or policy()).email_codes


def masked_email(email):
    """"so•••@gmail.com": enough to know which inbox, not enough to learn the address."""
    name, _at, host = (email or "").partition("@")
    return f"{name[:2] if len(name) > 3 else name[:1]}•••@{host}" if host else ""


def _digest(user, code):
    return salted_hmac("fintrack-2fa-mail", f"{user.pk}:{code}", algorithm="sha256").hexdigest()


def _mailed(request, user, to=None):
    """The codes emailed to this address (theirs) that still work, newest last."""
    to = to or user.email
    oldest = time.time() - policy().email_code_minutes * 60
    return [m for m in request.session.get(MAILED, []) if m["uid"] == user.pk and m["to"] == to and m["at"] > oldest]


def last_mailed(request, user, to=None):
    """(a code is on its way, seconds until "Send again")."""
    sent = _mailed(request, user, to)
    return bool(sent), max(int(RESEND_WAIT - (time.time() - sent[-1]["at"])), 0) if sent else 0


def send_code(request, user, to=None):
    """Emails a new code (to their address, or a new one being confirmed). "" when it went, else what to tell the person."""
    from apps.core import mailer
    from apps.core.ratelimit import client_ip, note, over

    from .signins import describe

    to = to or user.email
    wait = last_mailed(request, user, to)[1]
    if wait:
        return _("A code was sent just now. Wait %(n)s seconds before asking for another.") % {"n": wait}
    if over("2fa-mail", user.pk, _conf()["limit_code_mail"] or 5, 3600):
        note("code-mail", client_ip(request), user.get_username())
        return _("Too many codes were sent in the last hour. Use the newest one, or a recovery code.")
    code = f"{secrets.randbelow(10 ** totp.DIGITS):0{totp.DIGITS}d}"
    ctx = {"user": user, "code": code, "minutes": policy().email_code_minutes, "ip": client_ip(request) or "?",
           "device": describe(request.META.get("HTTP_USER_AGENT", ""))}
    msg = EmailMultiAlternatives(_("%(code)s is your FinTrack code") % {"code": code},
                                 render_to_string("accounts/email/code.txt", ctx, request=request), None, [to])
    msg.attach_alternative(render_to_string("accounts/email/code.html", ctx, request=request), "text/html")
    try:
        with mailer.direct():          # now, not through the worker: they're waiting for it, and a failure must show
            msg.send()
    except Exception:  # noqa: BLE001
        logger.exception("Couldn't email a sign-in code to user %s", user.pk)
        return _("The email couldn't be sent. Try again in a minute, or use a recovery code.")
    request.session[MAILED] = (_mailed(request, user, to) + [{"uid": user.pk, "to": to, "h": _digest(user, code), "at": time.time()}])[-MAILED_KEEP:]
    return ""


def check_mailed(request, user, code, to=None):
    """Is this one of the codes just emailed to them? Uses them all up when it is."""
    code = totp.only_digits(code)
    if len(code) != totp.DIGITS:
        return False
    digest = _digest(user, code)
    if any([constant_time_compare(m["h"], digest) for m in _mailed(request, user, to)]):
        request.session.pop(MAILED, None)
        return True
    return False


# ── Is the code right? ────────────────────────────────────────────────────
def check_code(tf, code, allow_recovery=True, request=None):
    """"app", "email" or "recovery" when the code is right (and uses it up), else None. `request` lets emailed codes count."""
    now = timezone.now()
    with transaction.atomic():
        row = TwoFactor.objects.select_for_update().filter(pk=tf.pk, enabled=True).first()
        if row is None:
            return None
        secret = secret_of(row) if row.method == TwoFactorMethod.APP else ""
        step = totp.verify(secret, code, row.last_step) if secret else None
        if step is not None:
            # Only from an older step: the same code sent twice at once counts once, whatever the database locks.
            if not TwoFactor.objects.filter(pk=row.pk, last_step__lt=step).update(last_step=step, last_used_at=now):
                return None
            if row.secret == secret:                # from before keys were encrypted
                TwoFactor.objects.filter(pk=row.pk).update(secret=keep_secret(secret))
            tf.last_step, tf.last_used_at = step, now
            return "app"
        if request is not None and email_usable(row.user, row) and check_mailed(request, row.user, code):
            TwoFactor.objects.filter(pk=row.pk).update(last_used_at=now)
            tf.last_used_at = now
            return "email"
        digest = totp.hash_code(code)
        if allow_recovery and digest in row.recovery_codes:
            row.recovery_codes = [h for h in row.recovery_codes if h != digest]
            row.last_used_at = now
            row.save(update_fields=["recovery_codes", "last_used_at"])
            tf.recovery_codes, tf.last_used_at = row.recovery_codes, now
            return "recovery"
    return None


# ── Trusted devices: no code on this browser for the admin's number of days ──
def _trust_value(user, generation):
    return f"{user.pk}:{generation}"


def is_trusted(request, user, tf, rules=None):
    days = (rules or policy()).trust_days
    if not days:
        return False
    value = request.get_signed_cookie(TRUST_COOKIE, default=None, salt="2fa-trust", max_age=days * 86400)
    return value == _trust_value(user, tf.generation)


def trust_device(response, request, user, tf, rules=None):
    days = (rules or policy()).trust_days
    if days:
        response.set_signed_cookie(TRUST_COOKIE, _trust_value(user, tf.generation), salt="2fa-trust", max_age=days * 86400,
                                   httponly=True, secure=request.is_secure(), samesite="Lax")


def password_changed(user, request=None, response=None):
    """Whoever learned the old password may have trusted a device with it: every device is asked again, except the one
    the person is changing it from (when it was trusted)."""
    tf = enabled_for(user)
    if tf is None:
        return
    keep = request is not None and response is not None and is_trusted(request, user, tf)
    forget_devices(user)
    if keep:
        tf.refresh_from_db(fields=["generation"])
        trust_device(response, request, user, tf)


# ── "Is it you?" before a change ──────────────────────────────────────────
def fresh(request):
    return time.time() - request.session.get(FRESH, 0) < FRESH_FOR


def make_fresh(request):
    request.session[FRESH] = time.time()


# ── The two steps ─────────────────────────────────────────────────────────
def start_pending(request, user, remember, next_url):
    request.session.pop(MAILED, None)
    request.session[PENDING] = {"uid": user.pk, "remember": bool(remember), "next": next_url or "", "at": time.time(), "tries": 0}


def pending_user(request):
    data = request.session.get(PENDING)
    if not data or time.time() - data.get("at", 0) > PENDING_MAX_AGE:
        request.session.pop(PENDING, None)
        return None, None
    user = get_user_model().objects.filter(pk=data["uid"], is_active=True).first()
    return user, data


def finish_login(request, user, remember, response_factory, new_account=False, how=SignInHow.PASSWORD):
    """Signs the person in for real and returns the response to send."""
    request.session.pop(PENDING, None)
    request.session.pop(MAILED, None)
    login(request, user, backend=BACKEND)
    if how != SignInHow.TRUSTED:       # a trusted device gave no code: changing two-step sign-in still asks for one
        make_fresh(request)
    # Remember me: keep the sign-in for SESSION_COOKIE_AGE (30 days); otherwise until the browser closes.
    request.session.set_expiry(None if remember else 0)
    profile, _created = UserProfile.objects.get_or_create(user=user)
    translation.activate(profile.language)
    response = response_factory()
    response.set_cookie(settings.LANGUAGE_COOKIE_NAME, profile.language)
    from . import signins

    signins.record(request, response, user, new_account=new_account, how=SignInHow.NEW if new_account else how)
    return response


# ── How well the account is protected (the account page, and a word on Home) ──
def checkup(user, tf=None):
    """The things that keep the account safe: [{"ok", "title", "text", "url", "do"}]."""
    acct = reverse("account_settings")
    out = [{"ok": bool(user.email), "title": _("Your email is added"), "missing": _("Add your email"),
            "text": _("To reset a forgotten password, and to tell you when a new device signs in."), "url": acct + "#email", "do": _("Add")}]
    out.append({"ok": tf is not None, "title": _("Two-step sign-in is on"), "missing": _("Turn on two-step sign-in"),
                "text": _("Your password alone won't open your account."), "url": reverse("two_factor_setup"), "do": _("Turn on")})
    if tf is not None:
        out.append({"ok": tf.recovery_left >= LOW_CODES, "title": _("You have recovery codes"), "missing": _("Make new recovery codes"),
                    "text": _("They let you in when you lose your phone."), "url": reverse("two_factor_recovery"), "do": _("Make")})
        if tf.method == TwoFactorMethod.APP and secret_of(tf) is None:
            out.append({"ok": False, "title": "", "missing": _("Set up your authenticator app again"),
                        "text": _("This server can't read the app's key any more (the server was moved). Turn two-step sign-in off with a recovery code, then on again."),
                        "url": reverse("two_factor_disable"), "do": _("Fix")})
    from . import quicklock

    lock = quicklock.of(user)
    out.append({"ok": lock is not None and quicklock.readable(lock), "title": _("The quick lock is on"), "missing": _("Turn on the quick lock"),
                "text": _("A short PIN after a few minutes away, so nobody who picks up your phone sees your money."), "url": reverse("quick_lock"), "do": _("Turn on")})
    return out


def suggest(user):
    """Home's quiet word about two-step sign-in: not when it's on, nor within a month of "Not now"."""
    if enabled_for(user):
        return False
    profile = getattr(user, "profile", None)
    later = profile.two_step_later if profile else None
    return later is None or later <= timezone.localdate()


# ── Security emails ───────────────────────────────────────────────────────
def when_text():
    from django.utils.formats import date_format

    return date_format(timezone.localtime(), "j M Y, g:i A")


def notify(request, user, subject, message, to=None, *, kind="other", sign_in=None, old_email=""):
    """A short security email ("your password was changed"…) with its "This wasn't me" button (alerts.py). Never blocks what
    it reports: a mail outage is only logged. Without an email address the alert is still kept, to be asked on a device."""
    from . import alerts

    to = to or user.email
    button = ""
    try:
        with transaction.atomic():
            _alert, button = alerts.make(request, user, kind, message, sign_in=sign_in, old_email=old_email, link=bool(to))
    except Exception:  # noqa: BLE001
        logger.exception("Couldn't keep a security alert for user %s", user.pk)
    if not to:
        return
    ctx = {"user": user, "message": message, "subject": subject, "button_url": button, "days": policy().alert_days,
           "reset_url": request.build_absolute_uri(reverse("password_reset")),
           "account_url": request.build_absolute_uri(reverse("account_settings"))}
    try:
        msg = EmailMultiAlternatives(subject, render_to_string("accounts/email/security_notice.txt", ctx, request=request), None, [to])
        msg.attach_alternative(render_to_string("accounts/email/security_notice.html", ctx, request=request), "text/html")
        msg.send()
    except Exception:  # noqa: BLE001
        logger.exception("Couldn't send a security email to user %s", user.pk)
