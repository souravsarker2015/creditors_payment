"""The server's own door (SSH): strangers who guess at it are shut out for a while, and the admin page says how many.

SSH does the shutting out itself (OpenSSH's PerSourcePenalties); this app only says how strict, and reads what came of it. The app can't
change the server's settings, and isn't meant to:

  the admin saves ServerSettings.door_tries / door_minutes → `ask` writes them to run/door.json
  → systemd sees the file change and runs /usr/local/sbin/fintrack-door as root (deploy/door/fintrack-door: it takes two numbers, nothing else)
  → that writes /etc/ssh/sshd_config.d/10-fintrack-door.conf, tests it, and has SSH read it again.

Set up once with `bash deploy/door.sh`, which makes run/. Without that folder nothing is written, and the page says how to set it up.
`counts` reads SSH's log (journalctl), which the server's user may read by being in the "adm" group.
"""
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache

log = logging.getLogger(__name__)
CONF = Path("/etc/ssh/sshd_config.d/10-fintrack-door.conf")
KEY, KEEP = "door-counts", 60 * 10
DAY, WEEK = 86400, 7 * 86400
# Matched from the start of what SSH itself wrote, the address last: a visitor picks the user name, and could write anything in it.
WRONG = re.compile(r"^(?:Connection (?:closed|reset) by|Disconnected from|Disconnecting) (?:authenticating|invalid) user .* ([0-9a-fA-F.:]+) port \d+(?::.*)? \[preauth\]$")
# The second way of saying it: shut out on the very first try.
SHUT = re.compile(r"^srclimit_penalise: (?:(?=\S+: activating )|ipv[46]: new (?=\S+ active penalty ))([0-9a-fA-F.:]+)/\d+[: ]")
TURNED = re.compile(r"^drop connection #\d+ from \[[^\]]+\]:\d+ on .* penalty: ")
MORE = re.compile(r"^PerSourcePenalties logging rate-limited: additional (\d+) connections dropped")
LET_IN = re.compile(r"^Accepted (\S+) for \S+ from ([0-9a-fA-F.:]+) port \d+ ")


def folder():
    return Path(settings.BASE_DIR) / "run"


def ask(s):
    """Say how strict it should be. True: written; False: the door isn't set up on this server."""
    where = folder()
    if not where.is_dir():
        return False
    text = json.dumps({"tries": s.door_tries, "minutes": s.door_minutes}) + "\n"
    path, new = where / "door.json", where / "door.json.new"
    try:
        if path.exists() and path.read_text() == text:
            return True
        new.write_text(text)
        os.replace(new, path)
        return True
    except OSError:
        log.exception("door: can't write %s", path)
        return False


def in_force():
    """{"tries", "minutes"} as SSH has it now, or None: SSH's own mild defaults."""
    try:
        found = re.search(r"^# tries=(\d+) minutes=(\d+)$", CONF.read_text(), re.M)
    except OSError:
        return None
    return {"tries": int(found[1]), "minutes": int(found[2])} if found else None


def _lines():
    """(when, what SSH wrote) of the last seven days; None: the log can't be read here."""
    try:
        done = subprocess.run(["journalctl", "-u", "ssh", "--since", "-7 days", "-o", "short-unix", "--no-pager", "-q"],
                              capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode or not done.stdout:
        return None
    out = []
    for line in done.stdout.splitlines():
        head, _sep, said = line.partition("]: ")
        try:
            out.append((float(head.split(" ", 1)[0]), said))
        except ValueError:
            continue
    return out


def count(lines, since):
    tries, places, shut, turned, let_in, from_, password = 0, set(), set(), 0, 0, set(), 0
    for at, said in lines:
        if at < since:
            continue
        if m := WRONG.match(said):
            tries += 1
            places.add(m[1])
        elif m := SHUT.match(said):
            shut.add(m[1])
        elif TURNED.match(said):
            turned += 1
        elif m := MORE.match(said):
            turned += int(m[1])
        elif m := LET_IN.match(said):
            let_in += 1
            from_.add(m[2])
            password += m[1] == "password"
    return {"tries": tries, "places": len(places), "shut": len(shut), "turned": turned, "in": let_in, "in_places": len(from_), "password": password}


def counts():
    """{"day", "week"} from the log, or None. Kept KEEP seconds."""
    got = cache.get(KEY)
    if got is None:
        lines, now = _lines(), time.time()
        got = {"day": count(lines, now - DAY), "week": count(lines, now - WEEK)} if lines is not None else {}
        cache.set(KEY, got, KEEP)
    return got or None


def state(s):
    """For the admin page and the status API. Never an address."""
    ready, now = folder().is_dir(), in_force()
    want = {"tries": s.door_tries, "minutes": s.door_minutes} if s.door_tries else None
    return {"ready": ready, "wanted": want, "in_force": now, "waiting": ready and now != want, **(counts() or {})}
