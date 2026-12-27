"""Passkeys (passkeys.py) with a fingerprint reader made of software: real keys, real signatures."""
import hashlib
import json
import os
import struct

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from fido2 import cbor
from fido2.cose import ES256
from fido2.utils import websafe_decode, websafe_encode

from apps.accounts import signins
from apps.accounts.models import Passkey, QuickLock, SecuritySettings, SignIn, TwoFactor
from apps.accounts.quicklock import keep_pin

HOST = "money.example.com"
PW = "pass-12345-word"


class SecureClient(Client):
    def generic(self, *args, secure=True, **kw):
        return super().generic(*args, secure=True, **kw)


class Finger:
    """One device's authenticator."""

    def __init__(self, origin=f"https://{HOST}", counts=False):
        self.key, self.id, self.origin, self.counts, self.count = ec.generate_private_key(ec.SECP256R1()), os.urandom(32), origin, counts, 0

    def _client(self, kind, challenge):
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}).encode()

    def _auth(self, rp, flags, extra=b""):
        self.count += 1 if self.counts else 0
        return hashlib.sha256(rp.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count) + extra

    def make(self, options, verified=True):
        o = options["publicKey"]
        cose = cbor.encode(dict(ES256.from_cryptography_key(self.key.public_key())))
        data = self._auth(o["rp"]["id"], 0x41 | (4 if verified else 0), bytes(16) + struct.pack(">H", 32) + self.id + cose)
        return {"id": websafe_encode(self.id), "rawId": websafe_encode(self.id), "type": "public-key", "clientExtensionResults": {}, "response": {
            "clientDataJSON": websafe_encode(self._client("webauthn.create", o["challenge"])),
            "attestationObject": websafe_encode(cbor.encode({"fmt": "none", "attStmt": {}, "authData": data}))}}

    def touch(self, options, verified=True, rp=None):
        o = options["publicKey"]
        data, client = self._auth(rp or o["rpId"], 1 | (4 if verified else 0)), self._client("webauthn.get", o["challenge"])
        sign = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": websafe_encode(self.id), "rawId": websafe_encode(self.id), "type": "public-key", "clientExtensionResults": {}, "response": {
            "clientDataJSON": websafe_encode(client), "authenticatorData": websafe_encode(data), "signature": websafe_encode(sign)}}


