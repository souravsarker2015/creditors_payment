"""How much of a bank's offer is used (offers.py): purchases tied to it, its limits, and the word before it ends."""
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from .. import alerts as al
from .. import offers as of
from ..models import Card, CardEntry, CardOffer, EntryKind
from .test_charges import Base


class OfferUse(Base):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()

    def offer(self, **kw):
        kw = {"card": self.card, "shop": "Daraz", "kind": "back", "rate": D("10"), **kw}
        return CardOffer.objects.create(user=self.me, **kw)

    def buy(self, amount, note="Daraz shoes", day=None, **kw):
        return CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D(amount), note=note, date=day or self.today, **kw)

    def live(self):
        return of.live(self.me, self.today)[0]

    def test_up_to_a_most_in_all(self):
        o = self.offer(most=D("200"), total=D("500"))
        self.assertEqual((self.live().pct, self.live().more), (0, D("5000")))
        self.buy("1000", offer=o)
        self.buy("5000", offer=o)                                  # 200 at most each time
        x = self.live()
        self.assertEqual((x.got, x.rest, x.pct, x.used_up, x.more), (D("300"), D("200"), 60, False, D("2000")))
        self.assertEqual(x.gain(D("9000")), D("200"))
        self.buy("3000", offer=o)
        x = self.live()
        self.assertEqual((x.got, x.rest, x.used_up, x.used_text), (D("500"), D("0"), True, "All used"))

    def test_a_discount_is_counted_back(self):
        o = self.offer(kind="off", rate=D("20"))
        self.assertEqual(of.saved(o, D("800")), D("200"))           # 20% off ৳1,000
        self.assertEqual(of.saved(self.offer(rate=D("20")), D("800")), D("160"))

    def test_each_month_anew(self):
        o = self.offer(times=1, monthly=True)
        before = self.today.replace(day=1) - timedelta(days=3)
        self.buy("1000", offer=o, day=before)
        self.assertFalse(self.live().used_up)
        self.buy("1000", offer=o)
        x = self.live()
        self.assertTrue(x.used_up)
        self.assertIn("again from 1", x.used_text)
        self.assertEqual(x.again.day, 1)
        CardOffer.objects.filter(pk=o.pk).update(until=self.today)
        self.assertIsNone(self.live().again)                        # over before then

    def test_ticked_on_the_form(self):
        o = self.offer()
        url = reverse("card_entry_add", args=[self.card.pk, "spend"])
        data = {"card": self.card.pk, "amount": "900", "date": self.today.isoformat(), "note": "Daraz", "currency": "bdt"}
        r = self.client.post(url, {**data, "offer": o.pk}, follow=True)
        self.assertContains(r, "cashback should come")
        self.assertEqual(CardEntry.objects.get().offer, o)
        self.client.post(url, {**data, "offer": "no"})
        e = CardEntry.objects.order_by("-pk").first()
        self.assertEqual((e.offer, e.offer_no), (None, True))
        for bad in ("999999", "abc", "-1"):
            self.assertEqual(self.client.post(url, {**data, "offer": bad}).status_code, 302)
            self.assertIsNone(CardEntry.objects.order_by("-pk").first().offer)

    def test_asked_afterwards(self):
        o = self.offer(least=D("500"))
        e, small, other = self.buy("900"), self.buy("100"), self.buy("900", note="Apex")
        r = self.client.get(reverse("card_offers"))
        self.assertContains(r, "Was it with this offer?")
        self.assertContains(r, reverse("card_entry_offer", args=[e.pk]))
        for x in (small, other):
            self.assertNotContains(r, reverse("card_entry_offer", args=[x.pk]))
        self.client.post(reverse("card_entry_offer", args=[e.pk]), {"offer": o.pk})
        e.refresh_from_db()
        self.assertEqual(e.offer, o)
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), "Daraz")
        self.client.post(reverse("card_entry_offer", args=[e.pk]), {"offer": "no"})
        self.assertNotContains(self.client.get(reverse("card_offers")), "Was it with this offer?")

    def test_someone_elses(self):
        o, e = self.offer(), self.buy("900")
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse("card_entry_offer", args=[e.pk]), {"offer": o.pk}).status_code, 404)

    def test_the_word_before_it_ends(self):
        o = self.offer(total=D("500"), until=self.today + timedelta(days=1))
        said = lambda: [a for a in al.build(self.me, self.today) if a.key.startswith(f"cardoffer:{o.pk}:")]  # noqa: E731
        self.assertIn("About ৳0 of ৳500 used", said()[0].text)
        self.buy("2000", offer=o)
        self.assertIn("About ৳200 of ৳500 used", said()[0].text)
        self.assertIn("About ৳3,000 more shopping there gets the rest", said()[0].text)
        self.buy("9000", offer=o)
        self.assertEqual(said(), [])

    def test_used_up_isnt_suggested(self):
        o = self.offer(times=1)
        self.buy("900", offer=o)
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]))
        self.assertNotContains(r, "10% cashback")
        self.assertContains(self.client.get(reverse("card_offers")), "All used")

    def test_deleting_the_offer_keeps_the_purchase(self):
        o = self.offer()
        e = self.buy("900", offer=o)
        o.delete()
        e.refresh_from_db()
        self.assertIsNone(e.offer)
        self.assertTrue(Card.objects.filter(pk=self.card.pk).exists())
