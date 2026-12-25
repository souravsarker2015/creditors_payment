"""The pay plan: a big amount through a wallet over some days, and a merchant's money kept for one card's bill."""
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from .. import alerts as al
from .. import held as hd
from .. import plan as pl
from .. import services as sv
from ..models import Card, CardEntry, MerchantReturn
from .test_plan_wallets import PlanBase, admin

ZERO = D(0)


class OverSomeDays(PlanBase):
    def setUp(self):
        super().setUp()
        admin(mfs_day_limit=25000)
        self.rule(self.bkash, "in", self.ucb, rate="0")
        self.rule(self.bkash, "bill", rate="0")

    def parts(self):
        return [x for x in self.plan().bills[0].parts if x.kind == "roll"]

    def test_the_rest_goes_another_day_and_says_so(self):
        a, b = sorted(self.parts(), key=lambda x: x.on)
        self.assertEqual({a.amount, b.amount}, {D("25000"), D("15000")})
        self.assertEqual((a.route, b.route, a.piece, b.piece, a.a_day), ("wallet", "wallet", (1, 2), (2, 2), D("25000")))
        self.assertGreater(b.on, a.on)
        self.assertLess(b.on, self.plan().bills[0].due)
        self.assertEqual(a.piece_text, "Part 1 of 2 — bKash takes ৳25,000 a day")
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "Part 1 of 2 — bKash takes ৳25,000 a day")
        self.assertContains(page, "over how many days?")

    def test_you_choose_how_many_days(self):
        url = reverse("card_plan")
        offer = self.client.get(url).context["purse"]["split"]
        self.assertEqual((offer["days"], offer["best"]), (3, 2))
        self.assertEqual([r["n"] for r in offer["rows"]], [1, 2, 3])
        self.assertGreater(offer["rows"][0]["cost"], offer["rows"][1]["cost"])
        r = self.client.post(url, {"action": "split", "days": "1", "to": "wallets"}, follow=True)
        self.assertContains(r, "in one day, or not at all")
        self.assertEqual([(x.route, x.amount) for x in self.parts()], [("wallet", D("25000")), ("merchant", D("15000"))])
        self.client.post(url, {"action": "split", "days": "2"})
        self.assertEqual(len([x for x in self.parts() if x.route == "wallet"]), 2)
        for bad in ("4", "99", "x", ""):
            self.client.post(url, {"action": "split", "days": bad})
            self.profile.refresh_from_db()
            self.assertEqual(self.profile.card_plan["split"], 2, bad)

    def test_no_choice_to_make_when_it_all_goes_in_one_day(self):
        admin(mfs_day_limit=100000)
        self.assertIsNone(self.client.get(reverse("card_plan")).context["purse"]["split"])
        self.assertEqual(len(self.parts()), 1)
        self.assertIsNone(self.parts()[0].piece)

    def test_the_reminder_and_the_calendar_say_which_part(self):
        p = self.plan()
        g = min((g for m in p.months for g in m.glance if g.piece), key=lambda g: g.on)
        got = al.plan_steps(self.me, g.on, sv.states(self.me, g.on), sv.merchant_rows(self.me, g.on), p)
        self.assertTrue(any("Part 1 of 2" in a.text for a in got), [a.text for a in got])
        self.assertIn("Part 1 of 2", self.client.get(reverse("card_calendar")).content.decode().replace("\r\n ", ""))


