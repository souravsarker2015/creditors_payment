"""The Creditors and Debtors lists (apps/core/party_list.py): the new filters, inactive people set aside with their
totals, cards or a table, and the downloads — Excel, PDF and CSV — each with the totals and the filters."""
import io
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345-long", first_name="Rina", last_name="Akter")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.karim = self.lender("Karim", "10000", paid="4000", due=self.today - timedelta(days=3), last=self.today - timedelta(days=200))
        self.rahim = self.lender("Rahim", "5000", due=self.today + timedelta(days=2))
        self.joy = self.lender("Joy", "3000", paid="3000")
        self.old = self.lender("Old Bank", "20000", active=False)

    def lender(self, name, amount, paid="0", due=None, active=True, last=None):
        c = Creditor.objects.create(user=self.me, name=name, due_date=due, is_active=active, phone="01711000000")
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(amount), date=last or self.today - timedelta(days=10))
        if D(paid):
            CT.objects.create(creditor=c, transaction_type=CT.REPAY, amount=D(paid), date=last or self.today - timedelta(days=5))
        return c

    def names(self, **params):
        r = self.client.get(reverse("creditor_list"), params)
        self.assertEqual(r.status_code, 200)
        return [p.name for p in r.context["page_obj"]], r


class FilterTests(Base):
    def test_default_active_with_open_ones_first_and_totals(self):
        names, r = self.names()
        self.assertEqual(names, ["Karim", "Rahim", "Joy"])
        t = r.context["totals"]
        self.assertEqual((t.out, t.back, t.left), (D("18000"), D("7000"), D("11000")))
        self.assertEqual((t.late_count, t.late_amount, t.soon_count, t.soon_amount), (1, D("6000"), 1, D("5000")))
        self.assertEqual(r.context["total_borrowed"], D("18000"))        # the names the page used before still work
        self.assertEqual(r.context["remaining"], D("11000"))

    def test_inactive_are_set_aside_and_said(self):
        _names, r = self.names()
        self.assertEqual(r.context["set_aside"], {"count": 1, "amount": D("20000")})
        self.assertContains(r, "Count them too")
        names, r = self.names(status="all")
        self.assertIn("Old Bank", names)
        self.assertEqual(r.context["totals"].left, D("31000"))
        self.assertEqual(r.context["counted_inactive"]["count"], 1)
        self.assertContains(r, "Leave them out")
        names, r = self.names(status="inactive")
        self.assertEqual(names, ["Old Bank"])
        self.assertEqual(r.context["totals"].left, D("20000"))

    def test_due_filters(self):
        self.assertEqual(self.names(due="late")[0], ["Karim"])
        self.assertEqual(self.names(due="soon")[0], ["Rahim"])
        self.assertEqual(self.names(due="none")[0], ["Joy"])

    def test_amount_range_either_way_round(self):
        self.assertEqual(self.names(min="5,000")[0], ["Karim", "Rahim"])
        self.assertEqual(self.names(min="5500", max="৳7000")[0], ["Karim"])
        self.assertEqual(self.names(min="7000", max="5500")[0], ["Karim"])     # swapped: still meant
        self.assertEqual(len(self.names(min="lots")[0]), 3)                    # not a number: no limit

    def test_quiet_ones_to_follow_up(self):
        self.assertEqual(self.names(quiet="180")[0], ["Karim"])
        self.assertEqual(self.names(quiet="365")[0], [])

    def test_sorts(self):
        self.assertEqual(self.names(sort="due")[0], ["Karim", "Rahim", "Joy"])
        self.assertEqual(self.names(sort="-remaining")[0], ["Karim", "Rahim", "Joy"])
        self.assertEqual(self.names(sort="-last")[0], ["Joy", "Rahim", "Karim"])
        self.assertEqual(self.names(sort="progress")[0], ["Rahim", "Karim", "Joy"])
        self.assertEqual(self.names(sort="nonsense")[0], self.names()[0])            # not a way to sort: the one it had
        self.assertEqual(self.names(sort="open")[0], ["Karim", "Rahim", "Joy"])

    def test_chips_remove_one_filter_each(self):
        _names, r = self.names(due="month", min="100", q="ka")
        chips = r.context["chips"]
        self.assertEqual(len(chips), 3)
        self.assertTrue(r.context["narrowed"])
        due = next(c for c in chips if "this month" in str(c[1]))
        self.assertNotIn("due=", due[2])
        self.assertIn("min=100", due[2])

    def test_a_lit_tab_is_not_said_twice(self):
        _names, r = self.names(due="late", q="ka")
        self.assertEqual((len(r.context["chips"]), r.context["narrowed"]), (1, False))             # the search; the tab says "Late"
        self.assertIn("Late", " ".join(r.context["pl"].filter_words()))                            # a download has no tabs: it's written there
        _names, r = self.names(due="late", payment_status="PAID")                                  # no tab is both
        self.assertEqual((len(r.context["chips"]), r.context["narrowed"]), (2, True))

    def test_table_view_is_remembered(self):
        r = self.client.get(reverse("creditor_list"), {"view": "table"})
        self.assertContains(r, 'class="pl-table"')
        self.assertContains(r, "Total of all 3")
        r = self.client.get(reverse("creditor_list"))
        self.assertContains(r, 'class="pl-table"')
        r = self.client.get(reverse("creditor_list"), {"view": "cards"})
        self.assertNotContains(r, 'class="pl-table"')

    def tab(self, r, key):
        return next((t for t in r.context["tabs"] if t["key"] == key), None)

    def test_quick_tabs_with_how_many_each_has(self):
        _names, r = self.names()
        self.assertEqual([(t["key"], t["n"]) for t in r.context["tabs"]],
                         [("", 3), ("open", 2), ("late", 1), ("soon", 1), ("paid", 1), ("inactive", 1), ("all", 4)])
        self.assertEqual([t["key"] for t in r.context["tabs"] if t["on"]], [""])
        for t in r.context["tabs"]:
            with self.subTest(t["key"]):
                page = self.client.get(reverse("creditor_list") + "?" + t["query"])
                self.assertEqual(page.context["page_obj"].paginator.count, t["n"])           # what the tab says is what it shows
                self.assertEqual([x["key"] for x in page.context["tabs"] if x["on"]], [t["key"]])
                self.assertEqual([x["n"] for x in page.context["tabs"]], [x["n"] for x in r.context["tabs"]])

    def test_tabs_keep_the_search_and_empty_ones_stay_away(self):
        _names, r = self.names(q="Karim", view="table")
        self.assertEqual([t["key"] for t in r.context["tabs"]], ["", "open", "late"])
        self.assertIn("q=Karim", self.tab(r, "late")["query"])
        _names, r = self.names(q="Karim", due="soon")                     # the one that's open stays, even with nobody in it
        self.assertEqual((self.tab(r, "soon")["n"], self.tab(r, "soon")["on"]), (0, True))

    def test_the_sort_is_remembered_for_each_list(self):
        self.names(sort="-name")
        names, r = self.names()
        self.assertEqual((names, r.context["sort"]), (["Rahim", "Karim", "Joy"], "-name"))
        self.assertEqual(self.client.get(reverse("debtor_list")).context["sort"], "open")
        self.assertEqual(self.names(sort="no-such")[1].context["sort"], "-name")
        self.assertEqual(self.names(sort="open")[1].context["sort"], "open")
        self.assertEqual(self.names()[1].context["sort"], "open")

    def test_changing_the_sort_keeps_the_tab_and_filters(self):
        _names, r = self.names(due="late", q="Karim", sort="name")
        self.assertEqual(dict(r.context["sort_pairs"]), {"due": "late", "q": "Karim"})
        self.assertContains(r, '<input type="hidden" name="due" value="late">')

    def test_someone_elses_never_show(self):
        other = User.objects.create_user("other", password="pw-12345-long")
        Creditor.objects.create(user=other, name="Theirs")
        self.assertNotIn("Theirs", self.names(status="all")[0])


