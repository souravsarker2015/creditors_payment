"""No card ever goes over its limit (cards/guard.py) — adding, changing, moving, deleting, Undo, “Not yet”, an EMI's fee —
with the cards as they're really used: ৳2 lakh, ৳3 lakh and ৳2 lakh, turned round through a merchant."""
import random
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.urls import reverse

from apps.trash.models import DeletedItem
from apps.wallets.models import Wallet

from .. import guard
from .. import services as sv
from ..models import Card, CardEntry, EmiPlan, Merchant, MerchantReturn
from .test_care import Base

LAKH = D("100000")


class ThreeCards(Base):
    look = True              # open the page after saving too

    def setUp(self):
        super().setUp()
        self.a = self.make("City Amex", limit=2 * LAKH)
        self.b = self.make("EBL Visa", limit=3 * LAKH, statement_day=12, due_day=2)
        self.c = self.make("UCB", limit=2 * LAKH, statement_day=20, due_day=10)
        self.cards = [self.a, self.b, self.c]
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("0"))
        self.bank = Wallet.objects.create(user=self.me, name="Visa debit", kind="bank", opening_date=date(2026, 1, 1), opening_balance=5 * LAKH)
        self.home = Wallet.objects.create(user=self.me, name="Home cash", kind="cash", opening_date=date(2026, 1, 1))

    def day(self, ago):
        return (self.today - timedelta(days=ago)).isoformat()

    def add(self, kind, card, amount, ago=0, **data):
        return self.client.post(reverse("card_entry_add", args=[card.pk, kind]), {"card": card.pk, "amount": str(amount), "date": self.day(ago), **data}, follow=self.look)

    def swipe(self, card, amount, ago=0, **data):
        """The merchant's QR, by card."""
        return self.add("merchant", card, amount, ago, merchant=self.rahim.pk, fee_rate="0", **data)

    def owed(self, card):
        return sv.card_state(Card.objects.get(pk=card.pk), self.today).owed

    def said(self, r):
        return " ".join(str(m) for m in r.context["messages"])


class CycleTests(ThreeCards):
    def test_card_to_merchant_to_home_then_next_month_from_the_others(self):
        # City's whole ৳2 lakh to Rahim; he hands it over and it goes home
        self.swipe(self.a, 2 * LAKH, 30, then="back", then_wallet=self.home.pk)
        self.assertEqual((self.owed(self.a), sv.merchant_owed(self.rahim, self.today)), (2 * LAKH, 0))
        self.assertEqual(MerchantReturn.objects.get().wallet, self.home)
        self.assertContains(self.swipe(self.a, 1, 29), "already at its limit")                  # not a taka more
        # next month: EBL pays Rahim ৳1.5 lakh and he pays City's bill with it; ৳30,000 is salary by Visa debit; UCB does the rest
        self.swipe(self.b, 150000, 6, then="bill", then_card=self.a.pk)
        self.add("pay", self.a, 30000, 5, source="wallet", wallet=self.bank.pk, route="direct")
        self.add("pay", self.a, 20000, 5, source="card", from_card=self.c.pk)
        self.assertEqual([self.owed(x) for x in self.cards], [0, D(150000), D(20000)])
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), 0)
        self.assertEqual(sv.card_state(self.a, self.today).available, 2 * LAKH)                # free again, for the next round
        self.swipe(self.a, 2 * LAKH, 1)
        self.assertEqual(self.owed(self.a), 2 * LAKH)

    def test_the_merchant_pays_it_before_giving_anything_back(self):
        self.swipe(self.a, 2 * LAKH, 10)
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), 2 * LAKH)
        self.add("pay", self.a, 2 * LAKH, 3, source="merchant", merchant=self.rahim.pk)
        self.assertEqual((self.owed(self.a), sv.merchant_owed(self.rahim, self.today)), (0, 0))

    def test_another_card_pays_only_as_far_as_its_own_limit(self):
        self.swipe(self.b, 3 * LAKH, 20)
        self.swipe(self.a, 150000, 10)
        self.assertContains(self.add("pay", self.b, 60000, 1, source="card", from_card=self.a.pk), "Only ৳50,000 is free on City Amex")
        self.assertEqual(self.owed(self.b), 3 * LAKH)
        self.add("pay", self.b, 50000, 1, source="card", from_card=self.a.pk)
        self.assertEqual((self.owed(self.a), self.owed(self.b)), (2 * LAKH, D(250000)))


