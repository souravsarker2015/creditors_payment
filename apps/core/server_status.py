"""How the server is doing — for a site admin, on the admin page and (when they turn it on) as a small API that a
monitoring app, a phone widget or a script can ask.

    GET /api/status/   everything below, as JSON. Needs the token (Authorization: Bearer <token>), or a site admin
                       signed in. Off: 404, as if it weren't there.
    GET /api/health/   only whether it's up: {"ok": true, "database": true, "cache": true, "worker": "ok"} — 200, or
                       503 when the database or the cache doesn't answer. Open to anyone if the admin allows (for
                       an uptime monitor), else the token too.

The switch, the token, an optional list of addresses allowed to ask, and whether /api/health/ is open are the
admin's (Account → Email & background jobs → Server status). The token is shown once when it's made; only its
SHA-256 is kept. A caller is allowed the admin's number of questions a minute (30 to start).

What's in it (never a secret, a person's money or an email address): the app's version, the server's memory, disk,
load and uptime, the database (answers? how fast, how big, connections), the cache and Redis (answers? memory,
jobs waiting), background jobs (switch, worker last seen, last tick), the weekly backup, email set up or not, the
AI helper's tokens this month, the server's own door (core/door.py: tries, addresses shut out, never which ones), how many people and how many records, and warnings worth acting on.
"""
import hashlib
import hmac
import ipaddress
import logging
import os
import platform
import secrets
import shutil
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.http import JsonResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache

log = logging.getLogger(__name__)



# ── The token ───────────────────────────────────────────────────────────────

def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(s, user=None):
    """Make a token (shown once), keep only its hash. Returns the token."""
    token = "fts_" + secrets.token_urlsafe(32)
    s.status_token_hash, s.status_token_hint, s.status_token_at = _hash(token), token[-4:], timezone.now()
    s.updated_by = user
    s.save(update_fields=["status_token_hash", "status_token_hint", "status_token_at", "updated_by", "updated_at"])
    return token


def forget_token(s, user=None):
    s.status_token_hash = s.status_token_hint = ""
    s.status_token_at = None
    s.updated_by = user
    s.save(update_fields=["status_token_hash", "status_token_hint", "status_token_at", "updated_by", "updated_at"])


def _given(request):
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("X-Status-Token", "").strip()


def token_ok(s, request):
    given = _given(request)
    return bool(given and s.status_token_hash and hmac.compare_digest(_hash(given), s.status_token_hash))


def parse_ips(text):
    """[ip_network] from "1.2.3.4, 10.0.0.0/24 ::1". Raises ValueError on one that isn't an address."""
    out = []
    for part in (text or "").replace(",", " ").split():
        out.append(ipaddress.ip_network(part, strict=False))
    return out


def _client_ip(request):
    return (request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "").strip()


def ip_ok(s, request):
    try:
        nets = parse_ips(s.status_ips)
    except ValueError:
        return False
    if not nets:
        return True
    try:
        ip = ipaddress.ip_address(_client_ip(request))
    except ValueError:
        return False
    return any(ip in net for net in nets)


def _too_many(request, s):
    key = f"status-api:{_client_ip(request)}:{int(time.time() // 60)}"
    cache.add(key, 0, 90)
    try:
        return cache.incr(key) > (s.status_rate or 30)       # the admin's choice, per address and minute
    except ValueError:
        return False


# ── What it says ────────────────────────────────────────────────────────────

def _version():
    """The git commit the server runs (deploy/update.sh pulls the repo), without running git."""
    git = Path(settings.BASE_DIR) / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = git / head[5:]
            if ref.exists():
                return ref.read_text().strip()[:7]
            packed = git / "packed-refs"
            for line in packed.read_text().splitlines() if packed.exists() else ():
                if line.endswith(head[5:]):
                    return line.split()[0][:7]
            return ""
        return head[:7]
    except OSError:
        return ""


def _meminfo():
    try:
        rows = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        kb = lambda k: int(rows[k].split()[0]) * 1024 if k in rows else None  # noqa: E731
        total, avail = kb("MemTotal"), kb("MemAvailable")
        swap_total, swap_free = kb("SwapTotal"), kb("SwapFree")
        return {"total": total, "available": avail, "used_pct": round((total - avail) / total * 100, 1) if total and avail is not None else None,
                "swap_total": swap_total, "swap_used": (swap_total - swap_free) if swap_total is not None and swap_free is not None else None}
    except (OSError, ValueError, KeyError):
        return None


def _uptime():
    try:
        return int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        return None


def _process_mb():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError):
        pass
    return None


def _server():
    disk = shutil.disk_usage(settings.BASE_DIR)
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = None
    return {
        "uptime_seconds": _uptime(), "load": load, "cpus": os.cpu_count(), "memory": _meminfo(),
        "disk": {"total": disk.total, "used": disk.used, "free": disk.free, "used_pct": round(disk.used / disk.total * 100, 1)},
        "process_mb": _process_mb(), "python": platform.python_version(), "system": platform.system(),
    }


