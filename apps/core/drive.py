"""A second copy of every backup, in an admin's Google Drive — so email isn't the only place outside the server.

Connecting (once)
    Google signs an app in on a web page only when the site has a domain name; this one may be a bare IP address. So the
    way for TVs is used: the app shows a short code, the admin types it at google.com/device on any phone or computer and
    says yes, and the app — asking every few seconds — gets its key (`start`, `poll`). The admin first makes a free
    "TVs and Limited Input devices" client in Google Cloud and pastes its id and secret; the page shows the steps.

What the app may touch
    Only files it made itself (the drive.file scope): it can't see anything else in the Drive.

When
    Each backup made for email (core/backup_mail.py: the weekly and the regular one) goes there too, locked with the
    backup password when one is set, however big it is. "Copy one now" makes one at once. After an upload Google's own
    checksum of the file is compared with ours, then only the newest few of each kind are kept there.

A copy that fails never stops the email. The reason is kept (ServerSettings.drive_error), shown on the admin page and in
the bell. Secrets — the client's and the key — are encrypted like the SMTP password.
"""
import hashlib
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext as _

from . import mailer

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/drive.file"
CODE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
FILES_URL = "https://www.googleapis.com/drive/v3/files"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_NAME = "FinTrack backups"
FOLDER_TYPE = "application/vnd.google-apps.folder"
PIECE = 4 * 1024 * 1024               # a multiple of 256 KB, as Google asks; one piece in memory at a time
TIMEOUT = 60
TOKEN_KEY = "drive:access"            # the short-lived key, in the cache (encrypted) until it runs out
PENDING_KEY = "drive:pending"         # a connection waiting for the admin's yes


class DriveError(Exception):
    """Google said no, or didn't answer; the text is for the admin."""


class Disconnected(DriveError):
    """The key doesn't work any more: connect again."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """308 is Google's "send the next piece", not a redirect."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _http(method, url, data=None, headers=None):
    """(status, headers, body). Raises DriveError when there's no answer. (On its own so tests never reach Google.)"""
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": "FinTrack-backup", **(headers or {})})
    try:
        with _opener.open(req, timeout=TIMEOUT) as r:        # noqa: S310 — only the addresses above
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()
    except Exception as exc:  # noqa: BLE001 — no network, a time-out…
        raise DriveError(_("Google didn't answer (%(why)s).") % {"why": getattr(exc, "reason", None) or exc.__class__.__name__}) from exc


