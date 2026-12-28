"""Repeating purchases, more: a price that changed, skipping the next one, pause / delete warnings, purchases that look
monthly; money back split like its purchase; the monthly summary email's own switch and "Email it to me"."""
import json
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.core import mail
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import email as em
from .. import repeats as rp
from .. import watch as wt
from ..models import CardEntry, CardRepeat, CardSplit, EntryKind
from .test_family_statement import TODAY
from .test_split_repeat_summary import _Today


class PriceAndSkipTests(_Today):
    def setUp(self):
        super().setUp()
        self.r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1100"), day=5, category=self.home, start=date(2026, 11, 1))
        rp.make_due(self.me, TODAY)                     # 5 Nov, 5 Dec

    def test_a_new_price_is_noticed_and_taken_on(self):
        last = self.r.entries.order_by("-date").first()
        self.assertIsNone(rp.new_price(self.r))
        r = self.client.post(reverse("card_entry_edit", args=[last.pk]), {"card": self.c.pk, "holder": "", "amount": "1250", "category": self.home.pk,
                                                                          "date": "2026-12-05", "note": "Netflix", "splits": ""}, follow=True)
        self.assertContains(r, "Netflix is set at ৳1,100 a month, but the last one was ৳1,250.")
        self.assertContains(r, "Did the price change?")
        self.assertEqual(rp.new_price(self.r), last)
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Set at ৳1,100, but the last one was ৳1,250. Did the price change?")
        r = self.client.post(reverse("card_repeat_price", args=[self.r.pk]), follow=True)
        self.assertContains(r, "Netflix is ৳1,250 a month from now on.")
        self.r.refresh_from_db()
        self.assertEqual(self.r.amount, D("1250"))
        self.assertIsNone(rp.new_price(self.r))

    def test_only_the_latest_one_asks(self):
        first = self.r.entries.order_by("date").first()
        first.amount = D("999")
        first.save()
        self.assertIsNone(rp.new_price(self.r))
        self.assertNotContains(self.client.get(reverse("card_entry_detail", args=[first.pk])), "Did the price change?")

    def test_skip_the_next_one(self):
        r = self.client.post(reverse("card_repeat_skip", args=[self.r.pk]), follow=True)
        self.assertContains(r, "Netflix won&#x27;t be entered on 5 Jan. Next: 5 Feb.")
        self.r.refresh_from_db()
        self.assertEqual(self.r.last_made, date(2027, 1, 5))
        with mock.patch("django.utils.timezone.localdate", return_value=date(2027, 1, 20)):
            self.assertEqual(rp.make_due(self.me, date(2027, 1, 20)).made, [])

    def test_warnings_before_pause_resume_skip_and_delete(self):
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Pause Netflix? It won't be entered from now on")
        self.assertContains(page, "Skip Netflix on 5 Jan? It won't be entered that day, and comes back on 5 Feb.")
        self.assertContains(page, "The 2 purchases it already entered stay on the card.")
        self.client.post(reverse("card_repeat_pause", args=[self.r.pk]))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Resume Netflix?")
        self.assertContains(page, "Paused — not entered until you resume it.")


class LikelyTests(_Today):
    def setUp(self):
        super().setUp()
        for d in (date(2026, 10, 12), date(2026, 11, 11), date(2026, 12, 12)):
            self.buy("299", d, category=self.home, note="Spotify!")
        self.buy("500", date(2026, 11, 2), note="Daraz")          # once: no
        for d in (date(2026, 10, 3), date(2026, 11, 3), date(2026, 12, 3)):
            self.buy("1000" if d.month != 12 else "3000", d, note="Shwapno")      # amounts too far apart: no

    def test_spotted_and_added_from_next_month(self):
        found = rp.likely(self.me, TODAY)
        self.assertEqual([(x.name, x.amount, x.day, x.months) for x in found], [("Spotify!", D("299"), 12, 3)])
        url = found[0].add_url(TODAY)
        self.assertIn("start=2027-01-01", url)                   # charged this month already: from next month
        page = self.client.get(url)
        self.assertContains(page, 'value="Spotify!"')
        self.assertContains(page, 'value="2027-01-01"')
        self.assertContains(self.client.get(reverse("card_repeats")), "These look like they repeat every month")
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "a subscription?")
        CardRepeat.objects.create(card=self.c, name="spotify", amount=D("299"), day=12, start=date(2027, 1, 1))
        self.assertEqual(rp.likely(self.me, TODAY), [])

    def test_not_monthly(self):
        key = rp.likely(self.me, TODAY)[0].dismiss
        r = self.client.post(reverse("card_repeat_not"), {"key": key, "name": "Spotify!"}, follow=True)
        self.assertContains(r, "Spotify! won&#x27;t be suggested again.")
        self.assertEqual(rp.likely(self.me, TODAY, UserProfile.objects.get(user=self.me).card_not_repeats), [])
        self.assertNotContains(self.client.get(reverse("card_repeats")), "These look like they repeat every month")

    def test_repeat_every_month_from_a_purchase(self):
        e = CardEntry.objects.filter(note="Daraz").get()
        page = self.client.get(reverse("card_entry_detail", args=[e.pk]))
        self.assertContains(page, "Repeat every month")
        self.assertContains(page, "name=Daraz")


