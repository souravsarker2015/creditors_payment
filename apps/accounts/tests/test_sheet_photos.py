"""The yearly look at the "If something happens" sheet, and photos of the papers on it."""
import io
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts import sheet, trusted
from apps.accounts.models import SafetySheet, ServerSettings, SheetLine, SheetPhoto, TrustedPerson, UserProfile
from apps.notifications.models import Notification
from apps.notifications.services import scan
from apps.trash.models import DeletedItem
from apps.trash.services import purge_old

TMP = Path(tempfile.mkdtemp())


def photo(name="deed.jpg", size=(900, 600), fmt="JPEG", mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, "green").save(out, fmt)
    return SimpleUploadedFile(name, out.getvalue(), content_type="image/jpeg")


@override_settings(MEDIA_ROOT=TMP / "media", BACKUP_DIR=TMP / "backups")
class Base(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.user = User.objects.create_user("rina", "rina@example.com", "pass-12345-word", first_name="Rina")
        UserProfile.objects.filter(user=self.user).update(language="en")
        self.client.force_login(self.user)
        self.url = reverse("safety_sheet")
        self.line = SheetLine.objects.create(user=self.user, kind="paper", name="Land deed", detail="Blue file")

    def long_ago(self, days=400):
        when = timezone.now() - timedelta(days=days)
        SheetLine.objects.update(created_at=when)
        SafetySheet.objects.update(updated_at=when, printed_at=when, checked_at=None)

    def scan(self):
        scan(self.user)
        return list(Notification.objects.filter(user=self.user, read_at=None).values_list("key", flat=True))


class YearlyTests(Base):
    def test_asked_once_a_year_and_not_again_after_yes(self):
        self.assertNotContains(self.client.get(self.url), "Is all of this still right?")
        self.assertFalse([k for k in self.scan() if k.startswith("sheet-check:")])
        self.long_ago()
        self.assertContains(self.client.get(self.url), "Is all of this still right?")
        self.assertContains(self.client.get(reverse("account_settings")), "Still right?")
        self.assertEqual(len([k for k in self.scan() if k.startswith("sheet-check:")]), 1)
        self.scan()
        self.assertEqual(Notification.objects.filter(key__startswith="sheet-check:").count(), 1)       # said once
        r = self.client.post(self.url, {"action": "right"}, follow=True)
        self.assertContains(r, "We&#x27;ll ask you again in")
        self.assertNotContains(r, "Is all of this still right?")
        self.assertFalse([k for k in self.scan() if k.startswith("sheet-check:")])                     # and put right by itself

    def test_a_sheet_nobody_wrote_on_or_printed_is_left_alone(self):
        SheetLine.objects.all().delete()
        self.assertIsNone(sheet.check_due(self.user, sheet.of(self.user), now=timezone.now() + timedelta(days=4000)))

    def test_printing_counts_as_looking_and_the_admin_can_turn_it_off(self):
        self.long_ago()
        ServerSettings.load()
        ServerSettings.objects.update(sheet_check_months=0)
        self.assertIsNone(sheet.check_due(self.user, sheet.of(self.user), months=0))
        self.assertIsNotNone(sheet.check_due(self.user, sheet.of(self.user), months=12))
        self.assertIsNone(sheet.check_due(self.user, sheet.of(self.user), months=24))
        self.client.get(reverse("safety_sheet_pdf"))
        self.assertIsNone(sheet.check_due(self.user, sheet.of(self.user), months=6))

    def test_yes_keeps_what_was_ticked(self):
        SafetySheet.objects.create(user=self.user, note="Be calm.", shows=["owed"], language="bn")
        sheet.still_right(self.user)
        s = SafetySheet.objects.get()
        self.assertEqual((s.note, s.shows, s.language), ("Be calm.", ["owed"], "bn"))
        self.assertIsNotNone(s.checked_at)


class PhotoTests(Base):
    def send(self, *files, line=None):
        return self.client.post(reverse("safety_photo_add", args=[(line or self.line).pk]), {"photos": list(files)}, follow=True)

    def test_added_seen_small_and_whole(self):
        r = self.send(photo(), photo("back.png", fmt="PNG", mode="RGBA"))
        self.assertContains(r, "2 photos added")
        self.assertRedirects(self.client.post(reverse("safety_photo_add", args=[self.line.pk]), {}), self.url + f"#line-{self.line.pk}")
        one = SheetPhoto.objects.first()
        url = reverse("receipt_view", args=["sheet", one.pk])
        self.assertContains(r, url + "?small=1")
        whole, small = self.client.get(url), self.client.get(url + "?small=1")
        self.assertEqual(Image.open(io.BytesIO(b"".join(whole.streaming_content))).size, (900, 600))
        self.assertEqual(max(Image.open(io.BytesIO(small.content)).size), 320)
        self.assertIn("private", small["Cache-Control"])
        self.assertNotIn("X-FT-Offline", small)                                    # never kept on the device by the app

    def test_a_pdf_has_no_little_picture(self):
        self.send(SimpleUploadedFile("fdr.pdf", b"%PDF-1.4 x", content_type="application/pdf"))
        p = SheetPhoto.objects.get()
        self.assertTrue(p.is_pdf)
        self.assertContains(self.client.get(self.url), "data-pdf")
        r = self.client.get(reverse("receipt_view", args=["sheet", p.pk]) + "?small=1")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(r.streaming_content).startswith(b"%PDF"))

    def test_a_huge_picture_doesnt_fill_the_servers_memory(self):
        with mock.patch("apps.core.receipts.MOST_PIXELS", 1_000_000):
            self.send(photo("big.png", (1200, 900), "PNG"), photo("big.jpg", (4000, 3000)))
            png, jpg = [self.client.get(reverse("receipt_view", args=["sheet", p.pk]) + "?small=1") for p in SheetPhoto.objects.all()]
        self.assertEqual(png["Content-Type"], "image/png")                         # too big to shrink: the file itself
        self.assertFalse(jpg.streaming)                                            # read at a fraction of its size
        list(png.streaming_content)

    def test_only_photos_and_pdfs_and_six_of_them(self):
        self.assertContains(self.send(SimpleUploadedFile("run.exe", b"MZ")), "run.exe:")
        self.assertFalse(SheetPhoto.objects.exists())
        self.assertContains(self.send(*[photo(f"{i}.jpg", (20, 20)) for i in range(8)]), "6 photos at most")
        self.assertEqual(self.line.photos.count(), 6)
        self.assertNotContains(self.client.get(self.url), reverse("safety_photo_add", args=[self.line.pk]))

    def test_with_a_new_line_and_not_on_a_person(self):
        self.client.post(self.url, {"action": "line", "kind": "bank", "name": "FDR", "detail": "Sonali", "photos": [photo()]})
        self.assertEqual(SheetLine.objects.get(name="FDR").photos.count(), 1)
        self.client.post(self.url, {"action": "line", "kind": "call", "name": "Karim", "photos": [photo()]})
        call = SheetLine.objects.get(name="Karim")
        self.assertEqual(call.photos.count(), 0)
        self.assertEqual(self.send(photo(), line=call).status_code, 404)
        r = self.client.post(self.url, {"action": "line", "kind": "paper", "name": "Cheques", "detail": "PIN 1234", "photos": [photo()]})
        self.assertContains(r, "Choose the photo again")

    def test_only_the_owner(self):
        self.send(photo())
        p = SheetPhoto.objects.get()
        self.client.force_login(User.objects.create_user("other", password="x", is_superuser=True))
        self.assertEqual(self.client.get(reverse("receipt_view", args=["sheet", p.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("safety_photo_remove", args=[p.pk])).status_code, 404)
        self.assertEqual(self.send(photo()).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("receipt_view", args=["sheet", p.pk]) + "?small=1").status_code, 302)

    def test_never_on_the_paper_or_the_trusted_persons_page(self):
        t = TrustedPerson.objects.create(user=self.user, name="Karim", email="karim@example.com", language="en", shows=["sheet"], key="k", stop_key="s")
        before = sheet.changed(self.user, sheet.of(self.user))
        size = len(self.client.get(reverse("safety_sheet_pdf")).content)
        self.send(photo(size=(2000, 2000)))
        self.assertLess(abs(len(self.client.get(reverse("safety_sheet_pdf")).content) - size), 500)
        self.assertEqual(sheet.changed(self.user, sheet.of(self.user)), before)         # a photo is no reason to print again
        r = self.client.get(reverse("trusted_preview", args=[t.pk]))
        self.assertContains(r, "Land deed")
        self.assertNotContains(r, "/receipts/")
        self.assertTrue(trusted.page(t))

    def test_removed_with_undo_and_gone_for_good_after_the_trash(self):
        self.send(photo())
        p = SheetPhoto.objects.get()
        store, name = p.file.storage, p.file.name
        self.client.post(reverse("safety_photo_remove", args=[p.pk]))
        self.assertFalse(SheetPhoto.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(SheetPhoto.objects.get().file.name, name)
        self.client.post(reverse("safety_sheet_remove", args=[self.line.pk]))           # the line takes its photos along
        self.assertFalse(SheetPhoto.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(self.client.get(reverse("receipt_view", args=["sheet", SheetPhoto.objects.get().pk])).status_code, 200)
        self.client.post(reverse("safety_sheet_remove", args=[self.line.pk]))
        self.assertTrue(store.exists(name))
        DeletedItem.objects.update(deleted_at=timezone.now() - timedelta(days=60))
        purge_old(self.user)
        self.assertFalse(store.exists(name))

    def test_photos_come_back_with_my_data(self):
        from apps.core import personal_backup as pb

        self.send(photo())
        SafetySheet.objects.create(user=self.user, note="Be calm.", checked_at=timezone.now())
        path = pb.save_copy(self.user)
        SheetPhoto.objects.get().file.delete(save=False)
        SheetLine.objects.all().delete()
        pb.restore(self.user, pb.read(path), keep_copy=False)
        p = SheetPhoto.objects.get()
        self.assertEqual((p.line.name, p.line.user), ("Land deed", self.user))
        self.assertGreater(p.file.size, 100)
        self.assertIsNotNone(SafetySheet.objects.get().checked_at)


@override_settings(SITE_URL="https://fin.example")
class PracticeReminderTests(Base):
    def setUp(self):
        super().setUp()
        self.t = TrustedPerson.objects.create(user=self.user, name="Karim", email="karim@example.com", language="en", shows=["sheet"], key="k", stop_key="s",
                                              practice_sent_at=timezone.now() - timedelta(days=8))

    def late(self):
        return [k for k in self.scan() if k.startswith("practice-late:")]

    def test_said_after_a_week_with_one_tap_to_send_it_again(self):
        page = reverse("trusted_people")
        self.assertEqual(len(self.late()), 1)
        self.assertContains(self.client.get(page), "Karim hasn't finished the practice yet")
        self.assertContains(self.client.get(reverse("account_settings")), "Practice not finished")
        self.client.post(reverse("trusted_practice_send", args=[self.t.pk]))
        self.assertNotContains(self.client.get(page), "Send it again")
        self.assertEqual(self.late(), [])                                              # put right by itself

    def test_not_too_soon_not_when_finished_and_not_when_off(self):
        T = TrustedPerson.objects
        T.update(practice_sent_at=timezone.now() - timedelta(days=6))
        self.assertEqual(self.late(), [])
        T.update(practice_sent_at=timezone.now() - timedelta(days=60), practiced_at=timezone.now() - timedelta(days=90))
        self.assertEqual(self.late(), [])
        T.update(practiced_at=None)
        ServerSettings.load()
        with mock.patch.object(ServerSettings, "current", return_value=ServerSettings(practice_remind_days=0)):
            self.assertFalse(trusted.of(self.user)[0].unfinished)
        T.update(answer="no", asked_at=timezone.now(), answered_at=timezone.now())     # something real is going on
        self.assertEqual(self.late(), [])
