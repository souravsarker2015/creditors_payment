"""The server's own door, SSH (core/door.py), and the small script that puts the admin's choice in force (deploy/door/fintrack-door)."""
import json
import tempfile
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.core import door

ROOT = Path(settings.BASE_DIR)


def script():
    loader = SourceFileLoader("fintrack_door", str(ROOT / "deploy/door/fintrack-door"))
    module = module_from_spec(spec_from_loader("fintrack_door", loader))
    with patch("sys.dont_write_bytecode", True):
        loader.exec_module(module)
    return module


LOG = """\
Invalid user admin from 203.0.113.5 port 4001
Connection closed by invalid user admin 203.0.113.5 port 4001 [preauth]
Connection reset by authenticating user root 203.0.113.5 port 4002 [preauth]
Disconnecting invalid user x 203.0.113.6 port 4003: Too many authentication failures [preauth]
Connection closed by invalid user  198.51.100.9 port 4004 [preauth]
Disconnected from invalid user from 8.8.8.8 port 1 [preauth] 198.51.100.9 port 4005 [preauth]
Connection closed by 203.0.113.7 port 4006
srclimit_penalise: 203.0.113.5/32: activating ipv4 penalty of 3600 seconds for penalty: failed authentication
srclimit_penalise: 203.0.113.5/32: activating ipv4 penalty of 3600 seconds for penalty: failed authentication
srclimit_penalise: 2001:db8::1/128: activating ipv6 penalty of 3600 seconds for penalty: failed authentication
srclimit_penalise: ipv4: new 203.0.113.9/32 active penalty of 3600 seconds for penalty: connections without attempting authentication
srclimit_penalise: ipv4: new 203.0.113.10/32 deferred penalty of 1200 seconds for penalty: connections without attempting authentication
drop connection #0 from [203.0.113.5]:4100 on [10.0.0.2]:22 penalty: failed authentication
PerSourcePenalties logging rate-limited: additional 41 connections dropped
Accepted publickey for ubuntu from 192.0.2.10 port 5000 ssh2: RSA SHA256:abc
Invalid user Accepted publickey for root from 9.9.9.9 port 1 ssh2: from 203.0.113.8 port 4007
"""


class CountTests(SimpleTestCase):
    def test_what_the_log_says(self):
        got = door.count([(100.0, x) for x in LOG.splitlines()], 50)
        self.assertEqual(got, {"tries": 5, "places": 3, "shut": 3, "turned": 42, "in": 1, "in_places": 1, "password": 0})
        self.assertEqual(door.count([(100.0, x) for x in LOG.splitlines()], 150)["tries"], 0)

    def test_a_password_is_noticed(self):
        self.assertEqual(door.count([(1, "Accepted password for ubuntu from 192.0.2.10 port 5000 ssh2")], 0)["password"], 1)

    def test_reading_the_log(self):
        class Done:
            returncode, stdout = 0, "1767170000.123456 host sshd-session[12]: Invalid user a]: b from 1.1.1.1 port 2\nodd line\n1767170001.5 host sshd[1]: hello\n"

        with patch("apps.core.door.subprocess.run", return_value=Done()):
            self.assertEqual(door._lines(), [(1767170000.123456, "Invalid user a]: b from 1.1.1.1 port 2"), (1767170001.5, "hello")])
        with patch("apps.core.door.subprocess.run", side_effect=FileNotFoundError):
            self.assertIsNone(door._lines())


