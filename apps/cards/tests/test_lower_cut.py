"""Asking a merchant for a lower cut (lower_cut.py): what it would have saved, worked out by hand; what it saves from here on; the
message; and the new cut once they agree."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings

from .. import lower_cut as lc
from .. import plan as pl
from .. import report_card as rc
from .. import services as sv
from ..models import CardEntry, Merchant, MerchantReturn
from .test_promise import PromiseBase, at


class SavesTests(SimpleTestCase):
    def test_by_hand(self):
        self.assertEqual(lc.saves([(D(100000), D(1500)), (D(33333), D(500))], D("0.25")), D("333.33"))        # 250 + 83.33
        self.assertEqual(lc.saves([(D(100000), D(100)), (D(5000), D(0))], D("0.25")), D(100))                  # never more than they took
        self.assertEqual(lc.saves([], D("0.25")), 0)

    def test_percent_in_words(self):
        self.assertEqual([lc.pct(D(x)) for x in ("1.50", "2.00", "10", "0.25")], ["1.5", "2", "10", "0.25"])


class LowerTests(PromiseBase):
    def setUp(self):
        super().setUp()
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=D("1.5"), phone="01711000000")
        self.rahim.refresh_from_db()
        self.pay_him(date(2026, 3, 1), 100000)
        self.pay_him(date(2026, 12, 1), 80000)

    def pay_him(self, day, amount, rate="1.5", m=None):
        return CardEntry.objects.create(card=self.city, kind="merchant", merchant=m or self.rahim, amount=D(amount), fee=D(amount) * D(rate) / 100, fee_rate=D(rate), date=day)

    def back(self):
        """Rahim gave it all back: the City bill is yours to pay, and he can be used for it."""
        MerchantReturn.objects.create(merchant=self.rahim, wallet=self.bank, amount=D(177300), date=date(2026, 12, 3))

    def low(self, m=None, year=2026):
        today = date(2026, 12, 26)
        return lc.lowers(self.me, rc.year(self.me, year, timezone.now()), today).get((m or self.rahim).pk)

    def test_this_year(self):
        x = self.low()
        self.assertEqual((x.rate, x.to, x.given, x.count, x.cut, x.saved), (D("1.5"), D("1.25"), D(180000), 2, D(2700), D(450)))        # 180,000 × 0.25%
        self.assertEqual(x.text, "Hi Rahim, in 2026 I paid you ৳1,80,000 by card, in 2 payments. Could you take 1.25% instead of 1.5% from now on? I'd like to keep coming to you. Thanks!")
        self.assertIn("wa.me/8801711000000", x.link)

    def test_ahead_is_the_plan_made_again(self):
        self.back()
        today = date(2026, 12, 26)
        s = pl.prepare(self.me, today)
        a, b = pl.simulate(s, D(10000)), pl.simulate(lc.with_rate(s, self.rahim.pk, D("1.25")), D(10000))
        self.assertGreater(a.cost, b.cost)
        self.assertEqual({x.rate for p in b.bills for x in p.parts if x.kind == "roll"}, {D("1.25")})
        self.assertEqual(self.low().ahead, (a.cost - b.cost).quantize(D(1)))
        self.go(at(26, 16))                                                                  # (after the payments were recorded)
        # just what the plan says once it's really their cut
        lc.agree(self.rahim, D("1.25"))
        self.assertEqual(pl.simulate(pl.prepare(self.me, today), D(10000)).cost, b.cost)

    def test_the_setup_itself_is_not_changed(self):
        s = pl.prepare(self.me, date(2026, 12, 26))
        lc.with_rate(s, self.rahim.pk, D(0))
        self.assertEqual((s.board[0].rate, s.way.rate), (D("1.5"), D("1.5")))

    def test_someone_cheaper_is_a_reason(self):
        self.assertIsNone(self.low().other)
        k = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D(1))
        self.assertEqual(self.low().other.merchant, k)
        self.assertContains(self.client.get(reverse("card_merchant_report")), "Karim takes 1%. That's a good reason to give.")

    def test_nothing_to_ask(self):
        self.assertIsNotNone(self.low())
        with mock.patch.object(sv, "merchant_rate", return_value=D("0.25")):                 # as small as the step already
            self.assertIsNone(self.low())
        Merchant.objects.filter(pk=self.rahim.pk).update(is_active=False)
        self.assertIsNone(self.low())

    def test_the_admins_step(self):
        self.site(lower_cut=D("0.5"))
        self.assertEqual((self.low().to, self.low().saved), (D(1), D(900)))

    def test_they_agreed(self):
        url = reverse("card_lower_cut", args=[self.rahim.pk])
        self.go(at(26, 16))
        r = self.client.post(url, {"rate": "1.25"}, follow=True)
        self.assertContains(r, "Saved: Rahim takes 1.25% from now on, not 1.5%.")
        self.rahim.refresh_from_db()
        self.assertEqual((self.rahim.fee_rate, sv.merchant_rate(self.rahim), self.rahim.cut_from), (D("1.25"), D("1.25"), self.now))
        self.assertEqual({w.rate for w in pl.prepare(self.me, date(2026, 12, 26)).ways[self.ucb.pk] if w.merchant}, {D("1.25")})
        self.go(at(26, 17))
        self.pay_him(date(2026, 12, 26), 1000, "1.4")                                        # …until they take another
        self.assertEqual(sv.merchant_rate(self.rahim), D("1.4"))

    def test_bad_rates_and_others_merchants(self):
        url = reverse("card_lower_cut", args=[self.rahim.pk])
        for bad in ("", "abc", "100", "-1"):
            self.client.post(url, {"rate": bad})
            self.assertEqual(sv.merchant_rate(self.rahim), D("1.5"), bad)
        self.assertEqual(self.client.get(url).status_code, 405)
        from django.contrib.auth.models import User
        other = Merchant.objects.create(user=User.objects.create_user("o", password="x"), name="Not mine", fee_rate=2)
        self.assertEqual(self.client.post(reverse("card_lower_cut", args=[other.pk]), {"rate": "1"}).status_code, 404)
        self.assertNotIn("evil", self.client.post(url, {"rate": "1.4", "next": "https://evil.example/"}).url)

    def test_the_edit_form_counts_too(self):
        """Their cut changed on the merchant's own form is their cut from then on, though the last payment had another."""
        self.go(at(26, 16))
        data = {"name": "Rahim", "fee_rate": "1.1", "phone": "", "email": "", "notes": "", "is_active": "on"}
        self.client.post(reverse("card_merchant_edit", args=[self.rahim.pk]), data)
        self.rahim.refresh_from_db()
        self.assertEqual((sv.merchant_rate(self.rahim), self.rahim.cut_from), (D("1.1"), self.now))
        self.client.post(reverse("card_merchant_edit", args=[self.rahim.pk]), {**data, "name": "Rahim Store"})
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).cut_from, self.now)

    def test_the_pages(self):
        for url in (reverse("card_merchant_report"), reverse("card_merchant_detail", args=[self.rahim.pk])):
            page = self.client.get(url)
            self.assertContains(page, "0.25% less would have saved you ৳450 in 2026")
            self.assertContains(page, reverse("card_lower_cut", args=[self.rahim.pk]))

    def test_after_a_restore_their_cut_is_the_same(self):
        import tempfile
        from pathlib import Path

        from django.contrib.auth.models import User

        from apps.core import personal_backup as pb
        from apps.core.my_data import build_zip

        self.go(at(26, 16))
        lc.agree(self.rahim, D("1.25"))
        self.go(at(28, 9))
        other = User.objects.create_user("o", password="x")
        path = Path(tempfile.mkdtemp()) / "me.zip"
        path.write_bytes(build_zip(self.me)[0])
        pb.restore(other, pb.read(path), keep_copy=False)
        m = Merchant.objects.get(user=other, name="Rahim")
        self.assertEqual((sv.merchant_rate(m), m.cut_from), (D("1.25"), at(26, 16)))
