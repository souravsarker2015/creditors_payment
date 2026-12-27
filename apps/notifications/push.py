"""Notifications on the phone with FinTrack closed (Web Push, the `pywebpush` package).

How it goes
    A person turns it on for a device (Notifications → "Show them on this device too"): the browser gives an address at
    its own push service (Google's, Mozilla's, Apple's, Microsoft's) and two keys → PushDevice. The background worker
    looks every minute (core/jobs.py → run_due) for notifications nobody has pushed or read yet, encrypts each one for
    each device and hands it to that service, which wakes the phone. Only the phone can read it: the text is sealed with
    the device's keys, and the service sees just that something came.

What is pushed
    Unread notifications from the last day, made after the device was added. A person picks "only what needs me"
    (heads-up and critical — the start) or everything, whether the text shows on the lock screen, and whether amounts
    show in it (core/masking.py). More than
    three at once go as one. In quiet hours nothing goes unless the admin lets critical ones through; they go when
    the hours end. The last hour's dollar reminders (cards/usdfix.py) are pushed at once, with their email.

Keys
    The site's own key pair (VAPID) is made the first time it's needed and kept on ServerSettings, the private half
    encrypted like the SMTP password. If this server can't read it (another SECRET_KEY), a new pair is made: devices
    sign up again by themselves the next time the app is opened on them (static/js/bell.js compares the public key).

A device the service no longer knows (404 / 410: the app was removed, permission taken back) is deleted; one that keeps
failing for two weeks too.
"""
import base64
import json
import logging
from datetime import timedelta
from urllib.parse import urlsplit

from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _, ngettext

from apps.core.masking import mask

from .models import Level, Notification, PushDevice

log = logging.getLogger(__name__)

# Only the browsers' own push services: the address comes from the page, and the server must never be sent elsewhere.
SERVICES = ("fcm.googleapis.com", "android.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com")
NEEDS = (Level.WARN, Level.CRITICAL)
FRESH = timedelta(hours=24)          # older ones aren't worth waking a phone for
ONE_BY_ONE = 3                       # more than this at once: one push for all
TIMEOUT = 10                         # seconds, for each device
KEEP_FAILING = timedelta(days=14)
MAX_DEVICES = 10                     # each person's; the oldest makes room


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


# ── The site's keys ─────────────────────────────────────────────────────────

def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _make_keys():
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    key = ec.generate_private_key(ec.SECP256R1())
    return (_b64(key.private_numbers().private_value.to_bytes(32, "big")),
            _b64(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)))


def keys(s=None):
    """(private, public), made and saved the first time."""
    from apps.accounts.models import ServerSettings
    from apps.core import mailer

    s = s if s is not None else _settings()
    private = mailer.unlock(s.push_key)
    if private and s.push_public:
        return private, s.push_public
    private, public = _make_keys()
    ServerSettings.load()
    # two at once: the first one's pair is kept, and both use it
    if not ServerSettings.objects.filter(pk=1, push_key=s.push_key).update(push_key=mailer.lock(private), push_public=public):
        s = ServerSettings.objects.get(pk=1)
        return mailer.unlock(s.push_key), s.push_public
    return private, public


def offered(s=None):
    """Whether a device can be added: the admin has it on, and the worker is there to send."""
    from apps.core import jobs

    s = s if s is not None else _settings()
    return bool(s.notify_on and s.push_on and jobs.background())


# ── Devices ─────────────────────────────────────────────────────────────────

def good_address(url):
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == s or host.endswith("." + s) for s in SERVICES)


def add_device(user, endpoint, p256dh, auth, name="", sign_in_device=""):
    """Remember this device for this person (and for nobody else: a phone two people sign in on belongs to the last
    one). None when the address or keys can't be right."""
    if len(endpoint) > 1000 or not good_address(endpoint):
        return None
    try:
        sizes = [len(base64.urlsafe_b64decode(k + "=" * (-len(k) % 4))) for k in (p256dh, auth)]
    except ValueError:
        return None
    if sizes != [65, 16]:
        return None
    PushDevice.objects.filter(endpoint=endpoint).exclude(user=user).delete()
    device, _new = PushDevice.objects.update_or_create(user=user, endpoint=endpoint, defaults={
        "p256dh": p256dh, "auth": auth, "name": name[:60], "failing_since": None, "sign_in_device": sign_in_device})
    extra = PushDevice.objects.filter(user=user).order_by("-created_at", "-pk").values_list("pk", flat=True)[MAX_DEVICES:]
    PushDevice.objects.filter(pk__in=list(extra)).delete()
    return device


