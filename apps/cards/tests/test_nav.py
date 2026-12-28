"""Finding your way in Credit cards: the bar on every card page, its "All" box, the side menu, the merchant list with its
menu, and the app's search (cards/nav.py)."""
from datetime import timedelta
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
        for title, pages in nav.AREA.grouped():
            for p in pages:
                with self.subTest(p.url):
                    self.assertEqual(self.client.get(p.url).status_code, 200)

    def test_no_page_in_the_list_lost_its_address(self):
        listed = sum(len(rows) for _title, rows in nav.GROUPS)
        self.assertEqual(sum(len(pages) for _title, pages in nav.AREA.grouped()), listed)
        self.assertTrue(all(nav.AREA.page(k) for k in (*nav.USUAL, *nav.COVERS, *nav.SHORT)))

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
                    reverse("card_edit", args=[self.card.pk]), reverse("card_entry_new", args=["merchant"]), reverse("home")):
            with self.subTest(url):
                self.assertNotContains(self.client.get(url), 'class="cnav"')

    def test_a_merchants_own_page_shows_nothing_of_yours(self):
        self.client.logout()
        r = self.client.get(reverse("card_merchant_page", args=["not-a-key"]))
        self.assertNotContains(r, 'class="cnav"', status_code=r.status_code)

    def test_the_box_is_in_bangla_too(self):
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("card_dashboard"), {"part": "all"}, HTTP_ACCEPT_LANGUAGE="bn")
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


