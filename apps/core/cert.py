"""The site's own HTTPS certificate: how much of its life is left, asked of the web server itself (so a new file that nginx hasn't
picked up yet still shows the old one).

Certificates renew by themselves (certbot, twice a day). When that stops, nothing looks wrong until the day every phone refuses the
site: so the worker's hourly check (notifications._for_admins) tells the admins in the bell while ServerSettings.status_cert_warn %
of its life is still left, and the server page and its API show the date. A share of its life, not days: a certificate for a bare
IP address lives six days, one for a name ninety.
"""
import logging
import socket
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone as tz
from urllib.parse import urlsplit

from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger(__name__)
KEY, KEEP = "site-cert", 60 * 55
TIMEOUT = 3


@dataclass
class Cert:
    start: datetime
    end: datetime

    @property
    def left(self):
        return self.end - timezone.now()

    @property
    def expired(self):
        return self.left.total_seconds() <= 0

    @property
    def left_pct(self):
        life = (self.end - self.start).total_seconds()
        return max(0, min(100, round(self.left.total_seconds() * 100 / life))) if life > 0 else 0

    def low(self, warn):
        return bool(warn) and self.left_pct < warn


def _ask(host, port, name):
    """The certificate the server at host:port shows for `name`. Not verified: an expired one is what we're looking for."""
    from cryptography import x509

    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=TIMEOUT) as raw, ctx.wrap_socket(raw, server_hostname=name) as s:
        c = x509.load_der_x509_certificate(s.getpeercert(binary_form=True))
    return Cert(c.not_valid_before_utc, c.not_valid_after_utc)


def current(fresh=False):
    """The site's Cert, asked at most once an hour. None: the site isn't on https, or it couldn't be asked."""
    from apps.business.core.summary import site_url

    kept = None if fresh else cache.get(KEY)
    if kept is not None:
        return Cert(*(datetime.fromtimestamp(x, tz.utc) for x in kept)) if kept else None
    url = urlsplit(site_url())
    out = None
    if url.scheme == "https" and url.hostname:
        for host in (url.hostname, "127.0.0.1"):       # a server often can't reach its own public address
            try:
                out = _ask(host, url.port or 443, url.hostname)
                break
            except (OSError, ValueError) as exc:
                log.info("certificate of %s at %s: %s", url.hostname, host, exc)
    cache.set(KEY, (out.start.timestamp(), out.end.timestamp()) if out else (), KEEP)
    return out


def warn_at():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().status_cert_warn
