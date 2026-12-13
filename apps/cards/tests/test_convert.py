"""A dual-currency card where you convert part of the limit to dollars yourself (Card.usd_convert): $50 at ৳120 takes
৳6,000 off the taka part and puts $50 on the dollar part. Dollars are spent only out of what was converted — with none
there, nothing can be bought in dollars — and the taka part never uses the taka set aside for them."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from apps.cards import alerts as al

from .. import services as sv
from ..models import Card, CardEntry, UsdMove

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.start = self.today - timedelta(days=60)
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="Brac Amex", statement_day=5, due_day=25, limit=D("100000"),
                                        usd_rate=D("120"), usd_convert=True, opening_date=self.start)

    def convert(self, usd, rate="120", day=None, back=False):
        return UsdMove.objects.create(card=self.card, direction=UsdMove.TO_BDT if back else UsdMove.TO_USD, usd=D(usd),
                                      rate=None if back else D(rate), date=day or self.today)

    def spend_usd(self, usd, rate="120", day=None):
        return CardEntry.objects.create(card=self.card, kind="spend", usd=D(usd), usd_rate=D(rate),
                                        amount=(D(usd) * D(rate)).quantize(D("0.01")), date=day or self.today)

    def spend(self, amount, day=None):
        return CardEntry.objects.create(card=self.card, kind="spend", amount=D(amount), date=day or self.today)

    def state(self):
        return sv.card_state(Card.objects.get(pk=self.card.pk), self.today)

    def post_spend(self, **data):
        data.setdefault("card", self.card.pk)
        data.setdefault("date", self.today.isoformat())
        return self.client.post(reverse("card_entry_add", args=[self.card.pk, "spend"]), data)

    def post_convert(self, **data):
        data.setdefault("direction", "to_usd")
        data.setdefault("date", self.today.isoformat())
        return self.client.post(reverse("card_usd_move", args=[self.card.pk]), data)


class TheTwoPartsTests(Base):
    def test_fifty_dollars_at_120_takes_6000_off_the_taka_part(self):
        self.convert("50")
        st = self.state()
        self.assertEqual(st.available, D("94000"))
        self.assertEqual(st.owed, 0)                                  # converting isn't owing
        self.assertEqual((st.usd.have, st.usd.held, st.usd.free, st.usd.limit), (D("50"), D("6000"), D("50"), D("50")))
        self.assertEqual(st.usd.taka_limit, D("94000"))

    def test_spending_the_dollars_doesnt_move_the_taka_part(self):
        self.convert("50")
        self.spend_usd("30")
        st = self.state()
        self.assertEqual(st.owed, D("3600"))
        self.assertEqual(st.available, D("94000"))
        self.assertEqual(st.usd.free, D("20"))
        self.assertEqual(st.held, D("2400"))                          # the $20 not spent yet

    def test_spent_at_another_rate_the_taka_part_still_doesnt_move(self):
        self.convert("50")
        self.spend_usd("30", rate="125")
        self.assertEqual(self.state().available, D("94000"))

    def test_taka_spending_comes_off_the_taka_part(self):
        self.convert("50")
        self.spend("10000")
        self.assertEqual(self.state().available, D("84000"))

    def test_back_to_taka_frees_the_taka_part_again(self):
        self.convert("50")
        self.spend_usd("30")
        self.convert("20", back=True)
        st = self.state()
        self.assertEqual(st.available, D("96400"))
        self.assertEqual((st.usd.have, st.usd.held, st.usd.free), (D("30"), D("3600"), D("0")))

    def test_back_at_the_rate_they_were_converted_at_on_average(self):
        self.convert("50", rate="120")
        self.convert("50", rate="130")
        m = self.convert("50", back=True)
        st = self.state()
        self.assertEqual(st.usd.held, D("6250"))                      # 12,500 for $100 → $50 back frees 6,250
        self.assertEqual(sv.move_taka(self.card, m), D("6250"))
        self.convert("50", back=True)
        self.assertEqual((self.state().usd.have, self.state().usd.held), (0, 0))     # nothing left over

    def test_paying_the_dollars_frees_the_dollar_part(self):
        self.convert("50")
        self.spend_usd("50")
        self.assertEqual(self.state().usd.free, 0)
        CardEntry.objects.create(card=self.card, kind="pay", usd=D("50"), usd_rate=D("120"), amount=D("6000"), date=self.today)
        st = self.state()
        self.assertEqual((st.usd.free, st.owed, st.available), (D("50"), 0, D("94000")))

    def test_a_card_with_a_fixed_dollar_limit_is_unchanged(self):
        self.card.usd_convert, self.card.usd_limit = False, D("500")
        self.card.save()
        self.spend_usd("30")
        st = self.state()
        self.assertEqual((st.available, st.usd.free, st.held), (D("96400"), D("470"), 0))


class BuyingInDollarsTests(Base):
    def test_no_dollars_converted_nothing_can_be_bought_in_dollars(self):
        r = self.post_spend(currency="usd", usd="10")
        self.assertEqual(r.status_code, 200)
        self.assertIn("No dollars are on the dollar part", str(r.context["form"].errors["usd"]))
        self.assertFalse(CardEntry.objects.exists())

    def test_more_than_converted_says_how_much_more_to_convert(self):
        self.convert("50")
        r = self.post_spend(currency="usd", usd="60")
        self.assertIn("Convert $10 more to dollars first", str(r.context["form"].errors["usd"]))

    def test_within_what_was_converted_it_fits_even_when_the_taka_part_is_full(self):
        self.convert("50")
        self.spend("94000")
        self.assertEqual(self.state().available, 0)
        r = self.post_spend(currency="usd", usd="50")
        self.assertEqual(r.status_code, 302, r.context and r.context["form"].errors)

    def test_taka_spending_cant_use_the_taka_set_aside_for_dollars(self):
        self.convert("50")
        r = self.post_spend(amount="95000")
        self.assertIn("94,000", str(r.context["form"].errors["amount"]))

    def test_dollars_bought_before_they_were_converted_dont_fit(self):
        self.convert("50", day=self.today - timedelta(days=2))
        r = self.post_spend(currency="usd", usd="10", date=(self.today - timedelta(days=5)).isoformat())
        self.assertIn("No dollars are on the dollar part", str(r.context["form"].errors["usd"]))

    def test_the_form_knows_the_card_converts_and_where_to(self):
        self.convert("50")
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]) + "?currency=usd")
        u = r.context["guide"]["usd"][str(self.card.pk)]
        self.assertEqual((u["convert"], u["room"], u["limit"]), (True, 50.0, 50.0))
        self.assertEqual(u["move"], reverse("card_usd_move", args=[self.card.pk]))


class ConvertFormTests(Base):
    def test_convert_and_come_back(self):
        back = reverse("card_entry_add", args=[self.card.pk, "spend"]) + "?currency=usd&usd=30"
        r = self.post_convert(usd="30", rate="120", next=back)
        self.assertRedirects(r, back, fetch_redirect_response=False)
        m = UsdMove.objects.get()
        self.assertEqual((m.direction, m.usd, m.rate), ("to_usd", D("30"), D("120")))

    def test_the_rate_left_empty_is_the_cards(self):
        self.post_convert(usd="10", rate="")
        self.assertEqual(UsdMove.objects.get().rate, D("120"))

    def test_the_page_fills_in_what_the_link_asks(self):
        r = self.client.get(reverse("card_usd_move", args=[self.card.pk]) + "?usd=25&direction=to_bdt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.context["guide"]["dir"], r.context["guide"]["usd"]), ("to_bdt", "25"))

    def test_not_more_than_the_taka_part_has(self):
        self.spend("97000")
        r = self.post_convert(usd="50")
        self.assertIn("Only ৳3,000 is free on the taka part", str(r.context["form"].errors["usd"]))
        self.assertFalse(UsdMove.objects.exists())

    def test_not_past_the_banks_cap(self):
        self.card.usd_limit = D("100")
        self.card.save()
        self.convert("80")
        r = self.post_convert(usd="30")
        self.assertIn("$20 more fits", str(r.context["form"].errors["usd"]))

    def test_only_unspent_dollars_go_back(self):
        self.convert("50")
        self.spend_usd("30")
        r = self.post_convert(direction="to_bdt", usd="30")
        self.assertIn("Only $20 on the dollar part", str(r.context["form"].errors["usd"]))
        self.post_convert(direction="to_bdt", usd="20")
        self.assertEqual(UsdMove.objects.filter(direction="to_bdt").get().rate, None)

    def test_not_in_the_future(self):
        r = self.post_convert(usd="10", date=(self.today + timedelta(days=1)).isoformat())
        self.assertIn("date", r.context["form"].errors)

    def test_editing_counts_without_its_old_amount(self):
        m = self.convert("50")
        self.spend_usd("40")
        url = reverse("card_usd_move_edit", args=[m.pk])
        r = self.client.post(url, {"direction": "to_usd", "usd": "30", "rate": "120", "date": self.today.isoformat()})
        self.assertIn("already spent", str(r.context["form"].errors["usd"]))      # $40 is spent: it can't go down to $30
        r = self.client.post(url, {"direction": "to_usd", "usd": "50", "rate": "120", "date": (self.today + timedelta(days=0)).isoformat()})
        self.client.post(url, {"direction": "to_usd", "usd": "45", "rate": "120", "date": self.today.isoformat()})
        self.assertEqual(UsdMove.objects.get().usd, D("45"))

    def test_a_card_without_conversion_goes_to_its_settings(self):
        self.card.usd_convert = False
        self.card.save()
        r = self.client.get(reverse("card_usd_move", args=[self.card.pk]))
        self.assertRedirects(r, reverse("card_edit", args=[self.card.pk]) + "#usd_limit-group", fetch_redirect_response=False)

    def test_someone_elses_conversion_is_not_found(self):
        other = User.objects.create_user("other", "o@example.com", PW)
        c = Card.objects.create(user=other, name="Theirs", statement_day=5, due_day=25, usd_rate=D("120"), usd_convert=True)
        m = UsdMove.objects.create(card=c, usd=D("5"), rate=D("120"))
        self.assertEqual(self.client.get(reverse("card_usd_move_edit", args=[m.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("card_usd_move_delete", args=[m.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("card_usd_move", args=[c.pk])).status_code, 404)


class DeleteTests(Base):
    def test_spent_dollars_keep_their_conversion(self):
        m = self.convert("50")
        self.spend_usd("30")
        r = self.client.post(reverse("card_usd_move_delete", args=[m.pk]), follow=True)
        self.assertTrue(UsdMove.objects.filter(pk=m.pk).exists())
        self.assertContains(r, "already spent")

    def test_an_unused_one_goes(self):
        m = self.convert("50")
        self.client.post(reverse("card_usd_move_delete", args=[m.pk]))
        self.assertFalse(UsdMove.objects.exists())
        self.assertEqual(self.state().available, D("100000"))

    def test_a_back_to_taka_whose_taka_was_used_stays(self):
        self.convert("50")
        m = self.convert("50", back=True)
        self.spend("100000")
        self.client.post(reverse("card_usd_move_delete", args=[m.pk]))
        self.assertTrue(UsdMove.objects.filter(pk=m.pk).exists())


class PagesTests(Base):
    def test_the_card_shows_both_parts_and_the_conversions(self):
        self.convert("50", day=self.today - timedelta(days=1))
        self.spend_usd("30")
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "Taka part")
        self.assertContains(r, "৳94,000")
        self.assertContains(r, "$20")
        self.assertContains(r, "Conversions")
        self.assertContains(r, reverse("card_usd_move_edit", args=[UsdMove.objects.get().pk]))
        self.assertContains(r, "Convert taka ⇄ dollars")

    def test_no_dollars_yet_says_so(self):
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "No dollars here yet")
        self.assertNotContains(r, "?currency=usd\" class=\"btn btn-secondary\"")      # no "Bought in dollars" with $0

    def test_in_bangla(self):
        self.convert("50")
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("card_detail", args=[self.card.pk]), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "টাকার অংশ")
        self.assertContains(r, "রূপান্তরগুলো")
        r = self.client.get(reverse("card_usd_move", args=[self.card.pk]), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "লিমিট রূপান্তর")

    def test_the_card_form_needs_the_rate_to_convert(self):
        c = Card.objects.create(user=self.me, name="New", statement_day=5, due_day=25)
        r = self.client.post(reverse("card_edit", args=[c.pk]), {"name": "New", "statement_day": 5, "due_day": 25, "usd_convert": "on",
                                                                  "opening_date": self.today.isoformat(), "color": "blue"})
        self.assertIn("usd_rate", r.context["form"].errors)

    def test_the_dollar_alert_says_convert_more(self):
        self.convert("50")
        self.spend_usd("45")
        with override("en"):
            a = next(x for x in al.build(self.me, self.today) if x.key.startswith("usd:"))
        self.assertIn("Convert more taka to dollars", a.text)
