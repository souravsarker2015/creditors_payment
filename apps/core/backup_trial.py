"""Is my backup really good? Once a week the newest backup is restored for real, in an empty test place, and everything in it is
compared with the file: every record, every photo. The answer is on the Backup & restore page, and in the admins' bell.

    run()       here, in the app or the worker: picks the newest backup, starts the trial, keeps the answer (ServerSettings.trial_result)
    inside()    in a process of its own (`manage.py backup_try --inside`), with config/settings/trial.py: a new SQLite file and photos
                folder in a temporary folder. The app's own read_backup() and restore_backup() are what is tried, not a copy of them.

Why a process of its own: the real database can't be reached from it even by a mistake (`inside` refuses to run on any other settings), and
the memory it takes is given back at once, which matters on a 1 GB server. It runs at the lowest priority, one at a time.

No backup kept on the server: one is made for the trial only. The answer holds no one's records: counts, and for each admin the three sums
they'd look at first (you owe, owed to you, in your wallets), so they can see their own money in it.
"""
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _, ngettext

from . import backup as bk

log = logging.getLogger(__name__)
MOST_SECONDS = 15 * 60
BUSY, ASKED = "backup-trial:busy", "backup-trial:asked"
SHOWN = 5                     # tables named when something differs
_PART = re.compile(r"^((?:\d{4}-\d\d-\d\dT)?\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?$")      # .843 and .843000, Z and +00:00: the same moment
OLD_DAYS = 8                  # the newest backup is older than this: said too


def newest():
    """The newest backup kept here that is a copy of the running system (not one made just before a restore)."""
    return next((b for b in bk.server_backups() if not b["automatic"]), None)


# ── Here ────────────────────────────────────────────────────────────────────

def run(now=None):
    """Try the newest backup. Returns the answer (a dict), kept on ServerSettings.trial_result. None: one is running already."""
    from apps.accounts.models import ServerSettings

    if not cache.add(BUSY, 1, MOST_SECONDS + 60):
        return None
    try:
        out = _try(now or timezone.now())
        ServerSettings.objects.filter(pk=ServerSettings.load().pk).update(trial_result=out)
        return out
    finally:
        cache.delete_many([BUSY, ASKED])


def busy():
    return bool(cache.get(BUSY) or cache.get(ASKED))


def ask():
    """"Try it now": through the worker when it's running, else right here. The answer, or None: it's on its way."""
    from . import jobs

    if busy():
        return None
    if jobs.background():
        try:
            from .tasks import try_backup

            cache.set(ASKED, 1, 180)
            try_backup.apply_async(retry=False)
            return None
        except Exception:  # noqa: BLE001 — no broker: done here
            log.exception("asking the worker to try the backup")
            cache.delete(ASKED)
    return run()


def _try(now):
    out = {"at": now.isoformat(), "ok": False}
    with tempfile.TemporaryDirectory(prefix="fintrack-trial-") as place:
        place = Path(place)
        found = newest()
        if found:
            path = bk.backup_dir() / found["name"]
            out |= {"name": found["name"], "made": found["when"].isoformat()}
        else:
            path = place / "made-now.zip"
            bk.write_backup(path)
            out |= {"name": "", "made": now.isoformat()}
        out["size"] = path.stat().st_size
        started = time.monotonic()
        try:
            out |= _process(path, place)
        except subprocess.TimeoutExpired:
            out |= {"why": "slow"}
        except Exception:  # noqa: BLE001 — whatever went wrong, the answer is "not proven", and the log says what
            log.exception("trying the backup %s", path.name)
            out |= {"why": "broke"}
        out["seconds"] = round(time.monotonic() - started)
    out["now"] = sum(bk.current_counts().values())
    if out["ok"]:
        out["sums_now"] = sums()
    return out


def _process(path, place):
    answer = place / "answer.json"
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings.trial", "FINTRACK_TRIAL_DIR": str(place)}
    done = subprocess.run([sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), "backup_try", "--inside", str(path), str(answer)],
                          env=env, cwd=settings.BASE_DIR, timeout=MOST_SECONDS, capture_output=True, text=True, errors="replace",
                          preexec_fn=_gently if os.name == "posix" else None)
    if not answer.exists():
        log.error("trying the backup %s: exit %s\n%s", path.name, done.returncode, done.stderr[-4000:])
        return {"why": "memory" if done.returncode in (-9, 137) else "broke"}
    return json.loads(answer.read_text(encoding="utf-8"))


