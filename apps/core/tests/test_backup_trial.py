"""Is my backup really good? The newest backup restored in a test place of its own, and every record compared (core/backup_trial.py)."""
import json
import tempfile
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.creditors.models import Creditor, Transaction
from apps.wallets.models import Wallet

from .. import backup as bk, backup_trial as bt
from ..backup_upgrades import interest_from, member_colors, note_categories_apart
from .test_backup_upgrades import reseal_whole

FRIDAY = timezone.make_aware(datetime(2027, 1, 1, 6))


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        keep = override_settings(BACKUP_DIR=folder.name)
        keep.enable()
        self.addCleanup(keep.disable)
        self.boss = User.objects.create_superuser("boss", "", "pw-12345!")
        c = Creditor.objects.create(user=self.boss, name="Karim")
        Transaction.objects.create(creditor=c, transaction_type="BORROW", amount=D("1200.50"), date=timezone.localdate())
        Wallet.objects.create(user=self.boss, name="Cash", opening_balance=D(300))

    def file(self, name="fintrack-backup-2026-12-30-100000.zip"):
        path = Path(bk.backup_dir()) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        bk.write_backup(path)
        return path


class RealTrialTests(Base):
    """In a process of its own, as on the server."""

    def test_a_good_one(self):
        ServerSettings.load()
        self.file()
        before = Creditor.objects.count()
        out = bt.run()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["records"], sum(bk.current_counts().values()))
        self.assertEqual(out["sums"][str(self.boss.pk)], ["1200.50", "0.00", "300.00"])
        self.assertEqual(out["sums"], out["sums_now"])
        self.assertEqual(ServerSettings.load().trial_result["ok"], True)
        self.assertEqual(Creditor.objects.count(), before)

    def test_a_damaged_one(self):
        path = self.file()
        with zipfile.ZipFile(path) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        parts["data.json"] = parts["data.json"].replace(b"1200.50", b"9200.50")
        with zipfile.ZipFile(path, "w") as z:
            for n, b in parts.items():
                z.writestr(n, b)
        out = bt.run()
        self.assertFalse(out["ok"])
        self.assertEqual(out["why"], "refused")
        self.assertTrue(bt.bell(ServerSettings.load()))


class AnswerTests(Base):
    def keep(self, **result):
        s = ServerSettings.load()
        ServerSettings.objects.filter(pk=s.pk).update(trial_result=result)
        return ServerSettings.load()

    def test_when_it_is_due(self):
        s = ServerSettings.load()
        self.assertEqual((s.trial_day, s.trial_hour), (4, 5))
        self.assertTrue(bt.due(s, FRIDAY))
        self.assertFalse(bt.due(s, FRIDAY - timedelta(hours=2)))                  # not yet five
        self.assertFalse(bt.due(s, FRIDAY + timedelta(days=1)))
        s = self.keep(at=FRIDAY.isoformat(), ok=True)
        self.assertFalse(bt.due(s, FRIDAY + timedelta(hours=3)))                  # done today
        self.assertTrue(bt.due(s, FRIDAY + timedelta(days=7)))
        s.trial_day = None
        self.assertFalse(bt.due(s, FRIDAY + timedelta(days=7)))

    def test_only_what_is_wrong_stays_in_the_bell(self):
        self.assertEqual(bt.bell(self.keep()), [])
        self.assertEqual(bt.bell(self.keep(at=FRIDAY.isoformat(), ok=True, records=5)), [])
        for why in ("refused", "differs", "slow", "memory", "broke"):
            rows = bt.bell(self.keep(at=FRIDAY.isoformat(), ok=False, why=why, name="x.zip"))
            self.assertEqual(len(rows), 1, why)
            self.assertTrue(rows[0][-1].startswith("trial:"))

    def test_a_different_record_is_found(self):
        self.file()
        self.assertEqual(bt._plain("2026-12-31T10:00:00.843Z"), bt._plain("2026-12-31T10:00:00.843000+00:00"))
        self.assertNotEqual(bt._plain("2026-12-31T10:00:00.843Z"), bt._plain("2026-12-31T10:00:01.843Z"))
        self.assertEqual(bt._plain([2, 1]), [1, 2])
        found = bk.read_backup(Path(bk.backup_dir()) / "fintrack-backup-2026-12-30-100000.zip")
        self.assertEqual(bt._differ(found), set())
        Creditor.objects.update(name="Rahim")
        Wallet.objects.all().delete()
        self.assertEqual(bt._differ(found), {"creditors.creditor", "wallets.wallet"})

    def test_it_never_runs_inside_the_real_place(self):
        with self.assertRaises(Exception):
            bt.inside(self.file())
        self.assertTrue(Creditor.objects.filter(name="Karim").exists())

    def test_two_at_once(self):
        cache.set(bt.BUSY, 1, 60)
        self.assertIsNone(bt.run())
        self.assertIsNone(bt.ask())


    def test_the_weekly_one_has_a_task_of_its_own(self):
        from .. import jobs, tasks

        self.assertGreater(tasks.try_backup.soft_time_limit, bt.MOST_SECONDS)      # the tick would be stopped before the trial is
        with patch.object(jobs, "background", return_value=True), patch.object(tasks.try_backup, "apply_async") as handed, patch.object(bt, "run") as here:
            self.assertEqual(bt.weekly(), 0)
        handed.assert_called_once()
        here.assert_not_called()
        self.assertTrue(bt.busy())


