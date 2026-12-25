"""Buying on a shop's EMI, the word before a pay-by date, the bank's kept terms, and paying an EMI off early (emi_compare.py).
The cards are test_plan_cycle's: City ৳2,13,198 by 25 Dec, ৳30,000 a month of your own, UCB to pass the rest through."""
from datetime import date
from decimal import Decimal as D
from urllib.parse import parse_qs, urlsplit

from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile

from .. import ai
from .. import alerts as al
from .. import emi_compare as ec
from .. import plan as pl
from .. import services as sv
from ..models import Card, CardBank, CardEntry, EmiPlan
from .test_plan_cycle import CycleBase


def admin(**kw):
    s = ServerSettings.current()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()


class Base(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.work_out()

    def work_out(self):
        self.saved = pl.saved(UserProfile.objects.get(user=self.me), self.now)
        self.setup_ = pl.prepare(self.me, self.now)
        self.before = pl.simulate(self.setup_, *self.saved)

    def shape(self, s):
        return (sorted((b.card.pk, b.date, b.due, b.amount, b.current, b.late) for b in s.bills), s.rooms, s.total, s.emi_due, s.beyond,
                {k: sorted(v) for k, v in s.emis.items()})


class BuyTests(Base):
    def buy(self, card, amount, months, rate="0", flat=False, fee="0"):
        return ec.buy(self.setup_, self.saved, card, D(amount), sv.free_limit(card, self.now), months, D(rate), flat, D(fee))

    def test_the_same_as_once_its_recorded(self):
        for card, months, rate, flat, fee in ((self.ebl, 6, "0", False, "0"), (self.ucb, 12, "18", False, "500"), (self.city, 24, "9", True, "250"), (self.ebl, 36, "0", False, "0")):
            w = self.buy(card, "50000", months, rate, flat, fee)
            e = CardEntry.objects.create(card=card, kind="spend", amount=D(50000), date=self.now)
            p = EmiPlan.objects.create(card=card, title="Phone", amount=D(50000), months=months, rate=D(rate), flat=flat, fee=D(fee), start=self.now, new_buy=True)
            real = pl.prepare(self.me, self.now)
            guess = ec.with_emi(self.setup_, None, ec.plan_of(card, D(50000), months, D(rate), flat, D(fee), self.now))
            self.assertEqual(self.shape(guess), self.shape(real), (card, months))
            after = pl.simulate(real, *self.saved)
            self.assertEqual((w.after.cost, w.after.short, w.after.free_by), (after.cost, after.short, after.free_by))
            p.delete(), e.delete()
        self.assertEqual(self.shape(self.setup_), self.shape(pl.prepare(self.me, self.now)))

    def test_a_bill_still_being_made(self):
        """City has a printed bill and one in the making: EMI on the second leaves the first alone."""
        CardEntry.objects.create(card=self.city, kind="spend", amount=D(40000), date=self.now)
        self.work_out()
        bill = next(b for b in self.setup_.bills if b.card == self.city and not b.current)
        guess = ec.with_emi(self.setup_, bill, ec.plan_of(self.city, D(30000), 6, D(12), False, D(300), self.now))
        r = self.client.get(reverse("card_emi_compare"), {"bill": f"{self.city.pk}-{bill.date:%Y%m%d}", "rate": "12"})
        self.assertContains(r, "&amp;new=1")
        EmiPlan.objects.create(card=self.city, title="x", amount=D(30000), months=6, rate=D(12), fee=D(300), start=self.now, new_buy=True)
        self.assertEqual(self.shape(guess), self.shape(pl.prepare(self.me, self.now)))

    def test_by_hand(self):
        w = self.buy(self.ebl, "60000", 12, "12", True, "600")
        # 12% flat of 60,000 for a year = 7,200: 5,600 a month; the bank takes 7,200 + 600
        self.assertEqual((w.each, w.interest, w.bank), (D(5600), D(7200), D(7800)))
        self.assertEqual((w.free, w.free_after), (D(200000), D(139400)))
        self.assertEqual(w.extra_cost, w.after.cost - w.before.cost + 7800)
        self.assertEqual(w.saves, w.once.extra_cost - w.extra_cost)
        free = self.buy(self.ebl, "60000", 12)
        self.assertEqual((free.each, free.bank), (D(5000), 0))
        self.assertGreater(free.saves, 0)                       # 0%, and the price needn't go through Rahim at once
        self.assertFalse(self.buy(self.ebl, "200000", 6, fee="1").fits)            # the fee needs room as well
        self.assertTrue(self.buy(self.ebl, "200000", 6).fits)

    def test_the_page(self):
        for page in ("card_plan", "card_today"):
            url = reverse(page)
            q = {"try_card": self.ebl.pk, "try_amount": "60000"}
            r = self.client.get(url, q)
            self.assertContains(r, "Pay it back")
            self.assertNotContains(r, "The bank takes")
            r = self.client.get(url, {**q, "try_months": "12", "try_rate": "12", "try_flat": "1", "try_fee": "1"})
            self.assertContains(r, "৳5,600")
            self.assertContains(r, "৳7,200 interest + ৳600 fee")
            self.assertContains(r, "Record the purchase, then its EMI")
            for bad in ({"try_months": "5"}, {"try_months": "12", "try_rate": "x"}, {"try_months": "12", "try_rate": "NaN"}, {"try_months": "12", "try_fee": "90"},
                        {"try_months": "²"}, {"try_months": "12", "try_amount": "0"}, {"try_months": "12", "try_card": "0"}, {"try_months": "12", "try_amount": "9999999"}):
                self.assertEqual(self.client.get(url, {**q, **bad}).status_code, 200, bad)
            r = self.client.get(url, {**q, "try_months": "12", "try_rate": "x"})
            self.assertIsNone(r.context["whatif"])                                     # no answer as if it were 0%
            self.assertContains(r, "Enter a yearly rate from 0 to 60, like 12.")
        self.assertFalse(EmiPlan.objects.exists())

    def test_record_then_its_emi(self):
        w = self.buy(self.ebl, "60000", 6, "0", False, "300")
        then = reverse("card_emi_add", args=[self.ebl.pk]) + "?" + w.emi_query
        r = self.client.post(reverse("card_entry_add", args=[self.ebl.pk, "spend"]), {"card": self.ebl.pk, "amount": "60000", "date": self.now.isoformat(), "next": then})
        self.assertRedirects(r, then)
        f = self.client.get(then).context["form"]
        self.assertEqual([str(f[n].value()) for n in ("amount", "months", "rate", "fee", "flat", "new_buy")], ["60000", "6", "0", "300", "False", "True"])

    def test_the_bill_already_made_stays_as_it_is(self):
        """Bought after the bill of 5 Dec and turned into EMI: the bank still wants all of that bill."""
        bill = sv.card_state(self.city, self.now).to_pay.left
        CardEntry.objects.create(card=self.city, kind="spend", amount=D(50000), date=self.now)
        data = {"card": self.city.pk, "title": "Phone", "amount": "50000", "months": "12", "rate": "0", "fee": "0", "start": self.now.isoformat()}
        self.client.post(reverse("card_emi_add", args=[self.city.pk]), {**data, "new_buy": "True"})
        p = EmiPlan.objects.get()
        st = sv.card_state(Card.objects.get(pk=self.city.pk), self.now)
        self.assertEqual((p.new_buy, st.to_pay.left), (True, bill))
        self.assertEqual(st.next_new, D("4166.67"))                                  # the next bill: the first installment only
        self.assertContains(self.client.get(reverse("card_emi_detail", args=[p.pk])), "Bought since the last bill")
        edit = reverse("card_emi_edit", args=[p.pk])
        self.assertEqual(str(self.client.get(edit).context["form"]["new_buy"].value()), "True")
        self.client.post(edit, {**data, "new_buy": "False"})                       # part of that bill: comes off it
        st = sv.card_state(Card.objects.get(pk=self.city.pk), self.now)
        self.assertEqual(st.to_pay.left, bill - 50000)
        self.assertEqual(st.next_new, D("54166.67"))
        # paid in full only when the whole bill is paid
        self.client.post(edit, {**data, "new_buy": "True"})
        CardEntry.objects.create(card=self.city, kind="pay", amount=bill - 50000, date=self.now)
        later = date(2026, 12, 30)
        self.assertEqual(sv.card_state(Card.objects.get(pk=self.city.pk), later).bills[-1].status, sv.PARTIAL)

    def test_from_the_purchase_itself(self):
        def link(e):
            return self.client.get(reverse("card_entry_detail", args=[e.pk])).context["emi_url"]

        e = CardEntry.objects.create(card=self.city, kind="spend", amount=D(50000), date=self.now, note="Phone")
        url = link(e)
        self.assertEqual(parse_qs(urlsplit(url).query), {"amount": ["50000"], "title": ["Phone"], "new": ["1"]})
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), "Turned into EMI?")
        f = self.client.get(url).context["form"]
        self.assertEqual([str(f[n].value()) for n in ("title", "amount", "new_buy")], ["Phone", "50000", "True"])
        emi = EmiPlan.objects.create(card=self.city, title="Phone", amount=D(50000), months=6, start=self.now, new_buy=True)
        self.assertEqual(link(e), "")                                                  # it is one already
        emi.delete()
        old = CardEntry.objects.create(card=self.city, kind="spend", amount=D(20000), date=date(2026, 12, 2))
        self.assertNotIn("new=1", link(old))                                           # on the bill of 5 Dec, still to pay
        CardEntry.objects.create(card=self.city, kind="pay", amount=D(233198), date=self.now)
        self.assertEqual(link(old), "")                                                # that bill is paid
        self.assertEqual(link(CardEntry.objects.create(card=self.city, kind="spend", amount=D(300), date=self.now)), "")

    def test_the_ai_helpers_tool(self):
        c = ai.context(self.me, self.now)
        w = self.buy(self.ebl, "60000", 12)
        out = ai.call_tool(c)("try_purchase", {"card": "EBL Visa", "amount": 60000, "installments": 12, "rate": 0})
        self.assertIn("৳5,000 a month", out)
        self.assertIn(f"Bought at once: {ai.money(w.once.extra_cost)}", out)
        self.assertIn("PURCHASE CHECK", ai.call_tool(c)("try_purchase", {"card": "EBL Visa", "amount": 60000, "installments": 0, "rate": 0}))
        self.assertIn("Fits: NO", ai.try_purchase(c, "EBL Visa", 300000, 12, 0))
        for months, rate in ((1, 0), (99, 0), (12, 90), (12, "nan"), ("x", 0)):
            with self.assertRaises(ValueError):
                ai.try_purchase(c, "EBL Visa", 60000, months, rate)


