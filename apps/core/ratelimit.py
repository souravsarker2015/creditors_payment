"""Limits against misuse — every number is the admin's (ServerSettings, Email & background jobs → #limits).

  * Signing in: wrong passwords for one account from one place, for one account from anywhere (a spread-out attack)
    and from one place for any account; then signing in pauses (accounts/forms.py). Wrong two-step codes start the
    sign-in again (accounts/views.py).
  * New accounts from one place an hour; password-reset emails to one address and from one place an hour.
  * Pages: a visitor who isn't signed in may open so many a minute from one place (and a signed-in person, when the
    admin sets it). A place that keeps asking for pages that don't exist (a scanner trying /wp-admin, /boaform…) is
    shut out for a while. Both answer 429 with Retry-After (RateLimitMiddleware).
  * Emails sent with a button ("Email a reminder now", "Email the statement"…): so many an hour for one person.

A place shut out again and again (the admin's number of times in 7 days) is offered on the admin page to be blocked
for good or for 30 days; a blocked place gets 403 for every page until then, or until the admin takes it off the list.

Never limited: requests from the server itself (no X-Real-IP from nginx and a loopback address — health checks,
the admin's own curl) and the admin's "Never limit these addresses" (pages and shut-outs only: wrong passwords
always count). Counters live in the cache (Redis on the live site, shared by every gunicorn worker).
"""
import ipaddress
import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger(__name__)

CONF_KEY = "ratelimit:conf"
EVENTS_KEY = "ratelimit:events"
FIELDS = ("limit_login_pair", "limit_login_account", "limit_login_place", "limit_login_minutes", "limit_two_step",
          "limit_pin", "limit_code_mail", "limit_signup", "limit_reset", "limit_reset_place", "limit_visitor", "limit_person", "limit_missing",
          "limit_shut_minutes", "limit_mail", "limit_skip_ips", "limit_block_after", "limit_block_ips", "limit_block_until")
BLOCK_DAYS = 30                   # "Block for 30 days"
MISSING_WINDOW = 10 * 60          # "20 missing pages in 10 minutes"
KEEP_EVENTS = 30


def conf():
    """The admin's limits, kept 30 seconds (every page asks). forget() after a save."""
    c = cache.get(CONF_KEY)
    if c is None:
        from apps.accounts.models import ServerSettings

        s = ServerSettings.current()
        c = {name: getattr(s, name) for name in FIELDS}
        cache.set(CONF_KEY, c, 30)
    return c


def forget():
    cache.delete(CONF_KEY)


def client_ip(request):
    meta = getattr(request, "META", {}) or {}
    return (meta.get("HTTP_X_REAL_IP") or meta.get("REMOTE_ADDR") or "").strip()[:64]


def from_server(request):
    """The server itself: nginx always sends X-Real-IP, so a loopback address without it never came through nginx."""
    meta = getattr(request, "META", {}) or {}
    if meta.get("HTTP_X_REAL_IP"):
        return False
    try:
        return ipaddress.ip_address((meta.get("REMOTE_ADDR") or "").strip()).is_loopback
    except ValueError:
        return False


def in_list(ip, parts):
    """Is this address one of these ("203.0.113.7", "198.51.100.0/24"…)? Parts that aren't addresses are skipped."""
    try:
        ip = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    for part in parts:
        try:
            if ip in ipaddress.ip_network(part, strict=False):
                return True
        except ValueError:
            continue
    return False


def _parts(text):
    return (text or "").replace(",", " ").split()


def trusted(request, c=None):
    """From the server, or one of the admin's "Never limit these addresses"."""
    if from_server(request):
        return True
    return in_list(client_ip(request), _parts((c or conf()).get("limit_skip_ips")))


def block_list(text, strict=False):
    """The admin's "Blocked for good" as tidy lines ("203.0.113.7", "198.51.100.0/24"), each once.
    strict: raises ValueError(part) on one that isn't an address (the form)."""
    out = []
    for part in _parts(text):
        try:
            net = ipaddress.ip_network(part, strict=False)
        except ValueError:
            if strict:
                raise ValueError(part)
            continue
        line = str(net) if net.num_addresses > 1 else str(net.network_address)
        if line not in out:
            out.append(line)
    return out


