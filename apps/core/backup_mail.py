"""Backups by email: a whole-system backup (backup.py) sent away from the server, so a copy lives outside it — if
the server is lost (a free VM reclaimed, a disk gone), the latest copy is in an inbox. Two kinds:

    weekly    every admin (plus "Also send to"), on the day and hour chosen.
    regular   every few hours — 3, 6, 12, 24 or any number the admin sets — to the address(es) the admin gives,
              by default only when something has changed since the last one (fingerprint()).
              Its copies on the server are auto-backup-….zip, the newest few. See run_often().

The rest of this note is about the weekly one; the regular one works the same way.

When
    The day and hour an admin chose (Account → Email & background jobs; no day: off). The background worker
    sends it (core/jobs.py); a server without the worker can run `python manage.py email_backup --if-due`
    once an hour or once a day from a scheduled task. "Email me a backup now" on the page sends one at once.

What
    The same .zip as "Download backup" on the Backup & restore page. A copy is also kept on the server
    (weekly-backup-….zip, the newest few — the admin chooses how many). Mail servers refuse big attachments
    (Gmail: 25 MB, which is about 18 MB of file once encoded), so a backup over the admin's limit isn't attached:
    the email says so and links to the Backup & restore page, where the server copy can be downloaded.

Who
    Every admin with an email address, plus any addresses the admin added under "Also send to".
"""
import logging
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from . import backup as bk
from . import mailer

log = logging.getLogger(__name__)

PREFIX = "weekly-backup"
OFTEN_PREFIX = "auto-backup"
# What changes without anyone touching their records: left out of the fingerprint, so the worker's own minute-by-
# minute bookkeeping never counts as "something changed". (A field missed here only means a backup too many.)
FINGERPRINT_SKIP_MODELS = {"accounts.serversettings", "notifications.notification", "notifications.pushdevice", "accounts.signin", "accounts.securityalert", "accounts.securityevent", "core.offlinereceipt"}
FINGERPRINT_SKIP_FIELDS = {"accounts.user": {"last_login"}, "auth.user": {"last_login"},
                           "accounts.userprofile": {"card_alerts_checked_on", "used_at"},
                           "accounts.twofactor": {"last_used_at", "last_step"},
                           "accounts.passkey": {"last_used_at", "count"},
                           "productivity.worksettings": {"api_token_used_at"}}


class NoOneToSend(Exception):
    """No admin has an email address."""


class LockUnreadable(Exception):
    """A backup password is saved but this server can't read it (another SECRET_KEY): set it again. A backup that
    should be locked never goes out plain."""

    def __str__(self):
        from django.utils.translation import gettext as _

        return _("The backup password can't be read on this server. Set it again under Weekly backup by email.")


class Damaged(Exception):
    """The file just made doesn't open again: it isn't sent, and the older good copies stay."""

    def __str__(self):
        from django.utils.translation import gettext as _

        return _("The backup was made but couldn't be opened again (%(why)s), so it wasn't sent.") % {"why": self.args[0] if self.args else "?"}


@dataclass
class Sent:
    path: object               # the copy kept on the server
    size: int                  # bytes
    attached: bool             # small enough to go with the email
    records: int
    files: int
    to: list
    on_drive: bool = False     # a copy is in Google Drive too (core/drive.py)
    locked: bool = False       # sealed with the admin's backup password (core/backup_lock.py)


@dataclass
class To:
    email: str
    name: str                  # "" for an extra address
    language: str


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def max_bytes(s=None):
    s = s if s is not None else _settings()
    return max(int(s.backup_max_mb or 0), 1) * 1024 * 1024


def extra_addresses(text):
    """The "Also send to" box as a list: commas, spaces or new lines between addresses."""
    import re

    return [a for a in re.split(r"[\s,;]+", text or "") if a]


def recipients(s=None):
    """[To]: the admins (active, with an email address), then the extra addresses — each once."""
    s = s if s is not None else _settings()
    out, seen = [], set()
    for u in (get_user_model().objects.filter(is_active=True, is_superuser=True).exclude(email="")
              .select_related("profile").order_by("pk")):
        if u.email.lower() not in seen:
            seen.add(u.email.lower())
            out.append(To(u.email, u.get_username(), getattr(getattr(u, "profile", None), "language", None) or settings.LANGUAGE_CODE))
    for a in extra_addresses(s.backup_to):
        if a.lower() not in seen:
            seen.add(a.lower())
            out.append(To(a, "", settings.LANGUAGE_CODE))
    return out


def often_recipients(s=None):
    """[To]: only the addresses the admin gave for the regular backup, in the language of whoever set it up."""
    s = s if s is not None else _settings()
    language = getattr(getattr(s.updated_by, "profile", None), "language", None) if s.updated_by_id else None
    out, seen = [], set()
    for a in extra_addresses(s.backup_often_to):
        if a.lower() not in seen:
            seen.add(a.lower())
            out.append(To(a, "", language or settings.LANGUAGE_CODE))
    return out