class PageTests(Base):
    def test_the_button_is_the_admins(self):
        url = reverse("backup_try")
        self.client.force_login(User.objects.create_user("rina", password="pw-12345!"))
        self.assertIn(self.client.post(url).status_code, (302, 403))
        self.client.force_login(self.boss)
        with patch.object(bt, "_process", return_value={"ok": True, "why": "", "records": 7, "photos": 0, "sums": {str(self.boss.pk): ["1.00", "2.00", "3.00"]}}):
            self.client.post(url, follow=True)
        page = self.client.get(reverse("backup_home"))
        self.assertContains(page, "Yes. It would bring everything back.")
        self.assertContains(page, "All 7 records")

    def test_not_tried_yet_and_wrong(self):
        self.client.force_login(self.boss)
        self.assertContains(self.client.get(reverse("backup_home")), "Not tried yet")
        ServerSettings.objects.filter(pk=ServerSettings.load().pk).update(trial_result={"at": FRIDAY.isoformat(), "ok": False, "why": "differs", "tables": ["creditors.creditor"], "name": "x.zip"})
        self.assertContains(self.client.get(reverse("backup_home")), "bring everything back")

    def test_the_settings_and_the_status(self):
        from ..server_status import _backups, _warnings

        self.client.force_login(self.boss)
        r = self.client.post(reverse("server_settings"), {"action": "trial", "trial-trial_day": "", "trial-trial_hour": "3"})
        self.assertEqual(r.status_code, 302)
        s = ServerSettings.load()
        self.assertEqual((s.trial_day, s.trial_hour, s.trial_tell), (None, 3, False))
        ServerSettings.objects.filter(pk=s.pk).update(trial_result={"at": FRIDAY.isoformat(), "ok": False, "why": "broke"})
        s = ServerSettings.load()
        said = _backups(s)
        self.assertEqual((said["trial"]["on"], said["trial"]["ok"]), (False, False))
        data = {"server": {"disk": {"used_pct": 1}}, "database": {"ok": True}, "cache": {"ok": True}, "redis": None, "jobs": {"switch": False, "worker_alive": False},
                "backups": said, "app": {"debug": False}}
        self.assertTrue(any("trial restore" in w for w in _warnings(data, s)))


class OldBackupTests(TestCase):
    """Three more updates that changed existing records: a backup from before them gets the same change."""

    def backup(self, *rows):
        return SimpleNamespace(rows=[{"model": m, "pk": pk, "fields": f} for m, pk, f in rows], manifest={"counts": {}, "total": len(rows)})

    def test_interest_counts_on_from_the_last_entry(self):
        b = self.backup(("creditors.creditor", 1, {"interest_type": "MONTHLY"}), ("creditors.creditor", 2, {"interest_type": ""}),
                        ("creditors.transaction", 1, {"creditor": 1, "date": "2026-01-05"}), ("creditors.transaction", 2, {"creditor": 1, "date": "2026-03-01"}))
        interest_from(b)
        self.assertEqual(b.rows[0]["fields"]["interest_from"], "2026-03-01")
        self.assertNotIn("interest_from", b.rows[1]["fields"])

    def test_each_member_gets_a_colour(self):
        b = self.backup(("household.householdmember", 1, {"user": 1, "created_at": "2026-01-02"}), ("household.householdmember", 2, {"user": 1, "created_at": "2026-01-01"}))
        member_colors(b)
        colors = [r["fields"]["color"] for r in b.rows]
        self.assertTrue(all(colors))
        self.assertNotEqual(*colors)

    def test_notes_get_categories_of_their_own(self):
        cat = "productivity.examcategory"
        b = self.backup((cat, 1, {"name": "Top", "parent": None, "owner": 1}), (cat, 2, {"name": "Notes", "parent": 1, "owner": 1}), (cat, 3, {"name": "Exam", "parent": 1, "owner": 1}),
                        ("productivity.note", 1, {"categories": [2]}), ("productivity.examnote", 1, {"categories": [3]}))
        b.manifest["counts"] = {cat: 3}
        note_categories_apart(b)
        kept = {r["fields"]["name"]: r["model"] for r in b.rows if "name" in r["fields"] and r["model"] == cat}
        mine = {r["pk"]: r["fields"] for r in b.rows if r["model"] == "productivity.notecategory"}
        self.assertEqual(set(kept), {"Top", "Exam"})                               # Top still holds Exam
        self.assertEqual(sorted(f["name"] for f in mine.values()), ["Notes", "Top"])
        note = next(r for r in b.rows if r["model"] == "productivity.note")["fields"]["categories"]
        self.assertEqual([mine[pk]["name"] for pk in note], ["Notes"])
        self.assertEqual(b.manifest["counts"], {cat: 2, "productivity.notecategory": 2})
