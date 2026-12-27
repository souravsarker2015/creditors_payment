"""The site's address: a name (fintrack.example.com) or only a number (an IP). Fingerprint sign-in needs a name
(accounts/passkeys.py); giving it one is done on the server with deploy/domain.sh — here an admin sees how it stands and whether
a new name already leads here."""
import ipaddress
import re
import socket
from urllib.parse import urlparse

from django.conf import settings

NAME = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")


def _ip(text):
    try:
        return str(ipaddress.ip_address(text.strip("[]")))
    except ValueError:
        return ""


def tidy(text):
    """"https://Fintrack.Example.com/" → "fintrack.example.com"; "" when it can't be a name."""
    text = (text or "").strip().lower()
    text = (urlparse(text).hostname or "") if "://" in text else text.split("/")[0]
    text = text.rstrip(".")
    return text if NAME.fullmatch(text) else ""


def state(request):
    """{"name", "ip", "here"}: the site's own name if it has one, its number, and what this page was opened by."""
    from apps.accounts.passkeys import site

    here = site(request)
    hosts = [urlparse(settings.SITE_URL).hostname or "", here, *settings.ALLOWED_HOSTS]
    return {"here": here, "name": next((h for h in hosts if tidy(h)), ""), "ip": next((_ip(h) for h in hosts if _ip(h) and not ipaddress.ip_address(_ip(h)).is_loopback), "")}


def leads_here(name, ip):
    """(does the name lead to this server?, where it leads now). Asks the name servers."""
    try:
        found = sorted({info[4][0] for info in socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)})
    except OSError:
        found = []
    return bool(ip) and ip in found, found
