"""What moving money costs (cards/charges.py): each bank's charge for each wallet, each wallet's own, and where they're used."""
import json
import shutil
import subprocess
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.cards import charges as ch
from apps.cards import services as sv
from apps.cards.models import Card, CardBank, CardEntry, Merchant, MfsFees, MoveFee
from apps.wallets.models import Transfer, Wallet

DAY = date(2026, 12, 20)


class Base(TestCase):
    def setUp(self):
        U = get_user_model()
        self.me = U.objects.create_user("mover", password="x-pass-123")
        self.other = U.objects.create_user("else", password="x-pass-123")
        self.today = timezone.localdate()
        old = self.today - timedelta(days=200)
        self.bkash, self.nagad = (Wallet.objects.create(user=self.me, name=n, kind="mobile", opening_balance=D("100000"), opening_date=old) for n in ("bKash", "Nagad"))
        self.bank = Wallet.objects.create(user=self.me, name="City account", kind="bank", opening_balance=D("0"), opening_date=old)
        self.ebl, self.ucb = (CardBank.objects.create(user=self.me, name=n) for n in ("EBL", "UCB"))
        self.card = Card.objects.create(user=self.me, name="EBL Visa", bank=self.ebl, limit=D("300000"), statement_day=20, due_day=10)
        self.card2 = Card.objects.create(user=self.me, name="UCB Master", bank=self.ucb, limit=D("300000"), statement_day=5, due_day=25)
        self.client.force_login(self.me)

    def rule(self, wallet, way, bank=None, **kw):
        kw = {k: D(v) if isinstance(v, str) and k not in ("offer_from", "offer_until", "note") else v for k, v in kw.items()}
        return MoveFee.objects.create(user=self.me, wallet=wallet, way=way, bank=bank, **kw)

    def pay(self, card, wallet, amount, day=None, route="mfs_bill", **kw):
        return CardEntry.objects.create(card=card, kind="pay", amount=D(amount), wallet=wallet, route=route, date=day or self.today, **kw)

    def cash(self, card, wallet, amount, day=None, **kw):
        return CardEntry.objects.create(card=card, kind="cash", amount=D(amount), wallet=wallet, date=day or self.today, **kw)


def one(**kw):
    kw = {k: D(v) if isinstance(v, str) else v for k, v in kw.items()}
    r = MoveFee(**kw)
    return ch.Charge(r.rate, "rule", r)


