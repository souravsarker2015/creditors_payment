"""Finding your way in Credit cards: the bar on every card page, its "All" box, the side menu, the merchant list with its
menu, and the app's search (cards/nav.py)."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .. import nav
from ..models import Card, CardEntry, Merchant

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="City Visa", statement_day=5, due_day=25, limit=D("100000"),
                                        opening_date=self.today)
        self.shop = Merchant.objects.create(user=self.me, name="Rahim Telecom", phone="01711000000", fee_rate=D("1"))


class BarTests(Base):
    def test_every_page_in_the_box_opens(self):
        for title, pages in nav.groups():
            for p in pages:
                with self.subTest(p.url):
                    self.assertEqual(self.client.get(p.url).status_code, 200)

    def test_no_page_in_the_list_lost_its_address(self):
        listed = sum(len(rows) for _title, rows in nav.GROUPS)
        self.assertEqual(sum(len(pages) for _title, pages in nav.groups()), listed)
        self.assertTrue(all(nav._url(row[0]) for row in nav.BAR))

    def test_the_bar_lights_up_where_you_are(self):
        for url, name in ((reverse("card_dashboard"), "card_dashboard"), (reverse("card_list"), "card_list"),
                          (reverse("card_detail", args=[self.card.pk]), "card_list"),
                          (reverse("card_merchants"), "card_merchants"),
                          (reverse("card_merchant_detail", args=[self.shop.pk]), "card_merchants"),
                          (reverse("card_merchant_report"), "card_merchants"), (reverse("card_plan"), "card_plan"),
                          (reverse("card_records"), "card_records")):
            with self.subTest(url):
                r = self.client.get(url)
                self.assertContains(r, 'class="cnav"', count=1)
                self.assertContains(r, 'class="cnav-item is-active"', count=1)
                self.assertContains(r, f'<a href="{reverse(name)}" class="cnav-item is-active"')

    def test_no_bar_on_a_form_or_outside_credit_cards(self):
        for url in (reverse("card_create"), reverse("card_merchant_add"), reverse("card_merchant_edit", args=[self.shop.pk]),
                    reverse("card_edit", args=[self.card.pk]), reverse("card_entry_new", args=["merchant"]), reverse("dashboard")):
            with self.subTest(url):
                self.assertNotContains(self.client.get(url), 'class="cnav"')

    def test_a_merchants_own_page_shows_nothing_of_yours(self):
        self.client.logout()
        r = self.client.get(reverse("card_merchant_page", args=["not-a-key"]))
        self.assertNotContains(r, 'class="cnav"', status_code=r.status_code)

    def test_the_box_is_in_bangla_too(self):
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("card_dashboard"), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "ক্রেডিট কার্ডের সবকিছু")
        self.assertContains(r, "<span>সব</span>")
        self.assertNotContains(r, "Everything in credit cards")


class MerchantListTests(Base):
    def test_open_add_change_stop_and_delete_are_all_on_the_list(self):
        r = self.client.get(reverse("card_merchants"))
        self.assertContains(r, reverse("card_merchant_add"))
        for name in ("card_merchant_detail", "card_merchant_edit", "card_merchant_toggle", "card_merchant_delete"):
            self.assertContains(r, reverse(name, args=[self.shop.pk]))
        self.assertContains(r, "Delete Rahim Telecom?")

    def test_the_list_comes_before_the_numbers_and_the_other_pages(self):
        CardEntry.objects.create(card=self.card, kind="merchant", amount=D("5000"), merchant=self.shop, date=self.today)
        html = self.client.get(reverse("card_merchants")).content.decode()
        main = html[html.index("page-title"):]
        self.assertLess(main.index("Rahim Telecom"), main.index("stat-grid"))
        self.assertLess(main.index("stat-grid"), main.index(reverse("card_merchant_report")))

    def test_the_side_menu_the_home_page_and_the_shortcuts_lead_to_it(self):
        url = reverse("card_merchants")
        self.assertContains(self.client.get(reverse("dashboard")), f'href="{url}"')
        self.assertContains(self.client.get(reverse("launcher")), f'href="{url}"')


class SearchTests(Base):
    def find(self, q):
        return self.client.get(reverse("search"), {"q": q})

    def test_a_merchant_is_found_by_name_and_phone(self):
        for q in ("rahim", "01711000000"):
            self.assertContains(self.find(q), reverse("card_merchant_detail", args=[self.shop.pk]))

    def test_somebody_elses_merchant_is_not(self):
        other = User.objects.create_user("other", "other@example.com", PW)
        theirs = Merchant.objects.create(user=other, name="Rahim Secret")
        self.assertNotContains(self.find("rahim"), "Rahim Secret")
        self.assertNotContains(self.find("rahim"), reverse("card_merchant_detail", args=[theirs.pk]))

    def test_pages_are_found_by_what_people_call_them(self):
        for q, name in (("merchant", "card_merchants"), ("nagad", "card_mfs"), ("subscription", "card_repeats"),
                        ("pin", "quick_lock"), ("fdr", "safety_sheet"), ("cashback", "card_offers")):
            with self.subTest(q):
                self.assertContains(self.find(q), reverse(name))
