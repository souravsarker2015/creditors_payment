"""The merchants' report card (report_card.py): times kept and missed, what each cost, worked out by hand here."""
from datetime import date, timedelta
from decimal import Decimal as D
import random

from django.urls import reverse
from django.utils import timezone

from .. import promise as pr
from .. import report_card as rc
from .. import services as sv
from .. import turnaround as tr
from ..models import CardEntry, EntryKind, Merchant, MerchantReturn
from .test_promise import PromiseBase, at


class ReportCardTests(PromiseBase):
    def add(self, day, amount, fee=0, back=None, merchant=None):
        e = CardEntry(card=self.ucb, kind=EntryKind.MERCHANT, merchant=merchant or self.rahim, amount=D(amount), fee=D(fee), date=day)
        pr.stamp(e, back)
        e.save()
        return e

    def got(self, day, amount, merchant=None):
        return MerchantReturn.objects.create(merchant=merchant or self.rahim, wallet=self.bank, amount=D(amount), date=day)

    def card(self, m=None, year=2026):
        return next((c for c in rc.year(self.me, year, timezone.now()) if c.merchant == (m or self.rahim)), None)

    def test_kept_missed_and_coming(self):
        self.add(date(2026, 10, 1), 10000, 150, at(3, month=10))
        self.got(date(2026, 10, 3), 9850)                                       # kept, the last day
        self.add(date(2026, 11, 1), 20000, 300, at(3, month=11))
        self.got(date(2026, 11, 2), 10000)
        self.got(date(2026, 11, 6), 9700)                                       # missed: the rest three days late
        self.add(date(2026, 12, 1), 30000, 450, at(28))                         # to come
        c = self.card()
        self.assertEqual((c.kept, c.missed, c.coming, c.pct, c.tone), (1, 1, 1, 50, "critical"))
        self.assertEqual([(x[1], x[2], x[3]) for x in c.late], [(date(2026, 11, 3), date(2026, 11, 6), 3)])
        self.assertEqual((c.count, c.given, c.cut, c.reached), (3, D(60000), D(900), D(59100)))
        self.assertEqual(c.per, D("1.52"))                                      # 900 / 59,100

    def test_a_time_over_and_a_time_moved_after_it(self):
        e = self.add(date(2026, 12, 20), 10000, 0, at(24))
        self.assertEqual((self.card().kept, self.card().missed), (0, 1))
        pr.set_time([e], at(28))
        self.assertEqual((self.card().missed, self.card().coming), (1, 1))
        self.got(date(2026, 12, 26), 10000)
        self.assertEqual((self.card().kept, self.card().missed), (1, 1))

    def test_no_times_given(self):
        self.add(date(2026, 12, 1), 10000)
        c = self.card()
        self.assertEqual((c.pct, c.tone, c.per), (None, "muted", D(0)))

    def test_what_the_cheapest_would_have_cost(self):
        karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D(1))
        self.add(date(2026, 5, 1), 100000, 2000)
        c = self.card()
        self.assertEqual((c.than, c.more), (karim, D(1010)))                    # 98,000 reached: Karim takes 98,000 / 99 = 989.9
        self.add(date(2026, 6, 1), 100000, 3000, merchant=karim)                # …but really took 3%
        self.assertIsNone(self.card().than)
        self.assertEqual(self.card(karim).than, self.rahim)

    def test_each_year_by_itself(self):
        CardEntry.objects.create(card=self.ucb, kind=EntryKind.MERCHANT, merchant=self.rahim, amount=D(5000), fee=D(50), date=date(2026, 1, 5))
        self.assertIsNone(self.card(year=2025))
        self.assertEqual(self.card().cut, D(50))
        self.assertEqual(rc.years(self.me, date(2026, 12, 26)), [2026])

    def test_settled_agrees_with_the_learned_days(self):
        r = random.Random(7)
        for i in range(40):
            CardEntry.objects.all().delete()
            MerchantReturn.objects.all().delete()
            d, owed = date(2026, 2, 1), 0
            for _n in range(r.randint(1, 9)):
                d += timedelta(days=r.randint(0, 9))
                if owed == 0 or r.random() < .5:
                    a = r.randint(1, 40) * 500
                    self.add(d, a)
                    owed += a
                else:
                    a = min(owed, r.randint(1, 40) * 500)
                    self.got(d, a)
                    owed -= a
            row = sv.merchant_rows(self.me, date(2026, 12, 26))[0]
            done = rc.settled(row)
            still = {o.entry.pk for o in sv.merchant_open(row)} if row.owed >= 1 else set()
            self.assertEqual({e.pk for e, day in done if day is None}, still, i)
            self.assertEqual(sorted((day - e.date).days for e, day in done if day), sorted(self.days(row)), i)

    def days(self, row):
        """Every payment's days, counted another way: when the money back in all first covered it."""
        out, need = [], D(0)
        backs = sorted(MerchantReturn.objects.all(), key=lambda x: (x.date, x.pk))
        for e in sorted(CardEntry.objects.all(), key=lambda x: (x.date, x.pk)):
            need += e.amount
            total = D(0)
            for b in backs:
                total += b.amount
                if total >= need:
                    out.append((b.date - e.date).days)
                    break
        return out

    def test_the_pages(self):
        self.add(date(2026, 10, 1), 10000, 150, at(3, month=10))
        self.got(date(2026, 10, 5), 9850)
        r = self.client.get(reverse("card_merchant_report"))
        self.assertContains(r, "Rahim")
        self.assertContains(r, "2 days late")
        self.assertEqual((r.context["kept"], r.context["times"], r.context["cut"]), (0, 1, D(150)))
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), 'id="report"')
        self.assertContains(self.client.get(reverse("card_merchants")), reverse("card_merchant_report"))
        self.assertEqual(self.client.get(reverse("card_merchant_report") + "?year=2019").status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("card_merchant_report")).status_code, 302)