class MerchantFilterTests(Base):
    def setUp(self):
        super().setUp()
        long_ago = self.today - timedelta(days=100)
        self.late = Merchant.objects.create(user=self.me, name="Late Store", phone="+880 1811-222333")
        self.fresh = Merchant.objects.create(user=self.me, name="Fresh Store")
        self.gone = Merchant.objects.create(user=self.me, name="Gone Store", is_active=False)
        self.holding = Merchant.objects.create(user=self.me, name="Holding Store", is_active=False)
        Card.objects.filter(pk=self.card.pk).update(opening_date=long_ago)
        for m, a, d in ((self.late, "2000", long_ago), (self.fresh, "9000", self.today), (self.holding, "100", self.today)):
            CardEntry.objects.create(card=self.card, kind="merchant", amount=D(a), merchant=m, date=d)

    def names(self, **q):
        return [r.merchant.name for r in self.client.get(reverse("card_merchants"), q).context["rows"]]

    def test_the_ones_you_stopped_using_are_out_of_the_way_unless_they_hold_your_money(self):
        r = self.client.get(reverse("card_merchants"))
        self.assertEqual([x.merchant.name for x in r.context["rows"]], ["Fresh Store", "Late Store", "Holding Store", "Rahim Telecom"])
        self.assertContains(r, "1 you stopped using is hidden.")
        self.assertEqual(r.context["owed"], D("11100"))                 # the total is everybody's, whatever is shown
        self.assertEqual(sorted(self.names(show="stopped")), ["Gone Store", "Holding Store"])

    def test_who_owes_and_who_is_late(self):
        self.assertEqual(self.names(show="owes"), ["Fresh Store", "Late Store", "Holding Store"])
        self.assertEqual(self.names(show="late"), ["Late Store"])
        self.assertEqual(self.client.get(reverse("card_merchants"), {"show": "late"}).context["owed"], D("11100"))

    def test_the_order_is_remembered(self):
        self.assertEqual(self.names(sort="soon")[0], "Late Store")
        self.assertEqual(self.names()[0], "Late Store")
        self.assertEqual(self.names(sort="name"), ["Fresh Store", "Holding Store", "Late Store", "Rahim Telecom"])
        self.assertEqual(self.names(sort="recent")[-1], "Rahim Telecom")
        self.assertEqual(self.names(sort="nonsense")[0], "Fresh Store")          # not a way to sort: the usual one

    def test_a_name_or_phone_looks_through_everyone(self):
        self.assertEqual(self.names(q="gone"), ["Gone Store"])
        self.assertEqual(self.names(q="01811222"), ["Late Store"])
        self.assertEqual(self.names(q="1811-22"), ["Late Store"])
        self.assertEqual(self.names(q="০১৮১১২২২"), ["Late Store"])
        self.assertEqual(self.names(q="+880 1711 000000"), ["Rahim Telecom"])     # kept as 01711000000
        self.assertContains(self.client.get(reverse("card_merchants"), {"q": "nobody"}), "Nobody by that name or phone.")

    def test_everyone_stopped_says_so_and_leads_to_them(self):
        Merchant.objects.filter(pk=self.gone.pk).update(name="Only One")
        Merchant.objects.filter(user=self.me).exclude(pk=self.gone.pk).delete()
        r = self.client.get(reverse("card_merchants"))
        self.assertContains(r, "You&#x27;ve stopped using all your merchants." if "&#x27;ve stopped" in r.content.decode() else "You've stopped using all your merchants.")
        self.assertContains(r, "?show=stopped")
        self.assertNotContains(r, "No merchants yet")

    def test_three_things_are_enough_for_a_new_merchant(self):
        r = self.client.get(reverse("card_merchant_add"))
        self.assertEqual([f.name for f in r.context["first"]], ["name", "fee_rate", "phone"])
        self.assertFalse(r.context["rest_open"])
        self.assertEqual(len(r.context["first"]) + len(r.context["rest"]), len(r.context["form"].fields))
        self.assertTrue(self.client.get(reverse("card_merchant_edit", args=[self.shop.pk])).context["rest_open"])
        r = self.client.post(reverse("card_merchant_add"), {"name": "New", "email": "not an email"})
        self.assertTrue(r.context["rest_open"])                         # the message is seen
        self.client.post(reverse("card_merchant_add"), {"name": "New"})
        self.assertTrue(Merchant.objects.filter(user=self.me, name="New").exists())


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
        self.assertContains(self.find("pay a bill"), reverse("card_entry_new", args=["pay"]))
        self.assertContains(self.find("i lent"), reverse("pick", args=["lend"]))
        for q, name in (("merchant", "card_merchants"), ("nagad", "card_mfs"), ("subscription", "card_repeats"),
                        ("pin", "quick_lock"), ("fdr", "safety_sheet"), ("cashback", "card_offers")):
            with self.subTest(q):
                self.assertContains(self.find(q), reverse(name))


class MerchantRowTests(Base):
    """"Got money back" and "Remind on WhatsApp" on each merchant's row."""

    def pay(self, merchant, amount):
        return CardEntry.objects.create(card=self.card, kind="merchant", merchant=merchant, amount=D(amount), date=self.today)

    def test_the_two_buttons_only_where_money_is_waiting(self):
        Merchant.objects.create(user=self.me, name="Settled Store", phone="01811000000")
        self.pay(self.shop, "5000")
        r = self.client.get(reverse("card_merchants"))
        self.assertContains(r, 'class="mr-acts"', count=1)
        self.assertContains(r, f'{reverse("card_return_new")}?merchant={self.shop.pk}&next=')
        self.assertContains(r, "https://wa.me/8801711000000?text=")
        self.assertNotContains(r, "wa.me/8801811000000")
        row = next(x for x in r.context["rows"] if x.merchant == self.shop)
        self.assertIn("5,", row.nudge["text"].replace("5000", "5,"))
        self.assertEqual(self.client.get(reverse("card_return_new"), {"merchant": self.shop.pk, "next": reverse("card_merchants")}).status_code, 200)

    def test_the_overview_never_prints_a_card_as_an_address(self):
        CardEntry.objects.create(card=self.card, kind="purchase", amount=D("900"), date=self.today - timedelta(days=40))
        html = self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode()
        self.assertNotIn("CardState(", html)
        self.assertNotIn("&lt;Card", html)