def lines_now(text, until, today=None):
    """The list without the lines whose days are over ("Block for 30 days")."""
    day = (today or timezone.localdate()).isoformat()
    until = until or {}
    return [line for line in block_list(text) if until.get(line, day) >= day]


def blocked(ip, c=None, today=None):
    c = c or conf()
    if not c.get("limit_block_ips"):
        return False
    return in_list(ip, lines_now(c.get("limit_block_ips"), c.get("limit_block_until"), today))


# ── Counting ──────────────────────────────────────────────────────────────────

def _shared_incr():
    """Redis keeps a key's time when it's raised; a file cache would cut it to 5 minutes."""
    return "redis" in settings.CACHES.get("default", {}).get("BACKEND", "").lower()


def _bucket(scope, ident, window):
    return f"rl:{scope}:{ident}:{int(time.time() // window)}"


def count(scope, ident, window):
    """How many so far in this window (fixed windows: "an hour" is this clock hour's slice)."""
    return cache.get(_bucket(scope, ident, window), 0)


def hit(scope, ident, window):
    """One more; returns the count after it."""
    key = _bucket(scope, ident, window)
    if _shared_incr():
        cache.add(key, 0, window + 5)
        try:
            return cache.incr(key)
        except ValueError:          # gone in between
            cache.set(key, 1, window + 5)
            return 1
    n = cache.get(key, 0) + 1
    cache.set(key, n, window + 5)
    return n


def retry_after(window):
    return max(int(window - time.time() % window), 1)


def over(scope, ident, limit, window):
    """Counts this one; True when it's past the limit (0 = no limit)."""
    if not limit:
        return False
    return hit(scope, ident, window) > limit


# ── What happened (for the admin page) ────────────────────────────────────────

def note(kind, where, detail=""):
    """Remember a limit that stopped someone: the admin page shows the last few. Never raises."""
    try:
        events = cache.get(EVENTS_KEY) or []
        events.insert(0, {"at": timezone.now().isoformat(), "kind": kind, "where": str(where)[:64], "detail": str(detail)[:120]})
        cache.set(EVENTS_KEY, events[:KEEP_EVENTS], 60 * 60 * 24 * 7)
    except Exception:  # noqa: BLE001
        log.exception("noting a limit")
    log.warning("rate limit %s: %s %s", kind, where, detail)


def events():
    from django.utils.dateparse import parse_datetime

    out = []
    for e in cache.get(EVENTS_KEY) or []:
        out.append({**e, "at": parse_datetime(e["at"])})
    return out


# ── Shut out ──────────────────────────────────────────────────────────────────

def _shut_key(ip):
    return f"rl:shut:{ip}"


def shut_until(ip):
    """When this place may come back (a unix time), or None."""
    until = cache.get(_shut_key(ip))
    return until if until and until > time.time() else None


def shut(ip, minutes):
    until = time.time() + minutes * 60
    cache.set(_shut_key(ip), until, minutes * 60)
    return until


def let_in(ip):
    """The admin's "Let in now"."""
    cache.delete(_shut_key(ip))


# ── Coming back again and again: offer to block for good ─────────────────────

STRIKES_KEY = "ratelimit:strikes"
WEEK = 7 * 24 * 60 * 60
KEEP_STRIKES = 100            # places remembered (the newest)


def strike(ip, now=None):
    """One more shut-out for this place; returns how many in the last 7 days."""
    now = now or time.time()
    try:
        strikes = cache.get(STRIKES_KEY) or {}
        for k in list(strikes):
            strikes[k] = [t for t in strikes[k] if t > now - WEEK]
            if not strikes[k]:
                del strikes[k]
        strikes.setdefault(ip, []).append(now)
        if len(strikes) > KEEP_STRIKES:
            for k in sorted(strikes, key=lambda k: strikes[k][-1])[:len(strikes) - KEEP_STRIKES]:
                del strikes[k]
        cache.set(STRIKES_KEY, strikes, WEEK + 24 * 60 * 60)
        return len(strikes.get(ip, []))
    except Exception:  # noqa: BLE001
        log.exception("counting a shut-out")
        return 0