class NothingGetsRoundIt(ThreeCards):
    def setUp(self):
        super().setUp()
        self.swipe(self.a, 2 * LAKH, 40)
        self.add("pay", self.a, 2 * LAKH, 20, source="merchant", merchant=self.rahim.pk)
        self.swipe(self.a, 2 * LAKH, 5)
        self.pay = CardEntry.objects.get(kind="pay")
        self.last = CardEntry.objects.filter(kind="merchant").order_by("-date").first()

    def still(self):
        self.pay.refresh_from_db()
        self.assertEqual((self.pay.amount, self.pay.card, self.pay.date), (2 * LAKH, self.a, self.today - timedelta(days=20)))
        self.assertEqual(self.owed(self.a), 2 * LAKH)

    def edit(self, **data):
        return self.client.post(reverse("card_entry_edit", args=[self.pay.pk]), {
            "card": self.a.pk, "source": "merchant", "merchant": self.rahim.pk, "amount": "200000", "date": self.pay.date.isoformat(), **data}, follow=True)

    def test_a_payment_the_next_purchase_needed_isnt_deleted(self):
        r = self.client.post(reverse("card_entry_delete", args=[self.pay.pk]), follow=True)
        self.assertIn("City Amex would go ৳2,00,000 over its limit of ৳2,00,000", self.said(r))
        self.assertFalse(DeletedItem.objects.exists())
        self.still()

    def test_nor_made_smaller_moved_to_another_card_or_to_a_later_day(self):
        for change, over in (({"amount": "150000"}, "৳50,000"), ({"card": self.b.pk}, "৳2,00,000"), ({"date": self.day(1)}, "৳2,00,000")):
            r = self.edit(**change)
            self.assertContains(r, f"City Amex would go {over} over its limit")
            self.still()
        self.edit(date=self.day(10), note="by bKash")                       # still before the next purchase: fine
        self.pay.refresh_from_db()
        self.assertEqual((self.pay.date, self.pay.note), (self.today - timedelta(days=10), "by bKash"))

    def test_not_yet_about_a_payment_whose_room_is_used(self):
        r = self.client.post(reverse("card_merchant_ask", args=[self.pay.pk]), {"answer": "notyet"}, follow=True)
        self.assertIn("Nothing was changed", self.said(r))
        r = self.client.post(reverse("card_merchant_ask", args=[self.pay.pk]), {"answer": "late", "date": self.day(2)}, follow=True)
        self.assertIn("Nothing was changed", self.said(r))
        self.still()

    def test_undo_when_the_room_has_been_used_since(self):
        self.client.post(reverse("card_entry_delete", args=[self.last.pk]))
        self.add("spend", self.a, 150000)
        item = DeletedItem.objects.get()
        r = self.client.post(reverse("trash_restore", args=[item.pk]), follow=True)
        self.assertIn("Not put back: its room on City Amex has been used since, so the card would go ৳1,50,000 over its limit", self.said(r))
        self.assertEqual(self.owed(self.a), D(150000))
        self.add("pay", self.a, 150000, source="wallet", wallet=self.bank.pk, route="direct")        # paid down: now it fits
        self.client.post(reverse("trash_restore", args=[item.pk]))
        self.assertEqual(self.owed(self.a), 2 * LAKH)
        self.assertFalse(DeletedItem.objects.exists())

    def test_a_deleted_card_comes_back_whole(self):
        self.client.post(reverse("card_delete", args=[self.a.pk]))
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.still()

    def test_an_emi_needs_room_for_its_fee(self):
        data = {"card": self.a.pk, "title": "Laptop", "amount": "50000", "months": "12", "rate": "0", "fee": "500", "start": self.day(0)}
        r = self.client.post(reverse("card_emi_add", args=[self.a.pk]), data)
        self.assertContains(r, "City Amex would go ৳500 over its limit")
        self.assertFalse(EmiPlan.objects.exists())
        self.client.post(reverse("card_emi_add", args=[self.a.pk]), {**data, "fee": "0"})
        self.assertTrue(EmiPlan.objects.exists())

    def test_the_banks_own_charge_is_kept_with_a_warning_and_can_be_put_right(self):
        r = self.add("charge", self.a, 575, charge_type="late")
        self.assertIn("City Amex is now ৳575 over its limit. Pay at least that much", self.said(r))
        self.assertIsNone(guard.without(CardEntry.objects.get(kind="charge")))         # it can still be deleted…
        self.assertIsNone(guard.without(self.last))
        self.add("pay", self.a, 100, source="wallet", wallet=self.bank.pk, route="direct")                   # …and paid down bit by bit
        self.assertEqual(self.owed(self.a), 2 * LAKH + 475)

    def test_already_owed_more_than_the_limit_is_a_typing_mistake(self):
        r = self.client.post(reverse("card_create"), {"name": "New", "limit": "200000", "statement_day": "5", "due_day": "20", "bill_covers": "before",
                                                     "opening_balance": "2000000", "opening_date": self.day(0)})
        self.assertContains(r, "That&#x27;s more than the card&#x27;s limit")

    def test_two_saves_at_once_only_the_one_that_fits(self):
        """The room is taken between the form's check and the save."""
        from .. import forms

        self.add("pay", self.a, 100000, source="wallet", wallet=self.bank.pk, route="direct")
        real, seen = forms.over_limit, []

        def before_the_other_save(*args, **kwargs):
            seen.append(1)
            return None if len(seen) == 1 else real(*args, **kwargs)

        with mock.patch.object(forms, "over_limit", before_the_other_save):
            r = self.add("spend", self.a, 100001)
        self.assertContains(r, "Only ৳1,00,000 is free on City Amex")
        self.assertEqual(self.owed(self.a), LAKH)


