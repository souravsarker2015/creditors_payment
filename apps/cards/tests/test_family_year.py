"""Family paybacks as money in (Money report, Home), each family member's year on their add-on card (watch.family_year),
and "What for?" filled in from the note (watch.category_hints)."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from apps.expense.models import Expense, ExpenseCategory

from .. import watch as wt
from ..models import AddonCard, AddonSettle, CardEntry, EntryKind
from .test_family_statement import TODAY, Base


class PaidBackInTheReportTests(Base):
    """The report and Home use the real date, so these purchases are this month's."""

    def setUp(self):
        super().setUp()
        self.now = timezone.localdate()
        self.first = self.now.replace(day=1)
        self.buy("6000", self.first, holder=self.rina, category=self.food)
        self.buy("1500", self.first)                                    # mine
        AddonSettle.objects.create(addon=self.rina, month=self.first, amount=D("4000"), date=self.first)

    def test_money_in_and_out(self):
        r = self.client.get(reverse("money_report") + f"?month={self.first:%Y-%m}")
        self.assertEqual(r.context["in_total"], D("4000"))
        self.assertEqual(r.context["out_total"], D("7500"))
        ins = {label: amount for label, amount, _url in r.context["in_rows"]}
        outs = {label: amount for label, amount, _url in r.context["out_rows"]}
        self.assertEqual(ins["Rina paid back (add-on card)"], D("4000"))
        self.assertEqual((outs["Credit card spending, by you"], outs["Family add-on cards"]), (D("1500"), D("6000")))
        self.assertContains(r, "Income, contributions and family paybacks")
        self.assertContains(r, reverse("card_addon_statement", args=[self.rina.pk]) + f"?month={self.first:%Y-%m}")

    def test_a_year_counts_it_in_its_month(self):
        r = self.client.get(reverse("money_report") + f"?year={self.now.year}")
        self.assertEqual(r.context["months"][self.now.month - 1]["in"], D("4000"))

    def test_home(self):
        r = self.client.get(reverse("networth"))
        self.assertEqual(r.context["in_month"], D("4000"))
        self.assertEqual(r.context["family_back"], D("4000"))
        self.assertEqual(r.context["total_income"], D("4000"))
        self.assertContains(r, "Paid back by family (add-on cards)")

    def test_no_family_no_mention(self):
        AddonSettle.objects.all().delete()
        r = self.client.get(reverse("money_report"))
        self.assertContains(r, "Income + contributions")
        self.assertNotContains(r, "family paybacks")


