"""Contributors from an Excel sheet: amounts written the usual ways are read, and nothing turns into 0 quietly."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from ..models import Contributor


class ImportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.user)

    def _send(self, text):
        f = SimpleUploadedFile("c.csv", text.encode(), content_type="text/csv")
        r = self.client.post(reverse("contributor_import"), {"csv_file": f}, follow=True)
        return [str(m) for m in r.context["messages"]]

    def test_commas_taka_sign_and_date(self):
        self._send('Name,Opening Contribution,Date\nUncle,"5,000",31/01/2025\nAunt,৳2500,\nBoss,750.50,2024-12-01\n')
        got = {c.name: c.contributions.values_list("amount", "date").get() for c in Contributor.objects.filter(user=self.user)}
        self.assertEqual(got, {"Uncle": (Decimal("5000"), date(2025, 1, 31)), "Aunt": (Decimal("2500"), timezone.localdate()),
                               "Boss": (Decimal("750.50"), date(2024, 12, 1))})

    def test_an_amount_that_cant_be_read_is_told(self):
        said = " ".join(self._send("Name,Opening Contribution\nUncle,five thousand\nUNCLE,5\n,7\n"))
        self.assertIn("Row 2", said)
        self.assertIn("five thousand", said)
        self.assertIn("Skipped 2", said)
        self.assertFalse(Contributor.objects.get(user=self.user).contributions.exists())