class AnythingAtAll(ThreeCards):
    look = False

    def test_hundreds_of_changes_at_random(self):
        """Whatever is added, changed, deleted or undone, in whatever order: after each one, every card is within its limit — on every day."""
        rnd = random.Random(41)
        done = {"ok": 0, "refused": 0}

        def step():
            card, other = rnd.sample(self.cards, 2)
            amount, ago = rnd.choice((5000, 40000, 90000, 150000, 200000, 300000)), rnd.randint(0, 60)
            entries = list(CardEntry.objects.filter(card__user=self.me))
            e = rnd.choice(entries) if entries else None
            what = rnd.choice(("swipe", "swipe", "spend", "pay", "pay", "paycard", "merchantpays", "edit", "delete", "undo", "notyet"))
            if what == "swipe":
                self.swipe(card, amount, ago, **rnd.choice(({}, {"then": "bill", "then_card": other.pk}, {"then": "back", "then_wallet": self.home.pk})))
            elif what == "spend":
                self.add("spend", card, amount, ago)
            elif what == "pay":
                self.add("pay", card, amount, ago, source="wallet", wallet=self.bank.pk, route="direct")
            elif what == "paycard":
                self.add("pay", card, amount, ago, source="card", from_card=other.pk)
            elif what == "merchantpays":
                self.add("pay", card, amount, ago, source="merchant", merchant=self.rahim.pk)
            elif what == "undo":
                item = DeletedItem.objects.order_by("?").first()
                if item:
                    self.client.post(reverse("trash_restore", args=[item.pk]))
            elif e is None:
                return
            elif what == "delete":
                self.client.post(reverse("card_entry_delete", args=[e.pk]))
            elif what == "notyet" and e.kind == "pay" and e.route == "merchant":
                self.client.post(reverse("card_merchant_ask", args=[e.pk]), {"answer": "notyet"})
            elif what == "edit":
                self.client.post(reverse("card_entry_edit", args=[e.pk]), {
                    "card": card.pk, "amount": str(amount), "date": self.day(ago), "merchant": self.rahim.pk, "fee_rate": "0", "wallet": self.bank.pk,
                    "source": {"card": "card", "merchant": "merchant"}.get(e.route, "wallet"), "from_card": other.pk, "route": "direct"})

        for n in range(200):
            before = list(CardEntry.objects.order_by("pk").values_list("pk", "card", "amount", "date", "from_card"))
            step()
            now = list(CardEntry.objects.order_by("pk").values_list("pk", "card", "amount", "date", "from_card"))
            done["ok" if now != before else "refused"] += 1
            for c in Card.objects.filter(pk__in=[x.pk for x in self.cards]):
                free, _usd = guard._free(c, date(2026, 1, 1))
                self.assertGreaterEqual(free, 0, f"step {n}: {c} over")
        self.assertGreater(done["ok"], 50)
        self.assertGreater(done["refused"], 25)