class RefundSplitTests(_Today):
    def test_money_back_splits_like_its_purchase(self):
        e = self.buy("3000", date(2026, 12, 9), category=self.food, note="Shwapno")
        CardSplit.objects.bulk_create([CardSplit(entry=e, category=self.food, amount=D("2000")), CardSplit(entry=e, category=self.home, amount=D("1000"))])
        detail = self.client.get(reverse("card_entry_detail", args=[e.pk]))
        self.assertContains(detail, "Money back for this")
        url = reverse("card_entry_add", args=[self.c.pk, "refund"]) + f"?refund_of={e.pk}"
        page = self.client.get(url)
        self.assertContains(page, "&quot;category&quot;: %d" % self.home.pk)
        self.assertContains(page, 'value="Back: Shwapno"')
        r = self.client.post(url, {"card": self.c.pk, "holder": "", "amount": "1500", "category": self.food.pk, "date": "2026-12-12",
                                   "note": "Back: Shwapno", "splits": json.dumps([{"category": self.home.pk, "amount": "1000"}])}, follow=True)
        self.assertEqual(r.status_code, 200)
        back = CardEntry.objects.get(kind=EntryKind.REFUND)
        self.assertEqual(sorted((s.category.name, s.amount) for s in back.splits.all()), [("Groceries", D("500")), ("Household", D("1000"))])
        self.assertEqual(wt.cat_sums(CardEntry.objects.all()), {self.food.pk: D("1500"), self.home.pk: D("0")})


class SummarySwitchTests(_Today):
    def setUp(self):
        super().setUp()
        self.buy("4000", date(2026, 11, 3), category=self.food)

    def test_its_own_switch(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_alerts": False, "card_summary_email": True})
        p = UserProfile.objects.get(user=self.me)
        self.assertTrue(em.summary_due(p, date(2026, 12, 3)))
        self.assertFalse(em.summary_due(p, date(2026, 12, 14)))
        self.assertIn(self.me, list(em.pending(date(2026, 12, 3))))
        em._after(self.me, "http://testserver/")
        UserProfile.objects.filter(user=self.me).update(card_summary_email=False)
        self.assertEqual(em.send_summary(self.me, date(2026, 12, 3)), "nothing")
        self.assertEqual(len(mail.outbox), 0)
        UserProfile.objects.filter(user=self.me).update(card_summary_email=True)
        self.assertEqual(em.send_summary(self.me, date(2026, 12, 3)), "sent")
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(em.summary_due(UserProfile.objects.get(user=self.me), date(2026, 12, 4)))

    def test_turn_off_and_on_and_send_now(self):
        UserProfile.objects.get_or_create(user=self.me)
        r = self.client.post(reverse("card_summary_email"), {"action": "off"}, follow=True)
        self.assertContains(r, "The monthly summary email is off.")
        self.assertFalse(UserProfile.objects.get(user=self.me).card_summary_email)
        r = self.client.post(reverse("card_summary_email"), {"action": "send", "month": "2026-12"}, follow=True)
        self.assertContains(r, "Sent to me@example.com.")
        self.assertEqual(mail.outbox[-1].subject, "Your cards in December so far: ৳0 spent")
        self.client.post(reverse("card_summary_email"), {"action": "send", "month": "2026-11"})
        self.assertEqual(mail.outbox[-1].subject, "Your cards in November: ৳4,000 spent")
        self.client.post(reverse("card_summary_email"), {"action": "on"})
        self.assertTrue(UserProfile.objects.get(user=self.me).card_summary_email)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Monthly summary, early each month")
