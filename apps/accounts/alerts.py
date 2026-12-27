"""Security emails with a "This wasn't me" button, and the same question on a device they already used.

  * twofactor.notify() makes one SecurityAlert for each security email (new device, password, email, two-step…) with a link of
    its own; only its hash is kept. It works for the admin's number of days (SecuritySettings.alert_days), once.
  * Opening the link only shows a page (mail programs open links by themselves); its button does the work (`secure`): everyone
    is signed out, trusted devices are forgotten, the old password stops working, an email address changed since from that
    device goes back, passkeys added since are gone — and they choose a new password right there.
  * It never turns two-step sign-in off: someone who only got into the mailbox must not get past the second step with it.
  * Signed in on a device they used before the new one: Home and the account page ask "Was this you?" too, for people without
    an email. There, "No" signs the others out and leads to a new password; the password itself stays until they change it.
"""
import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import AlertKind, SecurityAlert, SecuritySettings, SignIn, TwoFactor

KEEP = timedelta(days=90)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def make(request, user, kind, text, *, sign_in=None, old_email="", link=True):
    """(the alert, its "This wasn't me" address or "")."""
    from . import signins

    if sign_in is None and getattr(request, "session", None) is not None:
        sign_in = SignIn.objects.filter(pk=request.session.get(signins.SESSION_KEY), user=user).first()
    token = secrets.token_urlsafe(32) if link else ""
    alert = SecurityAlert.objects.create(user=user, kind=kind, text=text, sign_in=sign_in, device=sign_in.device if sign_in else "",
                                         old_email=old_email, token=_hash(token) if link else None)
    SecurityAlert.objects.filter(user=user, created_at__lt=timezone.now() - KEEP).delete()
    return alert, request.build_absolute_uri(reverse("security_alert", args=[token])) if link else ""


def _since():
    return timezone.now() - timedelta(days=SecuritySettings.load().alert_days)


def by_token(token):
    """The alert a link belongs to, while it works: not too old, not used, the account still open."""
    alert = SecurityAlert.objects.select_related("user", "sign_in").filter(token=_hash(token), created_at__gte=_since(), user__is_active=True).first()
    return alert if alert is not None and alert.answer != "not" else None


def to_ask(request):
    """The newest "Was this you?" for this page: a new device that signed in after this one was first used."""
    from . import signins

    now = SignIn.objects.filter(pk=request.session.get(signins.SESSION_KEY), user=request.user).first()
    if now is None:
        return None
    first = now.created_at
    if now.device:
        first = SignIn.objects.filter(user=request.user, device=now.device).order_by("created_at").values_list("created_at", flat=True).first() or first
    alert = (SecurityAlert.objects.filter(user=request.user, kind=AlertKind.DEVICE, answer="", created_at__gte=max(_since(), first))
             .exclude(sign_in=now).select_related("sign_in").first())
    if alert is None or (alert.device and alert.device == now.device):
        return None
    alert.label = alert.sign_in.name or signins.describe(alert.sign_in.user_agent) if alert.sign_in else ""
    return alert


def answer(alert, what):
    alert.answer, alert.answered_at = what, timezone.now()
    alert.save(update_fields=["answer", "answered_at"])


def _done_since(alert, **kw):
    """This one, and what else was done from the same device since."""
    rows = SecurityAlert.objects.filter(user=alert.user, created_at__gte=alert.created_at, **kw).order_by("created_at", "pk")
    return [a for a in rows if a.pk == alert.pk or (alert.device and a.device == alert.device) or (alert.sign_in_id and a.sign_in_id == alert.sign_in_id)]


def two_step_since(alert):
    """Was two-step sign-in turned on from that device? Then only an admin can turn it off (see above)."""
    return bool(_done_since(alert, kind=AlertKind.TWO_STEP)) and TwoFactor.objects.filter(user=alert.user, enabled=True, enabled_at__gte=alert.created_at).exists()


def email_since(alert):
    """The address to go back to, when that device changed it (and nobody else has it now)."""
    from .forms import email_taken

    changes = _done_since(alert, kind=AlertKind.EMAIL)
    old = changes[0].old_email if changes else ""
    return old if old and old.lower() != alert.user.email.lower() and not email_taken(old, exclude=alert.user) else ""


def secure(alert, request=None):
    """"This wasn't me": the account is the owner's again. Returns the user, whose next step is a new password."""
    from . import history, signins, twofactor
    from .models import EventKind

    with transaction.atomic():
        answer(alert, "not")                               # a write first: SQLite can't turn a read into a write while another writes
        user = get_user_model().objects.select_for_update().get(pk=alert.user_id)
        alert.user = user
        old = email_since(alert)
        if old:
            user.email = old
        user.set_password(secrets.token_urlsafe(32))       # not "unusable": "Forgot password?" must keep working for them
        user.save(update_fields=["email", "password"])
        user.passkeys.filter(created_at__gte=alert.created_at).delete()
        user.trusted_people.filter(created_at__gte=alert.created_at).delete()      # someone who added themselves
        twofactor.forget_devices(user)
        user.push_devices.all().delete()
        SecurityAlert.objects.filter(user=user, answer="").exclude(pk=alert.pk).filter(kind=AlertKind.DEVICE, device=alert.device).update(
            answer="not", answered_at=timezone.now())
    signins.sign_out_all(user)
    history.add(request, user, EventKind.NOT_ME)
    return user