class QuickButtonTests(Base):
    """"Paid" / "got it back" and a ready message, on every open one, in the cards and in the table."""

    def test_creditors_in_both_views(self):
        for view in ("cards", "table"):
            _names, r = self.names(view=view)
            html = r.content.decode()
            for c, there in ((self.karim, True), (self.rahim, True), (self.joy, False)):
                url = reverse("creditor_detail", args=[c.pk])
                self.assertEqual(html.count(f'{url}?record=REPAY#record'), int(there), (view, c.name))
            self.assertEqual(html.count("https://wa.me/8801711000000?text="), 2)
            self.assertNotIn("data-remind=", html)                                # you owe them: there's nobody to remind
        rows = {p.name: p.message.text for p in r.context["page_obj"] if hasattr(p, "message")}
        self.assertIn("sorry, I'm late with the ৳6,000", rows["Karim"])
        self.assertIn("I'll pay it by", rows["Rahim"])
        Creditor.objects.filter(pk=self.rahim.pk).update(due_date=None)
        self.assertIn("I'll pay it back soon", {p.name: p.message.text for p in self.names()[1].context["page_obj"] if hasattr(p, "message")}["Rahim"])

    def test_inactive_ones_have_none(self):
        _names, r = self.names(status="inactive")
        self.assertNotContains(r, "wa.me")

    def test_in_bangla_with_the_bangla_name(self):
        Creditor.objects.filter(pk=self.karim.pk).update(name_bn="করিম")
        _names, r = self.names(say="bn")
        self.assertIn("করিম", next(p for p in r.context["page_obj"] if p.name == "Karim").message.text)

    def test_shops_and_debtors(self):
        from apps.shops.models import Shop, Transaction as ST

        s = Shop.objects.create(user=self.me, name="Mudi", phone="01711000000")
        ST.objects.create(shop=s, transaction_type="PURCHASE", amount=D(500), date=self.today)
        self.assertContains(self.client.get(reverse("shop_list")), f'{reverse("shop_detail", args=[s.pk])}?record=PAYMENT#record')
        d = Debtor.objects.create(user=self.me, name="Selina", reminded_on=self.today)
        DT.objects.create(debtor=d, transaction_type="LEND", amount=D(500), date=self.today)
        r = self.client.get(reverse("debtor_list"))
        self.assertContains(r, f'{reverse("debtor_detail", args=[d.pk])}?record=RECEIVE#record')
        self.assertContains(r, f'data-remind="{reverse("people_reminded", args=["debtor", d.pk])}"')
        self.assertContains(r, "Reminded today")