def _database():
    out = {"vendor": connection.vendor, "ok": False}
    started = time.perf_counter()
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
            c.fetchone()
            out["ok"] = True
            out["ms"] = round((time.perf_counter() - started) * 1000, 1)
            if connection.vendor == "postgresql":
                c.execute("SELECT pg_database_size(current_database()), "
                          "(SELECT count(*) FROM pg_stat_activity WHERE datname = current_database())")
                out["size"], out["connections"] = c.fetchone()
            elif connection.vendor == "sqlite":
                name = connection.settings_dict.get("NAME")
                out["size"] = os.path.getsize(name) if name and os.path.exists(str(name)) else None
    except Exception as exc:  # noqa: BLE001
        out["error"] = exc.__class__.__name__
    return out


def _cache():
    started = time.perf_counter()
    backend = settings.CACHES.get("default", {}).get("BACKEND", "").rsplit(".", 1)[-1]
    try:
        cache.set("status-api:probe", 1, 10)
        ok = cache.get("status-api:probe") == 1
    except Exception:  # noqa: BLE001
        ok = False
    return {"backend": backend, "ok": ok, "ms": round((time.perf_counter() - started) * 1000, 1)}


def _redis():
    url = getattr(settings, "CELERY_BROKER_URL", "") or ""
    if not url.startswith(("redis://", "rediss://")):
        return None
    try:
        import redis

        r = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
        started = time.perf_counter()
        r.ping()
        info = r.info("memory")
        return {"ok": True, "ms": round((time.perf_counter() - started) * 1000, 1), "used_memory": info.get("used_memory"),
                "waiting_jobs": r.llen("celery")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": exc.__class__.__name__}


def _jobs(s):
    from . import jobs

    last = jobs.last_run()
    ping = jobs.last_ping()
    return {
        "switch": s.use_celery, "celery_set_up": jobs.configured(), "worker_alive": jobs.alive(s),
        "in_background": jobs.background(),
        "worker_seen_at": s.worker_seen_at.isoformat() if s.worker_seen_at else None,
        "last_tick": {"at": last.at.isoformat() if last.at else None, "done": last.done, "failed": last.failed} if last else None,
        "health_ping": {"at": ping.at.isoformat() if ping.at else None, "ok": ping.ok} if ping else None,
    }


def _backups(s):
    from . import backup as bk
    from . import backup_mail

    copies = bk.server_backups()
    return {"weekly_email": s.backup_on, "last_emailed_at": s.backup_sent_at.isoformat() if s.backup_sent_at else None,
            "late": bool(backup_mail.overdue(s)), "copies_on_server": len(copies),
            "newest_copy": copies[0]["name"] if copies else None, "trial": _trial(s),
            "regular_email": {"every_hours": s.backup_often_hours,
                              "last_emailed_at": s.backup_often_sent_at.isoformat() if s.backup_often_sent_at else None,
                              "last_look_at": s.backup_often_checked_at.isoformat() if s.backup_often_checked_at else None,
                              "late": bool(backup_mail.overdue_often(s))}}


def _trial(s):
    """Would it bring everything back? The last look at that (backup_trial.py)."""
    r = s.trial_result or {}
    return {"on": s.trial_day is not None, "at": r.get("at"), "ok": r.get("ok"), "records": r.get("records")}


def _usage():
    from django.contrib.auth import get_user_model

    from apps.accounts.models import SignIn

    week = timezone.now() - timedelta(days=7)
    users = get_user_model().objects
    counts = {}
    for label, model in _counted_models():
        try:
            counts[label] = model.objects.count()
        except Exception:  # noqa: BLE001
            counts[label] = None
    return {"people": users.filter(is_active=True).count(),
            "signed_in_last_7_days": SignIn.objects.filter(last_seen__gte=week, ended_at__isnull=True).values("user").distinct().count(),
            "records": counts}


def _counted_models():
    from apps.cards.models import CardEntry
    from apps.creditors.models import Creditor
    from apps.debtors.models import Debtor
    from apps.expense.models import Expense
    from apps.income.models import IncomeTransaction
    from apps.notifications.models import Notification

    return [("creditors", Creditor), ("debtors", Debtor), ("expenses", Expense), ("income", IncomeTransaction),
            ("card_entries", CardEntry), ("notifications", Notification)]


def _ai(s):
    from . import ai

    try:
        used = ai.month_used()
    except Exception:  # noqa: BLE001
        used = None
    return {"on": s.ai_on, "service": s.ai_provider, "tokens_this_month": used, "tokens_a_month": s.ai_month_tokens}


def room(s):
    """(disk % used, memory % used or None, and whether each is past the admin's line) — cheap enough for the
    hourly check that tells admins in the bell."""
    disk = shutil.disk_usage(settings.BASE_DIR)
    disk_pct = round(disk.used / disk.total * 100, 1)
    mem_pct = (_meminfo() or {}).get("used_pct")
    return {"disk_pct": disk_pct, "disk_high": disk_pct >= (s.status_disk_warn or 90),
            "memory_pct": mem_pct, "memory_high": mem_pct is not None and mem_pct >= (s.status_memory_warn or 90)}


def _certificate(s):
    from . import cert

    c = cert.current()
    return {"ends": c.end.isoformat(), "left_pct": c.left_pct, "expired": c.expired, "low": c.low(s.status_cert_warn)} if c else None


def _door(s):
    from . import door

    return door.state(s)


def _warnings(data, s):
    out = []
    mem, disk = (data["server"].get("memory") or {}), data["server"]["disk"]
    if disk["used_pct"] >= (s.status_disk_warn or 90):
        out.append(_("The disk is %(pct)s%% full.") % {"pct": disk["used_pct"]})
    if mem.get("used_pct") is not None and mem["used_pct"] >= (s.status_memory_warn or 90):
        out.append(_("Memory is %(pct)s%% used.") % {"pct": mem["used_pct"]})
    if not data["database"]["ok"]:
        out.append(_("The database doesn't answer."))
    if not data["cache"]["ok"]:
        out.append(_("The cache doesn't answer."))
    if data["redis"] is not None and not data["redis"]["ok"]:
        out.append(_("Redis doesn't answer."))
    j = data["jobs"]
    if j["switch"] and not j["worker_alive"]:
        out.append(_("Background jobs are on, but the worker isn't running."))
    if data["backups"]["late"]:
        out.append(_("The weekly backup email is late."))
    if data["backups"].get("regular_email", {}).get("late"):
        out.append(_("The regular backup email isn't going out."))
    if (t := data["backups"].get("trial") or {}).get("at") and not t["ok"]:
        out.append(_("The last trial restore of a backup didn't bring everything back."))
    c = data.get("certificate") or {}
    if c.get("expired"):
        out.append(_("The HTTPS certificate has run out."))
    elif c.get("low"):
        out.append(_("The HTTPS certificate hasn't been renewed: %(pct)s%% of its life is left.") % {"pct": c["left_pct"]})
    if (data.get("door") or {}).get("week", {}).get("password"):
        out.append(_("Someone signed in to the server with a password, not a key. If it wasn't you, act now."))
    if data["app"]["debug"]:
        out.append(_("Debug mode is on."))
    return out


def snapshot():
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    data = {"time": timezone.now().isoformat(), "timezone": settings.TIME_ZONE,
            "app": {"version": _version(), "django": __import__("django").get_version(), "debug": settings.DEBUG}}
    parts = (("server", _server), ("database", _database), ("cache", _cache), ("redis", _redis),
             ("certificate", lambda: _certificate(s)), ("jobs", lambda: _jobs(s)), ("backups", lambda: _backups(s)), ("usage", _usage), ("ai", lambda: _ai(s)), ("door", lambda: _door(s)))
    for name, run in parts:
        try:
            data[name] = run()
        except Exception as exc:  # noqa: BLE001 — one part failing leaves the rest
            log.exception("server status: %s", name)
            data[name] = {"error": exc.__class__.__name__}
    data["email"] = {"set_up": bool(s.smtp_host or settings.EMAIL_HOST_USER)}
    try:
        data["warnings"] = _warnings(data, s)
    except Exception:  # noqa: BLE001
        data["warnings"] = []
    data["ok"] = bool(data.get("database", {}).get("ok")) and bool(data.get("cache", {}).get("ok"))
    return data


def health():
    from apps.accounts.models import ServerSettings

    from . import jobs

    s = ServerSettings.current()
    db, c = _database()["ok"], _cache()["ok"]
    worker = ("ok" if jobs.alive(s) else "stopped") if s.use_celery else "off"
    return {"ok": db and c, "database": db, "cache": c, "worker": worker}


# ── The API ─────────────────────────────────────────────────────────────────

def _answer(data, status=200):
    response = JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "no-store"
    return response


def _gate(request, need_token=True):
    """None when the caller may ask, else the answer to give them."""
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    if not s.status_api_on:
        return _answer({"error": "not found"}, 404)
    if _too_many(request, s):
        return _answer({"error": "too many requests, wait a minute"}, 429)
    admin = getattr(request, "user", None) is not None and request.user.is_authenticated and request.user.is_superuser
    if need_token and not admin and not token_ok(s, request):
        return _answer({"error": "a valid token is needed: Authorization: Bearer <token>"}, 401)
    if not admin and not ip_ok(s, request):
        return _answer({"error": "not allowed from this address"}, 403)
    return None


@never_cache
def status_api_view(request):
    if request.method != "GET":
        return _answer({"error": "GET only"}, 405)
    stop = _gate(request)
    return stop or _answer(snapshot())


@never_cache
def health_api_view(request):
    if request.method not in ("GET", "HEAD"):
        return _answer({"error": "GET only"}, 405)
    from apps.accounts.models import ServerSettings

    stop = _gate(request, need_token=not ServerSettings.current().status_health_open)
    if stop:
        return stop
    data = health()
    return _answer(data, 200 if data["ok"] else 503)
