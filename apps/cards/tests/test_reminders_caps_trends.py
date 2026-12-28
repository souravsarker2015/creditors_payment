"""Reminding a family member who still owes (watch.unsettled, Owing, WhatsApp links, AddonCard.phone / pays_back),
your own monthly caps by category over all your cards (CardCap), and card spending by category against last month
(watch.cat_trends)."""
from datetime import date
from decimal import Decimal as D
from urllib.parse import unquote

from django.urls import reverse

from .. import alerts
from .. import watch as wt
from ..models import AddonCard, AddonSettle, CardCap, EntryKind
from .test_family_statement import TODAY, Base


class ReminderTests(Base):
    def setUp(self):
        super().setUp()
        self.buy("3000", date(2026, 10, 5), self.rina, self.food)
        self.buy("6000", date(2026, 11, 5), self.rina, self.food)
        AddonSettle.objects.create(addon=self.rina, month=date(2026, 11, 1), amount=D("2000"), date=date(2026, 12, 2))
        self.buy("1000", date(2026, 12, 5), self.rina, self.food)              # this month: not owed yet

    def test_what_is_owed_and_the_message(self):
        rows = wt.unsettled(self.rina, TODAY)
        self.assertEqual(rows, [(date(2026, 11, 1), D("4000")), (date(2026, 10, 1), D("3000"))])
        text = wt.reminder_text(self.rina, rows)
        self.assertIn("Hi Rina! A gentle reminder about the EBL Visa add-on card: ৳7,000 is left to settle —", text)
        self.assertIn("• November 2026: ৳4,000", text)
        self.assertIn("Thank you!", text)
        one = wt.reminder_text(self.rina, rows[:1])
        self.assertIn("৳4,000 is left to settle for November 2026.", one)

    def test_whatsapp_numbers(self):
        self.assertEqual(wt.wa_number("01712-345678"), "8801712345678")
        self.assertEqual(wt.wa_number("+880 1712 345678"), "8801712345678")
        self.assertEqual(wt.wa_number("1712345678"), "8801712345678")
        self.assertEqual(wt.wa_number(""), "")
        self.assertTrue(wt.wa_link("Hi there", "01712345678").startswith("https://wa.me/8801712345678?text=Hi%20there"))

    def test_shown_with_a_reminder_ready(self):
        self.rina.phone = "01712345678"
        self.rina.save()
        page = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(page, "Owes ৳7,000 for 2 months")
        self.assertContains(page, "https://wa.me/8801712345678?text=")
        self.assertContains(page, reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2026-10#settle")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.c.pk])), "Remind on WhatsApp")
        nov = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2026-11")
        self.assertContains(nov, "Send a reminder")
        self.assertContains(nov, "Send to Rina")
        self.assertNotContains(self.client.get(reverse("card_addon_statement", args=[self.rina.pk])), "Send a reminder")   # this month

    def test_alert_at_the_start_of_a_month(self):
        a = next(x for x in alerts.build(self.me, date(2026, 12, 3)) if x.key.startswith("famstmt:"))
        self.assertTrue(a.external)
        self.assertIn("৳4,000 is left to settle", a.text)
        self.assertIn("With earlier months, ৳7,000 in all.", a.text)
        self.assertIn("A gentle reminder", unquote(a.action_url))

    def test_family_who_dont_pay_back(self):
        self.rina.pays_back = False
        self.rina.save()
        self.assertEqual(wt.unsettled(self.rina, TODAY), [])
        self.assertFalse(any(x.key.startswith("famstmt:") for x in alerts.build(self.me, date(2026, 12, 3))))
        nov = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2026-11")
        self.assertContains(nov, "Yours to pay — nothing to settle")
        self.assertNotContains(nov, "Left to settle")
        self.assertNotContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Remind on WhatsApp")
        fy = wt.family_year(self.me, 2026, TODAY)
        self.assertEqual(fy.left, D("0"))

    def test_phone_on_the_form(self):
        url = reverse("card_addon_edit", args=[self.rina.pk])
        data = {"name": "Rina", "last4": "4321", "month_cap": "", "note": "", "is_active": "on", "pays_back": "on"}
        bad = self.client.post(url, {**data, "phone": "call me"})
        self.assertContains(bad, "A phone number, like 01712345678")
        self.client.post(url, {**data, "phone": "+880 1712-345678"})
        self.rina.refresh_from_db()
        self.assertEqual(self.rina.phone, "+880 1712-345678")


class CardCapTests(Base):
    def test_set_change_count_warn_remove(self):
        url = reverse("card_cap_save")
        r = self.client.post(url, {"category": self.food.pk, "month_cap": "5000"}, follow=True)
        self.assertContains(r, "Groceries: up to ৳5,000 a month on your cards.")
        r = self.client.post(url, {"category": self.food.pk, "month_cap": "6000"}, follow=True)
        self.assertContains(r, "Groceries: cap changed to ৳6,000 a month.")
        cap = CardCap.objects.get()
        self.assertEqual(cap.month_cap, D("6000"))
        self.buy("3000", date(2026, 12, 2), category=self.food)                       # mine
        self.buy("2500", date(2026, 12, 3), self.rina, self.food)                     # family counts too: one bill
        self.buy("500", date(2026, 12, 4), category=self.food, kind=EntryKind.REFUND)
        self.buy("9000", date(2026, 11, 30), category=self.food)                      # last month
        [k] = wt.card_cap_rows(self.me, TODAY)
        self.assertEqual((k.spent, k.pct, k.tone), (D("5000"), 83, "warn"))
        a = next(x for x in alerts.build(self.me, TODAY) if x.key.startswith("cap:"))
        self.assertEqual((a.key, a.level), (f"cap:{cap.pk}:2026-12:near", "info"))
        self.assertIn("Groceries: ৳5,000 of ৳6,000 this month — ৳1,000 left.", a.text)
        page = self.client.get(reverse("card_entry_add", args=[self.c.pk, "spend"]))
        self.assertEqual(page.context["guide"]["myCats"][str(self.food.pk)]["spent"], 5000.0)
        r = self.client.post(reverse("card_entry_add", args=[self.c.pk, "spend"]),
                             {"card": self.c.pk, "category": self.food.pk, "amount": "1500", "date": "2026-12-10"}, follow=True)
        self.assertContains(r, "Your cap · Groceries: ৳6,500 this month — ৳500 over the ৳6,000 cap.")
        self.client.post(reverse("card_cap_delete", args=[cap.pk]))
        self.assertFalse(CardCap.objects.exists())

    def test_others_cant_touch_it(self):
        from django.contrib.auth.models import User
        cap = CardCap.objects.create(user=self.me, category=self.food, month_cap=D("100"))
        other = User.objects.create_user("o", "o@example.com", "Str0ng-pass-123")
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("card_cap_delete", args=[cap.pk])).status_code, 404)
        self.client.post(reverse("card_cap_save"), {"category": self.food.pk, "month_cap": "5"})
        self.assertEqual(CardCap.objects.count(), 1)


