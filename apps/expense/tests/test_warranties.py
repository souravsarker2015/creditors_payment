"""Receipts and warranties (expense/warranties.py)."""
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.cards.models import Card, CardEntry, EntryKind
from apps.core.tests.test_receipts import PNG
from apps.notifications.models import Notification
from apps.notifications.services import scan

from ..models import Expense, ExpenseCategory, Warranty
from ..warranties import Row, bell

MEDIA = tempfile.mkdtemp()
TODAY = date(2026, 12, 31)


@override_settings(MEDIA_ROOT=MEDIA)
class WarrantyTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        p = patch("django.utils.timezone.localdate", side_effect=lambda value=None, timezone=None: value.date() if value is not None else TODAY)
        p.start()
        self.addCleanup(p.stop)
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)

    def photo(self):
        return SimpleUploadedFile("memo.png", PNG, content_type="image/png")

    def keep(self, name="Fridge", until=TODAY + timedelta(days=200), **more):
        return Warranty.objects.create(user=self.me, name=name, bought_on=TODAY - timedelta(days=100), until=until, **more)

    def add(self, query="", **data):
        return self.client.post(reverse("warranty_create") + query, {"name": "Fan", "bought_on": "2026-12-31", "length": "12", **data})

    def test_the_length_says_the_last_day(self):
        self.assertEqual(self.add(receipt=self.photo()).status_code, 302)
        w = Warranty.objects.get()
        self.assertEqual((w.until, w.user), (date(2027, 12, 30), self.me))
        self.assertEqual(self.client.get(reverse("receipt_view", args=["warranty", w.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse("warranty_list")), "1 year left")

    def test_a_day_of_your_own(self):
        self.assertContains(self.add(length=""), "Pick the last day")
        self.assertContains(self.add(length="", until="2026-01-01"), "before you bought it")
        self.add(length="", until="2027-02-03")
        self.assertEqual(Warranty.objects.get().until, date(2027, 2, 3))

    def test_from_a_spend_with_its_photo(self):
        x = Expense.objects.create(user=self.me, category=ExpenseCategory.objects.create(user=self.me, name="Home"), amount=D(25000), date=date(2026, 12, 1), note="Walton fridge\nsecond line", receipt=self.photo())
        page = self.client.get(reverse("warranty_create") + f"?expense={x.pk}")
        self.assertEqual(page.context["form"]["name"].value(), "Walton fridge")
        self.add(f"?expense={x.pk}", name="Walton fridge", bought_on="2026-12-01")
        w = Warranty.objects.get()
        self.assertEqual(w.expense, x)
        self.assertTrue(w.receipt)
        self.assertNotEqual(w.receipt.name, x.receipt.name)
        x.delete()
        w.refresh_from_db()
        self.assertIsNone(w.expense)
        self.assertTrue(w.receipt.storage.exists(w.receipt.name))

    def test_from_a_card_purchase(self):
        c = Card.objects.create(user=self.me, name="Visa", limit=100000, statement_day=20, due_day=5)
        e = CardEntry.objects.create(card=c, kind=EntryKind.SPEND, amount=D(9000), date=date(2026, 12, 20), note="Phone")
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), reverse("warranty_create") + f"?entry={e.pk}")
        self.add(f"?entry={e.pk}")
        self.assertEqual(Warranty.objects.get().entry, e)

    def test_only_yours(self):
        w = self.keep(receipt=self.photo())
        x = Expense.objects.create(user=self.me, amount=D(5), date=TODAY)
        self.client.force_login(User.objects.create_user("other", password="pw-12345!"))
        for url in (reverse("warranty_edit", args=[w.pk]), reverse("receipt_view", args=["warranty", w.pk])):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(reverse("warranty_delete", args=[w.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("warranty_list")), "Fridge")
        self.add(f"?expense={x.pk}")
        self.assertIsNone(Warranty.objects.get(name="Fan").expense)

    def test_edit_keeps_its_day(self):
        w = self.keep()
        self.client.post(reverse("warranty_edit", args=[w.pk]), {"name": "Fridge 2", "bought_on": w.bought_on.isoformat(), "length": "", "until": w.until.isoformat(), "phone": "01711111111"})
        w.refresh_from_db()
        self.assertEqual((w.name, w.until, w.phone), ("Fridge 2", TODAY + timedelta(days=200), "01711111111"))

    def test_deleted_and_back_with_its_photo(self):
        from apps.trash.models import DeletedItem

        w = self.keep(receipt=self.photo())
        name = w.receipt.name
        self.client.post(reverse("warranty_delete", args=[w.pk]))
        self.assertFalse(Warranty.objects.exists())
        item = DeletedItem.objects.get()
        self.client.post(reverse("trash_restore", args=[item.pk]))
        back = Warranty.objects.get()
        self.assertEqual(back.receipt.name, name)
        self.assertTrue(back.receipt.storage.exists(name))

    def test_the_bell_before_it_ends(self):
        s = ServerSettings.load()
        self.keep("Far", TODAY + timedelta(days=31))
        self.keep("Soon", TODAY + timedelta(days=30))
        self.keep("Last", TODAY + timedelta(days=3))
        self.keep("Over", TODAY - timedelta(days=1))
        rows = {r[2].split(":")[0]: r[-1] for r in bell(self.me, TODAY, s)}
        self.assertEqual(set(rows), {"Soon", "Last"})
        self.assertTrue(rows["Soon"].endswith(":soon") and rows["Last"].endswith(":last"))
        scan(self.me, TODAY)
        self.assertEqual(Notification.objects.filter(user=self.me, key__startswith="warranty:").count(), 2)
        s.warranty_days = 0
        self.assertEqual(bell(self.me, TODAY, s), [])

    def test_how_long_is_said(self):
        w = Warranty(name="x", bought_on=TODAY, until=TODAY)
        for days, words in ((-1, "ended"), (0, "today is the last day"), (1, "1 day left"), (59, "59 days left"), (364, "1 year left"), (425, "1 year 2 months left")):
            self.assertEqual(Row(w, days, False, 0).left, words)

    def test_found_by_search(self):
        self.keep("Walton fridge", shop_name="Plaza")
        self.assertContains(self.client.get(reverse("search") + "?q=walton"), "Walton fridge")