def _gently():
    os.nice(19)


# ── In the test place ───────────────────────────────────────────────────────

def inside(path):
    """Everything that is tried, in the test place. Returns the part of the answer it knows."""
    from django.db import connection

    if not getattr(settings, "TRIAL_PLACE", False) or connection.vendor != "sqlite":
        raise RuntimeError("Only in the test place (config/settings/trial.py).")
    _make_tables()
    try:
        backup = bk.read_backup(path)
        bk.restore_backup(backup, keep_copy=False)
    except bk.BackupError as exc:
        return {"ok": False, "why": "refused", "said": str(exc)[:300]}
    wrong, photos = _differ(backup), _photos_differ(backup)
    return {"ok": not wrong and not photos, "why": "differs" if wrong or photos else "", "tables": sorted(wrong)[:SHOWN], "photos_wrong": len(photos),
            "records": sum(backup.counts.values()), "photos": len(backup.media), "sums": sums()}


def _make_tables():
    """The tables as they are now, made in one go (the hundreds of migrations that led to them would take minutes), and the migrations
    noted as done, since restoring looks at them."""
    from django.apps import apps
    from django.contrib.auth.management import create_permissions
    from django.contrib.contenttypes.management import create_contenttypes
    from django.db import connection
    from django.db.migrations.loader import MigrationLoader
    from django.db.migrations.recorder import MigrationRecorder

    recorder = MigrationRecorder(connection)
    recorder.ensure_schema()
    with connection.schema_editor() as editor:
        for model in apps.get_models():
            if model._meta.managed and not model._meta.proxy:
                editor.create_model(model)
    recorder.migration_qs.bulk_create([recorder.Migration(app=app, name=name) for app, name in MigrationLoader(None).disk_migrations])
    for config in apps.get_app_configs():
        create_contenttypes(config, verbosity=0)
        create_permissions(config, verbosity=0)


def _differ(backup):
    """{table} where what came back isn't what the file holds. A column added since the backup was made isn't in the file: not looked at."""
    now = {}
    for r in bk._dump_rows()[0]:
        now[r["model"], str(r["pk"])] = r["fields"]
    wrong = set()
    for r in backup.rows:
        back = now.pop((r["model"], str(r["pk"])), None)
        if back is None or any(_plain(back.get(k)) != _plain(v) for k, v in r["fields"].items()):
            wrong.add(r["model"])
    return wrong | {model for model, _pk in now}


def _plain(value):
    """The same thing said the same way: times (older backups wrote them another way), and links to several records in order."""
    if isinstance(value, str):
        return _PART.sub(lambda m: m[1] + (m[2] or "").rstrip("0").rstrip(".") + (m[3] or "").replace("+00:00", "Z"), value)
    return sorted(value) if isinstance(value, list) and all(isinstance(x, int) for x in value) else value


def _photos_differ(backup):
    from django.core.files.storage import default_storage

    out = []
    for name in backup.media:
        try:
            with default_storage.open(name, "rb") as f:
                same = bk._sha256(f.read()) == backup.manifest["files"]["media/" + name]["sha256"]
        except OSError:
            same = False
        if not same:
            out.append(name)
    return out


def sums():
    """{admin's id: [you owe, owed to you, in your wallets]}, by the app's own ledgers."""
    from decimal import Decimal

    from django.contrib.auth import get_user_model

    from apps.wallets.services import holding

    from .ledgers import everyone

    out = {}
    for user in get_user_model().objects.filter(is_superuser=True, is_active=True):
        creditors, shops, debtors = everyone(user)
        owe, owed = (sum((max(r.left, Decimal(0)) for ledger in some for r in ledger.active), Decimal(0)) for some in ((creditors, shops), (debtors,)))
        out[str(user.pk)] = [f"{x:.2f}" for x in (owe, owed, sum((w.balance for w in holding(user)), Decimal(0)))]
    return out


# ── What's said ─────────────────────────────────────────────────────────────

