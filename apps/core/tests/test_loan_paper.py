"""A loan paper to sign (core/loan_paper.py): what it says in each language, the one-page PDF, the signed photo."""
import io
import tempfile
from datetime import date

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core import loan_paper as lp
from apps.creditors.models import Creditor
from apps.debtors.models import Debtor, DebtorPaper
from apps.trash.models import DeletedItem


def picture():
    from PIL import Image

    f = io.BytesIO()
    Image.new("RGB", (40, 60), "white").save(f, "PNG")
    return SimpleUploadedFile("signed.png", f.getvalue(), "image/png")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class LoanPaperTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("lp", password="x", first_name="Nirmol", last_name="Das")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.karim = Debtor.objects.create(user=self.user, name="Karim", name_bn="করিম", phone="01711000000")
        self.karim.transactions.create(transaction_type="LEND", amount=20000, date=date(2026, 12, 1))

    def fields(self, **kw):
        return {"lang": "en", "amount": "20000", "date": "2026-12-01", "purpose": "the shop", "back": "day", "due": "2027-06-30", "often": "month", "my_name": "Nirmol Das",
                "their_name": "Karim 2", "terms": "He can pay earlier.\n\n  Nothing else. ", **kw}

    def make(self, kind="debtor", person=None, **kw):
        person = person or self.karim
        r = self.client.post(reverse("loan_paper_new", args=[kind, person.pk]), self.fields(**kw))
        paper = lp.model_of(kind).objects.order_by("-pk").first()
        self.assertRedirects(r, reverse("loan_paper", args=[kind, paper.pk]))
        return paper

    def test_it_starts_filled_in(self):
        self.karim.due_date = date(2027, 5, 1)
        self.karim.save()
        f = self.client.get(reverse("loan_paper_new", args=["debtor", self.karim.pk])).context["form"]
        self.assertEqual((f["amount"].value(), f["date"].value(), f["due"].value(), f["their_name"].value(), f["their_phone"].value(), f["my_name"].value(), f["back"].value()),
                         (20000, date(2026, 12, 1), date(2027, 5, 1), "Karim", "01711000000", "Nirmol Das", "day"))
        # what you wrote about yourself is there the next time, whoever it's with
        self.make(my_father="Hari Das", my_nid="123 456")
        c = Creditor.objects.create(user=self.user, name="Rahim")
        f = self.client.get(reverse("loan_paper_new", args=["creditor", c.pk])).context["form"]
        self.assertEqual((f["my_father"].value(), f["my_nid"].value(), f["their_name"].value()), ("Hari Das", "123 456", "Rahim"))

    def test_an_installment_plan_is_known(self):
        from apps.plans.models import InstallmentPlan

        InstallmentPlan.objects.create(user=self.user, debtor=self.karim, amount=2000, start_date=date(2027, 1, 5))
        f = self.client.get(reverse("loan_paper_new", args=["debtor", self.karim.pk])).context["form"]
        self.assertEqual((f["back"].value(), f["part"].value(), f["often"].value(), f["first"].value()), ("parts", 2000, "month", date(2027, 1, 5)))

    def test_who_lends(self):
        c = lp.content(self.make(), "debtor")
        self.assertEqual((c.lender.name, c.borrower.name), ("Nirmol Das", "Karim 2"))
        self.assertIn("I, Karim 2, took a loan of ৳20,000 (Twenty thousand taka only) from Nirmol Das on 1 December 2026, for the shop.", c.says)
        self.assertEqual([t for _n, t in c.terms][:2], ["I will pay back all of it by 30 June 2027.", "No interest or profit is taken on this money."])
        self.assertEqual([t for _n, t in c.terms][3:5], ["He can pay earlier.", "Nothing else."])
        rahim = Creditor.objects.create(user=self.user, name="Rahim")
        c = lp.content(self.make("creditor", rahim, their_name="Rahim", interest="2% a month."), "creditor")
        self.assertEqual((c.lender.name, c.borrower.name), ("Rahim", "Nirmol Das"))
        self.assertIn("Interest or profit: 2% a month.", [t for _n, t in c.terms])

    def test_in_bangla_the_figures_are_too_but_not_what_was_typed(self):
        c = lp.content(self.make(lang="bn", back="parts", part="2000", first="2027-01-05", their_phone="01711"), "debtor")
        self.assertEqual(c.amount, "৳২০,০০০")
        self.assertIn("Karim 2", c.says)
        self.assertIn("২০২৬", c.date)
        self.assertIn("৳২,০০০", c.terms[0][1])
        self.assertEqual(c.terms[0][0], "১.")
        self.assertIn("01711", [v for _k, v in c.borrower.lines])

    def test_what_the_form_refuses(self):
        url = reverse("loan_paper_new", args=["debtor", self.karim.pk])
        for change, field in (({"due": ""}, "due"), ({"due": "2026-11-01"}, "due"), ({"back": "parts"}, "part"), ({"back": "parts", "part": "30000", "first": "2027-01-01"}, "part"),
                              ({"back": "parts", "part": "300"}, "first"), ({"their_name": ""}, "their_name"), ({"amount": "0"}, "amount")):
            r = self.client.post(url, self.fields(**change))
            self.assertIn(field, r.context["form"].errors, change)
        self.make(back="asked", due="")

    def test_the_pdf_is_one_page_even_with_a_lot_to_say(self):
        from pypdf import PdfReader

        long = "\n".join(f"{n}. This is a longer line about what we two agreed on, so the paper gets full." for n in range(14))
        for kw in ({}, {"lang": "bn"}, {"stamp": "on"}, {"terms": long[:1190]}, {"terms": long.replace("\n", " ")[:1190], "stamp": "on", "their_address": "House 12, Road 5, a long address in a village " * 4}):
            paper = self.make(**kw)
            r = self.client.get(reverse("loan_paper_pdf", args=["debtor", paper.pk]))
            self.assertEqual((r["Content-Type"], r["Cache-Control"]), ("application/pdf", "private, no-store"))
            self.assertEqual(len(PdfReader(io.BytesIO(r.content)).pages), 1, kw)

    def test_more_than_a_page_is_refused(self):
        r = self.client.post(reverse("loan_paper_new", args=["debtor", self.karim.pk]), self.fields(terms="\n".join("One more line" for _n in range(60)), stamp="on"))
        self.assertIn("terms", r.context["form"].errors)
        self.assertFalse(DebtorPaper.objects.exists())

    def test_the_signed_photo(self):
        paper = self.make()
        page, photo = reverse("loan_paper", args=["debtor", paper.pk]), reverse("loan_paper_photo", args=["debtor", paper.pk])
        self.assertContains(self.client.get(page), "Signed it?")
        self.client.post(photo, {})
        self.client.post(photo, {"file": SimpleUploadedFile("x.exe", b"MZ")})
        self.assertFalse(DebtorPaper.objects.get().file)
        self.client.post(photo, {"file": picture()})
        self.assertTrue(DebtorPaper.objects.get().file.name.startswith(f"receipts/{self.user.pk}/"))
        self.assertContains(self.client.get(page), "See the photo")
        view = reverse("receipt_view", args=["debtor-paper", paper.pk])
        self.assertEqual(self.client.get(view).status_code, 200)
        self.client.force_login(User.objects.create_user("else"))
        for url in (view, page, reverse("loan_paper_pdf", args=["debtor", paper.pk]), reverse("loan_paper_edit", args=["debtor", paper.pk]), reverse("loan_paper_new", args=["debtor", self.karim.pk])):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.client.force_login(self.user)
        self.client.post(photo, {"clear": "1"})
        self.assertFalse(DebtorPaper.objects.get().file)

    def test_on_their_page_changed_and_deleted(self):
        detail = reverse("debtor_detail", args=[self.karim.pk])
        self.assertContains(self.client.get(detail), "Make a loan paper to sign")
        paper = self.make()
        self.assertContains(self.client.get(detail), "not signed yet")
        self.client.post(reverse("loan_paper_edit", args=["debtor", paper.pk]), self.fields(amount="15000"))
        paper.refresh_from_db()
        self.assertEqual(paper.amount, 15000)
        self.assertEqual(self.karim.remaining, 20000)                    # a paper isn't money
        self.client.post(reverse("loan_paper_delete", args=["debtor", paper.pk]))
        self.assertFalse(DebtorPaper.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertTrue(DebtorPaper.objects.exists())

    def test_no_such_kind(self):
        self.assertEqual(self.client.get(reverse("loan_paper_new", args=["shop", 1])).status_code, 404)