class SumsTests(TestCase):
    def test_a_plain_percent_and_a_fixed_part(self):
        self.assertEqual(one(rate="1.5").fee(10000, day=DAY), D("150.00"))
        self.assertEqual(one(rate="1", fixed="10").fee(1000, day=DAY), D("20.00"))
        self.assertEqual(one(rate="1.5").fee(0, day=DAY), 0)

    def test_least_and_most(self):
        c = one(rate="1.5", minimum="20", maximum="100")
        self.assertEqual([c.fee(a, day=DAY) for a in (500, 4000, 50000)], [D("20.00"), D("60.00"), D("100.00")])

    def test_the_most_only_holds_until_the_month_passes_a_total(self):
        c = one(rate="1.49", maximum="100", cap_upto="50000")
        self.assertEqual(c.fee(20000, day=DAY), D("100.00"))
        self.assertEqual(c.fee(20000, before=D("40000"), day=DAY), D("298.00"))

    def test_the_first_part_of_a_month_is_free(self):
        c = one(rate="1", free_upto="25000")
        self.assertEqual(c.fee(10000, day=DAY), 0)
        self.assertEqual(c.fee(30000, day=DAY), D("50.00"))
        self.assertEqual(c.fee(10000, before=D("25000"), day=DAY), D("100.00"))

    def test_vat_goes_on_the_charge(self):
        self.assertEqual(one(rate="1", vat="15").fee(10000, day=DAY), D("115.00"))

    def test_an_offer_holds_on_its_days_only(self):
        c = one(rate="1.5", fixed="5", offer_rate="0", offer_from=date(2026, 12, 10), offer_until=date(2026, 12, 25))
        self.assertEqual(c.fee(10000, day=DAY), 0)
        self.assertEqual(c.rate_on(DAY), 0)
        self.assertEqual(c.fee(10000, day=date(2026, 12, 26)), D("155.00"))
        self.assertEqual(c.fee(10000, day=date(2026, 12, 9)), D("155.00"))
        self.assertIn("25 Dec", c.text(DAY))
        self.assertEqual(c.offer_note(date(2026, 12, 25)), "Offer ends today")
        self.assertEqual(c.offer_note(date(2026, 12, 1)), "Offer from 10 Dec")

    def test_in_words(self):
        self.assertEqual(one(rate="1.49", maximum="100", cap_upto="50000").text(DAY), "1.49% · at most ৳100 until ৳50,000 in the month")
        self.assertEqual(one(rate="0").text(DAY), "Free")
        self.assertEqual(one(rate="1.50", fixed="5", vat="15").text(DAY), "1.5% + ৳5 · +15% VAT")
        self.assertEqual(ch.Charge().text(DAY), "Not set")

    def test_the_page_works_out_the_same(self):
        """static/js/charges.js against Charge.fee, over many shapes of charge."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        shapes = [dict(rate="1.5"), dict(rate="1.49", maximum="100", cap_upto="50000"), dict(rate="1.85", fixed="7.5", minimum="25", vat="15"),
                  dict(rate="1", free_upto="25000", maximum="150"), dict(rate="2", offer_rate="0.5", offer_until=DAY, vat="7.5"),
                  dict(rate="2", offer_rate="0", offer_from=date(2026, 12, 21)), dict(rate="0", fixed="10"), dict(rate="0")]
        cases, mine = [], []
        for s in shapes:
            c = one(**s)
            for before in (0, 12345, 49000, 80000):
                js = c.js({"2026-12": D(before)}, DAY)
                for amount in ("0.5", "99.99", "1000", "3333.33", "10000", "24999.5", "50000", "123456.78"):
                    cases.append([js, float(amount), DAY.isoformat()])
                    mine.append(float(c.fee(D(amount), D(before), DAY)))
        code = ("global.window={};require(process.argv[1]);var s='';process.stdin.on('data',function(d){s+=d}).on('end',function(){"
                "console.log(JSON.stringify(JSON.parse(s).map(function(c){return window.moveFee(c[0],c[1],c[2])})))})")
        path = Path(settings.BASE_DIR) / "static/js/charges.js"
        out = subprocess.run([node, "-e", code, str(path)], input=json.dumps(cases), capture_output=True, text=True, timeout=30, check=True).stdout
        theirs = json.loads(out)
        self.assertEqual([(c, a, b) for c, a, b in zip(cases, mine, theirs) if abs(a - b) > 0.0101], [])      # half a paisa may round either way
        self.assertGreater(sum(1 for a, b in zip(mine, theirs) if a == b), len(mine) * 0.98)


class WhichChargeTests(Base):
    def test_the_banks_own_charge_then_every_other_cards(self):
        self.rule(self.bkash, "in", rate="2")
        self.rule(self.bkash, "in", self.ebl, rate="1.5")
        book = ch.Book(self.me)
        self.assertEqual(book.charge(self.bkash, "in", self.card).rate, D("1.5"))
        self.assertEqual(book.charge(self.bkash, "in", self.card2).rate, D("2"))
        self.assertFalse(book.charge(self.nagad, "in", self.card).known)

    def test_older_figures_still_hold_until_a_charge_is_saved(self):
        MfsFees.objects.create(wallet=self.nagad, bill_rate=D("1"), bank_rate=D("1.5"))
        Card.objects.filter(pk=self.card.pk).update(transfer_fee_rate=D("1.8"))
        self.card.refresh_from_db()
        book = ch.Book(self.me)
        self.assertEqual([book.charge(self.nagad, w, self.card).rate for w in ("in", "bill", "debit", "bank")], [D("1.8"), D("1"), D("1.5"), D("1.5")])
        self.rule(self.nagad, "bill", rate="0")
        c = ch.Book(self.me).charge(self.nagad, "bill", self.card)
        self.assertEqual((c.rate, c.known, c.text()), (0, True, "Free"))

    def test_a_new_charge_beats_the_one_used_last_time(self):
        self.cash(self.card, self.bkash, "1000", fee=D("20"), fee_rate=D("2"))
        self.assertEqual(ch.Book(self.me).charge(self.bkash, "in", self.card).source, "last")
        self.rule(self.bkash, "in", self.ebl, rate="1.2")
        self.assertEqual(ch.Book(self.me).charge(self.bkash, "in", self.card).rate, D("1.2"))

    def test_free_last_time_is_free_not_the_older_figure(self):
        Card.objects.filter(pk=self.card.pk).update(transfer_fee_rate=D("1.8"))
        self.card.refresh_from_db()
        self.cash(self.card, self.bkash, "1000", fee_rate=D("0"))
        c = ch.Book(self.me).charge(self.bkash, "in", self.card)
        self.assertEqual((c.rate, c.source), (0, "last"))

    def test_the_month_counts_this_banks_cards_or_all_that_left_the_wallet(self):
        self.rule(self.bkash, "in", self.ebl, rate="1", free_upto="10000")
        self.rule(self.nagad, "bank", rate="1", free_upto="10000")
        e = self.cash(self.card, self.bkash, "8000", self.today)
        self.cash(self.card2, self.bkash, "50000", self.today)
        book = ch.Book(self.me)
        self.assertEqual(book.fee(self.bkash, "in", 5000, self.today, self.card), D("30.00"))
        self.assertEqual(ch.Book(self.me, exclude=e.pk).fee(self.bkash, "in", 5000, self.today, self.card), 0)    # editing: not itself
        self.assertEqual(book.fee(self.bkash, "in", 5000, self.today - timedelta(days=62), self.card), 0)         # another month
        Transfer.objects.create(user=self.me, from_wallet=self.nagad, to_wallet=self.bank, amount=D("9000"), date=self.today)
        self.assertEqual(ch.Book(self.me).fee(self.nagad, "bank", 2000, self.today), D("10.00"))


class PageTests(Base):
    def test_the_page_opens_empty_and_full(self):
        r = self.client.get(reverse("card_charges"))
        self.assertContains(r, "EBL")
        self.assertTrue(r.context["filling"])                      # nothing set yet: straight to filling in
        self.rule(self.bkash, "in", self.ebl, rate="1.5")
        self.rule(self.bkash, "bill", rate="1.49", maximum="100")
        self.rule(self.bkash, "bill", self.ucb, rate="1")
        r = self.client.get(reverse("card_charges"))
        self.assertFalse(r.context["filling"])
        self.assertContains(r, "at most")
        self.assertContains(r, "UCB cards:")
        MoveFee.objects.filter(bank=self.ucb).update(rate=0)
        self.assertContains(self.client.get(reverse("card_charges")), "UCB cards: <b>Free</b>")
        Wallet.objects.filter(user=self.me).delete()
        self.assertContains(self.client.get(reverse("card_charges")), "Add your mobile banking first")

    def test_fill_them_all_in(self):
        self.rule(self.nagad, "in", self.ebl, rate="1.5", maximum="50")
        r = self.client.post(reverse("card_charges"), {
            f"in-{self.ebl.pk}-{self.bkash.pk}": "1.5", f"in-{self.ucb.pk}-{self.bkash.pk}": "0", f"in-{self.ebl.pk}-{self.nagad.pk}": "9",
            f"bill-0-{self.bkash.pk}": "1.49%", f"bank-0-{self.nagad.pk}": "abc", f"debit-0-{self.nagad.pk}": "", f"in-{self.ucb.pk}-{self.nagad.pk}": "101"})
        self.assertRedirects(r, reverse("card_charges"))
        got = {(m.wallet.name, m.way, m.bank and m.bank.name): m.rate for m in MoveFee.objects.all()}
        self.assertEqual(got, {("Nagad", "in", "EBL"): D("1.50"), ("bKash", "in", "EBL"): D("1.50"), ("bKash", "in", "UCB"): 0, ("bKash", "bill", None): D("1.49")})
        self.assertEqual(MfsFees.objects.get(wallet=self.bkash).bill_rate, D("1.49"))      # the older figure says the same

    def test_one_charge_with_everything_and_copied(self):
        url = reverse("card_charge_edit", args=[self.bkash.pk, "in"]) + f"?bank={self.ebl.pk}"
        self.assertContains(self.client.get(url), "EBL card → bKash")
        r = self.client.post(url, {"allowed": "on", "rate": "1.5", "fixed": "5", "minimum": "10", "maximum": "200", "vat": "15", "offer_rate": "0", "offer_from": "2026-12-01",
                                   "offer_until": "2026-12-31", "interest_now": "on", "note": "fee list", "also": [f"w{self.nagad.pk}", f"b{self.ucb.pk}"]})
        self.assertRedirects(r, reverse("card_charges"))
        self.assertEqual(MoveFee.objects.count(), 3)
        m = MoveFee.objects.get(wallet=self.bkash, bank=self.ebl)
        self.assertEqual((m.rate, m.fixed, m.maximum, m.vat, m.offer_rate, m.interest_now), (D("1.5"), 5, 200, 15, 0, True))
        twin = MoveFee.objects.get(wallet=self.nagad, bank=self.ebl)
        self.assertEqual((twin.rate, twin.offer_until, twin.note), (D("1.5"), date(2026, 12, 31), "fee list"))
        r = self.client.post(reverse("card_charge_clear", args=[m.pk]))
        self.assertRedirects(r, reverse("card_charges"))
        self.assertFalse(MoveFee.objects.filter(pk=m.pk).exists())

    def test_what_doesnt_add_up_is_said(self):
        url = reverse("card_charge_edit", args=[self.bkash.pk, "bill"])
        r = self.client.post(url, {"allowed": "on", "rate": "1", "minimum": "50", "maximum": "20"})
        self.assertContains(r, "The most can&#x27;t be less than the least.")
        r = self.client.post(url, {"allowed": "on", "rate": "1", "offer_from": "2026-12-10"})
        self.assertContains(r, "What does it charge during the offer?")
        r = self.client.post(url, {"allowed": "on", "rate": "1", "offer_rate": "0", "offer_from": "2026-12-10", "offer_until": "2026-12-01"})
        self.assertContains(r, "The offer ends before it starts.")
        self.assertEqual(MoveFee.objects.count(), 0)

    def test_nobody_elses(self):
        w = Wallet.objects.create(user=self.other, name="bKash", kind="mobile")
        b = CardBank.objects.create(user=self.other, name="EBL")
        self.assertEqual(self.client.get(reverse("card_charge_edit", args=[w.pk, "in"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("card_charge_edit", args=[self.bkash.pk, "in"]) + f"?bank={b.pk}").status_code, 404)
        self.assertEqual(self.client.get(reverse("card_charge_edit", args=[self.bkash.pk, "what"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("card_charge_edit", args=[self.bank.pk, "in"])).status_code, 404)       # not mobile banking
        m = MoveFee.objects.create(user=self.other, wallet=w, way="in")
        self.assertEqual(self.client.post(reverse("card_charge_clear", args=[m.pk])).status_code, 404)

    def test_the_wallets_own_form_and_the_charge_say_the_same(self):
        self.rule(self.bkash, "bill", rate="1")
        self.client.post(reverse("card_mfs_detail", args=[self.bkash.pk]), {"pays_bills": "on", "bill_rate": "1.3", "bank_rate": "0"})
        self.assertEqual(MoveFee.objects.get().rate, D("1.3"))

    def test_the_other_pages(self):
        self.rule(self.bkash, "in", self.ebl, rate="1.5", interest_now=True)
        self.rule(self.bkash, "debit", rate="0.7")
        for url in (reverse("card_mfs"), reverse("card_mfs_detail", args=[self.bkash.pk]), reverse("card_mfs_edit", args=[self.bkash.pk]), reverse("card_dashboard"),
                    reverse("card_guide"), reverse("card_detail", args=[self.card.pk]), reverse("wallet_transfer")):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertContains(self.client.get(reverse("card_mfs_detail", args=[self.bkash.pk])), "EBL")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), "bKash: 1.5%")
        self.assertContains(self.client.get(reverse("wallet_transfer")), "mv-guide")


class RecordTests(Base):
    def post(self, kind, card=None, **data):
        return self.client.post(reverse("card_entry_add", args=[(card or self.card).pk, kind]), {"card": (card or self.card).pk, "date": self.today.isoformat(), "source": "wallet", **data})

    def test_the_whole_charge_is_worked_out_when_no_fee_is_typed(self):
        self.rule(self.bkash, "in", self.ebl, rate="1.5", maximum="100", vat="15")
        self.post("cash", wallet=self.bkash.pk, amount="20000", fee_rate="1.5", fee="")
        self.assertEqual(CardEntry.objects.get().fee, D("115.00"))

    def test_a_percent_typed_by_hand_is_a_plain_percent(self):
        self.rule(self.bkash, "in", self.ebl, rate="1.5", maximum="100")
        self.post("cash", wallet=self.bkash.pk, amount="20000", fee_rate="2", fee="")
        self.assertEqual(CardEntry.objects.get().fee, D("400.00"))

    def test_paid_through_a_debit_card(self):
        self.post("pay", wallet=self.bkash.pk, amount="1000", route="mfs_debit", fee_rate="1", fee="")
        e = CardEntry.objects.get()
        self.assertEqual((e.route, e.fee), ("mfs_debit", D("10.00")))
        self.assertEqual(sv.card_state(self.card, self.today).owed, D("-1000"))

    def test_remember_this_charge(self):
        self.post("cash", wallet=self.bkash.pk, amount="10000", fee_rate="1.6", fee="160", remember="1")
        m = MoveFee.objects.get()
        self.assertEqual((m.wallet, m.way, m.bank, m.rate), (self.bkash, "in", self.ebl, D("1.60")))
        self.post("cash", wallet=self.bkash.pk, amount="10000", fee_rate="1.6", fee="120", remember="1")       # typed in taka: 1.2%
        m.refresh_from_db()
        self.assertEqual(m.rate, D("1.20"))
        self.post("pay", wallet=self.nagad.pk, amount="1000", route="mfs_bill", fee_rate="1", fee="10", remember="1")
        self.assertIsNone(MoveFee.objects.get(way="bill").bank)                 # the wallet's own: for every card
        self.post("cash", wallet=self.nagad.pk, amount="1000", fee_rate="1", fee="10")
        self.assertFalse(MoveFee.objects.filter(wallet=self.nagad, way="in").exists())      # not ticked: not kept

    def test_one_with_more_to_it_isnt_flattened(self):
        self.rule(self.bkash, "in", self.ebl, rate="1.5", maximum="100")
        self.post("cash", wallet=self.bkash.pk, amount="10000", fee_rate="2", fee="200", remember="1")
        m = MoveFee.objects.get()
        self.assertEqual((m.rate, m.maximum), (D("1.50"), D("100.00")))

    def test_the_form_knows_the_charges_the_limits_and_whats_left(self):
        self.rule(self.bkash, "in", self.ebl, rate="1.5", free_upto="5000")
        self.cash(self.card, self.bkash, "4000")
        g = self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"])).context["guide"]
        c = g["rates"][str(self.card.pk)][str(self.bkash.pk)]["cash"]
        self.assertEqual((c["rate"], c["src"], c["free"], c["before"][self.today.strftime("%Y-%m")]), (1.5, "rule", 5000.0, 4000.0))
        self.assertEqual(g["limits"][str(self.bkash.pk)], {"day": 50000.0, "month": 300000.0, "dayUsed": 4000.0, "monthUsed": 4000.0})

    def test_a_week_of_sms_uses_the_saved_charge(self):
        from apps.cards import many

        self.rule(self.bkash, "in", self.ebl, rate="1.5", maximum="100")
        row = many.Row(0, "cash", self.card, D("20000"), False, self.today, "", None, self.bkash.pk, None, None, "", on=True, seen="")
        e, why = many._save_one(self.me, row, self.today, False, None)
        self.assertFalse(why)
        self.assertEqual(CardEntry.objects.get().fee, D("100.00"))


class CheapestTests(Base):
    def test_not_set_isnt_free(self):
        self.rule(self.nagad, "bill", rate="1")
        routes = sv.pay_routes(self.me, D("10000"), card=self.card)
        self.assertEqual((routes[0].wallet, routes[0].route, routes[0].fee, routes[0].known), (self.nagad, "mfs_bill", D("100.00"), True))
        self.assertFalse(routes[1].known)

    def test_the_cards_bank_has_its_own_and_what_cant_be_done_is_left_out(self):
        self.rule(self.nagad, "bill", rate="1")
        self.rule(self.nagad, "bill", self.ebl, rate="0.2")
        self.rule(self.bkash, "bill", allowed=False)
        self.rule(self.bkash, "debit", rate="0.1")
        routes = sv.pay_routes(self.me, D("10000"), card=self.card)
        self.assertEqual([(r.wallet.name, r.route, r.fee) for r in routes[:2]], [("bKash", "mfs_debit", D("10.00")), ("Nagad", "mfs_bill", D("20.00"))])
        self.assertNotIn(("bKash", "mfs_bill"), [(r.wallet.name, r.route) for r in routes])
        self.assertEqual(sv.pay_routes(self.me, D("10000"), card=self.card2)[1].fee, D("100.00"))

    def test_what_it_cost_and_what_was_possible(self):
        self.rule(self.bkash, "in", self.ebl, rate="2")
        self.rule(self.nagad, "in", self.ebl, rate="0.5")
        self.cash(self.card, self.bkash, "10000", fee=D("200"), fee_rate=D("2"))
        self.pay(self.card2, self.nagad, "5000", fee=D("50"))
        p = ch.paid(self.me, self.today, self.today)
        self.assertEqual((p.total, p.could, p.count), (D("250"), D("100"), 2))       # the bill's charge isn't known elsewhere: its own


    def test_charged_more_than_saved_is_said_on_the_record(self):
        m = self.rule(self.bkash, "in", self.ebl, rate="1")
        MoveFee.objects.filter(pk=m.pk).update(updated_at=timezone.now() - timedelta(days=5))
        e = self.cash(self.card, self.bkash, "10000", fee=D("150"))
        ok = self.cash(self.card, self.bkash, "10000", fee=D("100"))
        self.assertEqual(ch.over_saved(e), (D("100.00"), D("50.00")))
        self.assertIsNone(ch.over_saved(ok))
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), "more than your saved charge")
        MoveFee.objects.filter(pk=m.pk).update(updated_at=timezone.now())            # changed since: the record was right on its day
        CardEntry.objects.filter(pk=e.pk).update(date=self.today - timedelta(days=3))
        self.assertIsNone(ch.over_saved(CardEntry.objects.get(pk=e.pk)))
        early = timezone.localtime().replace(hour=3, minute=0) + timedelta(days=1)       # 3 am here is still the day before in UTC
        MoveFee.objects.filter(pk=m.pk).update(updated_at=early)
        CardEntry.objects.filter(pk=e.pk).update(date=self.today)
        self.assertIsNone(ch.over_saved(CardEntry.objects.get(pk=e.pk)))

    def test_a_card_being_closed_isnt_suggested(self):
        Card.objects.filter(pk=self.card2.pk).update(close_asked=self.today)
        g = self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"])).context["guide"]
        self.assertEqual(list(g["names"].values()), ["EBL Visa"])


class LimitTests(Base):
    def test_counted_each_way_against_the_admins_or_its_own(self):
        s = ServerSettings.load()
        s.mfs_day_limit, s.mfs_month_limit = 40000, 0
        s.save()
        MfsFees.objects.create(wallet=self.nagad, day_limit=D("9000"))
        self.cash(self.card, self.bkash, "10000")
        self.pay(self.card, self.bkash, "4000")
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.bank, amount=D("1000"), date=self.today)
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.nagad, amount=D("700"), date=self.today)     # wallet to wallet: not counted
        lim = ch.limits(self.me, self.today)
        self.assertEqual((lim[self.bkash.pk]["in"].day_used, lim[self.bkash.pk]["out"].day_used, lim[self.bkash.pk]["in"].day), (10000, 5000, 40000))
        self.assertEqual((lim[self.nagad.pk]["in"].day, lim[self.nagad.pk]["in"].month), (D("9000"), 0))
        self.assertEqual(lim[self.bkash.pk]["in"].day_pct, 25)

    def test_over_the_limit_is_only_a_warning(self):
        self.client.post(reverse("card_entry_add", args=[self.card.pk, "cash"]), {"card": self.card.pk, "wallet": self.bkash.pk, "amount": "60000", "date": self.today.isoformat()})
        self.assertEqual(CardEntry.objects.count(), 1)