def due(s, now):
    """This week's trial should have been made by now and hasn't: its day, from its hour on."""
    if s.trial_day is None or now.weekday() != s.trial_day or now.hour < s.trial_hour:
        return False
    last = _at(s.trial_result)
    return last is None or timezone.localtime(last).date() < now.date()


def _at(result):
    return parse_datetime((result or {}).get("at") or "")


def why(result):
    """What went wrong, for a person."""
    kind = result.get("why")
    if kind == "refused":
        return result.get("said") or ""
    if kind == "differs":
        if result.get("tables"):
            return _("Some records came back different: %(tables)s.") % {"tables": ", ".join(_table(t) for t in result["tables"])}
        return ngettext("%(n)s photo didn't come back as it was.", "%(n)s photos didn't come back as they were.", result.get("photos_wrong", 0)) % {"n": result.get("photos_wrong", 0)}
    if kind == "memory":
        return _("The server ran out of memory while trying it, so there's no answer. Try again when it's less busy.")
    if kind == "slow":
        return _("It took longer than 15 minutes, so there's no answer. Try again when the server is less busy.")
    return _("The trial stopped halfway, so there's no answer. The server's log says why.")


def _table(label):
    from django.apps import apps

    try:
        return str(apps.get_model(label)._meta.verbose_name_plural)
    except (LookupError, ValueError):
        return label


def view(s, user):
    """For the Backup & restore page."""
    from decimal import Decimal

    r = s.trial_result or {}
    at = _at(r)
    out = {"on": s.trial_day is not None, "day": s.get_trial_day_display(), "hour": s.get_trial_hour_display(), "busy": busy(), "at": at, "r": r, "ok": bool(r.get("ok"))}
    if not at:
        return out
    out["made"] = parse_datetime(r.get("made") or "")
    out["old"] = bool(out["made"] and r.get("name") and (at - out["made"]) > timedelta(days=OLD_DAYS))
    out["why"] = "" if out["ok"] else why(r)
    was, then = (r.get("sums") or {}).get(str(user.pk)), (r.get("sums_now") or {}).get(str(user.pk))
    if was and then:
        out["sums"] = [{"name": n, "back": Decimal(a), "now": Decimal(b), "same": a == b}
                       for n, a, b in zip((_("You owe"), _("Owed to you"), _("In your wallets")), was, then)]
        out["all_same"] = all(x["same"] for x in out["sums"])
    out["newer"] = (r.get("now") or 0) - (r.get("records") or 0)
    return out


def bell(s):
    """For notifications/services.py (site admins): the last trial says a backup wouldn't bring everything back."""
    from django.urls import reverse

    from apps.notifications.models import Kind, Level

    r = s.trial_result or {}
    if not r.get("at") or r.get("ok"):
        return []
    sure = r.get("why") in ("refused", "differs")
    return [(Kind.APP, Level.CRITICAL if sure else Level.WARN,
             _("Your newest backup wouldn't bring everything back") if sure else _("The backup couldn't be tried"),
             why(r) + (" " + _("Make a new one now, and try it.") if sure else ""), reverse("backup_home") + "#trial", f"trial:{r['at'][:10]}:{r.get('why')}")]


def tell(result, s=None):
    """After a trial that went well: said to the admins once, quietly, when they want it."""
    from django.contrib.auth import get_user_model
    from django.urls import reverse
    from django.utils import translation

    from apps.accounts.models import ServerSettings
    from apps.notifications import services
    from apps.notifications.models import Kind, Level

    s = s or ServerSettings.current()
    if not result or not result.get("ok") or not s.trial_tell:
        return 0
    n = 0
    for user in get_user_model().objects.filter(is_superuser=True, is_active=True):
        with translation.override(services._language(user)):
            n += services.add(user, Kind.APP, _("Your backup would bring everything back"),
                              body=_("The newest one was restored in an empty test place: %(n)s records, and every one came back the same.") % {"n": f"{result['records']:,}"},
                              url=reverse("backup_home") + "#trial", level=Level.GOOD, key=f"trial-good:{result['at'][:10]}", s=s)
    return n


def run_due():
    """The worker's own task (core/tasks.py). 1: a trial was made."""
    result = run()
    tell(result)
    return int(bool(result))


def weekly():
    """From the tick (core/jobs.py): handed to a task of its own, which may take longer than the tick may."""
    result = ask()
    tell(result)
    return int(bool(result))
