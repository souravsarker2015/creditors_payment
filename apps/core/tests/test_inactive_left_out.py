"""Inactive people and shops are set aside: left out of every total, said once under the totals, and still findable
in the "Record money" picker behind a "Show inactive" box. Categories and income sources keep counting."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from apps.contributors.models import Contributor
from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT
from apps.income.models import IncomeSource
from apps.overview.views import inactive_open
from apps.shops.models import Shop, Transaction as ST

D = date(2026, 1, 2)


class InactiveLeftOutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("idle_owner", password="pw12345!")
        self.client.force_login(self.user)
        self.karim = Creditor.objects.create(user=self.user, name="Karim")
        CT.objects.create(creditor=self.karim, transaction_type=CT.BORROW, amount=Decimal("1000"), date=D)
        self.old = Creditor.objects.create(user=self.user, name="Old Lender", is_active=False)
        CT.objects.create(creditor=self.old, transaction_type=CT.BORROW, amount=Decimal("300"), date=D)
        self.rafi = Debtor.objects.create(user=self.user, name="Rafi")
        DT.objects.create(debtor=self.rafi, transaction_type=DT.LEND, amount=Decimal("500"), date=D)
        self.gone = Debtor.objects.create(user=self.user, name="Gone", is_active=False)
        DT.objects.create(debtor=self.gone, transaction_type=DT.LEND, amount=Decimal("200"), date=D)

    # ---- dashboards ---------------------------------------------------------------------------------------------
    def test_creditor_dashboard_leaves_inactive_out_and_says_so(self):
        r = self.client.get(reverse("dashboard"))
        self.assertEqual(r.context["remaining"], Decimal("1000"))
        note = r.context["inactive_note"]
        self.assertEqual((note["on"], note["count"], note["amount"]), (False, 1, Decimal("300")))
        self.assertContains(r, "Not counted: 1 inactive")
        self.assertContains(r, "Count inactive too")

    def test_ticking_the_box_counts_them_again(self):
        r = self.client.get(reverse("dashboard") + "?inactive=1")
        self.assertEqual(r.context["remaining"], Decimal("1300"))
        self.assertTrue(r.context["inactive_note"]["on"])
        self.assertContains(r, "Leave them out")
        self.assertNotIn("inactive=1", r.context["inactive_note"]["toggle_url"])

    def test_recent_transactions_follow_the_same_rule(self):
        names = {t.creditor.name for t in self.client.get(reverse("dashboard")).context["recent_transactions"]}
        self.assertEqual(names, {"Karim"})

    def test_debtor_and_shop_dashboards_too(self):
        self.assertEqual(self.client.get(reverse("debtor_dashboard")).context["total_lent"], Decimal("500"))
        shop = Shop.objects.create(user=self.user, name="Corner", is_active=False)
        ST.objects.create(shop=shop, transaction_type=ST.PURCHASE, amount=Decimal("90"), date=D)
        r = self.client.get(reverse("shop_dashboard"))
        self.assertEqual(r.context["total_due"], Decimal("0"))
        self.assertEqual(r.context["inactive_note"]["amount"], Decimal("90"))

    def test_no_note_when_nothing_is_inactive(self):
        self.old.delete()
        r = self.client.get(reverse("dashboard"))
        self.assertEqual(r.context["inactive_note"]["count"], 0)
        self.assertNotContains(r, "dash-inactive-note")

    # ---- Home and zakat -------------------------------------------------------------------------------------------
    def test_home_balances_leave_inactive_out_and_list_them_below(self):
        r = self.client.get(reverse("home"))
        self.assertEqual((r.context["receivables"], r.context["payables"]), (Decimal("500"), Decimal("1000")))
        rows = {row["label"]: row["amount"] for row in r.context["inactive_open"]}
        self.assertEqual(rows, {"owed to you": Decimal("200"), "you owe": Decimal("300")})
        self.assertContains(r, "Not counted (inactive)")

    def test_inactive_open_links_to_the_inactive_tab(self):
        urls = [row["url"] for row in inactive_open(self.user)]
        self.assertIn(reverse("creditor_list") + "?status=inactive", urls)

    def test_inactive_with_nothing_open_is_not_listed(self):
        CT.objects.create(creditor=self.old, transaction_type=CT.REPAY, amount=Decimal("300"), date=D)
        self.assertEqual([row["label"] for row in inactive_open(self.user)], ["owed to you"])

    def test_zakat_sheet_leaves_inactive_out_and_says_so(self):
        r = self.client.get(reverse("zakat"))
        lines = {line.key: line.amount for line in r.context["sheet"].lines}
        self.assertEqual((lines["debtors"], lines["creditors"]), (Decimal("500"), Decimal("1000")))
        self.assertContains(r, "Not counted below")

    # ---- picker -----------------------------------------------------------------------------------------------------
    def test_picker_keeps_inactive_last_and_marked(self):
        r = self.client.get(reverse("pick", args=["repay"]))
        items = r.context["items"]
        self.assertEqual([(i["name"], i["active"]) for i in items], [("Karim", True), ("Old Lender", False)])
        self.assertEqual((r.context["active_count"], r.context["idle_count"]), (1, 1))
        self.assertContains(r, "Show inactive (1)")

    def test_picker_shows_inactive_straight_away_when_nobody_is_active(self):
        Creditor.objects.filter(pk=self.karim.pk).update(is_active=False)
        r = self.client.get(reverse("pick", args=["repay"]))
        self.assertContains(r, "idle: true")

    # ---- toggle messages ----------------------------------------------------------------------------------------
    def _message(self, urlname, obj):
        r = self.client.post(reverse(urlname, args=[obj.pk]))
        return [str(m) for m in get_messages(r.wsgi_request)][-1]

    def test_marking_inactive_warns_about_the_open_amount(self):
        msg = self._message("creditor_toggle_active", self.karim)
        self.assertIn("left out of your totals", msg)
        self.assertIn("৳1,000 still open is not counted", msg)

    def test_marking_back_active_says_it_counts_again(self):
        msg = self._message("creditor_toggle_active", self.old)
        self.assertIn("is active again", msg)
        self.assertIn("counts in your totals again", msg)

    def test_settled_person_gets_the_plain_message(self):
        DT.objects.create(debtor=self.rafi, transaction_type=DT.RECEIVE, amount=Decimal("500"), date=D)
        msg = self._message("debtor_toggle_active", self.rafi)
        self.assertNotIn("still open", msg)
        self.assertIn("left out of your totals", msg)

    def test_contributor_and_income_source_messages(self):
        self.assertIn("left out of your totals", self._message("contributor_toggle_active", Contributor.objects.create(user=self.user, name="K")))
        msg = self._message("income_source_toggle_active", IncomeSource.objects.create(user=self.user, name="Job"))
        self.assertIn("still counts", msg)

    def test_zakat_leaves_inactive_family_members_out(self):
        from apps.household.models import HouseholdMember, Purchase
        bhai = HouseholdMember.objects.create(user=self.user, name="Bhai")
        Purchase.objects.create(user=self.user, buyer=bhai, amount=Decimal("400"), date=D)
        lines = lambda: {line.key: line.amount for line in self.client.get(reverse("zakat")).context["sheet"].lines}
        self.assertEqual(lines()["household"], Decimal("400"))
        HouseholdMember.objects.filter(pk=bhai.pk).update(is_active=False)
        self.assertNotIn("household", lines())
        self.assertIn({"label": "owed to family", "amount": Decimal("400"), "count": 1},
                      [{k: r[k] for k in ("label", "amount", "count")} for r in inactive_open(self.user)])