class KeptForABill(PlanBase):
    """Rahim hands over the money: kept for the EBL bill, the plan pays that bill with it."""

    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.card2, kind="merchant", merchant=self.rahim, amount=D("20300"), fee=D("300"), date=self.today)
        self.url = reverse("card_return_new")

    def back(self, **kw):
        return self.client.post(self.url, {"merchant": self.rahim.pk, "wallet": self.bank.pk, "amount": "20000", "date": self.today.isoformat(), **kw}, follow=True)

    def held(self):
        return [(b.card.pk, x.amount, x.wallet, x.kept) for b in self.plan().bills for x in b.parts if x.kind == "held"]

    def test_it_pays_that_bill_first(self):
        r = self.back(keep=self.card.pk)
        self.assertContains(r, "kept for the EBL Visa bill")
        b = MerchantReturn.objects.get()
        self.assertEqual((b.for_bills, b.for_card), (True, self.card))
        self.assertEqual(self.held(), [(self.card.pk, D("20000"), self.bank, True)])
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "is kept in <strong>City account</strong> for this", html=False)
        self.pay(self.card, self.bank, "20000", route="direct")
        self.assertEqual(self.held(), [])
        self.assertEqual(hd.card_money(self.me, self.today).own(self.today, self.today), 0)       # it came out of a card

    def test_left_alone_it_is_yours(self):
        self.back()
        self.assertFalse(MerchantReturn.objects.get().for_bills)
        self.assertEqual(self.held(), [])

    def test_kept_for_one_card_it_isnt_used_for_another(self):
        Card.objects.filter(pk=self.card2.pk).update(opening_balance=D("5000"))
        self.back(keep=self.card2.pk)
        self.assertNotIn(self.card.pk, {pk for pk, *_rest in self.held()})
        MerchantReturn.objects.update(for_card=None)                                                 # any bill: the first one
        self.assertEqual(self.held()[0][0], self.card.pk)

    def test_the_form_offers_the_bills_and_remembers(self):
        page = self.client.get(self.url, {"merchant": self.rahim.pk, "keep": self.card.pk})
        self.assertContains(page, f'value="{self.card.pk}" checked')
        self.assertContains(page, "The EBL Visa bill")
        self.back(keep=self.card.pk)
        b = MerchantReturn.objects.get()
        edit = reverse("card_return_edit", args=[b.pk])
        self.assertContains(self.client.get(edit), f'value="{self.card.pk}" checked')
        self.client.post(edit, {"merchant": self.rahim.pk, "wallet": self.bank.pk, "amount": "20000", "date": self.today.isoformat(), "keep": ""})
        b.refresh_from_db()
        self.assertEqual((b.for_bills, b.for_card), (False, None))

    def test_only_your_own_cards(self):
        theirs = Card.objects.create(user=self.other, name="Theirs", limit=D("1000"), statement_day=1, due_day=20)
        for bad in (theirs.pk, "abc", "0"):
            r = self.back(keep=bad)
            self.assertContains(r, "Pick the bill from the list.")
        self.assertFalse(MerchantReturn.objects.exists())

    def test_said_with_the_card_payment_itself(self):
        url = reverse("card_entry_add", args=[self.card2.pk, "merchant"])
        self.assertContains(self.client.get(url + f"?then=back&keep={self.card.pk}"), f'value="{self.card.pk}" checked')
        r = self.client.post(url, {"card": self.card2.pk, "merchant": self.rahim.pk, "amount": "5075", "fee_rate": "1.5", "fee": "75", "then": "back",
                                   "then_wallet": self.bank.pk, "then_amount": "5000", "then_keep": self.card.pk, "date": self.today.isoformat()}, follow=True)
        self.assertContains(r, "kept for the EBL Visa bill")
        self.assertEqual(MerchantReturn.objects.get().for_card, self.card)

    def test_ticked_again_after_it_was_for_something_else(self):
        self.back(keep=self.card.pk)
        self.client.post(reverse("card_plan"), {"action": "aside", "on": "1", "wallet": self.bank.pk})
        self.assertEqual(self.held(), [])
        b = MerchantReturn.objects.get()
        self.client.post(reverse("card_return_edit", args=[b.pk]), {"merchant": self.rahim.pk, "wallet": self.bank.pk, "amount": "20000",
                                                                    "date": self.today.isoformat(), "keep": self.card.pk})
        self.assertEqual(len(self.held()), 1)

    def test_no_reminder_until_the_bill_is_near(self):
        self.back(keep=self.card.pk)
        p, states, rows = self.plan(), sv.states(self.me, self.today), sv.merchant_rows(self.me, self.today)
        due = p.bills[0].due

        def said(day):
            return any(a.key.startswith("plan:held:") for a in al.plan_steps(self.me, day, states, rows, p))

        self.assertFalse(said(due - timedelta(days=al.KEPT_DAYS + 1)))
        self.assertTrue(said(due - timedelta(days=al.KEPT_DAYS)))

    def test_your_own_money_isnt_taken_from_it(self):
        """20,000 kept in the bank for the bill isn't offered as "your own money" for another part of it."""
        self.profile.card_plan = {"monthly": "15000"}
        self.profile.save()
        self.back(keep=self.card.pk)
        setup = pl.prepare(self.me, self.today)
        self.assertEqual(pl.balances_of(self.me, setup)[self.bank.pk], ZERO)
        plan = self.client.get(reverse("card_plan")).context["plan"]
        self.assertTrue(all(x.src is None or x.src.wallet != self.bank for b in plan.bills for x in b.parts if x.kind == "own"))


