"""Sending email: which SMTP server, and whether a message goes now or to the background worker.

EMAIL_BACKEND points at `Backend` below, so every email in the app (card warnings, reminders, password links,
security notices…) passes through here.

Which SMTP server
    1. What an admin saved under Account → Email & background jobs (`ServerSettings`). The password is stored
       encrypted with a key made from SECRET_KEY: a database copy alone doesn't give it away, and on a server with
       another secret key it can't be read (the admin types it again; until then the .env is used).
    2. Otherwise the server's .env (EMAIL_HOST_USER, EMAIL_HOST_PASSWORD…), as before.
    3. Neither: the message is printed to the server log instead of sent (development).

Now or later
    With background jobs on and the worker running (jobs.background()), a message sent while a page is being
    served is handed to the worker (tasks.send_email) and the page doesn't wait for the mail server. Inside the
    worker — and whenever the worker is off or down — it goes out right away. If handing it over fails, it goes
    out right away too: an email is never lost to a broken queue.
"""
import base64
import contextlib
import contextvars
import hashlib
import logging
from dataclasses import dataclass

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.mail.backends.base import BaseEmailBackend

log = logging.getLogger(__name__)

_DIRECT = contextvars.ContextVar("fintrack_mail_direct", default=False)
DEFAULT_PORTS = {"tls": 587, "ssl": 465, "none": 25}

RECENT_KEY = "mail:recent"
RECENT_KEEP = 30                       # the last emails the admin page lists (kept in the cache, 14 days)


# ── What went out (the admin page's "Recent emails") ───────────────────────

def note(messages, status, via, error=""):
    """Remember these messages for the admin page: status "sent", "queued" or "failed"; via "app" or "worker".
    Kept in the cache (Redis or files on a server, so the pages see the worker's), never in the database."""
    from django.core.cache import cache
    from django.utils import timezone

    try:
        rows = list(cache.get(RECENT_KEY) or [])
        at = timezone.now().isoformat()
        for m in messages:
            rows.insert(0, {"at": at, "subject": str(m.subject)[:140], "to": ", ".join(m.to)[:120], "status": status,
                            "via": via, "error": str(error)[:200]})
        cache.set(RECENT_KEY, rows[:RECENT_KEEP], 60 * 60 * 24 * 14)
    except Exception:  # noqa: BLE001 — a cache problem never stops an email
        log.exception("noting sent email")


def recent():
    """[{at (datetime), subject, to, status, via, error}], newest first."""
    from django.core.cache import cache
    from django.utils.dateparse import parse_datetime

    out = []
    for row in cache.get(RECENT_KEY) or []:
        row = dict(row)
        row["at"] = parse_datetime(row["at"])
        out.append(row)
    return out


# ── The saved password ──────────────────────────────────────────────────────