class DownloadTests(Base):
    def get(self, fmt, **params):
        r = self.client.get(reverse("creditor_list"), {"export": fmt, **params})
        self.assertEqual(r.status_code, 200)
        return r

    def sheet(self, **params):
        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(self.get("xlsx", **params).content)).active
        head = next(r for r in range(1, 20) if ws.cell(row=r, column=1).value == "#")
        return ws, head

    def test_no_csv_any_more(self):
        r = self.client.get(reverse("creditor_list"), {"export": "csv"})
        self.assertIn("text/html", r["Content-Type"])          # the list itself — CSV is gone, Excel and PDF stay

    def test_excel_has_the_totals_row(self):
        ws, head = self.sheet()
        self.assertEqual([ws.cell(row=head, column=c).value for c in range(1, 6)], ["#", "Creditor", "Category", "Phone", "Due date"])
        total = head + 3 + 1
        self.assertEqual(ws.cell(row=total, column=1).value, "Total (3)")
        self.assertEqual(ws.cell(row=total, column=6).value, 18000)
        self.assertEqual(ws.cell(row=total, column=8).value, 11000)          # still owed

    def test_excel_is_a_real_sheet_with_totals(self):
        r = self.get("xlsx", due="late")
        self.assertIn("spreadsheetml", r["Content-Type"])
        self.assertIn(".xlsx", r["Content-Disposition"])
        ws, head = self.sheet(due="late")
        self.assertEqual(ws["A1"].value, "Creditors")
        self.assertIn("Prepared for Rina Akter", ws["A2"].value)
        self.assertIn("Due: Late", ws["A3"].value)
        self.assertEqual(ws["A5"].value, "REMAINING DEBT")                # the summary boxes, as on the PDF
        self.assertEqual(ws.cell(row=head, column=2).value, "Creditor")
        self.assertEqual(ws.cell(row=head + 1, column=2).value, "Karim")
        self.assertEqual(ws.cell(row=head + 1, column=6).value, 10000)    # a number, so Excel sums it
        self.assertEqual(ws.cell(row=head + 1, column=8).value, 6000)
        self.assertEqual(ws.cell(row=head + 2, column=1).value, "Total (1)")
        self.assertEqual(ws.cell(row=head + 2, column=8).value, 6000)
        self.assertEqual(ws.freeze_panes, f"A{head + 1}")
        self.assertGreaterEqual(ws.column_dimensions["E"].width, 13)      # dates never show ####

    def test_excel_never_runs_a_formula_from_a_name(self):
        from openpyxl import load_workbook

        self.lender("=HYPERLINK(\"http://x\")", "10")
        ws = load_workbook(io.BytesIO(self.get("xlsx").content)).active
        cell = next(c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and "HYPERLINK" in c.value)
        self.assertEqual(cell.data_type, "s")

    def test_pdf_report(self):
        r = self.get("pdf")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn(b"FinTrack", r.content)

    def test_pdf_in_bangla_and_with_nothing_to_show(self):
        from apps.accounts.models import UserProfile

        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn"})
        self.client.cookies["django_language"] = "bn"
        self.lender("করিম ভাই", "2500")
        self.assertTrue(self.get("pdf").content.startswith(b"%PDF"))
        self.assertTrue(self.get("pdf", q="nobody-at-all").content.startswith(b"%PDF"))

    def test_downloads_carry_everything_not_one_page(self):
        for i in range(30):
            self.lender(f"Person {i:02d}", "100")
        ws, head = self.sheet()
        self.assertEqual(ws.cell(row=head + 33 + 1, column=1).value, "Total (33)")


class DebtorTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345-long")
        self.client.force_login(self.me)
        today = timezone.localdate()
        d = Debtor.objects.create(user=self.me, name="Nila", due_date=today - timedelta(days=1))
        DT.objects.create(debtor=d, transaction_type=DT.LEND, amount=D("8000"), date=today)
        DT.objects.create(debtor=d, transaction_type=DT.RECEIVE, amount=D("3000"), date=today)
        idle = Debtor.objects.create(user=self.me, name="Gone", is_active=False)
        DT.objects.create(debtor=idle, transaction_type=DT.LEND, amount=D("700"), date=today)

    def test_list_words_and_totals(self):
        r = self.client.get(reverse("debtor_list"))
        self.assertContains(r, "Remaining to Collect")
        self.assertEqual(r.context["total_lent"], D("8000"))
        self.assertEqual(r.context["total_received"], D("3000"))
        self.assertEqual(r.context["set_aside"], {"count": 1, "amount": D("700")})
        self.assertContains(r, "Got money back")

    def test_downloads(self):
        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(self.client.get(reverse("debtor_list"), {"export": "xlsx"}).content)).active
        head = next(r for r in range(1, 20) if ws.cell(row=r, column=1).value == "#")
        self.assertEqual(ws["A1"].value, "Debtors")
        self.assertEqual(ws.cell(row=head, column=6).value, "Lent")
        self.assertEqual(ws.cell(row=head + 2, column=1).value, "Total (1)")
        r = self.client.get(reverse("debtor_list"), {"export": "pdf", "view": "table"})
        self.assertTrue(r.content.startswith(b"%PDF"))
