"""This month's card shopping against the usual month, or an amount of your own (shop_limit.py)."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile

from .. import alerts as al
from .. import services as sv
from .. import shop_limit as sh
from ..models import CardEntry, CardRepeat
from .test_plan_cycle import CycleBase


class ShopTests(CycleBase):
    """Bought: ৳1,500 on the 2nd, 10th, 18th and 26th of Sep, Oct and Nov. The 90 days to 30 Nov (from 2 Sep) have all 12:
    18,000 × 30 / 90 = ৳6,000 a month. Today is 16 Dec: 16 days to go, today included."""

    def setUp(self):
        super().setUp()
        CardEntry.objects.bulk_create([CardEntry(card=self.city, kind="spend", amount=D(1500), date=date(2026, m, d)) for m in (9, 10, 11) for d in (2, 10, 18, 26)])

    def data(self):
        return UserProfile.objects.get(user=self.me).card_plan

    def shop(self):
        return sh.month(self.me, sv.states(self.me, self.now), self.now, self.data())

    def words(self):
        return [a for a in al.build(self.me, self.now) if a.key.startswith("shop:")]

    def buy(self, amount, **kw):
        r = self.client.post(reverse("card_entry_add", args=[self.city.pk, "spend"]), {"card": self.city.pk, "amount": amount, "date": self.now.isoformat(), **kw}, follow=True)
        return [str(m) for m in r.context["messages"]]

    def set(self, **data):
        return self.client.post(reverse("card_plan"), {"action": "shop", **data}, follow=True)

    def test_the_usual_month_isnt_moved_by_this_one(self):
        s = self.shop()
        self.assertEqual((s.limit, s.source, s.spent, s.days, s.left, s.a_day), (D(6000), "usual", 0, 16, D(6000), D(370)))
        self.buy("2000")
        s = self.shop()
        self.assertEqual((s.limit, s.spent, s.left, s.a_day, s.state), (D(6000), D(2000), D(4000), D(250), ""))

    def test_said_when_well_above_the_usual(self):
        self.assertEqual([m for m in self.buy("6900") if "usual" in m], [])                  # 15% above: an ordinary month
        self.assertEqual(self.words(), [])
        said = [m for m in self.buy("500") if "usual" in m]                                  # 7,400: 23% above
        self.assertEqual(said, ["Card shopping is ৳1,400 above your usual month. ৳7,400 so far this month; you usually buy about ৳6,000. "
                                "What you buy now comes on the next card bill, so keep it to what you can pay back."])
        self.assertEqual([a.key for a in self.words()], ["shop:2026-12:over"])
        self.assertEqual([m for m in self.buy("100") if "usual" in m], [])                   # said with the one before

    def test_your_own_amount_nearly_used_and_over(self):
        self.assertContains(self.set(amount="10000"), "Saved: you get a message when card shopping goes over ৳10,000 in a month.")
        self.buy("7900")
        self.assertEqual(self.words(), [])
        said = [m for m in self.buy("300") if "card shopping" in m]
        self.assertEqual(said, ["82% of this month's card shopping is used. ৳8,200 of ৳10,000, ৳1,800 left. ৳110 a day keeps you within it for the 16 days left."])
        self.assertEqual([(a.key, a.level) for a in self.words()], [("shop:2026-12:near:10000", "info")])
        self.buy("1800")                                                                     # exactly the amount isn't over it
        self.assertEqual((self.shop().over, self.shop().state), (0, "near"))
        said = [m for m in self.buy("1") if "Card shopping" in m]
        self.assertIn("Card shopping is ৳1 over your monthly amount", said[0])
        self.assertEqual([(a.key, a.level) for a in self.words()], [("shop:2026-12:over:10000", "warn")])
        ServerSettings.objects.update_or_create(pk=1, defaults={"shop_near": 0})
        self.set(amount="10500")
        self.assertEqual(self.words(), [])

    def test_the_amount_the_plan_counts(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "usual": {"amount": "9000"}})
        self.assertEqual((self.shop().limit, self.shop().source), (D(9000), "plan"))
        self.set(amount="7000")
        self.assertEqual((self.shop().limit, self.shop().source), (D(7000), "own"))
        self.assertEqual(self.data()["usual"], {"amount": "9000"})
        self.set(usual="1")
        self.assertEqual(self.shop().source, "plan")

    def test_a_phone_isnt_shopping_and_refunds_come_off(self):
        self.buy("60000")
        s = self.shop()
        self.assertEqual((s.spent, [e.amount for e in s.big]), (0, [D(60000)]))
        self.buy("3000")
        self.client.post(reverse("card_entry_add", args=[self.city.pk, "refund"]), {"card": self.city.pk, "amount": "1000", "date": self.now.isoformat()})
        self.assertEqual(self.shop().spent, D(2000))
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "The big one-off of ৳60,000 isn't counted.")

    def test_what_repeats_is_kept_for(self):
        CardRepeat.objects.create(card=self.city, name="Internet", amount=D(1200), day=28, start=date(2026, 12, 1))
        s = self.shop()
        self.assertEqual((s.coming, s.a_day), (D(1200), D(300)))                             # (6,000 − 1,200) / 16

    def test_no_words_when_turned_off(self):
        self.set(amount="1000")
        self.set(on="0")
        self.assertEqual([m for m in self.buy("5000") if "shopping" in m], [])
        self.assertEqual(self.words(), [])
        self.assertEqual(self.shop().limit, D(1000))                                         # the page still shows it
        self.set(on="1")
        self.assertEqual(len(self.words()), 1)

    def test_nothing_to_hold_it_against(self):
        CardEntry.objects.all().delete()
        self.assertIsNone(self.shop())
        self.assertNotContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), 'id="shop"')
        self.buy("500")
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Set an amount for the month")

    def test_wrong_amounts(self):
        for bad in ("", "abc", "-5", "0", "99999999999"):
            self.set(amount=bad)
            self.assertIsNone(sh.setting(self.data())[0], bad)
        self.assertEqual(sh.setting({"shop": "x"}), (None, False))
        self.assertEqual(sh.setting({"shop": {"limit": "nan"}}), (None, False))
