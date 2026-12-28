"""An add-on card's own yearly fee (services.fee_cards) and the airport lounge visits left (care.lounge)."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.urls import reverse

from .. import alerts as al, care, plan as pl, services as sv
from ..models import LOUNGE_ANY, AddonCard, Card, LoungeVisit
from .test_usd_fix import Base as Clock
from .test_care import Base


class FeeBase(Clock):
    """16 Dec 2026. City Amex: a fee of ৳5,000 in March, skipped with 18 purchases. Rina's add-on card: ৳2,000 of its own."""

    def setUp(self):
        super().setUp()
        Card.objects.filter(pk=self.card.pk).update(annual_fee=D("5000"), fee_vat=D("15"), annual_fee_month=3, waive_count=18)
        self.card = Card.objects.get(pk=self.card.pk)
        self.rina = AddonCard.objects.create(card=self.card, name="Rina", annual_fee=D("2000"), fee_vat=D("15"))

    def set(self, **kw):
        AddonCard.objects.filter(pk=self.rina.pk).update(**kw)
        self.rina.refresh_from_db()
        self.card = Card.objects.get(pk=self.card.pk)

    def fees(self):
        return [(sv.fee_for(c).name if sv.fee_for(c) else "", c.annual_due, c.annual_fee_month) for c in sv.fee_cards(self.card)]

    def buy(self, n, **kw):
        for i in range(n):
            e = self.spend("500", self.today - timedelta(days=i + 1))
            if kw:
                type(e).objects.filter(pk=e.pk).update(**kw)