class TrendTests(Base):
    def setUp(self):
        super().setUp()
        self.buy("9000", date(2026, 11, 6), category=self.food)
        self.buy("4000", date(2026, 11, 20), category=self.food)                      # after the 14th: not compared
        self.buy("11700", date(2026, 12, 6), self.rina, self.food)
        self.buy("2000", date(2026, 11, 3), category=self.med)
        self.buy("1500", date(2026, 12, 3), category=self.med)
        self.buy("800", date(2026, 12, 9))                                            # no category

    def test_by_category_against_last_month(self):
        t = wt.cat_trends(self.me, TODAY)
        self.assertEqual((t.prev_start, t.prev_upto), (date(2026, 11, 1), date(2026, 11, 14)))
        rows = {(r.category.name if r.category else None): r for r in t.rows}
        self.assertEqual((rows["Groceries"].now, rows["Groceries"].before, rows["Groceries"].change), (D("11700"), D("9000"), 30))
        self.assertEqual(rows["Medicine"].change, -25)
        self.assertIsNone(rows[None].change)
        self.assertIsNone(t.rows[-1].category)                                         # not given: last
        self.assertEqual(t.headline.category, self.food)
        self.assertEqual(t.headline_text, "Groceries on your cards is up 30% from the same days last month: ৳9,000 → ৳11,700.")

    def test_on_the_dashboard_and_its_page(self):
        CardCap.objects.create(user=self.me, category=self.food, month_cap=D("10000"))
        dash = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(dash, "Card spending by category")
        self.assertContains(dash, "Groceries on your cards is up 30%")
        self.assertContains(dash, "↑ 30%")
        self.assertContains(dash, "৳1,700 over your ৳10,000 cap")
        page = self.client.get(reverse("card_categories") + f"?category={self.food.pk}")
        self.assertContains(page, "Change the Groceries cap")
        self.assertContains(page, "↓ 25%")
        self.assertContains(page, f"?category={self.food.pk}&amp;start=2026-12-01&amp;end=2026-12-14")
