"""Messages to a phone: SMS through the admin's gateway, WhatsApp through their own Meta account.

Both are off until an admin turns them on (ServerSettings.sms_on, wa_on; Account → Email & background jobs → Messages) and has put in what
that company gave them. The keys are encrypted like the SMTP password, and are never shown again, logged or put in an error.

  * SMS: Alpha SMS (https://alpha.net.bd/SMS/API/), or any other gateway: its address, how it's sent, and what it's sent with
    (sms_fields, a line each: "number={to}"), and the words in its answer that say it worked.
  * WhatsApp: Meta's Cloud API. A business may only start a conversation with a template Meta approved, so the admin makes one from the text
    on the settings page (TEMPLATE) and puts its name here; send_whatsapp fills its four places.

send() is the one way out: it checks the switch, the number and the month's most (text_month_max), counts the message, and keeps what happened in
text_log for the admin page — with only the last digits of the number. No answer at all counts as sent: sending twice is worse than not
knowing (Unsure).
"""
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext as _

from . import mailer

log = logging.getLogger(__name__)
SMS, WHATSAPP = "sms", "whatsapp"
ALPHA = "https://api.sms.net.bd/"
GRAPH = "https://graph.facebook.com/"
TIMEOUT = 15
LOG = 20                         # how many of the last messages are kept for the admin page
PLACES = ("key", "sender", "to", "local", "text")      # what a line of sms_fields can have in { }
VERSION = re.compile(r"^v\d{1,3}\.\d$")
# What to paste into Meta's template form (category: Utility). {{1}} their name, {{2}} yours, {{3}} the money, {{4}} the day.
TEMPLATE = {
    "bn": "আসসালামু আলাইকুম {{1}}, {{2}} মনে করিয়ে দিচ্ছেন: আপনার কাছে থাকা {{3}} টাকা {{4}} তারিখের মধ্যে দরকার। এই টাকায় কার্ডের বিল দেওয়া হবে। ধন্যবাদ।",
    "en": "Hello {{1}}, a reminder from {{2}}: the {{3}} taka you are holding is needed by {{4}}. It pays a card bill. Thank you.",
}
# https://alpha.net.bd/SMS/API/ → its error numbers, in our words
ALPHA_SAYS = {
    405: lambda: _("The API key isn't right."), 409: lambda: _("The company's server has a problem. Try again later."),
    410: lambda: _("The account there has ended or is closed."), 413: lambda: _("The sender ID isn't approved for this account."),
    414: lambda: _("The message is empty."), 415: lambda: _("The message is too long."), 416: lambda: _("The phone number isn't right."),
    417: lambda: _("No balance left. Top up the account."), 420: lambda: _("The company blocked the message's words."),
}


class TextError(Exception):
    """str() is what to tell the person."""


class Unsure(TextError):
    """It was handed over, but no answer came: it may have gone."""


@dataclass
class Result:
    ok: bool
    error: str = ""
    unsure: bool = False


# ── Set up, or not ───────────────────────────────────────────────────────────

def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def missing(via, s=None):
    """What's still to be filled in before this way can work: [text]."""
    s = s or _settings()
    out = []
    if via == SMS:
        if not mailer.unlock(s.sms_key):
            out.append(_("the API key"))
        if s.sms_gateway == "custom":
            if not s.sms_url:
                out.append(_("the gateway's address"))
            if "{to}" not in s.sms_fields and "{local}" not in s.sms_fields or "{text}" not in s.sms_fields:
                out.append(_("where the number and the message go"))
    else:
        if not mailer.unlock(s.wa_token):
            out.append(_("the access token"))
        if not s.wa_phone_id:
            out.append(_("the phone number ID"))
        if not s.wa_template:
            out.append(_("the template's name"))
    return out


def ways(s=None):
    """The ways that are on and set up: ["sms", "whatsapp"]."""
    s = s or _settings()
    return [v for v, on in ((SMS, s.sms_on), (WHATSAPP, s.wa_on)) if on and not missing(v, s)]


def number(phone):
    """A phone number as the companies want it, digits with the country: 01711… → 8801711…. "" when it can't be one."""
    import unicodedata

    from .templatetags.ui import whatsapp_number

    n = whatsapp_number("".join(str(unicodedata.digit(ch)) for ch in phone or "" if ch.isdigit()))
    if n.startswith("880"):
        return n if re.fullmatch(r"8801[3-9]\d{8}", n) else ""
    return n if 10 <= len(n) <= 15 and n[0] != "0" else ""


