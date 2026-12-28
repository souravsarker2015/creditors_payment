"""More for dollar spending: the bank's fee on dollar purchases (Card.usd_fee_rate), a word when converted dollars sit
unused, and the yearly dollar quota on the passport (UsdQuota) that all cards share."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from apps.cards import alerts as al

from .. import services as sv
from ..models import Card, CardEntry, ChargeType, UsdMove, UsdQuota

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.start = self.today - timedelta(days=60)
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="City Amex", statement_day=5, due_day=25, limit=D("100000"), usd_limit=D("500"),
                                        usd_rate=D("120"), usd_fee_rate=D("2"), opening_date=self.start)

    def buy(self, card=None, **data):
        card = card or self.card
        data = {"card": card.pk, "currency": "usd", "usd_rate": "120", "date": self.today.isoformat(), "add_fee": "on", **data}
        return self.client.post(reverse("card_entry_add", args=[card.pk, "spend"]), data)

    def spend_usd(self, usd, day=None, card=None, kind="spend"):
        return CardEntry.objects.create(card=card or self.card, kind=kind, usd=D(usd), usd_rate=D("120"),
                                        amount=(D(usd) * 120).quantize(D("0.01")), date=day or self.today)


class FeeTests(Base):
    def test_the_fee_is_added_as_its_own_charge_in_dollars(self):
        r = self.buy(usd="30", note="Netflix")
        self.assertEqual(r.status_code, 302)
        buy, fee = CardEntry.objects.get(kind="spend"), CardEntry.objects.get(kind="charge")
        self.assertEqual((buy.usd, buy.amount), (D("30"), D("3600")))
        self.assertEqual((fee.charge_type, fee.usd, fee.amount, fee.date), (ChargeType.FOREIGN, D("0.60"), D("72"), buy.date))
        self.assertIn("2% on $30", fee.note)
        self.assertIn("Netflix", fee.note)
        st = sv.card_state(Card.objects.get(pk=self.card.pk), self.today)
        self.assertEqual(st.usd.owed, D("30.60"))
        self.assertEqual(st.costs.foreign, D("72"))
        self.assertIn(("Foreign purchase fees", D("72")), [(str(a), b) for a, b in st.costs.rows()])

    def test_unticked_no_fee(self):
        self.buy(usd="30", add_fee="")
        self.assertFalse(CardEntry.objects.filter(kind="charge").exists())

    def test_a_card_without_a_fee_has_no_box(self):
        self.card.usd_fee_rate = None
        self.card.save()
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]))
        self.assertNotIn("add_fee", r.context["form"].fields)
        self.buy(usd="30")
        self.assertEqual(CardEntry.objects.count(), 1)

    def test_taka_purchases_have_no_fee(self):
        self.client.post(reverse("card_entry_add", args=[self.card.pk, "spend"]),
                         {"card": self.card.pk, "currency": "bdt", "amount": "500", "date": self.today.isoformat(), "add_fee": "on"})
        self.assertEqual(CardEntry.objects.count(), 1)

    def test_editing_a_purchase_adds_no_fee(self):
        self.buy(usd="30")
        e = CardEntry.objects.get(kind="spend")
        r = self.client.get(reverse("card_entry_edit", args=[e.pk]))
        self.assertNotIn("add_fee", r.context["form"].fields)

    def test_the_fee_counts_against_the_dollar_limit(self):
        self.spend_usd("480")                                       # $20 left of $500
        r = self.buy(usd="20")                                      # $20 + $0.40 fee
        self.assertIn("$0.40", str(r.context["form"].errors["usd"]))
        self.assertEqual(CardEntry.objects.count(), 1)
        self.buy(usd="19.60")                                       # $19.60 + $0.39 = $19.99
        self.assertEqual(CardEntry.objects.count(), 3)

    def test_on_a_card_you_convert_on_the_fee_needs_dollars_too(self):
        Card.objects.filter(pk=self.card.pk).update(usd_convert=True, usd_limit=None)
        self.card.refresh_from_db()
        UsdMove.objects.create(card=self.card, usd=D("30"), rate=D("120"), date=self.today)
        r = self.buy(usd="30")
        self.assertEqual(r.status_code, 200)                        # $30.60 needed, $30 there
        self.buy(usd="29")                                          # $29 + $0.58
        self.assertEqual(sv.usd_state(self.card, self.today).free, D("0.42"))
        st = sv.card_state(self.card, self.today)
        self.assertEqual(st.available, D("96400"))                  # the fee came out of the converted dollars

    def test_the_page_knows_the_fee(self):
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]) + "?currency=usd")
        g = r.context["guide"]
        self.assertEqual(g["usd"][str(self.card.pk)]["fee"], 2.0)
        self.assertTrue(g["addFee"])
        self.assertContains(r, 'name="add_fee"')

    def test_the_card_form_takes_the_fee(self):
        r = self.client.post(reverse("card_edit", args=[self.card.pk]), {
            "name": "City Amex", "statement_day": 5, "due_day": 25, "limit": "100000", "usd_rate": "120", "usd_limit": "500",
            "usd_fee_rate": "1.5", "opening_balance": "0", "opening_date": self.start.isoformat(), "color": "blue", "bill_covers": "before"})
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.assertEqual(Card.objects.get(pk=self.card.pk).usd_fee_rate, D("1.5"))


class IdleDollarsTests(Base):
    def setUp(self):
        super().setUp()
        Card.objects.filter(pk=self.card.pk).update(usd_convert=True, usd_limit=None, usd_fee_rate=None)
        self.card.refresh_from_db()
        UsdMove.objects.create(card=self.card, usd=D("50"), rate=D("120"), date=self.today - timedelta(days=20))

    def test_dollars_unused_for_a_while_are_flagged(self):
        idle = sv.idle_usd(self.card, self.today)
        self.assertEqual((idle["usd"], idle["taka"], idle["days"]), (D("50"), D("6000"), 20))
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "Convert $50 back to taka")
        self.assertContains(r, "?direction=to_bdt&amp;usd=50")
        a = [x for x in al.build(self.me, self.today) if x.key.startswith("idle:")]
        self.assertEqual(len(a), 1)
        self.assertIn("$50 unspent for 20 days", a[0].title)

    def test_recent_dollar_spending_is_not_idle(self):
        self.spend_usd("10", day=self.today - timedelta(days=3))
        self.assertIsNone(sv.idle_usd(self.card, self.today))

    def test_all_spent_is_not_idle(self):
        self.spend_usd("50", day=self.today - timedelta(days=19))
        self.assertIsNone(sv.idle_usd(self.card, self.today))

    def test_a_fresh_conversion_is_not_idle(self):
        UsdMove.objects.all().update(date=self.today - timedelta(days=5))
        self.assertIsNone(sv.idle_usd(self.card, self.today))


class QuotaTests(Base):
    def setUp(self):
        super().setUp()
        self.other = Card.objects.create(user=self.me, name="EBL Visa", statement_day=10, due_day=1, limit=D("200000"), usd_rate=D("120"),
                                         opening_date=self.start)

    def test_all_cards_count_this_year_only(self):
        UsdQuota.objects.create(user=self.me, usd=D("12000"))
        self.spend_usd("100")
        self.spend_usd("50", card=self.other)
        self.spend_usd("5", kind="charge")
        self.spend_usd("20", kind="refund")
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("900"), date=self.today)            # taka: not counted
        CardEntry.objects.create(card=self.card, kind="spend", usd=D("999"), usd_rate=D("120"), amount=D("119880"),
                                 date=date(self.today.year - 1, 12, 31))                                    # last year
        q = sv.quota_state(self.me, self.today)
        self.assertEqual(q.spent, D("135"))
        self.assertEqual(q.left, D("11865"))
        self.assertEqual([(c.name, v) for c, v in q.cards], [("City Amex", D("85")), ("EBL Visa", D("50"))])

    def test_set_change_and_remove_the_quota(self):
        url = reverse("card_usd_quota")
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {"usd": "12000"})
        self.assertRedirects(r, reverse("card_dashboard"), fetch_redirect_response=False)
        self.assertEqual(UsdQuota.objects.get(user=self.me).usd, D("12000"))
        self.client.post(url, {"usd": "6000"})
        self.assertEqual(UsdQuota.objects.get(user=self.me).usd, D("6000"))
        self.client.post(url, {"remove": "1"})
        self.assertFalse(UsdQuota.objects.exists())

    def test_the_dashboard_shows_it(self):
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Set the yearly quota")                     # a dollar card, no quota yet
        UsdQuota.objects.create(user=self.me, usd=D("1000"))
        self.spend_usd("250")
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Yearly dollar quota")
        self.assertContains(r, "$750")

    def test_no_dollar_card_no_panel(self):
        Card.objects.update(usd_rate=None, usd_limit=None)
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertIsNone(r.context["quota"])

    def test_nearly_used_up_warns(self):
        UsdQuota.objects.create(user=self.me, usd=D("100"))
        self.spend_usd("85")
        a = [x for x in al.build(self.me, self.today) if x.key.startswith("quota:")]
        self.assertEqual((len(a), a[0].level), (1, "info"))
        self.spend_usd("20", card=self.other)
        a = [x for x in al.build(self.me, self.today) if x.key.startswith("quota:")]
        self.assertEqual(a[0].level, "warn")
        self.assertIn("used up", a[0].title)

    def test_the_purchase_page_knows_whats_left(self):
        UsdQuota.objects.create(user=self.me, usd=D("1000"))
        self.spend_usd("100")
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]) + "?currency=usd")
        self.assertEqual(r.context["guide"]["quotaLeft"], 900.0)

    def test_over_the_quota_still_saves_with_a_warning(self):
        UsdQuota.objects.create(user=self.me, usd=D("100"))
        self.card.usd_fee_rate = None
        self.card.save()
        r = self.buy(usd="120")
        self.assertEqual(r.status_code, 302)                              # the bank decides: the app only warns
        msgs = [str(m) for m in r.wsgi_request._messages]
        self.assertTrue(any("used up" in m for m in msgs), msgs)

    def test_bangla(self):
        UsdQuota.objects.create(user=self.me, usd=D("12000"))
        with override("bn"):
            self.client.cookies["django_language"] = "bn"
            r = self.client.get(reverse("card_usd_quota"), HTTP_ACCEPT_LANGUAGE="bn")
            self.assertContains(r, "বছরের ডলার কোটা")
            r = self.client.get(reverse("card_dashboard"), {"part": "all"}, HTTP_ACCEPT_LANGUAGE="bn")
            self.assertEqual(r.status_code, 200)