class CashKeptForABill(PlanBase):
    """Money straight out of a card, as cash or to a bank account: one tap keeps it for a bill."""

    def setUp(self):
        super().setUp()
        self.url = reverse("card_entry_add", args=[self.card2.pk, "cash"])

    def out(self, wallet=None, **kw):
        return self.client.post(self.url, {"card": self.card2.pk, "wallet": (wallet or self.bank).pk, "amount": "20000", "fee_rate": "0", "fee": "0",
                                           "date": self.today.isoformat(), **kw}, follow=True)

    def held(self):
        return [(b.card.pk, x.amount, x.wallet, x.kept) for b in self.plan().bills for x in b.parts if x.kind == "held"]

    def entry(self):
        e = CardEntry.objects.filter(kind="cash").latest("pk")
        return e.for_bills, e.for_card

    def test_kept_in_the_bank_it_pays_that_bill_first(self):
        r = self.out(keep=self.card.pk)
        self.assertContains(r, "kept for the EBL Visa bill")
        self.assertEqual(self.entry(), (True, self.card))
        self.assertEqual(self.held(), [(self.card.pk, D("20000"), self.bank, True)])
        self.pay(self.card, self.bank, "20000", route="direct")
        self.assertEqual(self.held(), [])
        money = hd.card_money(self.me, self.today)
        self.assertEqual(money.own(self.today, self.today), 0)
        self.assertEqual(sum(money.sent.values()), D("20000"))

    def test_what_is_usual_isnt_a_choice(self):
        for wallet, keep, want in ((self.bank, "no", (None, None)), (self.bank, None, (None, None)), (self.bkash, "any", (None, None)), (self.bkash, None, (None, None)),
                                   (self.bank, "any", (True, None)), (self.bkash, "no", (False, None)), (self.bkash, self.card.pk, (True, self.card))):
            self.out(wallet, **({} if keep is None else {"keep": keep}))
            self.assertEqual(self.entry(), want, (wallet.name, keep))
            CardEntry.objects.filter(kind="cash").delete()

    def test_sent_to_a_wallet_but_yours_to_use(self):
        self.out(self.bkash, keep="no")
        self.assertEqual(self.held(), [])
        CardEntry.objects.filter(kind="cash").update(for_bills=None)
        self.assertEqual([(pk, kept) for pk, _a, _w, kept in self.held()], [(self.card.pk, False)])

    def test_changed_later_and_shown_on_the_record(self):
        self.out(keep=self.card.pk)
        e = CardEntry.objects.get(kind="cash")
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), "Kept for the EBL Visa bill")
        edit = reverse("card_entry_edit", args=[e.pk])
        self.assertContains(self.client.get(edit), f'value="{self.card.pk}" checked')
        data = {"card": self.card2.pk, "wallet": self.bank.pk, "amount": "20000", "fee_rate": "0", "fee": "0", "date": self.today.isoformat()}
        self.client.post(edit, data)                                    # a page without the question: as it was
        self.assertEqual(self.entry(), (True, self.card))
        self.client.post(edit, {**data, "keep": "no"})
        self.assertEqual(self.entry(), (None, None))

    def test_only_your_own_cards(self):
        theirs = Card.objects.create(user=self.other, name="Theirs", limit=D("1000"), statement_day=1, due_day=20)
        for bad in (theirs.pk, "abc", "0"):
            self.assertContains(self.out(keep=bad), "Pick the bill from the list.")
        self.assertFalse(CardEntry.objects.filter(kind="cash").exists())