def size_text(size):
    from django.template.defaultfilters import filesizeformat

    return filesizeformat(size)


def _write(keep, prefix=PREFIX):
    """The backup, saved on the server under `prefix`; only the newest `keep` of them stay. Returns (path, manifest).
    It's opened and checked as a restore would (every file, every table) before it takes an older one's place; Damaged if it fails."""
    path = bk.backup_dir() / bk.backup_filename(prefix)
    tmp = path.with_suffix(".part")
    try:
        manifest = bk.write_backup(tmp)
        try:
            bk.read_backup(tmp)
        except Exception as exc:
            raise Damaged(str(exc)[:160] or exc.__class__.__name__) from exc
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    bk.prune(keep, prefix)
    return path, manifest


def fingerprint():
    """A short hash of everyone's records (the same rows a backup holds, less what changes by itself): equal
    fingerprints mean nothing was added, changed or deleted in between."""
    import hashlib
    import json

    from django.db import transaction

    h = hashlib.sha256()
    with transaction.atomic():
        for model in bk.backup_models():
            label = model._meta.label_lower
            if label in FINGERPRINT_SKIP_MODELS:
                continue
            skip = FINGERPRINT_SKIP_FIELDS.get(label, ())
            h.update(label.encode())
            for o in bk.serialize_rows(model, model._base_manager.order_by("pk")):
                for name in skip:
                    o["fields"].pop(name, None)
                h.update(json.dumps(o, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
    return h.hexdigest()


def send(now=None, often=False):
    """Make a backup and email it — the weekly one to the admins, or (often) the regular one to its addresses.
    Returns Sent. Raises NoOneToSend, or the mail server's error (the copy on the server stays either way)."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils import translation
    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    from apps.accounts.models import ServerSettings
    from apps.business.core.summary import site_url

    s = ServerSettings.current()
    people = often_recipients(s) if often else recipients(s)
    from . import drive

    to_drive = drive.ready(s)
    if not people and not to_drive:
        raise NoOneToSend
    now = timezone.localtime(now)
    keep = max((s.backup_often_keep if often else s.backup_keep) or 0, 1)
    from . import backup_lock

    if backup_lock.unreadable(s):
        raise LockUnreadable
    secret = backup_lock.password(s)
    path, manifest = _write(keep, OFTEN_PREFIX if often else PREFIX)
    size = path.stat().st_size
    limit = max_bytes(s)
    attached = size <= limit
    blob, file_name, file_type = None, path.name, "application/zip"
    prefix, on_drive = OFTEN_PREFIX if often else PREFIX, False
    if secret and (attached or to_drive):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:          # only the sealed copy leaves the server
            sealed = Path(tmp) / (path.name + backup_lock.SUFFIX)
            backup_lock.lock_file(path, sealed, secret)
            opened = Path(tmp) / "opened"
            try:                                            # the password opens it again, to the same file
                backup_lock.unlock_file(sealed, opened, secret)
                same = bk._sha256(opened) == bk._sha256(path)
            except (backup_lock.WrongPassword, ValueError):
                same = False
            if not same:
                raise Damaged(_("the locked copy doesn't open with its password"))
            opened.unlink()
            if to_drive:
                on_drive = drive.copy(sealed, prefix)
            blob = sealed.read_bytes() if attached and people and sealed.stat().st_size <= limit else None
        file_name, file_type = path.name + backup_lock.SUFFIX, "application/octet-stream"
        attached = blob is not None
    else:
        if to_drive:
            on_drive = drive.copy(path, prefix)
        blob = path.read_bytes() if attached and people else None
    result = Sent(path, size, attached, manifest["total"], len(manifest["files"]) - 1, [p.email for p in people],
                  locked=bool(secret), on_drive=on_drive)
    if not people and not on_drive:                         # Drive was the only place, and it didn't go
        raise drive.DriveError(ServerSettings.current().drive_error)
    base = site_url()
    for person in people:
        with translation.override(person.language):
            ctx = {"person": person, "r": result, "size": size_text(size), "limit": size_text(limit), "keep": keep,
                   "name": path.name, "file_name": file_name, "when": date_format(now, "j F Y, H:i" if often else "j F Y"),
                   "often": often, "hours": s.backup_often_hours, "changes_only": s.backup_often_changes_only,
                   "backup_url": base + reverse("backup_home"),
                   "settings_url": base + reverse("server_settings") + ("#often" if often else "#backup")}
            day = date_format(now, "j M Y, H:i" if often else "j M Y")
            subject = _("FinTrack backup — %(date)s") % {"date": day}
            if not attached:
                subject = _("FinTrack backup — %(date)s (too big to attach)") % {"date": day}
            msg = EmailMultiAlternatives(subject, render_to_string("backup/email.txt", ctx), None, [person.email])
            msg.attach_alternative(render_to_string("backup/email.html", ctx), "text/html")
        if attached:
            msg.attach(file_name, blob, file_type)
        with mailer.direct():           # straight to the mail server: a big file never goes through the queue
            msg.send()
    ServerSettings.load()
    # the regular one counts from the tick's own time (its periods follow it); the weekly one from the moment it went
    ServerSettings.objects.filter(pk=1).update(**{"backup_often_sent_at": now} if often else {"backup_sent_at": timezone.now()})
    return result


def drive_now():
    """"Copy one now" on the admin page: a backup made and sent to Google Drive only. Returns whether it's there."""
    import tempfile

    from . import backup_lock, drive

    s = _settings()
    if backup_lock.unreadable(s):
        drive._save(drive_error=str(LockUnreadable()))
        return False
    try:
        path, _manifest = _write(max(s.backup_keep or 0, 1))
    except Damaged as exc:
        drive._save(drive_error=str(exc)[:300])
        return False
    secret = backup_lock.password(s)
    if not secret:
        return drive.copy(path, PREFIX)
    with tempfile.TemporaryDirectory() as tmp:
        sealed = Path(tmp) / (path.name + backup_lock.SUFFIX)
        backup_lock.lock_file(path, sealed, secret)
        return drive.copy(sealed, PREFIX)


def send_often_now(now=None, fp=None):
    """The regular backup, now (its time has come, or "Send one now"): sent, then remembered — when, and what the
    records looked like — so the next one can tell whether anything changed. A failure is remembered too, for the
    admin to see, and raised."""
    from apps.accounts.models import ServerSettings

    fp = fp or fingerprint()
    try:
        result = send(now, often=True)
    except Exception as exc:
        reason = _no_one() if isinstance(exc, NoOneToSend) else (str(exc)[:250] or exc.__class__.__name__)
        ServerSettings.objects.filter(pk=1).update(backup_often_error=reason)
        raise
    ServerSettings.objects.filter(pk=1).update(backup_often_checked_at=result_time(now), backup_often_hash=fp, backup_often_error="")
    return result


def result_time(now=None):
    return now if now is not None else timezone.now()


def _no_one():
    from django.utils.translation import gettext as _

    return _("There's no address to send it to.")


def run_often(now=None):
    """The worker (and `email_backup --if-due`): this period's regular backup, if it hasn't been looked at yet.
    With "only when something has changed", an unchanged fingerprint sends nothing — the look still counts.
    Returns 1 when one went, 0 when nothing was due or nothing had changed."""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    if not s.often_due(now):
        return 0
    ServerSettings.load()
    fp = fingerprint()
    if s.backup_often_changes_only and s.backup_often_sent_at and fp == s.backup_often_hash:
        ServerSettings.objects.filter(pk=1).update(backup_often_checked_at=result_time(now), backup_often_error="")
        return 0
    send_often_now(now, fp)
    return 1


def overdue_often(s, now=None):
    """For admins, on every page: the regular backup is on but its last look failed, or none has happened for well
    over its period (the worker's down…). None when all is well."""
    from datetime import timedelta

    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    if not s.often_on:
        return None
    if s.backup_often_error:
        return _("The last regular backup email didn't go: %(error)s") % {"error": s.backup_often_error}
    now = now or timezone.now()
    allow = timedelta(hours=2 * s.backup_often_hours + 1)
    if s.quiet_hours and not s.backup_often_quiet:          # it waits out the night
        allow += timedelta(hours=(s.quiet_to - s.quiet_from) % 24)
    since = s.backup_often_checked_at or s.updated_at
    if since is None or now - since < allow:
        return None
    if s.backup_often_checked_at:
        return _("The regular backup hasn't run since %(when)s.") % {
            "when": date_format(timezone.localtime(s.backup_often_checked_at), "j M, H:i")}
    return _("The regular backup is on, but none has gone out yet.")


def run_due(now=None):
    """This week's backup, if its time has come and it hasn't gone (the worker, and `email_backup --if-due`).
    Returns 1 when it went, 0 when nothing was due."""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    if not s.backup_due(now):
        return 0
    try:
        send(now)
    except NoOneToSend:
        log.warning("weekly backup: no admin has an email address")
        return 0
    return 1


def overdue(s, now=None):
    """For admins, on every page: the weekly backup is on but hasn't gone for over a week (the worker's down, the
    mail server refuses it…). None when all is well."""
    from datetime import timedelta

    if s.backup_day is None:
        return None
    now = now or timezone.now()
    since = s.backup_sent_at or s.updated_at
    if since is None or now - since < timedelta(days=8):
        return None
    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    if s.backup_sent_at:
        return _("The weekly backup email hasn't gone out since %(when)s.") % {
            "when": date_format(timezone.localtime(s.backup_sent_at), "j M")}
    return _("The weekly backup email is on, but none has gone out yet.")