def _json(body):
    try:
        out = json.loads(body or b"{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def _form(url, fields):
    status, _h, body = _http("POST", url, urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
    return status, _json(body)


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def _save(**fields):
    from apps.accounts.models import ServerSettings

    ServerSettings.load()
    ServerSettings.objects.filter(pk=1).update(**fields)


def connected(s=None):
    s = s if s is not None else _settings()
    return bool(s.drive_client_id and s.drive_token)


def ready(s=None):
    """Whether backups go there: connected, and not paused."""
    s = s if s is not None else _settings()
    return s.drive_on and connected(s)


# ── Connecting ──────────────────────────────────────────────────────────────

@dataclass
class Pending:
    code: str
    url: str
    every: int
    until: object


def start(client_id, secret):
    """Ask Google for a code to show. Saves the client; raises DriveError with what's wrong."""
    status, data = _form(CODE_URL, {"client_id": client_id, "scope": SCOPE})
    if status != 200 or not data.get("device_code"):
        raise DriveError(_client_words(data) or _("Google refused (%(why)s).") % {"why": data.get("error_description") or data.get("error") or f"HTTP {status}"})
    _save(drive_client_id=client_id, drive_client_secret=mailer.lock(secret))
    seconds = min(int(data.get("expires_in") or 1800), 3600)
    until = timezone.now() + timedelta(seconds=seconds)
    p = {"device": mailer.lock(data["device_code"]), "code": data.get("user_code", ""), "url": data.get("verification_url") or data.get("verification_uri") or "https://www.google.com/device",
         "every": max(int(data.get("interval") or 5), 5), "until": until.isoformat()}
    cache.set(PENDING_KEY, p, seconds)
    return _pending(p)


def _pending(p):
    from django.utils.dateparse import parse_datetime

    return Pending(p["code"], p["url"] if p["url"].startswith("https://") else "https://www.google.com/device", p["every"], parse_datetime(p["until"]))


def pending():
    p = cache.get(PENDING_KEY)
    return _pending(p) if p else None


def _client_words(data):
    if data.get("error") in ("invalid_client", "unauthorized_client", "deleted_client"):
        return _("Google doesn't know that client ID and secret. Copy both again — and make sure the type is “TVs and Limited Input devices”.")
    return ""


def poll():
    """Has the admin said yes? "waiting", "connected", or raises DriveError (said no, ran out, a wrong secret)."""
    p = cache.get(PENDING_KEY)
    if not p:
        if connected():
            return "connected"
        raise DriveError(_("The code ran out. Start again."))
    if not cache.add(PENDING_KEY + ":asked", 1, max(p["every"] - 1, 1)):      # two tabs: Google is asked once
        return "waiting"
    s = _settings()
    status, data = _form(TOKEN_URL, {"client_id": s.drive_client_id, "client_secret": mailer.unlock(s.drive_client_secret) or "",
                                     "device_code": mailer.unlock(p["device"]) or "", "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
    error = data.get("error")
    if status == 200 and data.get("refresh_token"):
        if SCOPE not in (data.get("scope") or SCOPE).split():
            cache.delete(PENDING_KEY)
            raise DriveError(_("The box that lets FinTrack keep files in your Drive wasn't ticked. Start again and tick it."))
        cache.delete(PENDING_KEY)
        _save(drive_token=mailer.lock(data["refresh_token"]), drive_token_at=timezone.now(), drive_on=True, drive_error="", drive_folder="")
        _keep_access(data)
        return "connected"
    if error == "authorization_pending":
        return "waiting"
    if error == "slow_down":
        p["every"] += 5
        cache.set(PENDING_KEY, p, 1800)
        return "waiting"
    cache.delete(PENDING_KEY)
    if error == "access_denied":
        raise DriveError(_("Google says you said no. Start again if that was a mistake."))
    if error in ("expired_token", "invalid_grant"):
        raise DriveError(_("The code ran out. Start again."))
    raise DriveError(_client_words(data) or _("Google refused (%(why)s).") % {"why": data.get("error_description") or error or f"HTTP {status}"})


def cancel():
    cache.delete(PENDING_KEY)


def disconnect():
    """Forget the key, here and at Google. The copies already in the Drive stay."""
    token = mailer.unlock(_settings().drive_token)
    cache.delete(TOKEN_KEY)
    _save(drive_token="", drive_folder="", drive_error="", drive_on=False)
    if token:
        try:
            _form(REVOKE_URL, {"token": token})
        except DriveError:                                   # forgotten here all the same
            log.warning("drive: couldn't tell Google the key is given back")


# ── The key ─────────────────────────────────────────────────────────────────

def _keep_access(data):
    if data.get("access_token"):
        cache.set(TOKEN_KEY, mailer.lock(data["access_token"]), max(int(data.get("expires_in") or 3600) - 300, 60))
    return data.get("access_token") or ""


def _access(fresh=False):
    held = None if fresh else mailer.unlock(cache.get(TOKEN_KEY) or "")
    if held:
        return held
    s = _settings()
    token, secret = mailer.unlock(s.drive_token), mailer.unlock(s.drive_client_secret)
    if not token or secret is None:
        raise Disconnected(_("The saved key can't be read on this server. Connect Google Drive again."))
    status, data = _form(TOKEN_URL, {"client_id": s.drive_client_id, "client_secret": secret, "refresh_token": token, "grant_type": "refresh_token"})
    if status == 200 and data.get("access_token"):
        return _keep_access(data)
    if data.get("error") == "invalid_grant":
        week = s.drive_token_at and (timezone.now() - s.drive_token_at).days <= 8
        raise Disconnected(_("Google ended the connection after a week, because the project is still in “Testing”. In Google Cloud → Google Auth Platform → "
                             "Audience press “Publish app”, then connect again here.") if week else
                           _("Google ended the connection. Connect Google Drive again."))
    raise DriveError(_client_words(data) or _("Google refused the key (%(why)s).") % {"why": data.get("error") or f"HTTP {status}"})


def _call(method, url, data=None, headers=None, ok=(200,)):
    """One question to Drive with the key; an old key is renewed once. (status, headers, body)."""
    for again in (False, True):
        status, head, body = _http(method, url, data, {**(headers or {}), "Authorization": f"Bearer {_access(fresh=again)}"})
        if status != 401:
            break
    if status not in ok:
        err = _json(body).get("error")
        err = err if isinstance(err, dict) else {}
        reasons = {e.get("reason") for e in err.get("errors") or [] if isinstance(e, dict)}
        if "storageQuotaExceeded" in reasons:
            raise DriveError(_("Your Google Drive is full."))
        if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
            raise DriveError(_("The Google Drive API isn't turned on in your Google Cloud project. Turn it on there (APIs & Services → Library → Google Drive API)."))
        raise Status(status, _("Google Drive refused (%(why)s).") % {"why": str(err.get("message") or f"HTTP {status}")[:160]})
    return status, head, body


class Status(DriveError):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


# ── Files ───────────────────────────────────────────────────────────────────

def _folder():
    """The app's own folder in the Drive; made again when it's gone (or in the bin)."""
    s = _settings()
    if s.drive_folder:
        try:
            _s, _h, body = _call("GET", f"{FILES_URL}/{urllib.parse.quote(s.drive_folder)}?fields=id,trashed")
            if not _json(body).get("trashed"):
                return s.drive_folder
        except Status as exc:
            if exc.status != 404:
                raise
    _s, _h, body = _call("POST", f"{FILES_URL}?fields=id", json.dumps({"name": FOLDER_NAME, "mimeType": FOLDER_TYPE}).encode(),
                         {"Content-Type": "application/json; charset=UTF-8"})
    folder = _json(body).get("id") or ""
    if not folder:
        raise DriveError(_("Google Drive didn't make the folder."))
    _save(drive_folder=folder)
    return folder


def upload(path, name):
    """The file into the folder, piece by piece, then checked against Google's checksum. Returns its id."""
    size = path.stat().st_size
    meta = json.dumps({"name": name, "parents": [_folder()]}).encode()
    _s, head, _b = _call("POST", f"{UPLOAD_URL}?uploadType=resumable&fields=id,md5Checksum,size", meta,
                         {"Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": "application/octet-stream", "X-Upload-Content-Length": str(size)})
    session = head.get("Location") or ""
    if urllib.parse.urlsplit(session).hostname != "www.googleapis.com" or not session.startswith("https://"):
        raise DriveError(_("Google Drive gave no place to send the file."))
    md5, sent, body = hashlib.md5(usedforsecurity=False), 0, b""
    with open(path, "rb") as f:
        while sent < size:
            piece = f.read(PIECE)
            md5.update(piece)
            end = sent + len(piece)
            status, _h, body = _call("PUT", session, piece, {"Content-Range": f"bytes {sent}-{end - 1}/{size}"}, ok=(200, 201, 308))
            sent = end
    done = _json(body)
    if not done.get("id"):
        raise DriveError(_("Google Drive didn't finish taking the file."))
    if done.get("md5Checksum") != md5.hexdigest():
        _call("DELETE", f"{FILES_URL}/{urllib.parse.quote(done['id'])}", ok=(200, 204, 404))
        raise DriveError(_("The copy in Google Drive came out different, so it was removed. It's tried again with the next backup."))
    return done["id"]


def files():
    """The app's backups in the Drive, newest first: [{id, name, size, createdTime}]."""
    s = _settings()
    if not s.drive_folder:
        return []
    q = urllib.parse.urlencode({"q": f"'{s.drive_folder}' in parents and trashed = false", "orderBy": "createdTime desc", "pageSize": "200",
                                "fields": "files(id,name,size,createdTime)"})
    _s, _h, body = _call("GET", f"{FILES_URL}?{q}")
    return [f for f in _json(body).get("files") or [] if isinstance(f, dict) and f.get("id") and f.get("name")]


def tidy(prefix, keep):
    """Only the newest `keep` whose name starts with `prefix` stay."""
    mine = [f for f in files() if f["name"].startswith(prefix + "-")]
    for f in mine[max(keep, 1):]:
        _call("DELETE", f"{FILES_URL}/{urllib.parse.quote(f['id'])}", ok=(200, 204, 404))


def copy(path, prefix):
    """Send a backup file there and remember how it went. True when it's safely in. Never raises."""
    try:
        upload(path, path.name)
    except Exception as exc:  # noqa: BLE001 — the email goes on
        if not isinstance(exc, DriveError):
            log.exception("drive: copying a backup")
        else:
            log.warning("drive: %s", exc)
        _save(drive_error=(str(exc) if isinstance(exc, DriveError) else exc.__class__.__name__)[:300])
        return False
    _save(drive_sent_at=timezone.now(), drive_error="", drive_size=path.stat().st_size)
    try:
        tidy(prefix, _settings().drive_keep or 10)
    except DriveError as exc:                                # the copy is in; the old ones go next time
        log.warning("drive: tidying: %s", exc)
    return True