class FamilyYearTests(Base):
    def setUp(self):
        super().setUp()
        self.abba = AddonCard.objects.create(card=self.c, name="Abba")
        self.buy("4000", date(2026, 3, 4), holder=self.rina, category=self.food)
        self.buy("2500", date(2026, 3, 20), holder=self.rina, category=self.med)
        self.buy("8000", date(2026, 11, 2), holder=self.rina, category=self.food)
        self.buy("500", date(2026, 11, 5), holder=self.rina, category=self.food, kind=EntryKind.REFUND)
        self.buy("3000", date(2026, 6, 1), holder=self.abba)
        self.buy("9999", date(2025, 6, 1), holder=self.abba)            # last year
        self.buy("7000", date(2026, 6, 1))                              # mine: not family
        AddonSettle.objects.create(addon=self.rina, month=date(2026, 3, 1), amount=D("6500"), date=date(2026, 4, 2))

    def test_the_year(self):
        fy = wt.family_year(self.me, 2026, TODAY)
        self.assertEqual([r.addon.name for r in fy.rows], ["Rina", "Abba"])
        rina = fy.rows[0]
        self.assertEqual((rina.net, rina.count, rina.paid, rina.left), (D("14000"), 3, D("6500"), D("7500")))
        self.assertEqual([(c.name, a, p) for c, a, p in rina.by_cat], [("Groceries", D("11500"), 100), ("Medicine", D("2500"), 21)])
        self.assertEqual((rina.months[2]["amount"], rina.months[10]["amount"], rina.months[10]["pct"]), (D("6500"), D("7500"), 100))
        self.assertEqual((rina.top_month["start"], rina.per_month), (date(2026, 11, 1), D("1167")))   # 14,000 over 12 months
        self.assertTrue(rina.months[11]["future"] is False)
        self.assertEqual((fy.net, fy.paid, fy.left, fy.years), (D("17000"), D("6500"), D("10500"), [2026, 2025]))
        text = rina.text()
        self.assertIn("Rina — EBL Visa add-on card, 2026", text)
        self.assertIn("Groceries · ৳11,500", text)
        self.assertIn("Total: ৳14,000 (3 purchases)", text)
        self.assertIn("Left to settle: ৳7,500", text)

    def test_the_page(self):
        r = self.client.get(reverse("card_family") + "?year=2026")
        self.assertContains(r, "Family cards, 2026")
        self.assertContains(r, "৳17,000")
        self.assertContains(r, "৳6,500 paid back · ৳10,500 to settle")
        self.assertContains(r, 'id="fy-share-%d"' % self.rina.pk)
        self.assertContains(r, reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2026-11")
        self.assertContains(r, "https://wa.me/?text=")
        last = self.client.get(reverse("card_family") + "?year=2025")
        self.assertEqual([x.addon.name for x in last.context["fy"].rows], ["Abba"])
        future = self.client.get(reverse("card_family") + "?year=2031")
        self.assertEqual(future.context["fy"].year, TODAY.year)

    def test_empty_and_others(self):
        from django.contrib.auth.models import User
        other = User.objects.create_user("other", "o@example.com", "Str0ng-pass-123")
        self.client.force_login(other)
        r = self.client.get(reverse("card_family"))
        self.assertEqual(r.context["fy"].rows, [])
        self.assertContains(r, "No family add-on cards yet")
        self.assertNotContains(r, "Rina")


class CategoryHintTests(Base):
    def test_hints_from_past_notes(self):
        self.buy("900", date(2026, 11, 1), category=self.food, note="Shwapno Gulshan")
        self.buy("700", date(2026, 11, 8), category=self.food, note="shwapno, banani")
        Expense.objects.create(user=self.me, category=self.med, amount=D("300"), date=date(2026, 10, 1), note="Lazz Pharma")
        self.buy("200", date(2026, 11, 9), category=self.food, note="Daraz")      # Daraz: one each — no hint
        self.buy("250", date(2026, 11, 10), category=self.med, note="Daraz")
        self.buy("100", date(2026, 11, 11), category=self.food, note="ok")         # too short a word alone
        h = wt.category_hints(self.me)
        self.assertEqual(h["shwapno"], self.food.pk)
        self.assertEqual(h["shwapno gulshan"], self.food.pk)
        self.assertEqual(h["lazz pharma"], self.med.pk)
        self.assertEqual(h["lazz"], self.med.pk)
        self.assertNotIn("daraz", h)
        self.assertIn("ok", h)                 # (the whole note is still a key)
        self.assertEqual(wt.norm_note("  Shwapno — Gulshan-2!! "), ["shwapno", "gulshan", "2"])
        self.assertEqual(wt.norm_note("মীনা বাজার, ধানমন্ডি"), ["মীনা", "বাজার", "ধানমন্ডি"])   # Bangla vowel signs stay in the word

    def test_hidden_or_others_categories_dont_count(self):
        self.food.is_active = False
        self.food.save()
        self.buy("900", date(2026, 11, 1), category=self.food, note="Shwapno")
        self.assertEqual(wt.category_hints(self.me), {})

    def test_on_the_new_purchase_form_only(self):
        self.buy("900", date(2026, 11, 1), category=self.food, note="Shwapno")
        r = self.client.get(reverse("card_entry_add", args=[self.c.pk, "spend"]))
        self.assertEqual(r.context["guide"]["catHints"], {"shwapno": self.food.pk})
        self.assertContains(r, "is filled in under “What for?”")
        e = CardEntry.objects.get(note="Shwapno")
        r = self.client.get(reverse("card_entry_edit", args=[e.pk]))
        self.assertNotIn("catHints", r.context["guide"])
