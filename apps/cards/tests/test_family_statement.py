"""The note when a card's limit is raised, family members' caps per category (AddonCap), and the monthly family
statement with settling up (watch.statement, AddonSettle)."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.expense.models import ExpenseCategory
from apps.wallets.models import Wallet
from apps.wallets.services import balances

from .. import alerts
from .. import watch as wt
from ..models import AddonCap, AddonCard, AddonSettle, BillCovers, Card, CardEntry, EntryKind

PW = "Str0ng-pass-123"
TODAY = date(2026, 12, 14)


class Base(TestCase):
    today = TODAY

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        p = mock.patch("apps.cards.views._today", return_value=self.today)
        p.start()
        self.addCleanup(p.stop)
        self.c = Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, limit=D("100000"),
                                     opening_date=date(2026, 1, 1), bill_covers=BillCovers.DAY_BEFORE)
        self.rina = AddonCard.objects.create(card=self.c, name="Rina", last4="4321")
        self.food = ExpenseCategory.objects.create(user=self.me, name="Groceries", icon="🛒")
        self.med = ExpenseCategory.objects.create(user=self.me, name="Medicine")

    def buy(self, amount, day, holder=None, category=None, kind=EntryKind.SPEND, note=""):
        return CardEntry.objects.create(card=self.c, kind=kind, amount=D(amount), date=day, holder=holder, category=category, note=note)


class LimitRaisedTests(Base):
    def form(self, limit):
        data = {"name": "EBL Visa", "statement_day": 5, "due_day": 25, "limit": limit, "opening_date": "2026-01-01",
                "bill_covers": "before", "color": "blue", "transfer_fee_rate": "0", "min_due_rate": "5", "min_due_floor": "500", "opening_balance": "0"}
        return self.client.post(reverse("card_edit", args=[self.c.pk]), data, follow=True)

    def test_raised_well_done_with_the_new_share(self):
        self.buy("40000", date(2026, 10, 10))
        CardEntry.objects.create(card=self.c, kind=EntryKind.PAY, amount=D("40000"), date=date(2026, 11, 20), route="direct")
        self.buy("30000", date(2026, 12, 1))
        r = self.form("150000")
        self.assertContains(r, "EBL Visa&#x27;s limit raised from ৳1,00,000 to ৳1,50,000 — well done!")
        self.assertContains(r, "What you owe now, ৳30,000, is 20% of it (it was 30%).")
        self.assertContains(r, "Your biggest recent bill, ৳40,000, would be 26% (it was 40%).")
        self.assertContains(r, "Keep spending as before and it stays under 30%")
        self.c.refresh_from_db()
        self.assertEqual((self.c.limit, self.c.limit_nudged), (D("150000"), TODAY))

    def test_lowered_below_what_is_owed(self):
        self.buy("60000", date(2026, 12, 1))
        r = self.form("50000")
        self.assertContains(r, "limit changed from ৳1,00,000 to ৳50,000.")
        self.assertContains(r, "That&#x27;s ৳10,000 over the new limit")
        self.c.refresh_from_db()
        self.assertIsNone(self.c.limit_nudged)

    def test_same_limit_just_saved(self):
        self.assertContains(self.form("100000"), "Saved: EBL Visa.")


class CategoryCapTests(Base):
    def test_add_a_cap_and_count_it(self):
        r = self.client.post(reverse("card_addon_cap_add", args=[self.rina.pk]), {"category": self.food.pk, "month_cap": "8000"}, follow=True)
        self.assertContains(r, "Rina: Groceries up to ৳8,000 a month.")
        self.assertContains(r, "Caps by category")
        cap = AddonCap.objects.get()
        again = self.client.post(reverse("card_addon_cap_add", args=[self.rina.pk]), {"category": self.food.pk, "month_cap": "5"}, follow=True)
        self.assertEqual(AddonCap.objects.count(), 1)                        # one cap per category
        self.assertContains(again, "Select a valid choice")
        page = self.client.get(reverse("card_entry_add", args=[self.c.pk, "spend"]))
        self.assertContains(page, "What for?")
        self.assertContains(page, '"cats": {"%s": {"cat": %s, "name": "Groceries", "cap": 8000.0, "spent": 0.0}}' % (self.food.pk, self.food.pk))
        r = self.client.post(reverse("card_entry_add", args=[self.c.pk, "spend"]),
                             {"card": self.c.pk, "holder": self.rina.pk, "category": self.food.pk, "amount": "7000", "date": "2026-12-10"}, follow=True)
        self.assertContains(r, "Rina · Groceries: ৳7,000 of ৳8,000 this month — ৳1,000 left.")
        self.buy("1500", date(2026, 12, 11), self.rina, self.food)
        self.buy("900", date(2026, 12, 11), self.rina, self.med)              # another category: not counted
        [k] = wt.cap_rows(self.rina, TODAY)
        self.assertEqual((k.spent, k.over, k.tone), (D("8500"), D("500"), "critical"))
        [row] = wt.addon_rows(self.c, TODAY)
        self.assertEqual(row.tone, "critical")
        a = next(x for x in alerts.build(self.me, TODAY) if x.key.startswith("addoncat:"))
        self.assertEqual((a.key, a.level), (f"addoncat:{cap.pk}:2026-12:over", "warn"))
        self.assertIn("Groceries: ৳8,500 this month — ৳500 over the ৳8,000 cap.", a.text)
        self.assertContains(self.client.get(reverse("card_detail", args=[self.c.pk])), "৳8,500 / ৳8,000")
        recs = self.client.get(reverse("card_records") + f"?category={self.food.pk}")
        self.assertEqual(recs.context["count"], 2)
        self.client.post(reverse("card_addon_cap_delete", args=[cap.pk]))
        self.assertFalse(AddonCap.objects.exists())

    def test_someone_elses_category_isnt_offered(self):
        other = User.objects.create_user("x", "x@example.com", PW)
        theirs = ExpenseCategory.objects.create(user=other, name="Theirs")
        self.client.post(reverse("card_addon_cap_add", args=[self.rina.pk]), {"category": theirs.pk, "month_cap": "100"})
        self.assertFalse(AddonCap.objects.exists())


class StatementTests(Base):
    def setUp(self):
        super().setUp()
        self.buy("12800", date(2026, 11, 3), self.rina, self.food, note="Shwapno")
        self.buy("900", date(2026, 11, 8), self.rina, self.med)
        self.buy("300", date(2026, 11, 9), self.rina, self.food, kind=EntryKind.REFUND, note="Returned eggs")
        self.buy("5000", date(2026, 11, 9))                                    # yours
        self.buy("2000", date(2026, 12, 2), self.rina, self.food)
        self.bkash = Wallet.objects.create(user=self.me, name="bKash", kind="mobile", opening_date=date(2026, 1, 1))

    def test_the_month_by_category_and_as_text(self):
        st = wt.statement(self.rina, date(2026, 11, 1), TODAY)
        self.assertEqual((st.spent, st.refunds, st.net, st.left, len(st.entries)), (D("13700"), D("300"), D("13400"), D("13400"), 3))
        self.assertEqual([(c.name, a) for c, a in st.by_cat], [("Groceries", D("12500")), ("Medicine", D("900"))])
        self.assertEqual((st.prev, st.next), (None, date(2026, 12, 1)))
        self.assertEqual(st.text().splitlines()[0], "Rina — EBL Visa add-on card, November 2026")
        self.assertIn("3 Nov · Shwapno · ৳12,800", st.text())
        self.assertIn("9 Nov · Returned eggs · −৳300", st.text())
        self.assertIn("Left to settle: ৳13,400", st.text())
        page = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2026-11")
        self.assertContains(page, "Rina's statement")
        self.assertContains(page, "৳13,400 to settle")
        self.assertContains(page, "https://wa.me/?text=")
        self.assertContains(page, "Record what they paid")
        future = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2027-05")
        self.assertEqual(future.context["st"].month, date(2026, 12, 1))       # no month after this one
        bad = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]) + "?month=junk")
        self.assertEqual(bad.context["st"].month, date(2026, 12, 1))

    def test_settle_up_into_a_wallet(self):
        url = reverse("card_addon_settle", args=[self.rina.pk])
        r = self.client.post(url, {"month": "2026-11", "amount": "10000", "wallet": self.bkash.pk, "date": "2026-12-05"}, follow=True)
        self.assertContains(r, "Rina paid back ৳10,000 for November 2026. bKash goes up by ৳10,000. ৳3,400 is still to settle.")
        self.assertEqual(balances(self.me)[self.bkash.pk], D("10000"))
        x = AddonSettle.objects.get()
        self.assertEqual(x.month, date(2026, 11, 1))
        self.assertContains(self.client.get(reverse("wallet_detail", args=[self.bkash.pk])), "Paid back by Rina")
        r = self.client.post(url, {"month": "2026-11", "amount": "3400", "date": "2026-12-06"}, follow=True)
        self.assertContains(r, "All settled.")
        self.assertTrue(wt.statement(self.rina, date(2026, 11, 1), TODAY).settled)
        self.assertEqual(balances(self.me)[self.bkash.pk], D("10000"))        # the second wasn't into a wallet
        self.assertEqual(wt.owed_by(self.rina, TODAY), D("2000"))              # December's purchase
        self.client.post(reverse("card_addon_settle_delete", args=[x.pk]))
        self.assertEqual(balances(self.me)[self.bkash.pk], D("0"))
        self.assertEqual(wt.statement(self.rina, date(2026, 11, 1), TODAY).left, D("10000"))

    def test_a_future_date_or_nothing_is_refused(self):
        self.client.post(reverse("card_addon_settle", args=[self.rina.pk]), {"month": "2026-11", "amount": "", "date": "2026-12-20"})
        self.assertFalse(AddonSettle.objects.exists())

    def test_others_cant_see_it(self):
        other = User.objects.create_user("x", "x@example.com", PW)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("card_addon_statement", args=[self.rina.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("card_addon_settle", args=[self.rina.pk]), {"amount": "1"}).status_code, 404)


class StatementAlertTests(Base):
    today = date(2026, 12, 3)

    def test_last_months_statement_at_the_start_of_a_month(self):
        self.buy("2500", date(2026, 11, 20), self.rina, self.food)
        a = next(x for x in alerts.build(self.me, self.today) if x.key.startswith("famstmt:"))
        self.assertEqual((a.key, a.title), (f"famstmt:{self.rina.pk}:2026-11", "Rina's November statement: ৳2,500"))
        self.assertTrue(a.url.endswith("?month=2026-11"))
        self.assertTrue(a.external and a.action_url.startswith("https://wa.me/?text="))     # the reminder, ready to send
        AddonSettle.objects.create(addon=self.rina, month=date(2026, 11, 1), amount=D("2500"), date=self.today)
        self.assertFalse(any(x.key.startswith("famstmt:") for x in alerts.build(self.me, self.today)))
        self.assertFalse(any(x.key.startswith("famstmt:") for x in alerts.build(self.me, date(2026, 12, 9))))
