"""Paid a merchant by card, nothing written after it: "Did Rahim give you the money?" (open_money.py) — its answers, what
each does to the pay plan, money back that's in no wallet ("given at home, or used"), and the plan's word when the wallets are
short but every bill is covered."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile
from apps.wallets.services import balances

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import Merchant, MerchantReturn
from .test_plan_cycle import CycleBase


class OpenBase(CycleBase):
    """12 Dec: ৳1,40,000 to Rahim by City Amex (cut 0%). It's on the 5 Jan bill, to pay by the 25th. Today is the 16th."""

    def setUp(self):
        super().setUp()
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=0)
        self.set_today(date(2026, 12, 12))
        self.add("merchant", self.city, merchant=self.rahim.pk, amount="140000", fee_rate="0")
        self.set_today(self.today)
        self.url = reverse("card_money_back", args=[self.rahim.pk])

    def answer(self, **data):
        return self.client.post(self.url, data, follow=True)

    def asked(self):
        got = self.client.get(reverse("card_plan")).context["money_back"]
        return got["rows"] if got else []

    def jan(self):
        return next(b for b in self.plan().bills if b.due == date(2027, 1, 25))


class AskedTests(OpenBase):
    def test_asked_on_the_three_pages_with_what_it_changes(self):
        for name in ("card_dashboard", "card_plan", "card_today"):
            r = self.client.get(reverse(name), {"part": "all"})
            self.assertContains(r, "Did Rahim give you the ৳1,40,000?", msg_prefix=name)
        (b,) = self.asked()
        self.assertEqual((b.amount, b.count, b.card, b.needed_by, b.guess), (D(140000), 1, self.city, date(2027, 1, 25), date(2026, 12, 13)))
        self.assertEqual((b.effect.bill.card, b.effect.more, b.effect.short), (self.city, D(140000), D(0)))

    def test_not_the_same_day_and_never_when_turned_off(self):
        self.set_today(date(2026, 12, 12))
        self.assertEqual(self.asked(), [])
        self.set_today(date(2026, 12, 13))
        self.assertEqual(len(self.asked()), 1)
        ServerSettings.objects.update_or_create(pk=1, defaults={"merchant_ask_days": 0})
        self.assertEqual(self.asked(), [])

    def test_the_bell_says_it_once(self):
        keys = [a.key for a in al.build(self.me, self.now) if a.key.startswith("back:")]
        self.assertEqual(keys, [f"back:{self.rahim.pk}:2026-12-12"])

    def test_used_at_home(self):
        self.assertEqual(self.jan().from_merchants, D(140000))
        before = balances(self.me)
        r = self.answer(answer="got", where="used", amount="140000", date="2026-12-13")
        self.assertContains(r, "used already")
        back = MerchantReturn.objects.get()
        self.assertEqual((back.wallet, back.amount, back.date, back.for_bills), (None, D(140000), date(2026, 12, 13), False))
        self.assertEqual(balances(self.me), before)
        b = self.jan()                      # ৳30,000 of December waits, ৳30,000 more comes in January; the other ৳80,000 through a card
        self.assertEqual((b.from_merchants, b.own, b.rolled, b.short), (D(0), D(60000), D(80000), D(0)))
        self.assertEqual(self.asked(), [])
        self.answer(answer="got", where="used", amount="140000", date="2026-12-13")         # a second tap
        self.assertEqual(MerchantReturn.objects.count(), 1)

    def test_in_a_wallet_kept_for_the_bill(self):
        self.answer(answer="got", where=str(self.bank.pk), keep="1", amount="100000", date="2026-12-14")
        back = MerchantReturn.objects.get()
        self.assertEqual((back.wallet, back.for_bills, back.for_card), (self.bank, True, None))          # whichever bill comes first
        self.assertEqual(balances(self.me)[self.bank.pk], D(100000))
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), D(40000))
        self.assertEqual([b.amount for b in self.asked()], [D(40000)])
        b = self.jan()
        self.assertEqual((b._sum("held"), b.from_merchants, b.own, b.rolled), (D(100000), D(40000), D(0), D(0)))

    def test_not_yet_is_asked_again(self):
        r = self.answer(answer="notyet")
        self.assertContains(r, "asked again on 19 Dec")
        self.assertEqual((self.asked(), MerchantReturn.objects.count()), ([], 0))
        self.set_today(date(2026, 12, 18))
        self.assertEqual(self.asked(), [])
        self.set_today(date(2026, 12, 19))
        (b,) = self.asked()
        self.assertEqual(b.key, f"back:{self.rahim.pk}:2026-12-12:2026-12-19")            # a new word in the bell
        self.answer(answer="notyet")
        self.add("merchant", self.ebl, merchant=self.rahim.pk, amount="5000", fee_rate="0")
        self.set_today(date(2026, 12, 20))
        self.assertEqual([b.amount for b in self.asked()], [D(5000)])                     # a newer payment is asked about on its own

    def test_they_keep_it_for_the_bill(self):
        self.answer(answer="hold")
        self.set_today(date(2027, 1, 21))
        self.assertEqual(self.asked(), [])
        self.set_today(date(2027, 1, 22))                                                 # three days before the 25th
        (b,) = self.asked()
        self.assertFalse(b.can_hold)

    def test_mistakes_save_nothing(self):
        ok = {"answer": "got", "where": "used", "amount": "140000", "date": "2026-12-13"}
        for bad in ({"amount": ""}, {"amount": "140001"}, {"date": "2026-12-11"}, {"date": "2026-12-17"}, {"date": "x"}, {"where": ""}, {"where": "9999"}):
            self.answer(**{**ok, **bad})
            self.assertEqual(MerchantReturn.objects.count(), 0, bad)

    def test_only_your_own_merchant(self):
        other = User.objects.create_user("other", password="Str0ng-pass-123")
        UserProfile.objects.get_or_create(user=other)
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url, {"answer": "got", "where": "used", "amount": "1", "date": "2026-12-13"}).status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 405)


