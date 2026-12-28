"""The bar on top of credit cards, creditors, debtors and shop dues, its "All" box, and choosing what's in it (core/page_bar.py)."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.creditors.models import Creditor
from apps.debtors.models import Debtor
from apps.shops.models import Shop

from .. import page_bar as pb

PW = "Str0ng-pass-123"
LIT = 'class="cnav-item is-active"'


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)

    def lit(self, url):
        r = self.client.get(url)
        self.assertContains(r, LIT, count=1)
        html = r.content.decode()
        return html[:html.index(LIT)].rsplit('href="', 1)[1].split('"')[0].replace("&amp;", "&")

    def in_bar(self, area):
        self.me.profile.refresh_from_db()
        return [p.key for p in pb.areas()[area].chosen(self.me)]


class LedgerBarTests(Base):
    def test_every_page_the_search_knows_has_an_address(self):
        from ..search import PAGES

        self.assertEqual([row[1] for row in PAGES if not pb.page_url(row[1])], [])       # farm pages have a ":" in their name
        self.assertEqual(pb.page_url("business:feed_plan"), reverse("business:feed_plan"))
        self.assertEqual(pb.page_url("pick:lend"), reverse("pick", args=["lend"]))
        self.assertEqual(pb.page_url("no_such:page"), "")

    def test_every_page_in_the_boxes_opens(self):
        for area in pb.areas().values():
            if area.key in ("cards", "farm", "work"):      # (they need a card, a farm…: cards/tests/test_nav.py, test_page_bar_farm_work.py)
                continue
            self.assertEqual(sum(len(pages) for _t, pages in area.grouped()), sum(len(rows) for _t, rows in area.groups))
            for _title, pages in area.grouped():
                for p in pages:
                    with self.subTest(area=area.key, page=p.key):
                        self.assertEqual(self.client.get(p.url, follow=True).status_code, 200)

    def test_every_usual_page_and_short_name_is_a_page(self):
        for area in pb.areas().values():
            for k in (*area.usual, *area.covers):
                self.assertIsNotNone(area.page(k), (area.key, k))
            self.assertLessEqual(len(area.usually()), pb.MOST)

    def test_it_lights_up_where_you_are(self):
        c = Creditor.objects.create(user=self.me, name="Rahim")
        d = Debtor.objects.create(user=self.me, name="Karim")
        s = Shop.objects.create(user=self.me, name="Mudi")
        for url, lit in ((reverse("dashboard"), reverse("dashboard")), (reverse("creditor_list"), reverse("creditor_list")),
                         (reverse("creditor_detail", args=[c.pk]), reverse("creditor_list")),
                         (reverse("pick", args=["repay"]), reverse("pick", args=["repay"])),
                         (reverse("debtor_dashboard"), reverse("debtor_dashboard")), (reverse("debtor_detail", args=[d.pk]), reverse("debtor_list")),
                         (reverse("pick", args=["lend"]), reverse("pick", args=["lend"])),
                         (reverse("shop_dashboard"), reverse("shop_dashboard")), (reverse("shop_detail", args=[s.pk]), reverse("shop_list")),
                         (reverse("pick", args=["shop"]), reverse("pick", args=["shop"]))):
            with self.subTest(url):
                self.assertEqual(self.lit(url), lit)

    def test_the_everyday_money_pages_too(self):
        from apps.household.models import HouseholdMember
        from apps.income.models import IncomeSource
        from apps.wallets.models import Wallet

        m = HouseholdMember.objects.create(user=self.me, name="Salma")
        w, i = Wallet.objects.create(user=self.me, name="Tin box"), IncomeSource.objects.create(user=self.me, name="Salary")
        r = reverse
        for url, lit in ((r("household_dashboard"),) * 2, (r("household_purchase_all"),) * 2, (r("household_list"),) * 2, (r("household_member_list"),) * 2,
                         (r("household_category_list"),) * 2, (r("household_member_detail", args=[m.pk]), r("household_member_list")),
                         (r("household_month_detail", args=[2026, 5]), r("household_list")),
                         (r("expense_dashboard"),) * 2, (r("expense_list"),) * 2, (r("category_list"),) * 2, (r("recurring_expense_list"),) * 2,
                         (r("income_dashboard"),) * 2, (r("pick", args=["income"]),) * 2, (r("income_source_detail", args=[i.pk]), r("income_source_list")),
                         (r("wallet_list"),) * 2, (r("wallet_detail", args=[w.pk]), r("wallet_list")), (r("budget_list"),) * 2, (r("goal_list"),) * 2, (r("zakat"),) * 2,
                         (r("contributor_dashboard"),) * 2, (r("contributor_list"),) * 2, (r("contributor_categories"),) * 2, (r("people_remind"),) * 2):
            with self.subTest(url):
                self.assertEqual(self.lit(url), lit)
        html = self.client.get(r("wallet_list")).content.decode()
        box = html[html.index('id="cnav-box"'):]
        self.assertLess(box.index("All wallets"), box.index("Household overview"))

    def test_no_bar_on_a_form_or_elsewhere(self):
        c = Creditor.objects.create(user=self.me, name="Rahim")
        for url in (reverse("creditor_create"), reverse("creditor_edit", args=[c.pk]), reverse("debtor_create"), reverse("shop_create"),
                    reverse("home"), reverse("expense_create"), reverse("wallet_transfer"), reverse("household_member_create"), reverse("goal_create"), reverse("page_bar", args=["cards"])):
            with self.subTest(url):
                self.assertNotContains(self.client.get(url), 'class="cnav"')

    def test_the_box_puts_your_own_part_first(self):
        html = self.client.get(reverse("shop_dashboard")).content.decode()
        box = html[html.index('id="cnav-box"'):]
        self.assertLess(box.index("Shop dues (baki)"), box.index("People you owe (creditors)"))
        self.assertIn(reverse("page_bar", args=["shops"]), box)

    def test_bangla(self):
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("debtor_dashboard"), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "যাঁরা আপনার কাছে ঋণী (দেনাদার)")
        self.assertNotContains(r, "All of them together")


class ChooseTests(Base):
    def save(self, area, *pages, **more):
        return self.client.post(reverse("page_bar", args=[area]), {"page": list(pages), **more})

    def test_your_own_pages_in_your_own_order(self):
        r = self.save("cards", "card_merchants", "card_entry_new:pay", "card_offers", "card_list", "card_mfs")
        self.assertRedirects(r, reverse("card_dashboard"))
        self.assertEqual(self.in_bar("cards"), ["card_merchants", "card_entry_new:pay", "card_offers", "card_list", "card_mfs"])
        html = self.client.get(reverse("card_merchants")).content.decode()
        nav = html[html.index('class="cnav"'):html.index("</nav>", html.index('class="cnav"'))]
        self.assertEqual(nav.count("<a "), 5)
        self.assertEqual(nav.count("data-wide"), 1)                              # four on a phone
        self.assertEqual(self.lit(reverse("card_offers")), reverse("card_offers"))      # its own place, before "Cards" that covers it
        self.assertNotContains(self.client.get(reverse("card_dashboard")), LIT)          # not in the bar now: "All" is lit by the CSS
        self.assertEqual(self.in_bar("creditors"), list(pb.areas()["creditors"].usual))  # the other bars are as they were

    def test_the_usual_ones_come_back(self):
        self.save("shops", "shop_list")
        self.assertContains(self.client.get(reverse("page_bar", args=["shops"])), "Put the usual ones back")
        self.save("shops", usual="1")
        self.me.profile.refresh_from_db()
        self.assertEqual(self.me.profile.page_bars, {})
        self.assertNotContains(self.client.get(reverse("page_bar", args=["shops"])), "Put the usual ones back")

    def test_only_pages_of_that_part_once_each_and_no_more_than_fit(self):
        every = [row[0] for _t, rows in pb.areas()["cards"].groups for row in rows]
        self.save("cards", "card_list", "card_list", "creditor_list", "admin:index", "<script>", *every)
        self.assertEqual(len(self.in_bar("cards")), pb.MOST)
        self.assertEqual(self.in_bar("cards")[0], "card_list")
        self.assertEqual(len(set(self.in_bar("cards"))), pb.MOST)

    def test_an_empty_bar_is_not_saved(self):
        self.save("cards", "card_guide")
        self.assertRedirects(self.save("cards"), reverse("page_bar", args=["cards"]))
        self.assertEqual(self.in_bar("cards"), ["card_guide"])

    def test_a_damaged_or_old_choice_never_breaks_a_page(self):
        for bad in ({"cards": ["gone_page"]}, {"cards": "card_list"}, {"cards": None}, [], {"cards": [None, 3, {}]}):
            self.me.profile.page_bars = bad
            self.me.profile.save()
            with self.subTest(bad=bad):
                self.assertEqual(self.client.get(reverse("page_bar", args=["cards"])).status_code, 200)
                self.assertContains(self.client.get(reverse("card_dashboard")), LIT)
        self.assertEqual(self.client.get(reverse("page_bar", args=["nothing"])).status_code, 404)

    def test_signed_out_it_asks_to_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("page_bar", args=["cards"])).status_code, 302)