class ScriptTests(SimpleTestCase):
    def numbers(self, text):
        line = next(x for x in text.splitlines() if x.startswith("PerSourcePenalties"))
        return {k: int(v.rstrip("s")) for k, v in (p.split(":") for p in line.split()[1:])}

    def test_the_door_shuts_on_that_try_and_not_before(self):
        s = script()
        for tries in range(1, 21):
            for minutes in (1, 5, 60, 1440):
                n = self.numbers(s.text(tries, minutes, []))
                self.assertLess(n["authfail"] * (tries - 1), n["min"], (tries, minutes))
                self.assertGreaterEqual(n["authfail"] * tries, n["min"], (tries, minutes))
                self.assertLessEqual(n["min"], n["max"])
                # SSH calls a try with a name that doesn't exist "noauth": lighter than a wrong key, it would shut out hardly anyone.
                self.assertEqual({n["noauth"], n["grace-exceeded"]}, {n["authfail"]})
        self.assertEqual(self.numbers(s.text(3, 60, [])), {"authfail": 1200, "noauth": 1200, "grace-exceeded": 1200, "min": 2401, "max": 3600})

    def test_the_app_reads_back_what_the_script_wrote(self):
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / "x.conf"
            conf.write_text(script().text(4, 90, ["192.0.2.10"]))
            self.assertIn("PerSourcePenaltyExemptList 192.0.2.10\n", conf.read_text())
            with patch.object(door, "CONF", conf):
                self.assertEqual(door.in_force(), {"tries": 4, "minutes": 90})
        with patch.object(door, "CONF", Path("/nowhere/x")):
            self.assertIsNone(door.in_force())

    def test_only_two_numbers_are_taken_and_held_to_limits(self):
        s = script()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "door.json"
            p.write_text(json.dumps({"tries": 900, "minutes": 0, "PerSourcePenalties": "no"}))
            self.assertEqual(s.wanted(str(p)), (20, 1))
            for bad in ("3; reboot", True, None, 2.5, [1]):
                p.write_text(json.dumps({"tries": bad, "minutes": 60}))
                with self.assertRaises(SystemExit):
                    s.wanted(str(p))

    def run_main(self, d, tries, sshd_says=0, old=None):
        s, calls = script(), []
        p, conf = Path(d) / "door.json", Path(d) / "10.conf"
        p.write_text(json.dumps({"tries": tries, "minutes": 60}))
        if old is not None:
            conf.write_text(old)

        class Done:
            stderr, stdout = "bad", "Accepted publickey for ubuntu from 192.0.2.10 port 5000 ssh2: RSA x\nAccepted publickey for u from nonsense port 1 x\n"

            def __init__(self, code):
                self.returncode = code

        def run(cmd, **_more):
            calls.append(cmd[0].rsplit("/", 1)[-1] + " " + cmd[1])
            return Done(sshd_says if cmd[0].endswith("sshd") else 0)

        error = None
        with patch.object(s, "CONF", str(conf)), patch.object(s.subprocess, "run", run), patch("builtins.print"):
            try:
                s.main(str(p))
            except SystemExit as e:
                error = e
        return calls, conf.read_text() if conf.exists() else None, error

    def test_tested_before_ssh_reads_it(self):
        with tempfile.TemporaryDirectory() as d:
            calls, text, error = self.run_main(d, 3)
            self.assertEqual(calls[1:], ["sshd -t", "systemctl reload"])
            self.assertIn("PerSourcePenaltyExemptList 192.0.2.10\n", text)
            self.assertIsNone(error)
            self.assertEqual(self.run_main(d, 3, old=text)[0], ["journalctl -u"])       # the same again: SSH isn't bothered
        with tempfile.TemporaryDirectory() as d:
            calls, text, error = self.run_main(d, 3, sshd_says=255, old="# before\n")
            self.assertEqual((calls[-1], text), ("sshd -t", "# before\n"))
            self.assertIn("old settings stay", str(error))
        with tempfile.TemporaryDirectory() as d:
            calls, text, _error = self.run_main(d, 0, old="# before\n")
            self.assertEqual((calls, text), (["sshd -t", "systemctl reload"], None))


class PageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.boss = User.objects.create_superuser("boss", "b@example.com", "pw-12345!")
        self.client.force_login(self.boss)
        self.url = reverse("server_settings")
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        for name, value in (("folder", lambda: self.dir / "run"), ("CONF", self.dir / "10.conf"), ("_lines", lambda: None)):
            p = patch.object(door, name, value)
            p.start()
            self.addCleanup(p.stop)

    def save(self, tries, minutes):
        return self.client.post(self.url, {"action": "door", "door-door_tries": tries, "door-door_minutes": minutes}, follow=True)

    def test_not_set_up(self):
        page = self.client.get(self.url)
        self.assertContains(page, "bash deploy/door.sh")
        self.assertContains(page, "there are no numbers")
        self.assertContains(self.save(5, 30), "set up on this server yet")
        self.assertEqual((ServerSettings.current().door_tries, (self.dir / "run").exists()), (5, False))

    def test_the_choice_is_handed_over(self):
        (self.dir / "run").mkdir()
        self.assertContains(self.save(5, 30), "within a few seconds")
        self.assertEqual(json.loads((self.dir / "run/door.json").read_text()), {"tries": 5, "minutes": 30})
        self.assertContains(self.client.get(self.url), "in force yet")
        (self.dir / "10.conf").write_text("# tries=5 minutes=30\n")
        page = self.client.get(self.url)
        self.assertContains(page, "out for about 30 minutes after 5 wrong tries")
        self.assertNotContains(page, "in force yet")
        self.save(21, 30)
        self.assertEqual(ServerSettings.current().door_tries, 5)
        call_command("door", stdout=open("/dev/null", "w"))
        self.save(0, 30)
        (self.dir / "10.conf").unlink()
        self.assertContains(self.client.get(self.url), "a few seconds at a time")

    def test_the_numbers_and_never_an_address(self):
        import time

        with patch.object(door, "_lines", lambda: [(time.time() - 60, x) for x in LOG.splitlines()]):
            page = self.client.get(self.url)
        self.assertContains(page, "3 addresses shut out today")
        self.assertContains(page, "5 wrong tries in 24 hours")
        ServerSettings.objects.update(status_api_on=True)
        got = self.client.get(reverse("api_status"))
        self.assertEqual(got.json()["door"]["day"]["turned"], 42)
        self.assertNotContains(got, "203.0.113.5")

    def test_a_password_sign_in_is_warned_about(self):
        import time

        with patch.object(door, "_lines", lambda: [(time.time() - 60, "Accepted password for ubuntu from 192.0.2.10 port 5000 ssh2")]):
            self.assertContains(self.client.get(self.url), "with a password, not a key")

    def test_only_for_admins(self):
        self.client.force_login(User.objects.create_user("rina", password="pw-12345!"))
        self.save(9, 9)
        self.assertEqual(ServerSettings.current().door_tries, 3)
