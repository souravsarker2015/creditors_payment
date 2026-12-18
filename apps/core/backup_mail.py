"""The weekly backup by email: a whole-system backup (backup.py) sent to every admin, so a copy lives outside
the server — if the server is lost (a free VM reclaimed, a disk gone), the latest week is in the inbox.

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

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from . import backup as bk
from . import mailer

log = logging.getLogger(__name__)

PREFIX = "weekly-backup"


class NoOneToSend(Exception):
    """No admin has an email address."""


@dataclass
class Sent:
    path: object               # the copy kept on the server
    size: int                  # bytes
    attached: bool             # small enough to go with the email
    records: int
    files: int
    to: list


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


def size_text(size):
    from django.template.defaultfilters import filesizeformat

    return filesizeformat(size)


def _write(keep):
    """The backup, saved on the server under PREFIX; only the newest `keep` of them stay. Returns (path, manifest)."""
    path = bk.backup_dir() / bk.backup_filename(PREFIX)
    tmp = path.with_suffix(".part")
    try:
        manifest = bk.write_backup(tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    bk.prune(keep, PREFIX)
    return path, manifest


def send(now=None):
    """Make a backup and email it to the admins. Returns Sent. Raises NoOneToSend, or the mail server's error
    (the copy on the server stays either way)."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils import translation
    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    from apps.accounts.models import ServerSettings
    from apps.business.core.summary import site_url

    s = ServerSettings.current()
    people = recipients(s)
    if not people:
        raise NoOneToSend
    now = timezone.localtime(now)
    keep = max(s.backup_keep or 0, 1)
    path, manifest = _write(keep)
    size = path.stat().st_size
    limit = max_bytes(s)
    attached = size <= limit
    blob = path.read_bytes() if attached else None
    result = Sent(path, size, attached, manifest["total"], len(manifest["files"]) - 1, [p.email for p in people])
    base = site_url()
    for person in people:
        with translation.override(person.language):
            ctx = {"person": person, "r": result, "size": size_text(size), "limit": size_text(limit), "keep": keep,
                   "name": path.name, "when": date_format(now, "j F Y"),
                   "backup_url": base + reverse("backup_home"), "settings_url": base + reverse("server_settings") + "#backup"}
            subject = _("FinTrack backup — %(date)s") % {"date": date_format(now, "j M Y")}
            if not attached:
                subject = _("FinTrack backup — %(date)s (too big to attach)") % {"date": date_format(now, "j M Y")}
            msg = EmailMultiAlternatives(subject, render_to_string("backup/email.txt", ctx), None, [person.email])
            msg.attach_alternative(render_to_string("backup/email.html", ctx), "text/html")
        if attached:
            msg.attach(path.name, blob, "application/zip")
        with mailer.direct():           # straight to the mail server: a big file never goes through the queue
            msg.send()
    ServerSettings.load()
    ServerSettings.objects.filter(pk=1).update(backup_sent_at=timezone.now())
    return result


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