def _fernet():
    from cryptography.fernet import Fernet

    key = hashlib.sha256(("fintrack-smtp-password:" + settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def lock(text):
    """The password as stored: encrypted (empty stays empty)."""
    return _fernet().encrypt(text.encode()).decode() if text else ""


def unlock(token):
    """The stored password in plain text; "" when none is saved; None when it can't be read here (it was saved
    under another SECRET_KEY, e.g. a backup restored on a new server)."""
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:  # noqa: BLE001 — InvalidToken, or a damaged value
        return None


# ── Which server ────────────────────────────────────────────────────────────

@dataclass
class Smtp:
    source: str          # "admin" (saved in the app) or "env" (the server's .env)
    host: str
    port: int
    user: str
    password: str
    use_tls: bool
    use_ssl: bool
    from_email: str


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def smtp_config(s=None):
    """The SMTP server to use, or None (print to the log)."""
    s = s if s is not None else _settings()
    if s.smtp_host:
        password = unlock(s.smtp_password)
        if password is not None:
            security = s.smtp_security or "tls"
            sender = s.from_email or (f"FinTrack <{s.smtp_user}>" if "@" in (s.smtp_user or "") else settings.DEFAULT_FROM_EMAIL)
            return Smtp("admin", s.smtp_host, s.smtp_port or DEFAULT_PORTS.get(security, 587), s.smtp_user, password,
                        security == "tls", security == "ssl", sender)
    if settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD:
        return Smtp("env", settings.EMAIL_HOST, settings.EMAIL_PORT, settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD,
                    settings.EMAIL_USE_TLS, getattr(settings, "EMAIL_USE_SSL", False), settings.DEFAULT_FROM_EMAIL)
    return None


def connection(cfg, fail_silently=False, timeout=None):
    """A Django mail connection for this server (the console one when there's none). `timeout`: how long to wait for
    the mail server, in seconds (EMAIL_TIMEOUT when not given)."""
    if cfg is None:
        from django.core.mail.backends.console import EmailBackend as Console

        return Console(fail_silently=fail_silently)
    from django.core.mail.backends.smtp import EmailBackend as Smtp_

    return Smtp_(host=cfg.host, port=cfg.port, username=cfg.user or None, password=cfg.password or None,
                 use_tls=cfg.use_tls, use_ssl=cfg.use_ssl, timeout=timeout or settings.EMAIL_TIMEOUT, fail_silently=fail_silently)


def timeout_for(messages):
    """A file attached (the backup): the mail server takes a while to check it before it says "got it" — wait longer,
    or the mail arrives while the app reports it as failed."""
    if any(getattr(m, "attachments", None) for m in messages):
        return max(settings.EMAIL_ATTACHMENT_TIMEOUT, settings.EMAIL_TIMEOUT)
    return settings.EMAIL_TIMEOUT


def send_now(messages, fail_silently=False):
    """Send right away with the current SMTP settings. Returns how many went."""
    cfg = smtp_config()
    if cfg is not None and cfg.source == "admin":
        for m in messages:            # "from" left to the default: the address the admin chose
            if not m.from_email or m.from_email == settings.DEFAULT_FROM_EMAIL:
                m.from_email = cfg.from_email
    via = "worker" if _DIRECT.get() else "app"
    try:
        sent = connection(cfg, fail_silently, timeout_for(messages)).send_messages(messages) or 0
    except Exception as exc:
        note(messages, "failed", via, exc.__class__.__name__ + (f": {exc}" if str(exc) else ""))
        raise
    note(messages, "sent" if cfg is not None else "logged", via)
    return sent


@contextlib.contextmanager
def direct():
    """Inside this block email goes out right away, never to the worker (the worker itself uses it)."""
    token = _DIRECT.set(True)
    try:
        yield
    finally:
        _DIRECT.reset(token)


# ── Handing a message to the worker ─────────────────────────────────────────

def pack(msg):
    """A message as plain JSON for the queue, or None when it can't be (an attachment that's a MIME part)."""
    attachments = []
    for a in msg.attachments:
        if not isinstance(a, tuple) or len(a) != 3:
            return None
        name, content, mimetype = a
        if isinstance(content, str):
            content = content.encode()
        attachments.append([name, base64.b64encode(content).decode(), mimetype])
    return {
        "subject": str(msg.subject), "body": str(msg.body), "from": msg.from_email, "to": list(msg.to),
        "cc": list(msg.cc), "bcc": list(msg.bcc), "reply_to": list(msg.reply_to), "headers": dict(msg.extra_headers),
        "subtype": msg.content_subtype,
        "alternatives": [[str(c), m] for c, m in getattr(msg, "alternatives", [])],
        "attachments": attachments,
    }


def unpack(data):
    msg = EmailMultiAlternatives(subject=data["subject"], body=data["body"], from_email=data["from"], to=data["to"],
                                 cc=data["cc"], bcc=data["bcc"], reply_to=data["reply_to"], headers=data["headers"])
    msg.content_subtype = data.get("subtype") or "plain"
    for content, mimetype in data["alternatives"]:
        msg.attach_alternative(content, mimetype)
    for name, content, mimetype in data["attachments"]:
        msg.attach(name, base64.b64decode(content), mimetype)
    return msg


def _queue(messages):
    """Hand the messages to the worker as one task. Returns how many, or None when they must go now instead."""
    packed = [pack(m) for m in messages]
    if any(p is None for p in packed):
        return None
    try:
        from apps.core.tasks import send_email

        send_email.apply_async(args=[packed], retry=False)
    except Exception:  # noqa: BLE001 — the queue is down: send now instead
        log.exception("handing %s email(s) to the worker; sending now instead", len(packed))
        return None
    note(messages, "queued", "worker")
    return len(packed)


class Backend(BaseEmailBackend):
    """EMAIL_BACKEND: the right SMTP server, now or through the worker (see the module's notes)."""

    def send_messages(self, email_messages):
        from .masking import emails

        messages = emails(list(email_messages or []))      # ••• for people who hide amounts in what's sent to them
        if not messages:
            return 0
        if not _DIRECT.get():
            from apps.core import jobs

            if jobs.background():
                queued = _queue(messages)
                if queued is not None:
                    return queued
        return send_now(messages, fail_silently=self.fail_silently)