class TipTests(Base):
    def setUp(self):
        super().setUp()
        self.set_today(date(2026, 12, 20))
        self.work_out()

    def emi_alerts(self):
        return [a for a in al.build(self.me, self.now) if a.key.startswith("emi:")]

    def keep(self, **kw):
        self.city.bank = CardBank.objects.create(user=self.me, name="City Bank", hotline="16234", **{"emi_rate": D(0), **kw})
        self.city.save()
        self.work_out()

    def test_with_the_banks_own_terms(self):
        self.keep(emi_rate=D("2"), emi_fee=D(1), emi_fee_least=D(150))
        t = ec.tip(self.before, self.now)
        self.assertEqual((t.bill.card, t.amount, t.known), (self.city, D(183198), True))
        self.assertEqual(t.option.fee, D("1831.98"))
        c = ec.compare(self.setup_, self.saved, self.before, t.bill, t.amount, D(2), False, D("1831.98"), 12)
        self.assertEqual(t.saves, max(o.saves for o in c.options if o.months in ec.TIP_MONTHS))      # what the page says too
        a, = self.emi_alerts()
        self.assertIn("on the City Amex bill", a.title)
        self.assertIn("By City Bank's terms: ৳1,83,198 over", a.text)
        self.assertTrue(a.email)
        self.assertContains(self.client.get(a.url), "Filled in with City Bank's terms you saved.")
        r = self.client.get(reverse("card_plan"))
        self.assertContains(r, "EMI could save you about")
        self.assertContains(r, "tel:16234")
        self.assertIn("EMI would cost less: turning ৳1,83,198 of the City Amex bill", ai.facts(ai.context(self.me, self.now)))

    def test_only_when_its_clear_and_in_time(self):
        self.keep()
        self.assertEqual(len(self.emi_alerts()), 1)
        saves = ec.tip(self.before, self.now).saves
        admin(emi_tell_least=int(saves) + 1)
        self.assertEqual(self.emi_alerts(), [])
        admin(emi_tell_least=500, emi_tell_days=4)                    # five days to go
        self.assertEqual(self.emi_alerts(), [])
        admin(emi_tell_days=5)
        self.assertEqual(len(self.emi_alerts()), 1)
        admin(emi_tell_days=0)
        self.assertEqual(self.emi_alerts(), [])

    def test_the_usual_terms_when_the_banks_arent_known(self):
        admin(emi_usual_rate=D(5), emi_usual_fee=D(1))
        a, = self.emi_alerts()
        self.assertIn("Even if the bank takes 5% a year and a 1% fee", a.text)
        admin(emi_usual_rate=D(60))
        self.assertEqual(self.emi_alerts(), [])

    def test_an_admin_sets_it(self):
        self.me.is_staff = self.me.is_superuser = True
        self.me.save()
        url = reverse("server_settings")
        self.assertContains(self.client.get(url), 'id="emi-word"')
        self.client.post(url, {"action": "carduse", "carduse-emi_tell_days": "0", "carduse-emi_tell_least": "1200", "carduse-emi_usual_rate": "18.5", "carduse-emi_usual_fee": "1.15"})
        v = ServerSettings.current()
        self.assertEqual((v.emi_tell_days, v.emi_tell_least, v.emi_usual_rate, v.emi_usual_fee), (0, 1200, D("18.5"), D("1.15")))
        self.client.post(url, {"action": "carduse", "carduse-emi_usual_rate": "99"})
        self.assertEqual(ServerSettings.current().emi_usual_rate, D("18.5"))

    def test_none_without_a_saved_amount_or_once_done(self):
        self.keep()
        t = ec.tip(self.before, self.now)
        emi = EmiPlan.objects.create(card=self.city, title="Dec", amount=t.amount, months=12, rate=0, start=self.now)
        self.assertEqual(self.emi_alerts(), [])                      # turned into EMI: nothing more to say
        emi.delete()
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.assertEqual(self.emi_alerts(), [])

    def test_keeping_and_forgetting_terms(self):
        self.city.bank = CardBank.objects.create(user=self.me, name="City Bank")
        self.city.save()
        url, terms = reverse("card_emi_compare"), reverse("card_emi_terms")
        key = f"{self.city.pk}-20261205"
        r = self.client.get(url, {"bill": key, "from": key, "rate": "12", "flat": "1", "fee": "1.15", "least": "150"})
        self.assertContains(r, "Are these City Bank's real terms?")
        r = self.client.post(terms, {"bank": self.city.bank.pk, "rate": "12", "flat": "1", "fee": "1.15", "least": "150", "next": f"{url}?bill={key}"}, follow=True)
        self.city.bank.refresh_from_db()
        b = self.city.bank
        self.assertEqual((b.emi_rate, b.emi_flat, b.emi_fee, b.emi_fee_least), (D(12), True, D("1.15"), D(150)))
        c = r.context["c"]
        self.assertEqual((c.rate, c.flat, c.fee), (D(12), True, D("2106.78")))        # 1.15% of 1,83,198
        self.assertFalse(r.context["keep"])
        r = self.client.get(url, {"bill": key, "from": key, "rate": "8"})             # typed by hand: what's typed counts
        self.assertEqual((r.context["c"].rate, r.context["c"].flat), (D(8), False))
        r = self.client.get(url, {"bill": key, "from": "other", "rate": "8"})         # typed for another bank's bill
        self.assertEqual(r.context["c"].rate, D(12))
        for bad in ({"rate": ""}, {"rate": "x"}, {"rate": "99"}, {"rate": "5", "fee": "50"}):
            self.client.post(terms, {"bank": b.pk, **bad})
        b.refresh_from_db()
        self.assertEqual(b.emi_rate, D(12))
        self.client.post(terms, {"bank": b.pk, "forget": "1"})
        b.refresh_from_db()
        self.assertIsNone(b.emi_rate)
        other = CardBank.objects.create(user=type(self.me).objects.create_user("other", "o@example.com", "x"), name="Theirs")
        self.assertEqual(self.client.post(terms, {"bank": other.pk, "rate": "1"}).status_code, 404)