class NoWalletTests(OpenBase):
    """The forms can say it too: money back that's in no wallet."""

    def test_with_the_card_payment(self):
        self.add("merchant", self.ebl, merchant=self.rahim.pk, amount="50000", fee_rate="0", then="back", then_wallet="used", then_amount="50000",
                 then_keep=str(self.city.pk))
        back = MerchantReturn.objects.get()
        self.assertEqual((back.wallet, back.amount, back.for_bills, back.for_card), (None, D(50000), False, None))
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), D(140000))

    def test_the_money_back_form(self):
        url = reverse("card_return_new")
        data = {"merchant": self.rahim.pk, "amount": "140000", "date": "2026-12-13", "keep": str(self.city.pk)}
        self.assertIn("wallet", self.client.post(url, data).context["form"].errors)       # nothing picked
        r = self.client.post(url, {**data, "wallet": "used"}, follow=True)
        self.assertNotContains(r, "into None")
        back = MerchantReturn.objects.get()
        self.assertEqual((back.wallet, back.for_bills), (None, False))
        edit = reverse("card_return_edit", args=[back.pk])
        self.assertEqual(self.client.get(edit).context["form"]["wallet"].value(), "used")
        self.client.post(edit, {**data, "wallet": self.bank.pk})
        back.refresh_from_db()
        self.assertEqual((back.wallet, back.for_card), (self.bank, self.city))
        self.assertNotContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), "into None")


class CoveredTests(CycleBase):
    def test_the_plan_covers_what_the_wallets_dont(self):
        self.take_cash()
        self.set_today(date(2026, 12, 20))
        MerchantReturn.objects.update(wallet=None)                                        # given at home: the wallets are empty
        got = {a.key.split(":")[0]: a for a in al.build(self.me, self.now) if a.key.split(":")[0] in ("short", "cover")}
        self.assertEqual(list(got), ["cover"])
        self.assertIn("৳30,000 from your own money", got["cover"].text)
        self.assertIn("UCB through Rahim, by", got["cover"].text)
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Your plan covers the bills due by 25 Dec.")
        UserProfile.objects.filter(user=self.me).update(card_plan={})                     # no monthly amount said: it can't know
        keys = {a.key.split(":")[0] for a in al.build(self.me, self.now)}
        self.assertIn("short", keys)
        self.assertNotIn("cover", keys)

    def test_not_when_a_bill_cant_be_paid(self):
        self.take_cash()
        MerchantReturn.objects.update(wallet=None)
        self.ucb.delete()
        self.ebl.delete()
        self.assertIsNone(pl.cover(self.plan(), date(2026, 12, 25)))


class TabsTests(OpenBase):
    def test_the_part_in_the_address_opens(self):
        url = reverse("card_plan")
        for ask, tab in (("", "do"), ("?tab=money", "money"), ("?tab=months", "months"), ("?tab=nonsense", "do"), (f"?try_card={self.city.pk}&try_amount=500", "ask")):
            self.assertEqual(self.client.get(url + ask).context["tab"], tab, ask)

    def test_amounts_to_start_with(self):
        self.answer(answer="got", where="used", amount="140000", date="2026-12-13")
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        r = self.client.get(reverse("card_plan"))
        self.assertTrue(r.context["picks"])
        for x in r.context["picks"]:
            self.assertEqual(x["plan"].monthly, x["amount"])
        self.client.post(reverse("card_plan"), {"monthly": str(r.context["picks"][0]["amount"])})
        self.assertEqual(self.client.get(reverse("card_plan")).context["picks"], [])