class AddonFeeTests(FeeBase):
    def test_every_fee_on_the_cards_bills(self):
        self.assertEqual(self.fees(), [("", D("5750.00"), 3), ("Rina", D("2300.00"), 3)])       # no month of its own: the card's
        self.set(annual_fee_month=8)
        self.assertEqual(self.fees()[1], ("Rina", D("2300.00"), 8))
        self.set(is_active=False)
        self.assertEqual(len(self.fees()), 1)
        self.set(is_active=True, annual_fee=None)
        self.assertEqual(len(self.fees()), 1)
        self.assertEqual(self.card.name, "City Amex")                                     # the copy never touches the card

    def test_the_plan_sets_both_aside(self):
        st = sv.card_state(self.card, self.today)
        out = pl._annual_fees(st, self.today, date(2027, 6, 30))
        self.assertEqual(sum(out.values()), D("8050.00"))
        self.set(annual_fee_month=4)
        self.assertEqual(sorted(pl._annual_fees(sv.card_state(self.card, self.today), self.today, date(2027, 6, 30)).values()), [D("2300.00"), D("5750.00")])

    def test_its_own_target_counts_only_what_they_buy(self):
        self.set(waive_count=5)
        self.buy(3, holder=self.rina)
        self.buy(4)
        main, theirs = sv.card_waivers(self.card, self.today)
        self.assertEqual((main.count, theirs.count), (4, 3))
        self.assertFalse(theirs.done)
        self.buy(2, holder=self.rina)
        self.assertTrue(sv.card_waivers(self.card, self.today)[1].done)
        self.assertEqual(sum(pl._annual_fees(sv.card_state(self.card, self.today), self.today, date(2027, 6, 30)).values()), D("5750.00"))

    def test_skipped_along_with_the_main_card(self):
        self.set(waive_with_card=True)
        self.buy(10, holder=self.rina)
        self.buy(8)
        self.assertEqual([w.count for w in sv.card_waivers(self.card, self.today)], [18])       # one target, theirs counts for it
        self.assertEqual(pl._annual_fees(sv.card_state(self.card, self.today), self.today, date(2027, 6, 30)), {})

    def test_the_first_year_free(self):
        self.set(opened_on=date(2026, 9, 1), first_year_free=True)
        self.assertEqual(sum(pl._annual_fees(sv.card_state(self.card, self.today), self.today, date(2027, 6, 30)).values()), D("5750.00"))

    def test_the_reminder_names_them(self):
        got = [a for a in al.build(self.me, date(2027, 2, 10)) if a.key.startswith("annual:")]
        self.assertEqual([a.key for a in got], [f"annual:{self.card.pk}-{self.rina.pk}:2027"])
        self.assertIn("Rina", got[0].title)
        self.assertIn("Ask the bank to close it", got[0].text)
        self.set(waive_count=5)
        self.assertTrue([a for a in al.build(self.me, date(2027, 2, 25)) if a.key.startswith(f"waive:{self.card.pk}-{self.rina.pk}:")])

    def test_a_fee_recorded_is_theirs_by_name_or_by_its_amount(self):
        from ..models import CardEntry

        def charge(amount, day, **kw):
            return CardEntry.objects.create(card=self.card, kind="charge", charge_type="annual", amount=D(amount), date=day, **kw)

        a, b, c = charge("5750", date(2026, 3, 5)), charge("2300", date(2026, 3, 5)), charge("2300", date(2027, 3, 5), holder=self.rina)
        got = sv.fee_owners(sv.fee_cards(self.card), [a, b, c])
        self.assertEqual([sv.fee_for(got[x.pk]) for x in (a, b, c)], [None, self.rina, self.rina])

    def test_the_form_and_the_pages(self):
        url = reverse("card_addon_edit", args=[self.rina.pk])
        self.assertContains(self.client.get(url), "Its annual fee")
        data = {"name": "Rina", "is_active": "on", "annual_fee": "1500", "fee_vat": "15", "annual_fee_month": "5", "waive_count": "6", "waive_rule": "any"}
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.rina.refresh_from_db()
        self.assertEqual((self.rina.annual_fee, self.rina.annual_fee_month, self.rina.waive_count), (D("1500"), 5, 6))
        page = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(page, "City Amex · Rina")
        self.assertEqual(self.client.get(reverse("card_dashboard"), {"part": "all"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("card_plan")).status_code, 200)


class LoungeTests(Base):
    def setUp(self):
        super().setUp()
        self.card.lounge_free = 4
        self.card.save()

    def go(self, people=1, day=None, **kw):
        return self.client.post(reverse("card_lounge", args=[self.card.pk]), {"date": (day or self.today).isoformat(), "people": people, "place": "Balaka", **kw}, follow=True)

    def test_counted_down_and_past_the_free_ones(self):
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), 'id="lounge"')
        self.assertContains(self.go(3), "1 free visit left this year")
        lg = care.lounge(self.card, self.today)
        self.assertEqual((lg.used, lg.left, lg.extra, lg.dots), (3, 1, 0, [True, True, True, False]))
        self.assertContains(self.go(2), "past this year")
        lg = care.lounge(self.card, self.today)
        self.assertEqual((lg.used, lg.left, lg.extra), (5, 0, 1))

    def test_it_starts_again_each_year(self):
        LoungeVisit.objects.create(card=self.card, date=date(self.today.year - 1, 6, 1), people=4)
        lg = care.lounge(self.card, self.today)
        self.assertEqual((lg.left, len(lg.before)), (4, 1))

    def test_no_end_to_them_and_not_followed(self):
        self.card.lounge_free = LOUNGE_ANY
        self.card.save()
        self.go(9)
        lg = care.lounge(self.card, self.today)
        self.assertTrue(lg.any and lg.extra == 0 and lg.dots == [])
        self.card.lounge_free = None
        self.card.save()
        self.assertIsNone(care.lounge(self.card, self.today))
        self.assertNotContains(self.client.get(reverse("card_detail", args=[self.card.pk])), 'id="lounge"')

    def test_deleted_with_undo_and_only_your_own(self):
        from django.contrib.auth.models import User

        self.go()
        v = LoungeVisit.objects.get()
        self.assertEqual(self.client.get(reverse("card_lounge_delete", args=[v.pk])).status_code, 405)
        other = User.objects.create_user("other", password="x-long-pass-1")
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("card_lounge_delete", args=[v.pk])).status_code, 404)
        self.client.force_login(self.me)
        self.client.post(reverse("card_lounge_delete", args=[v.pk]))
        self.assertFalse(LoungeVisit.objects.exists())

    def test_a_visit_to_come_is_refused(self):
        self.go(day=self.today + timedelta(days=3))
        self.assertFalse(LoungeVisit.objects.exists())
