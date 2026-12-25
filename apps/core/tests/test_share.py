"""What another app shares with the installed one (core/share.py): by POST, nothing saved by itself, each kind to its own reader."""
import base64
import re

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.cards.models import Card, CardEntry

SMS = "BDT 2,500.00 spent on your card ****1234 at SHWAPNO DHANMONDI on 24-DEC-26. Avail limit BDT 85,000."


class ShareTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rahim", password="pw-12345-x")
        self.client = Client(enforce_csrf_checks=True)              # Android sends no token
        self.client.force_login(self.user)
        self.card = Card.objects.create(user=self.user, name="EBL Visa", last4="1234", limit=100000, statement_day=5, due_day=25)
        self.url = reverse("share_in")

    def test_the_manifest_sends_it_as_a_post(self):
        target = self.client.get(reverse("manifest")).json()["share_target"]
        self.assertEqual((target["action"], target["method"], target["enctype"]), (self.url, "POST", "multipart/form-data"))
        self.assertEqual(target["params"]["files"][0]["name"], "file")

    def test_a_card_sms_goes_on_to_the_sms_page(self):
        r = self.client.post(self.url, {"text": SMS})
        self.assertContains(r, 'action="%s"' % reverse("card_sms"))
        self.assertContains(r, "SHWAPNO")
        self.assertIn("no-store", r["Cache-Control"])
        self.assertFalse(CardEntry.objects.exists())

    def test_a_pdf_comes_back_inside_the_page(self):
        data = b"%PDF-1.4 pretend"
        r = self.client.post(self.url, {"file": SimpleUploadedFile("Dec </script>.pdf", data, "application/pdf")})
        self.assertContains(r, reverse("card_bill_pdf", args=[self.card.pk]))
        held = re.search(r'id="shr-data" type="application/json">"([^"]+)"', r.content.decode()).group(1)
        self.assertEqual(base64.b64decode(held), data)

    def test_a_file_that_is_no_pdf_and_no_card(self):
        r = self.client.post(self.url, {"file": SimpleUploadedFile("a.pdf", b"hello", "application/pdf")})
        self.assertRedirects(r, reverse("card_dashboard"), fetch_redirect_response=False)
        Card.objects.all().delete()
        r = self.client.post(self.url, {"file": SimpleUploadedFile("a.pdf", b"%PDF-1.4", "application/pdf")})
        self.assertRedirects(r, reverse("card_create"), fetch_redirect_response=False)

    def test_anything_else(self):
        r = self.client.post(self.url, {"title": "Bug", "text": "See https://github.com/a/b/issues/3 please"})
        self.assertRedirects(r, reverse("home"), fetch_redirect_response=False)            # no Productivity
        self.user.is_superuser = True
        self.user.save()
        r = self.client.post(self.url, {"title": "Bug", "text": "See https://github.com/a/b/issues/3 please"})
        self.assertContains(r, "https://github.com/a/b/issues/3")

    def test_signed_out_or_opened_by_hand(self):
        self.assertRedirects(self.client.get(self.url), reverse("home"), fetch_redirect_response=False)
        self.client.logout()
        self.assertRedirects(self.client.post(self.url, {"text": SMS}), reverse("login"), fetch_redirect_response=False)
