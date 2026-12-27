"""A lower cut promised "from next month" (Merchant.cut_next, lower_cut.promise): it's their cut from that day by itself, the plan counts
it from that day and not before, and you're told when they still take the old one (lower_cut.Over) — with each answer to it."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from django.urls import reverse

from .. import alerts as al
from .. import choice as ch
from .. import lower_cut as lc
from .. import plan as pl
from .. import services as sv
from ..models import CardEntry, Merchant
from .test_choice import KARIM, RAHIM, two_cards, way
from .test_promise import PromiseBase, at

JAN = date(2027, 1, 1)


class PlanTests(SimpleTestCase):
    """A bill of ৳50,000 due 25 Jan, paid through Karim on the 23rd (test_choice.two_cards): the promised cut counts from its day on, never before."""

    def parts(self, due, w):
        return [(x.merchant.name, x.rate, x.on, x.charge) for x in pl.simulate(two_cards(due, [w]), D(0)).bills[0].parts if x.kind == "roll"]

    def test_only_from_its_day(self):
        w = way(KARIM, "2", 2)
        w.then = (JAN, D(1))
        (_n, rate, on, charge), = self.parts(date(2026, 12, 28), w)
        self.assertEqual((rate, charge), (D(1), D(50506)))                       # 50,506 − 1% = 50,000.94
        self.assertEqual(on, date(2027, 1, 23))
        w.then = (date(2027, 1, 24), D(1))                                       # a day after they're to be paid for this bill
        (_n, rate, on, charge), = self.parts(date(2026, 12, 28), w)
        self.assertEqual((rate, charge), (D(2), D(51021)))

    def test_someone_dearer_now_is_kept_when_they_get_cheaper(self):
        a, b = ch.Option(RAHIM, D(1), 2), ch.Option(KARIM, D(2), 2, then=(JAN, D("0.5")))
        self.assertEqual([o.merchant.name for o in ch.useful([a, b])], ["Rahim", "Karim"])
        b.then = (JAN, D("1.5"))
        self.assertEqual([o.merchant.name for o in ch.useful([a, b])], ["Rahim"])
        self.assertEqual((b.rate_on(date(2026, 12, 31)), b.rate_on(JAN)), (D(2), D("1.5")))


class PromisedBase(PromiseBase):
    def setUp(self):
        super().setUp()
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=D("1.5"), phone="01711000000")
        self.rahim.refresh_from_db()
        self.url = reverse("card_lower_cut", args=[self.rahim.pk])
        self.answer = reverse("card_cut_answer", args=[self.rahim.pk])
        self.page = reverse("card_merchant_detail", args=[self.rahim.pk])

    def pay_him(self, day, amount, rate):
        return CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D(amount), fee=D(amount) * D(rate) / 100, fee_rate=D(rate), date=day)

    def fresh(self):
        return Merchant.objects.get(pk=self.rahim.pk)

    def owed(self):
        return sv.merchant_rows(self.me, self.now.date(), only=self.rahim)[0].owed


class PromiseTests(PromisedBase):
    def test_from_next_month(self):
        r = self.client.post(self.url, {"rate": "1.25", "from": "month"}, follow=True)
        self.assertContains(r, "Saved: Rahim takes 1.25% from 1 January 2027.")
        m = self.fresh()
        self.assertEqual((m.promised, m.cut_now, sv.merchant_rate(m)), ((JAN, D("1.25")), D("1.5"), D("1.5")))
        page = self.client.get(self.page)
        self.assertContains(page, "1.25% from 1 January 2027")
        self.assertContains(self.client.get(reverse("card_merchants")), "1.25% from 1 Jan")
        self.go(at(1, 9, month=1, year=2027))
        m = self.fresh()                                                         # nothing was run or saved in between
        self.assertEqual((m.promised, m.cut_now, sv.merchant_rate(m)), (None, D("1.25"), D("1.25")))

    def test_the_last_payment_before_it_doesnt_count_after(self):
        self.pay_him(date(2026, 12, 26), 10000, "1.5")
        lc.promise(self.rahim, D("1.25"), JAN)
        self.assertEqual(sv.merchant_rate(self.fresh()), D("1.5"))
        self.go(at(2, 9, month=1, year=2027))
        self.assertEqual(sv.merchant_rate(self.fresh()), D("1.25"))
        self.pay_him(date(2027, 1, 2), 10000, "1.4")
        self.assertEqual(sv.merchant_rate(self.fresh()), D("1.4"))               # what they really took last

    def test_a_day_of_your_own(self):
        self.client.post(self.url, {"rate": "1", "from": "day", "day": "2027-02-10"})
        self.assertEqual(self.fresh().promised, (date(2027, 2, 10), D(1)))
        self.client.post(self.url, {"rate": "1.1", "from": "day", "day": "2026-12-26"})      # today: from now on, and the promise is over
        m = self.fresh()
        self.assertEqual((m.promised, m.cut_next, m.fee_rate), (None, None, D("1.1")))
        for bad in ("2026-12-25", "2028-01-01", "", "x"):
            self.assertContains(self.client.post(self.url, {"rate": "1", "from": "day", "day": bad}, follow=True), "Pick the day it begins")
        self.assertEqual(self.fresh().fee_rate, D("1.1"))

    def test_it_isnt_happening(self):
        lc.promise(self.rahim, D("1.25"), JAN)
        self.client.post(self.answer, {"do": "forget"})
        self.go(at(5, 9, month=1, year=2027))
        self.assertEqual((self.fresh().cut_next, self.fresh().cut_now), (None, D("1.5")))

    def test_a_second_promise_keeps_the_first(self):
        lc.promise(self.rahim, D("1.25"), JAN)
        self.go(at(5, 9, month=1, year=2027))
        lc.promise(self.fresh(), D(1), date(2027, 2, 1))
        m = self.fresh()
        self.assertEqual((m.cut_now, m.agreed(date(2027, 2, 1))[0], m.agreed()[1]), (D("1.25"), D(1), at(1, 0, month=1, year=2027)))

    def test_not_asked_again_while_one_is_on_its_way(self):
        self.pay_him(date(2026, 3, 1), 100000, "1.5")
        self.assertContains(self.client.get(self.page), "0.25% less would have saved you")
        lc.promise(self.rahim, D("1.25"), JAN)
        self.assertNotContains(self.client.get(self.page), "0.25% less would have saved you")
        self.assertContains(self.client.get(reverse("card_merchant_report")), "Rahim promised 1.25% from 1 January 2027.")

    def test_edited_by_hand_after_it_began(self):
        lc.promise(self.rahim, D("1.25"), JAN)
        self.go(at(5, 9, month=1, year=2027))
        edit = reverse("card_merchant_edit", args=[self.rahim.pk])
        self.assertEqual(self.client.get(edit).context["form"]["fee_rate"].value(), D("1.25"))
        self.client.post(edit, {"name": "Rahim", "fee_rate": "1.1", "phone": "", "email": "", "is_active": "on"})
        self.assertEqual((self.fresh().cut_now, self.fresh().cut_next), (D("1.1"), None))

    def test_the_alert_when_it_begins(self):
        lc.promise(self.rahim, D("1.25"), JAN)
        keys = lambda: [a for a in al.build(self.me, self.now.date()) if a.key.startswith("cutfrom:")]
        self.assertEqual(keys(), [])
        self.go(at(1, 9, month=1, year=2027))
        a, = keys()
        self.assertEqual((a.title, a.level), ("Rahim takes 1.25% from now on", "info"))
        self.assertIn("before that it was 1.5%", a.text)
        self.go(at(6, 9, month=1, year=2027))
        self.assertEqual(keys(), [])

    def test_restored_from_a_backup(self):
        import tempfile
        from pathlib import Path

        from apps.core import personal_backup as pb
        from apps.core.my_data import build_zip

        lc.promise(self.rahim, D("1.25"), JAN)
        Merchant.objects.filter(pk=self.rahim.pk).update(hold_most=D(30000))
        other = User.objects.create_user("o", password="x")
        path = Path(tempfile.mkdtemp()) / "me.zip"
        path.write_bytes(build_zip(self.me)[0])
        pb.restore(other, pb.read(path), keep_copy=False)
        m = Merchant.objects.get(user=other, name="Rahim")
        self.assertEqual((m.promised, m.hold_most), ((JAN, D("1.25")), D(30000)))


class OverTests(PromisedBase):
    def setUp(self):
        super().setUp()
        lc.promise(self.rahim, D("1.25"), JAN)
        self.go(at(3, 9, month=1, year=2027))
        self.rahim.refresh_from_db()

    def test_by_hand(self):
        self.assertIsNone(lc.over(self.rahim))
        self.pay_him(date(2026, 12, 31), 40000, "1.5")                           # before their day: the old cut is right
        self.pay_him(date(2027, 1, 2), 20000, "1.25")
        self.assertIsNone(lc.over(self.rahim))
        a = self.pay_him(date(2027, 1, 2), 40000, "1.5")
        b = self.pay_him(date(2027, 1, 3), 10000, "2")
        x = lc.over(self.rahim)
        self.assertEqual([(e.pk, r, much) for e, r, much in x.rows], [(b.pk, D(2), D(75)), (a.pk, D("1.50"), D(100))])      # 0.75% of 10,000 · 0.25% of 40,000
        self.assertEqual((x.total, x.taken), (D(175), D(2)))
        self.assertIn("That's ৳175 too much", x.text)

    def test_a_rounded_cut_is_kept(self):
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D(10100), fee=D(130), date=date(2027, 1, 3))      # 126.25 → 130
        self.assertIsNone(lc.over(self.rahim))

    def test_without_an_agreement_nothing_is_said(self):
        m = Merchant.objects.create(user=self.me, name="Karim", fee_rate=1)
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=m, amount=D(10000), fee=D(300), date=date(2027, 1, 3))
        self.assertIsNone(lc.over(m))

    def ask(self):
        self.last = self.pay_him(date(2027, 1, 3), 40000, "1.5")
        return self.owed()

    def test_told(self):
        self.ask()
        a, = [a for a in al.build(self.me, self.now.date()) if a.key.startswith("cutover:")]
        self.assertEqual((a.title, a.level, a.url), ("Rahim took 1.5%, not the 1.25% you agreed on", "warn", self.page + "#cut"))
        self.assertIn("৳100 too much", a.text)
        page = self.client.get(self.page)
        self.assertContains(page, "Rahim took 1.5%, not the 1.25% you agreed on")
        self.assertContains(page, "wa.me/8801711000000")

    def test_theyll_give_it_back(self):
        was = self.ask()
        self.client.post(self.answer, {"do": "back", "last": self.last.pk})
        self.last.refresh_from_db()
        self.assertEqual((self.last.fee, self.last.fee_rate, self.owed() - was), (D(500), D("1.25"), D(100)))
        self.assertIsNone(lc.over(self.fresh()))

    def test_its_the_new_cut(self):
        was = self.ask()
        self.client.post(self.answer, {"do": "new", "last": self.last.pk})
        m = self.fresh()
        self.assertEqual((m.cut_now, m.cut_next, sv.merchant_rate(m), lc.over(m), self.owed()), (D("1.5"), None, D("1.5"), None, was))

    def test_just_this_once(self):
        self.ask()
        self.go(at(3, 9, 5, month=1, year=2027))
        self.client.post(self.answer, {"do": "once", "last": self.last.pk})
        self.go(at(3, 10, month=1, year=2027))
        m = self.fresh()
        self.assertEqual((m.cut_now, sv.merchant_rate(m), lc.over(m)), (D("1.25"), D("1.25"), None))
        self.pay_him(date(2027, 1, 3), 10000, "1.5")
        self.assertEqual(lc.over(m).total, D(25))                                # the next one is asked about again

    def test_an_old_page_and_others_merchants(self):
        self.ask()
        self.client.post(self.answer, {"do": "new", "last": self.last.pk + 99})
        self.assertEqual(self.fresh().cut_now, D("1.25"))
        self.assertEqual(self.client.get(self.answer).status_code, 405)
        other = Merchant.objects.create(user=User.objects.create_user("o", password="x"), name="Not mine")
        self.assertEqual(self.client.post(reverse("card_cut_answer", args=[other.pk]), {"do": "forget"}).status_code, 404)

    def test_said_when_the_payment_is_saved(self):
        r = self.client.get(reverse("card_entry_new", args=["merchant"]) + f"?merchant={self.rahim.pk}")
        self.assertContains(r, '"agreed": 1.25')
        self.assertContains(r, "overCut()")