def device_name(agent):
    """"Chrome on Android" from the browser's own description, for the list of devices."""
    system = next((label for word, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                             ("Mac OS", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux")) if word in agent), "")
    browser = next((label for word, label in (("Edg", "Edge"), ("OPR", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                                              ("Firefox", "Firefox"), ("CriOS", "Chrome"), ("Chrome", "Chrome"), ("Safari", "Safari")) if word in agent), "")
    if browser and system:
        return _("%(browser)s on %(system)s") % {"browser": browser, "system": system}
    return browser or system or _("This device")


# ── Sending ─────────────────────────────────────────────────────────────────

def _post(device, data, private, urgent):
    """One push. Raises WebPushException. (On its own so tests never reach a push service.)"""
    from pywebpush import webpush

    from apps.business.core.summary import site_url

    host = urlsplit(site_url()).hostname or ""               # who sends it, as the push services ask: the site, never an email address
    webpush({"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}}, data=data,
            vapid_private_key=private, vapid_claims={"sub": f"https://{host}" if "." in host else "https://localhost"},
            ttl=60 * 60 * 24, timeout=TIMEOUT, headers={"Urgency": "high" if urgent else "normal"})


def send(user, title, body="", url="", *, tag="", urgent=False, devices=None, private_text=None):
    """Push one message to a person's devices. Returns how many took it. Never raises."""
    devices = list(PushDevice.objects.filter(user=user)) if devices is None else list(devices)
    if not devices:
        return 0
    profile = _profile(user)
    if private_text is None:
        private_text = not profile["details"]
    if profile["hide"]:                                      # ••• for amounts (core/masking.py)
        title, body = mask(title), mask(body)
    if private_text:
        title, body = _("Something in FinTrack needs you"), _("Open the app to see it.")
    unread = Notification.objects.filter(user=user, read_at__isnull=True).count()
    data = json.dumps({"title": str(title)[:200], "body": str(body)[:400], "url": url or reverse("notifications"), "tag": tag,
                       "unread": unread, "urgent": urgent}, ensure_ascii=False)
    try:
        private, _public = keys()
    except Exception:  # noqa: BLE001
        log.exception("push: the site's keys")
        return 0
    took, now = 0, timezone.now()
    for d in devices:
        try:
            _post(d, data, private, urgent)
        except Exception as exc:  # noqa: BLE001 — one device failing leaves the others
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410) or (d.failing_since and now - d.failing_since > KEEP_FAILING):
                PushDevice.objects.filter(pk=d.pk).delete()
            elif not d.failing_since:
                PushDevice.objects.filter(pk=d.pk).update(failing_since=now)
            # the address is the device's secret: only the service's name goes in the log
            log.warning("push to %s for user %s failed: %s", urlsplit(d.endpoint).hostname, user.pk, status or exc.__class__.__name__)
            continue
        took += 1
        PushDevice.objects.filter(pk=d.pk).update(last_ok_at=now, failing_since=None)
    return took


def _profile(user):
    from apps.accounts.models import UserProfile

    p = UserProfile.objects.filter(user=user).values("push_everything", "push_details", "language", "hide_amounts_out").first() or {}
    return {"hide": p.get("hide_amounts_out", False), "everything": p.get("push_everything", False), "details": p.get("push_details", True), "language": p.get("language") or "en"}


def run_due(now=None, quiet=False):
    """The worker, every minute: what came into the bell and hasn't been pushed. Returns how many messages went."""
    s = _settings()
    if not (s.notify_on and s.push_on):
        return 0
    if not s.push_public:
        keys(s)                                              # pages hand it to the devices that said yes before
    if not PushDevice.objects.exists():
        return 0
    if quiet and not s.push_quiet_critical:
        return 0                                             # it goes when the quiet hours end
    now = now or timezone.now()
    sent = 0
    waiting = (Notification.objects.filter(read_at__isnull=True, pushed_at__isnull=True, created_at__gte=now - FRESH,
                                           user__is_active=True, user__in=PushDevice.objects.values("user"))
               .select_related("user").order_by("user_id", "created_at", "pk"))
    if quiet:
        waiting = waiting.filter(level=Level.CRITICAL)
    people = {}
    for n in waiting:
        people.setdefault(n.user, []).append(n)
    for user, rows in people.items():
        # claimed before it's sent: a push service that hangs never makes the same news come twice
        ids = [n.pk for n in rows]
        if Notification.objects.filter(pk__in=ids, pushed_at__isnull=True).update(pushed_at=now) != len(ids):
            continue
        p = _profile(user)
        devices = list(PushDevice.objects.filter(user=user))
        since = min(d.created_at for d in devices) if devices else now
        rows = [n for n in rows if n.created_at >= since and (p["everything"] or n.level in NEEDS)]
        if not rows:
            continue
        with translation.override(p["language"]):
            if len(rows) > ONE_BY_ONE:
                rows.sort(key=lambda n: (n.level != Level.CRITICAL, n.level != Level.WARN))
                title = ngettext("%(n)s new thing in FinTrack", "%(n)s new things in FinTrack", len(rows)) % {"n": len(rows)}
                body = " · ".join(n.title for n in rows[:3]) + "…"
                sent += bool(send(user, title, body, reverse("notifications"), tag="ntf-many", urgent=any(n.level == Level.CRITICAL for n in rows),
                                  devices=devices, private_text=not p["details"]))
            else:
                for n in rows:
                    sent += bool(send(user, n.title, n.body, reverse("notification_open", args=[n.pk]), tag=f"ntf-{n.pk}",
                                      urgent=n.level == Level.CRITICAL, devices=devices, private_text=not p["details"]))
    return sent


def try_it(user_id):
    """"Send a test": straight to this person's devices, whatever the hour."""
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(pk=user_id).first()
    if user is None:
        return 0
    with translation.override(_profile(user)["language"]):
        return send(user, _("It works!"), _("This is how FinTrack will tell you when something needs you, even when it's closed."),
                    reverse("notifications") + "#choose", tag="ntf-test", private_text=False)
