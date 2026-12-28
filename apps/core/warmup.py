"""The web app gets itself ready after it starts, so the first person to open a page doesn't wait for it.

A fresh process has read none of the addresses and compiled none of the templates; without this, whoever opens the first page after an
update (or after gunicorn starts a new worker, every thousand requests or so) pays for that: a few seconds on the small server. Here a
quiet thread does it in the first moments instead. It reads files only — no database, no person's data — and if anything goes
wrong the page just does it itself, as before.
"""
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)
# whole folders: what nearly every page is made of, and the pages opened most
FOLDERS = ("templates", "apps/overview/templates", "apps/cards/templates", "apps/notifications/templates")
PAGES = ("business/home.html", "work/today.html", "core/party_list.html", "expense/dashboard.html", "household/dashboard.html")


def templates(base):
    names = [p.relative_to(base / f).as_posix() for f in FOLDERS for p in sorted((base / f).rglob("*.html"))]
    return list(dict.fromkeys([*names, *PAGES]))


def get_ready():
    """How many templates were made ready."""
    from django.conf import settings
    from django.template import TemplateDoesNotExist, TemplateSyntaxError
    from django.template.loader import get_template
    from django.urls import get_resolver

    get_resolver().url_patterns           # imports every page's code
    n = 0
    for name in templates(Path(settings.BASE_DIR)):
        try:
            get_template(name)
            n += 1
        except (TemplateDoesNotExist, TemplateSyntaxError):
            log.warning("warm-up: %s", name, exc_info=True)
        time.sleep(0.002)                 # a page asked for meanwhile goes first
    return n


def start():
    def run():
        t = time.monotonic()
        try:
            log.info("warm-up: %s templates in %.1f s", get_ready(), time.monotonic() - t)
        except Exception:  # noqa: BLE001 — never in the way of a page
            log.exception("warm-up")

    threading.Thread(target=run, name="warm-up", daemon=True).start()