def parts(text):
    """How many SMS a text is counted (and paid) as: 160 plain letters, or 70 when there's Bangla in it."""
    plain = all(ord(ch) < 128 for ch in text)
    one, more = (160, 153) if plain else (70, 67)
    size = len(text) if plain else len(text.encode("utf-16-be")) // 2
    return 1 if size <= one else -(-size // more)


# ── The web ──────────────────────────────────────────────────────────────────

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key is in the request: it never follows one to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _http(method, url, data=None, headers=None):
    """(status, body text). On its own, so that tests never send anything."""
    try:
        req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": "FinTrack", "Accept": "application/json", **(headers or {})})
        with _opener.open(req, timeout=TIMEOUT) as r:                # noqa: S310 — http(s) only: URLField, and the addresses above
            return r.status, r.read(100_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(100_000).decode("utf-8", "replace")
    except (TimeoutError, ConnectionResetError) as exc:
        raise Unsure(_("No answer came, so it may or may not have gone.")) from exc
    except Exception as exc:  # noqa: BLE001 — no network, a wrong address…: nothing was sent
        if isinstance(getattr(exc, "reason", None), TimeoutError):
            raise Unsure(_("No answer came, so it may or may not have gone.")) from exc
        raise TextError(_("The company's server couldn't be reached.")) from exc


def _json(body):
    try:
        out = json.loads(body or "{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def _clean(text, *secrets):
    """What a company answered, short, on one line, and without our key in it."""
    for x in secrets:
        if x:
            text = text.replace(x, "…").replace(urllib.parse.quote_plus(x), "…")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", text)).strip()[:160]


# ── SMS ──────────────────────────────────────────────────────────────────────

def read_fields(text):
    """"number={to}" a line each → [(name, value)]. Raises ValueError with the line that can't be read."""
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        name, eq, value = line.strip().partition("=")
        if not eq or not name.strip() or any(x not in PLACES for x in re.findall(r"\{(\w*)\}", value)):
            raise ValueError(line.strip())
        out.append((name.strip(), value.strip()))
    return out


def _fill(value, words):
    return re.sub(r"\{(\w+)\}", lambda m: words[m.group(1)], value)


def send_sms(to, text, s):
    key = mailer.unlock(s.sms_key) or ""
    if s.sms_gateway == "alpha":
        fields = {"api_key": key, "msg": text, "to": to, **({"sender_id": s.sms_sender} if s.sms_sender else {})}
        status, body = _http("POST", ALPHA + "sendsms", urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
        d = _json(body)
        if d.get("error") == 0:
            return
        said = ALPHA_SAYS.get(d.get("error"))
        raise TextError(said() if said else _("The SMS company said: %(m)s") % {"m": _clean(str(d.get("msg") or body or status), key)})
    words = {"key": key, "sender": s.sms_sender, "to": to, "local": to[2:] if to.startswith("880") else to, "text": text}
    fields = [(n, _fill(v, words)) for n, v in read_fields(s.sms_fields)]
    if s.sms_way == "get":
        url = s.sms_url + ("&" if "?" in s.sms_url else "?") + urllib.parse.urlencode(fields)
        status, body = _http("GET", url)
    elif s.sms_way == "json":
        status, body = _http("POST", s.sms_url, json.dumps(dict(fields)).encode(), {"Content-Type": "application/json"})
    else:
        status, body = _http("POST", s.sms_url, urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
    if not 200 <= status < 300 or s.sms_good and s.sms_good.lower() not in body.lower():
        raise TextError(_("The SMS company said: %(m)s") % {"m": _clean(body, key) or status})


def balance(s=None):
    """What's left at Alpha SMS, asked now and kept: "125.50". Raises TextError."""
    from apps.accounts.models import ServerSettings

    s = s or _settings()
    key = mailer.unlock(s.sms_key)
    if s.sms_gateway != "alpha" or not key:
        return ""
    _status, body = _http("GET", ALPHA + "user/balance/?" + urllib.parse.urlencode({"api_key": key}))
    d = _json(body)
    if d.get("error") != 0:
        said = ALPHA_SAYS.get(d.get("error"))
        raise TextError(said() if said else _("The SMS company said: %(m)s") % {"m": _clean(str(d.get("msg") or body), key)})
    left = str((d.get("data") or {}).get("balance") or "")[:40]
    ServerSettings.objects.filter(pk=1).update(text_balance=left, text_balance_at=timezone.now())
    return left


# ── WhatsApp ─────────────────────────────────────────────────────────────────

def send_whatsapp(to, values, s):
    """The approved template with its places filled: [their name, yours, the money, the day]."""
    token = mailer.unlock(s.wa_token) or ""
    body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "template",
            "template": {"name": s.wa_template, "language": {"code": s.wa_lang}, "components": [
                {"type": "body", "parameters": [{"type": "text", "text": re.sub(r"\s+", " ", str(v)).strip() or "-"} for v in values]}]}}
    status, text = _http("POST", f"{GRAPH}{s.wa_version}/{urllib.parse.quote(s.wa_phone_id, safe='')}/messages", json.dumps(body).encode(),
                         {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    d = _json(text)
    if 200 <= status < 300 and d.get("messages"):
        return
    err = d.get("error") if isinstance(d.get("error"), dict) else {}
    says = {
        190: _("The access token has ended or isn't right. Make a new one that doesn't expire."),
        132000: _("The template has another number of places than four. Make it from the text here."),
        132001: _("There's no approved template with this name in this language."),
        131026: _("This number isn't on WhatsApp, or can't get the message."),
        131030: _("A test number can only write to numbers you added at Meta."),
        131042: _("Meta needs a way to pay for messages. Add one to the account."),
    }.get(err.get("code"))
    raise TextError(says or _("WhatsApp said: %(m)s") % {"m": _clean(str(err.get("message") or text or status), token)})


# ── Out ──────────────────────────────────────────────────────────────────────

def left_this_month(s=None):
    """How many more may go this month. None: as many as you like."""
    s = s or _settings()
    if not s.text_month_max:
        return None
    used = s.text_count if s.text_month == f"{timezone.localdate():%Y-%m}" else 0
    return max(s.text_month_max - used, 0)


def _claim():
    """Counts one more this month, and False when the most was reached: one statement, so two at once can't both take the last."""
    from apps.accounts.models import ServerSettings

    month, row = f"{timezone.localdate():%Y-%m}", ServerSettings.objects.filter(pk=1)
    row.exclude(text_month=month).update(text_month=month, text_count=0)
    return bool(row.filter(text_month_max=0).update(text_count=F("text_count") + 1)
                or row.filter(text_count__lt=F("text_month_max")).update(text_count=F("text_count") + 1))


def _note(via, to, r):
    from apps.accounts.models import ServerSettings

    row = {"at": timezone.now().isoformat(timespec="seconds"), "via": via, "to": f"…{to[-3:]}" if to else "—", "ok": r.ok, "error": r.error}
    ServerSettings.objects.filter(pk=1).update(text_log=[row, *(_settings().text_log or [])][:LOG])
    return r


def send(via, phone, text="", values=(), test=False):
    """One message: `text` by SMS, or the template's `values` by WhatsApp. Never raises: a Result. `test`: the admin tries it before turning
    it on."""
    s, to = _settings(), number(phone)
    if not to:
        return _note(via, "", Result(False, _("The phone number isn't right.")))
    lacks = missing(via, s)
    if lacks:
        return Result(False, _("Still to be filled in: %(what)s.") % {"what": ", ".join(lacks)})
    if not test and via not in ways(s):
        return Result(False, _("This way is turned off."))
    if not _claim():
        return _note(via, to, Result(False, _("This month's most messages (%(n)s) was reached.") % {"n": s.text_month_max}))
    try:
        send_sms(to, text, s) if via == SMS else send_whatsapp(to, values, s)
    except Unsure as exc:
        return _note(via, to, Result(True, str(exc), unsure=True))
    except TextError as exc:
        return _note(via, to, Result(False, str(exc)))
    except Exception as exc:  # noqa: BLE001 — a page or the worker must not break. Only the kind of error is logged: its text may hold the key
        log.error("a %s message didn't go: %s", via, exc.__class__.__name__)
        return _note(via, to, Result(False, _("Something went wrong here. The server's log says what.")))
    return _note(via, to, Result(True))