class PayOffTests(Base):
    def setUp(self):
        super().setUp()
        self.set_today(date(2026, 11, 20))
        CardEntry.objects.create(card=self.ebl, kind="spend", amount=D(60000), date=self.now)
        self.emi = EmiPlan.objects.create(card=self.ebl, title="Laptop", amount=D(60000), months=12, rate=D(18), start=self.now)
        CardEntry.objects.create(card=self.ebl, kind="spend", amount=D(5000), date=self.now)
        other = CardEntry.objects.create(card=self.ebl, kind="spend", amount=D(9000), date=self.now)
        EmiPlan.objects.create(card=self.ebl, title="Other", amount=other.amount, months=6, rate=0, start=self.now)
        self.set_today(self.today)
        self.work_out()

    def test_the_same_as_once_its_done(self):
        st = sv.emi_state(self.emi, self.now)
        for fee in (D(0), D(700)):
            x = ec.pay_off(self.setup_, self.saved, st, fee)
            self.assertEqual((x.rest, x.interest), (st.left, st.interest_total - sum(r.interest for r in st.billed)))
            EmiPlan.objects.filter(pk=self.emi.pk).update(closed_on=self.now, close_fee=fee)
            real = pl.prepare(self.me, self.now)
            after = pl.simulate(real, *self.saved)
            self.assertEqual((x.after.total, x.after.cost, x.after.short, x.after.free_by), (after.total, after.cost, after.short, after.free_by))
            self.assertEqual(sorted((b.card.pk, b.date, b.amount) for b in x.after.setup.bills), sorted((b.card.pk, b.date, b.amount) for b in real.bills))
            self.assertEqual((x.after.setup.rooms, x.after.setup.emi_due), (real.rooms, real.emi_due))
            self.assertEqual(x.saves, x.interest - fee - (after.cost - self.before.cost))
            EmiPlan.objects.filter(pk=self.emi.pk).update(closed_on=None, close_fee=0)

    def test_the_page_and_the_fee(self):
        url, off = reverse("card_emi_detail", args=[self.emi.pk]), reverse("card_emi_payoff", args=[self.emi.pk])
        r = self.client.get(url)
        self.assertContains(r, "Interest you no longer pay")
        left = r.context["st"].left
        r = self.client.get(url, {"fee": "1"})
        self.assertEqual(r.context["early"].fee, sv.q(left / 100))
        for bad in ("x", "99", "NaN"):
            self.assertEqual(self.client.get(url, {"fee": bad}).context["early"].fee, 0)
        owed = sv.card_state(self.ebl, self.now).owed
        self.client.post(off, {"closed_on": "2026-11-01", "close_fee": "0"})                # before it began
        self.emi.refresh_from_db()
        self.assertIsNone(self.emi.closed_on)
        r = self.client.post(off, {"closed_on": self.now.isoformat(), "close_fee": "600"}, follow=True)
        self.emi.refresh_from_db()
        self.assertEqual((self.emi.closed_on, self.emi.close_fee), (self.now, D(600)))
        self.assertEqual(sv.card_state(Card.objects.get(pk=self.ebl.pk), self.now).owed, owed + 600)
        self.assertContains(r, "Fee for paying it off early")
        self.client.post(off, {"reopen": "1"})
        self.emi.refresh_from_db()
        self.assertEqual((self.emi.closed_on, self.emi.close_fee), (None, 0))

    def test_the_fee_never_goes_over_the_limit(self):
        free = sv.free_limit(self.ebl, self.now)
        CardEntry.objects.create(card=self.ebl, kind="spend", amount=free, date=self.now)
        self.client.post(reverse("card_emi_payoff", args=[self.emi.pk]), {"closed_on": self.now.isoformat(), "close_fee": "10000"})
        self.emi.refresh_from_db()
        self.assertIsNone(self.emi.closed_on)
