"""Your year with the cards on one page (year_end.py): the same figures as the pages it links to, and what to change."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from .. import services as sv
from .. import year_end as ye
from ..models import CardEntry, Merchant, MerchantReturn
from .test_promise import PromiseBase, at


class YearEndTests(PromiseBase):
    def setUp(self):
        super().setUp()
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=1)
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=2)
        self.rahim.refresh_from_db()

    def through(self, m, amount, fee, day, card=None):
        e = CardEntry.objects.create(card=card or self.city, kind="merchant", merchant=m, amount=D(amount), fee=D(fee), date=day)
        MerchantReturn.objects.create(merchant=m, wallet=self.bank, amount=D(amount) - D(fee), date=day)
        return e

    def fill(self):
        self.through(self.rahim, 100000, 2000, date(2026, 3, 1))
        self.through(self.karim, 50000, 500, date(2026, 5, 1))
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="interest", amount=D(700), date=date(2026, 5, 20))
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="annual", amount=D(1500), date=date(2026, 6, 1))

    def year(self, y=2026):
        return ye.year_end(self.me, y, timezone.now(), self.now.date())

    def test_by_hand(self):
        self.fill()
        y = self.year()
        self.assertEqual({p.kind: p.amount for p in y.parts}, {"cuts": D(2500), "interest": D(700), "fees": D(1500)})
        self.assertEqual((y.total, y.before, y.so_far, y.end), (D(4700), None, True, date(2026, 12, 26)))
        self.assertEqual([(m.day.month, m.total) for m in y.months if m.total], [(3, D(2000)), (5, D(1200)), (6, D(1500))])
        self.assertEqual(len(y.months), 12)
        self.assertEqual((y.best.merchant.name, y.dearest.merchant.name, y.only), ("Karim", "Rahim", None))
        self.assertEqual(y.dear_month.day, date(2026, 3, 1))
        whole = sv.costs([e for st in sv.states(self.me, self.now.date()) for e in st.events], date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(y.total, whole.total)

    def test_every_cost_has_its_kind(self):
        """A new field of services.Costs must get a place here: the parts always make up the whole."""
        c = sv.Costs()
        named = {f for fields in ye.KINDS.values() for f in fields}
        for n, f in enumerate(sorted(named), 1):
            setattr(c, f, D(n))
        self.assertEqual(sum(ye._parts(c).values()), c.total)
        money = {k for k, v in vars(sv.Costs()).items() if isinstance(v, D)}
        for f in money - named:                                                  # anything else in there isn't a cost of its own
            x = sv.Costs()
            setattr(x, f, D(5))
            self.assertEqual(x.total, 0, f)

    def test_what_to_change(self):
        self.fill()
        y = self.year()
        got = {t.title: t.save for t in y.tips}
        self.assertEqual(got["Pay every bill in full by its date"], D(700))
        self.assertEqual(got["Use Karim instead of Rahim"], y.merchants[0].more if y.merchants[0].merchant == self.rahim else y.merchants[1].more)
        self.assertEqual(got["Ask the bank to take off UCB's yearly fee"], D(1500))
        self.assertEqual(got["Ask for a lower cut"], D(375))                                       # 0.25% of 1,50,000
        saves = [t.save for t in y.tips if t.save]
        self.assertEqual(saves, sorted(saves, reverse=True))

    def test_against_the_year_before(self):
        self.fill()
        self.through(self.rahim, 10000, 200, date(2025, 6, 1))
        self.through(self.rahim, 10000, 200, date(2025, 12, 30))                                   # after this day of the year: not counted against a year so far
        y = self.year()
        self.assertEqual((y.before, y.change), (D(200), D(4500)))
        self.assertContains(self.client.get(reverse("card_year")), "than the same days of the year before")
        self.assertEqual((self.year(2025).total, self.year(2025).so_far), (D(400), False))

    def test_the_page(self):
        self.fill()
        r = self.client.get(reverse("card_year"))
        for words in ("Your 2026 with the cards", "৳4,700", "What to change in 2027", "Use Karim instead of Rahim", "The one to keep", "The dearest", "The dearest was March: ৳2,000"):
            self.assertContains(r, words)
        for name in ("card_review", "card_dashboard"):
            self.assertContains(self.client.get(reverse(name), {"part": "all"}), reverse("card_year"))
        self.assertEqual(self.client.get(reverse("card_year") + "?year=1999").context["y"].year, 2026)
        self.assertEqual(self.client.get(reverse("card_year") + "?year=x").context["y"].year, 2026)

    def test_january_looks_back(self):
        self.fill()
        self.go(at(5, 9, month=1, year=2027))
        r = self.client.get(reverse("card_year"))
        self.assertEqual((r.context["y"].year, r.context["y"].so_far, r.context["next"]), (2026, False, 2027))
        self.assertEqual(self.client.get(reverse("card_year") + "?year=2027").context["y"].year, 2027)

    def test_one_merchant_and_nothing(self):
        self.assertContains(self.client.get(reverse("card_year")), "Nothing on the cards in 2026")
        self.through(self.rahim, 100000, 2000, date(2026, 3, 1))
        y = self.year()
        self.assertEqual((y.best, y.dearest, y.only.merchant), (None, None, self.rahim))
        self.assertContains(self.client.get(reverse("card_year")), "Your only merchant")