def repeat_offenders(c=None, now=None):
    """Places shut out at least the admin's number of times in the last 7 days and not blocked yet:
    [{"ip", "times", "last" (datetime)}], the most first. Empty when the admin turned the offer off."""
    from datetime import datetime, timezone as dt_tz

    c = c or conf()
    after = c.get("limit_block_after") or 0
    if not after:
        return []
    now = now or time.time()
    out = []
    for ip, times in (cache.get(STRIKES_KEY) or {}).items():
        recent = [t for t in times if t > now - WEEK]
        if len(recent) >= after and not blocked(ip, c) and not in_list(ip, _parts(c.get("limit_skip_ips"))):
            out.append({"ip": ip, "times": len(recent), "last": datetime.fromtimestamp(max(recent), tz=dt_tz.utc)})
    return sorted(out, key=lambda o: (-o["times"], o["ip"]))


def forgive(ip):
    """The admin's "Not now": its shut-outs so far are forgotten (it's offered again if it keeps coming back)."""
    strikes = cache.get(STRIKES_KEY) or {}
    if strikes.pop(ip, None) is not None:
        cache.set(STRIKES_KEY, strikes, WEEK + 24 * 60 * 60)


def block(ip, user=None, days=0):
    """Adds a place to "Blocked for good" (and lets the shut-out go: the block is stronger) — with `days`, only for
    that long: a robot's address is often someone else's a month later. False when it isn't an address or is
    blocked already."""
    from datetime import timedelta
    from apps.accounts.models import ServerSettings

    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return False
    s = ServerSettings.load()
    lines = lines_now(s.limit_block_ips, s.limit_block_until)
    if in_list(ip, lines):
        return False
    line = str(ipaddress.ip_address(ip))
    until = {k: v for k, v in (s.limit_block_until or {}).items() if k in lines}
    if days:
        until[line] = (timezone.localdate() + timedelta(days=days)).isoformat()
    s.limit_block_ips, s.limit_block_until = "\n".join([*lines, line]), until
    s.updated_by = user
    s.save(update_fields=["limit_block_ips", "limit_block_until", "updated_at", "updated_by"])
    forget()
    forgive(ip)
    let_in(ip)
    return True


def unblock(line, user=None):
    """Takes one line off "Blocked for good". False when it wasn't there."""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.load()
    lines = block_list(s.limit_block_ips)
    if line not in lines:
        return False
    lines.remove(line)
    s.limit_block_ips = "\n".join(lines)
    s.limit_block_until = {k: v for k, v in (s.limit_block_until or {}).items() if k in lines}
    s.updated_by = user
    s.save(update_fields=["limit_block_ips", "limit_block_until", "updated_at", "updated_by"])
    forget()
    return True


def block_rows(s):
    """The blocked places for the admin page: [(line, its last day or None)]."""
    from datetime import date

    until = s.limit_block_until or {}
    return [(line, date.fromisoformat(until[line]) if line in until else None) for line in lines_now(s.limit_block_ips, until)]


def drop_ended():
    """The worker's daily upkeep: blocks whose days are over come off the list. Returns how many."""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.load()
    if not s.limit_block_until:
        return 0
    lines, before = lines_now(s.limit_block_ips, s.limit_block_until), block_list(s.limit_block_ips)
    if len(lines) == len(before):
        return 0
    s.limit_block_ips = "\n".join(lines)
    s.limit_block_until = {k: v for k, v in s.limit_block_until.items() if k in lines}
    s.save(update_fields=["limit_block_ips", "limit_block_until", "updated_at"])
    forget()
    return len(before) - len(lines)


def turned_away_today():
    """How many pages were refused to blocked places today (a day's slice of the clock)."""
    return count("blocked", "all", 24 * 60 * 60)


def shut_out():
    """Places shut out now, from the events (the cache can't list its keys): [(ip, until as datetime)]."""
    from datetime import datetime, timezone as dt_tz

    seen, out = set(), []
    for e in cache.get(EVENTS_KEY) or []:
        ip = e.get("where")
        if e.get("kind") != "shut" or ip in seen:
            continue
        seen.add(ip)
        until = shut_until(ip)
        if until:
            out.append((ip, datetime.fromtimestamp(until, tz=dt_tz.utc)))
    return out


