"""Passkeys: sign in with the phone's or computer's own fingerprint, face or screen lock (WebAuthn, the fido2 library).

  * The secret never leaves the device; the server keeps the public half (Passkey). A fake site can't use it, and there's no code
    to type: it stands for the password and the second step together (the device itself checks the finger or PIN).
  * Browsers allow it only on a domain name over https (or localhost) — never on an IP address. `possible` says so; until the site
    has a name (deploy/domain.sh) nothing of it is offered. A passkey belongs to the name it was made on.
  * One question and one answer, for five things (`purpose`): signing in, opening the quick lock, "Is it you?", a big action (bigstep.py), and adding one.
    The question is in the session and good once.

fido2 is imported only when used: most pages never need it, and the server is small.
"""
import base64
import ipaddress
import json
import logging
import time

from django.db import transaction
from django.db.models import F
from django.http.request import split_domain_port
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Passkey, SecuritySettings

logger = logging.getLogger(__name__)
ASKED = "passkey_asked"           # session: {"for", "state", "at"}
ASK_FOR = 5 * 60
MOST = 10
PURPOSES = ("login", "open", "fresh", "big", "add")


def site(request):
    return split_domain_port(request.get_host())[0].strip("[]")


def is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def possible(request, rules=None):
    """May passkeys be offered at the address this page was opened by?"""
    host = site(request)
    if is_ip(host) or not (request.is_secure() or host == "localhost"):
        return False
    return (rules or SecuritySettings.load()).passkeys


def _server(request):
    from fido2.server import Fido2Server
    from fido2.webauthn import PublicKeyCredentialRpEntity

    here = f"{'https' if request.is_secure() else 'http'}://{request.get_host()}"
    return Fido2Server(PublicKeyCredentialRpEntity(id=site(request), name="FinTrack"), verify_origin=lambda origin: origin == here)


def _credential(row):
    from fido2.utils import websafe_decode
    from fido2.webauthn import AttestedCredentialData

    return AttestedCredentialData(websafe_decode(row.data))


def _handle(user):
    """What the device files the passkey under: always the same for one person, and says nothing about them."""
    return salted_hmac("fintrack-passkey", str(user.pk), algorithm="sha256").digest()


def handle(user):
    return base64.urlsafe_b64encode(_handle(user)).decode().rstrip("=")


def ask(request, purpose, user=None):
    """What the browser needs for its fingerprint box, as plain data."""
    from fido2.webauthn import PublicKeyCredentialUserEntity, ResidentKeyRequirement, UserVerificationRequirement

    server = _server(request)
    known = [_credential(p) for p in user.passkeys.filter(site=site(request))] if user is not None else []
    if purpose == "add":
        who = PublicKeyCredentialUserEntity(id=_handle(user),
                                            name=user.get_username(), display_name=user.get_full_name() or user.get_username())
        options, state = server.register_begin(who, credentials=known, resident_key_requirement=ResidentKeyRequirement.REQUIRED,
                                               user_verification=UserVerificationRequirement.REQUIRED)
    else:
        options, state = server.authenticate_begin(known or None, user_verification=UserVerificationRequirement.REQUIRED)
    request.session[ASKED] = {"for": purpose, "state": state, "at": time.time()}
    return json.loads(json.dumps(dict(options)))


def _asked(request, purpose):
    asked = request.session.pop(ASKED, None)
    return asked["state"] if asked and asked["for"] == purpose and time.time() - asked["at"] < ASK_FOR else None


def add(request, user, answer, name, device=""):
    """Keeps a new one. None when it doesn't fit the question."""
    from fido2.utils import websafe_encode

    state = _asked(request, "add")
    if state is None or user.passkeys.count() >= MOST:
        return None
    try:
        data = _server(request).register_complete(state, answer)
        found = data.credential_data
        key_id = websafe_encode(found.credential_id)
        if not data.is_user_verified() or len(key_id) > 1400 or Passkey.objects.filter(key_id=key_id).exists():
            return None
        return Passkey.objects.create(user=user, name=name[:40], site=site(request), key_id=key_id, data=websafe_encode(bytes(found)),
                                      count=data.counter, device=device)
    except Exception:  # noqa: BLE001 — anything the browser sent that isn't right
        logger.warning("A passkey couldn't be added for user %s", user.pk, exc_info=True)
        return None


def check(request, purpose, answer, user=None):
    """The passkey that answered the question rightly, or None. `user`: only one of theirs will do."""
    from fido2.webauthn import AuthenticationResponse

    state = _asked(request, purpose)
    if state is None or not isinstance(answer, dict):
        return None
    key_id = str(answer.get("id", "")).rstrip("=")
    with transaction.atomic():
        Passkey.objects.filter(key_id=key_id).update(count=F("count"))      # a write first: SQLite can't turn a read into a write
        row = (Passkey.objects.select_for_update().select_related("user")
               .filter(key_id=key_id, site=site(request), user__is_active=True).first())
        if row is None or (user is not None and row.user_id != user.pk):
            return None
        try:
            _server(request).authenticate_complete(state, [_credential(row)], answer)
            count = AuthenticationResponse.from_dict(answer).response.authenticator_data.counter
        except Exception:  # noqa: BLE001
            logger.warning("A passkey answer wasn't right for user %s", row.user_id, exc_info=True)
            return None
        if (count or row.count) and count <= row.count:      # a device that counts, and went back: a copy
            logger.warning("Passkey %s of user %s counts backwards: refused", row.pk, row.user_id)
            return None
        row.count, row.last_used_at = count, timezone.now()
        row.save(update_fields=["count", "last_used_at"])
    return row