@override_settings(ALLOWED_HOSTS=["*"])
class PasskeyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rina", "rina@example.com", PW)
        self.c = self.browser()
        self.c.post(reverse("login"), {"username": "rina", "password": PW, "remember_me": "on"})
        self.finger = Finger()

    def browser(self, host=HOST):
        return SecureClient(headers={"host": host})

    def ask(self, purpose, c=None):
        return (c or self.c).post(reverse("passkey_ask"), {"for": purpose})

    def done(self, purpose, answer, c=None, **more):
        return (c or self.c).post(reverse("passkey_done"), {"for": purpose, "answer": json.dumps(answer), **more})

    def add(self, finger=None):
        return self.done("add", (finger or self.finger).make(self.ask("add").json()["options"]))

    def login(self, finger=None, c=None, **kw):
        c = c or self.browser()
        r = self.done("login", (finger or self.finger).touch(self.ask("login", c).json()["options"], **kw), c)
        return r, c

    def test_add_then_sign_in_without_password_or_code(self):
        self.assertTrue(self.add().json()["ok"])
        self.assertIn("was added", mail.outbox[-1].subject)
        TwoFactor.objects.create(user=self.user, enabled=True, secret="x")
        r, c = self.login()
        self.assertEqual(r.json(), {"ok": True, "go": reverse("home")})
        self.assertEqual(SignIn.objects.get(pk=c.session[signins.SESSION_KEY]).how, "passkey")
        self.assertIsNotNone(Passkey.objects.get().last_used_at)
        self.assertContains(self.browser().get(reverse("login")), 'data-passkey="login"')

    def test_not_on_an_ip_address_plain_http_or_when_turned_off(self):
        self.add()
        ip = self.browser("130.210.108.142")
        self.assertNotContains(ip.get(reverse("login")), "data-passkey")
        self.assertEqual(self.ask("login", ip).status_code, 400)
        self.assertEqual(Client(headers={"host": HOST}).post(reverse("passkey_ask"), {"for": "login"}).status_code, 400)
        SecuritySettings.objects.update_or_create(pk=1, defaults={"passkeys": False})
        self.assertEqual(self.ask("login", self.browser()).status_code, 400)
        self.assertNotContains(self.browser().get(reverse("login")), "data-passkey")

    def test_wrong_answers(self):
        self.add()
        good = self.browser()
        answer = self.finger.touch(self.ask("login", good).json()["options"])
        self.assertEqual(self.done("login", answer, self.browser()).status_code, 404)              # another browser's question
        self.assertTrue(self.done("login", answer, good).json()["ok"])
        self.assertEqual(self.done("login", answer, self.browser()).status_code, 404)              # the same answer again
        self.assertEqual(self.login(verified=False)[0].status_code, 404)                           # touched, but no finger or PIN checked
        self.assertEqual(self.login(rp="evil.example.net")[0].status_code, 404)
        self.assertEqual(self.login(Finger())[0].status_code, 404)                                 # a key nobody knows
        fake = Finger(origin="https://money.example.net")                                          # a look-alike site
        fake.key, fake.id = self.finger.key, self.finger.id
        self.assertEqual(self.login(fake)[0].status_code, 404)
        forged = Finger()
        forged.id = self.finger.id
        self.assertEqual(self.login(forged)[0].status_code, 404)
        for junk in ("", "[]", "null", '{"id": 5}', "{}"):
            c = self.browser()
            self.ask("login", c)
            self.assertIn(c.post(reverse("passkey_done"), {"for": "login", "answer": junk}).status_code, (400, 404), junk)

    def test_a_copied_key_that_counts_is_refused(self):
        f = Finger(counts=True)
        self.add(f)
        self.assertTrue(self.login(f)[0].json()["ok"])
        f.count = 0
        self.assertEqual(self.login(f)[0].status_code, 404)

    def test_adding_needs_is_it_you_and_a_checked_finger(self):
        self.assertFalse(self.done("add", self.finger.make(self.ask("add").json()["options"], verified=False)).json()["ok"])
        self.assertTrue(self.add().json()["ok"])
        self.assertFalse(self.add().json()["ok"])                                                  # the same one twice
        s = self.c.session
        s.pop("2fa_fresh")
        s.save()
        self.assertIn("is-it-you", self.ask("add").json()["go"])

    def test_is_it_you_by_finger(self):
        self.add()
        s = self.c.session
        s.pop("2fa_fresh")
        s.save()
        self.assertContains(self.c.get(reverse("two_factor_confirm")), 'data-passkey="fresh"')
        r = self.done("fresh", self.finger.touch(self.ask("fresh").json()["options"]), next=reverse("quick_lock"))
        self.assertEqual(r.json()["go"], reverse("quick_lock"))
        self.assertEqual(self.c.get(reverse("quick_lock")).status_code, 200)

    def test_opens_the_quick_lock_only_for_its_owner(self):
        self.add()
        QuickLock.objects.create(user=self.user, pin=keep_pin("7391"), where="all")
        self.c.post(reverse("quick_lock_now"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(self.ask("add").status_code, 423)
        self.assertContains(self.c.get(reverse("quick_lock_page")), "data-lock-finger")
        other = User.objects.create_user("karim", "", PW)
        theirs = self.browser()
        theirs.post(reverse("login"), {"username": "karim", "password": PW})
        f = Finger()
        self.assertTrue(self.done("add", f.make(self.ask("add", theirs).json()["options"]), theirs).json()["ok"])
        self.assertFalse(self.done("open", f.touch(self.ask("open").json()["options"])).json()["ok"])
        self.assertEqual(self.c.get(reverse("home"), HTTP_ACCEPT="text/html").status_code, 302)
        self.assertTrue(self.done("open", self.finger.touch(self.ask("open").json()["options"])).json()["ok"])
        self.assertEqual(self.c.get(reverse("home"), HTTP_ACCEPT="text/html").status_code, 200)
        self.c.post(reverse("passkey_remove", args=[other.passkeys.get().pk]))
        self.assertEqual(other.passkeys.count(), 1)

    def test_removed_is_gone_and_a_closed_account_stays_closed(self):
        self.add()
        page = self.c.get(reverse("account_settings"))
        self.assertContains(page, "data-passkeys-all")
        self.assertEqual(len(websafe_decode(page.context["passkey_user"])), 32)
        User.objects.update(is_active=False)
        self.assertEqual(self.login()[0].status_code, 404)
        User.objects.update(is_active=True)
        self.c = self.browser()
        self.c.post(reverse("login"), {"username": "rina", "password": PW})
        self.c.post(reverse("passkey_remove", args=[Passkey.objects.get().pk]))
        self.assertEqual(self.login()[0].status_code, 404)


class SiteNameTests(TestCase):
    def test_names(self):
        from apps.core.site_name import tidy

        self.assertEqual(tidy(" https://FinTrack.Example.com/x "), "fintrack.example.com")
        for bad in ("130.210.108.142", "localhost", "a b.com", "x;rm -rf.com", "", "-a.com", "a..com"):
            self.assertEqual(tidy(bad), "", bad)

    def test_the_admin_checks_a_name(self):
        from unittest.mock import patch

        User.objects.create_superuser("boss", "b@example.com", PW)
        self.client.login(username="boss", password=PW)
        with patch("apps.core.site_name.leads_here", return_value=(True, ["1.2.3.4"])):
            self.assertContains(self.client.post(reverse("server_settings"), {"action": "site_check", "name": "my.example.com"}), "bash deploy/domain.sh my.example.com")
        self.assertContains(self.client.post(reverse("server_settings"), {"action": "site_check", "name": "1.2.3.4"}), "look like a name")