# ── Emails sent with a button ─────────────────────────────────────────────────

def mail_by_hand(user):
    """Counts one email this person sends with a button. True when it may go; False: over the hour's limit."""
    c = conf()
    if over("mail", f"{user.pk}", c.get("limit_mail") or 20, 60 * 60):
        note("mail", user.get_username(), "")
        return False
    return True


def mail_wait_minutes():
    return (retry_after(60 * 60) + 59) // 60


# ── Pages ─────────────────────────────────────────────────────────────────────

SKIP_PREFIXES = ("/static/", "/media/", "/api/")     # nginx serves files; the status API has its own limit
FILES = ("/static/", "/media/")


def too_many(request, wait, shut_out=False, blocked=False):
    """429 with Retry-After: a small page that needs no database (it may be a flood). blocked: 403, for good."""
    from django.template.loader import render_to_string
    from django.http import HttpResponse

    minutes = max((wait + 59) // 60, 1)
    try:
        from django.utils import translation

        html = render_to_string("429.html", {"wait": wait, "minutes": minutes, "shut_out": shut_out, "blocked": blocked,
                                             "LANGUAGE_CODE": translation.get_language()})
    except Exception:  # noqa: BLE001
        html = "Too many requests. Please wait a little and try again."
    if blocked:
        return HttpResponse(html, status=403)
    response = HttpResponse(html, status=429)
    response["Retry-After"] = str(max(int(wait), 1))
    return response


class RateLimitMiddleware:
    """Pages a minute (visitors, and signed-in people when the admin sets it) and the shut-out for a place asking for
    many missing pages. Never blocks when the limits can't be read."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(FILES) or from_server(request):
            return self.get_response(request)
        try:
            c = conf()
            safe = trusted(request, c)
        except Exception:  # noqa: BLE001 — the database is down: let the page answer for itself
            log.exception("rate limits")
            return self.get_response(request)
        ip = client_ip(request)
        if not safe and blocked(ip, c):          # blocked for good: every page, the API too
            hit("blocked", "all", 24 * 60 * 60)
            return too_many(request, 0, blocked=True)
        if request.path.startswith(SKIP_PREFIXES):
            return self.get_response(request)
        signed_in = False
        if not safe:
            until = shut_until(ip)
            if until:
                return too_many(request, int(until - time.time()), shut_out=True)
            user = getattr(request, "user", None)
            signed_in = bool(user is not None and user.is_authenticated)
            if signed_in:
                limit = c.get("limit_person") or 0
                if limit and not user.is_superuser:
                    n = hit("person", user.pk, 60)
                    if n > limit:
                        if n == limit + 1:
                            note("person", user.get_username(), request.path)
                        return too_many(request, retry_after(60))
            else:
                limit = c.get("limit_visitor") or 0
                if limit:
                    n = hit("visitor", ip, 60)
                    if n > limit:
                        if n == limit + 1:
                            note("visitor", ip, request.path)
                        return too_many(request, retry_after(60))
        response = self.get_response(request)
        if response.status_code == 404 and not safe and not signed_in and c.get("limit_missing"):
            if hit("missing", ip, MISSING_WINDOW) > c["limit_missing"]:
                minutes = c.get("limit_shut_minutes") or 60
                shut(ip, minutes)
                note("shut", ip, request.path)
                times = strike(ip)
                after = c.get("limit_block_after") or 0
                if after and times == after:
                    note("again", ip, str(times))
        return response


def mail_blocked(request):
    """For a view about to send an email with a button: True (and a message on the page) when this person has sent
    the admin's number this hour."""
    from django.contrib import messages
    from django.utils.translation import ngettext

    if mail_by_hand(request.user):
        return False
    n = mail_wait_minutes()
    messages.error(request, ngettext("That's a lot of emails this hour. Try again in %(n)s minute.",
                                     "That's a lot of emails this hour. Try again in %(n)s minutes.", n) % {"n": n})
    return True
