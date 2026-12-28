"""Repeating purchases, more: a break for a set time that ends by itself, every free trial in one place, ticking off the
subscriptions on a bill against the bank's statement, settling several months (or paying family plans ahead) in one
tap, and the subscriptions tile on the cards dashboard."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.core import personal_backup as pb
from apps.core.tests.test_my_backup import MyBackupBase
from apps.wallets.models import Wallet

from .. import alerts as al
from .. import repeats as rp
from ..models import AddonCard, AddonSettle, Card, CardEntry, CardRepeat, EntryKind, RepeatPart
from .test_family_statement import TODAY            # 14 Dec 2026
from .test_split_repeat_summary import _Today


class HoldTests(_Today):
    def setUp(self):
        super().setUp()
        self.gym = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=28, start=date(2026, 1, 1),
                                             last_made=date(2026, 11, 28))
        self.url = reverse("card_repeat_hold", args=[self.gym.pk])

    def test_the_menu_says_when_it_is_back(self):
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Take a break — back on by itself")
        self.assertContains(page, "For 2 months")
        self.assertContains(page, "back 28 Feb")
        self.assertContains(page, "Until I resume it")

    def test_a_break_skips_its_days_and_comes_back_by_itself(self):
        r = self.client.post(self.url, {"months": "2"}, follow=True)
        self.assertContains(r, "it isn&#x27;t entered on 28 Dec, 28 Jan, and it&#x27;s back on by itself on 28 Feb 2027")
        self.gym.refresh_from_db()
        self.assertEqual((self.gym.last_made, self.gym.hold_until, self.gym.is_active), (date(2027, 1, 28), date(2027, 2, 28), True))
        self.assertContains(r, "On a break until 28 Feb")
        self.assertContains(r, "Back on now")
        self.assertEqual(rp.due_days(self.gym, date(2027, 2, 27)), [])                 # nothing while on the break
        self.assertEqual(rp.due_days(self.gym, date(2027, 2, 28)), [date(2027, 2, 28)])
        self.assertFalse(rp.on_hold(self.gym, date(2027, 2, 28)))                       # over by itself

    def test_a_word_before_it_starts_again(self):
        rp.hold(self.gym, TODAY, 1)
        self.assertFalse([x for x in al.build(self.me, TODAY) if x.key.startswith("back:")])
        a = [x for x in al.build(self.me, date(2027, 1, 25)) if x.key.startswith("back:")]
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0].key, f"back:{self.gym.pk}:2027-01-28")
        self.assertIn("Gym starts again in 3 days", a[0].title)
        self.assertEqual(a[0].action, "Pause it longer")

    def test_longer_and_back_on_now(self):
        rp.hold(self.gym, TODAY, 1)                                # 28 Dec skipped, back 28 Jan
        self.client.post(self.url, {"months": "2"})                # longer: 28 Jan and 28 Feb skipped as well
        self.gym.refresh_from_db()
        self.assertEqual((self.gym.last_made, self.gym.hold_until), (date(2027, 2, 28), date(2027, 3, 28)))
        r = self.client.post(self.url, {"action": "end"}, follow=True)
        self.assertContains(r, "Gym is back on now. Next: 28 Dec.")
        self.gym.refresh_from_db()
        self.assertEqual((self.gym.last_made, self.gym.hold_until), (TODAY - timedelta(days=1), None))

    def test_pausing_or_resuming_ends_the_break(self):
        rp.hold(self.gym, TODAY, 2)
        self.client.post(reverse("card_repeat_pause", args=[self.gym.pk]))
        self.gym.refresh_from_db()
        self.assertEqual((self.gym.is_active, self.gym.hold_until, self.gym.last_made), (False, None, TODAY - timedelta(days=1)))
        self.client.post(reverse("card_repeat_pause", args=[self.gym.pk]))
        self.gym.refresh_from_db()
        self.assertEqual(rp.next_day(self.gym, TODAY), date(2026, 12, 28))

    def test_only_monthly_and_only_the_set_lengths(self):
        yearly = CardRepeat.objects.create(card=self.c, name="Domain", amount=D("1500"), day=27, every=12, start=date(2026, 12, 1))
        r = self.client.post(reverse("card_repeat_hold", args=[yearly.pk]), {"months": "2"}, follow=True)
        self.assertContains(r, "can&#x27;t take a break like that")
        self.client.post(self.url, {"months": "5"})
        self.gym.refresh_from_db()
        self.assertIsNone(self.gym.hold_until)
        other = get_user_model().objects.create_user("other", password="pw")
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url, {"months": "2"}).status_code, 404)


class TrialTests(_Today):
    def test_every_trial_in_one_place(self):
        CardRepeat.objects.create(card=self.c, name="ChatGPT Plus", amount=D("2400"), day=18, start=date(2026, 12, 18),
                                  trial_until=date(2026, 12, 18))
        CardRepeat.objects.create(card=self.c, name="Hoichoi", amount=D("299"), day=10, start=date(2027, 1, 10),
                                  trial_until=date(2027, 1, 10))
        CardRepeat.objects.create(card=self.c, name="Old", amount=D("100"), day=1, start=date(2026, 1, 1),
                                  trial_until=date(2026, 12, 1))                       # over: not a trial any more
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, 'id="rp-trials"')
        self.assertContains(page, "2 free trials")
        self.assertContains(page, "If you keep them all, that's ৳2,699 a month more.")
        self.assertContains(page, "Your free ChatGPT Plus ends Fri, 18 Dec")
        self.assertContains(page, "4 days left")
        self.assertContains(page, "27 days left")
        self.assertNotContains(page, "Your free Old")
        self.assertEqual([t.rep.name for t in rp.trials(list(CardRepeat.objects.select_related("card")), TODAY)], ["ChatGPT Plus", "Hoichoi"])


class BillSubsTests(_Today):
    """The 5 Dec bill counts 5 Nov – 4 Dec."""

    def setUp(self):
        super().setUp()
        self.net = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=20, start=date(2026, 1, 1),
                                             last_made=date(2026, 12, 13))
        self.spot = CardRepeat.objects.create(card=self.c, name="Spotify", amount=D("300"), day=25, start=date(2026, 1, 1),
                                              last_made=date(2026, 12, 13))
        self.e1 = CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D("1200"), date=date(2026, 11, 20), repeat=self.net, note="Netflix")
        self.e2 = CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D("300"), date=date(2026, 11, 25), repeat=self.spot, note="Spotify")
        self.later = CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D("1200"), date=date(2026, 12, 6), repeat=self.net, note="Netflix")
        self.page = reverse("card_bill_check", args=[self.c.pk, "2026-12-05"])
        self.url = reverse("card_bill_subs", args=[self.c.pk, "2026-12-05"])

    def test_tick_them_off(self):
        page = self.client.get(self.page)
        self.assertContains(page, "Subscriptions on this bill")
        self.assertContains(page, f'name="seen" value="{self.e1.pk}"')
        self.assertNotContains(page, f'name="seen" value="{self.later.pk}"')            # on the next bill
        r = self.client.post(self.url, {"seen": [self.e1.pk, self.later.pk]}, follow=True)
        self.assertContains(r, "1 isn&#x27;t on the bank&#x27;s statement — see below what to do.")
        self.assertContains(r, "Not on the bank's statement?")
        self.assertContains(r, reverse("card_entry_delete", args=[self.e2.pk]))
        self.assertEqual(set(CardEntry.objects.filter(on_statement=True).values_list("pk", flat=True)), {self.e1.pk})
        r = self.client.post(self.url, {"seen": [self.e1.pk, self.e2.pk]}, follow=True)
        self.assertContains(r, "All 2 ticked off — on the bank&#x27;s statement.")
        self.assertNotContains(r, "Not on the bank's statement?")
        self.assertContains(self.client.get(reverse("card_repeats")), "Seen on the bank's statement · 20 Nov")

    def test_charged_here_but_not_set_up(self):
        for m in (9, 10, 11, 12):
            CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D("299"), date=date(2026, m, 10), note="Hoichoi")
        page = self.client.get(self.page)
        self.assertContains(page, "Charged on this card, not set up here")
        self.assertContains(page, "Hoichoi · ৳299")
        self.assertContains(page, "Add it as repeating")
        self.assertContains(page, reverse("card_repeats") + f"?card={self.c.pk}#add")

    def test_pause_from_the_bill_comes_back_here(self):
        r = self.client.post(reverse("card_repeat_pause", args=[self.spot.pk]), {"next": self.page + "?subs=1"})
        self.assertEqual(r["Location"], self.page + "?subs=1")


class SettleManyTests(_Today):
    def setUp(self):
        super().setUp()
        self.wallet = Wallet.objects.create(user=self.me, name="bKash")
        self.buy("1000", date(2026, 10, 3), holder=self.rina)
        self.buy("500", date(2026, 11, 8), holder=self.rina)
        self.buy("200", date(2026, 12, 2), holder=self.rina)
        self.page = reverse("card_addon_statement", args=[self.rina.pk])
        self.url = reverse("card_addon_settle_many", args=[self.rina.pk])

    def test_every_month_in_one_go(self):
        page = self.client.get(self.page)
        self.assertContains(page, "Settle up in one tap")
        self.assertContains(page, 'value="2026-10"')
        self.assertContains(page, 'value="2026-12"')
        r = self.client.post(self.url, {"month": ["2026-10", "2026-11"], "wallet": self.wallet.pk, "date": "2026-12-12"}, follow=True)
        self.assertContains(r, "Rina paid back ৳1,500 for 2 months (Oct 2026 – Nov 2026). bKash goes up by ৳1,500.")
        got = list(AddonSettle.objects.order_by("month").values_list("month", "amount", "wallet", "date"))
        self.assertEqual(got, [(date(2026, 10, 1), D("1000"), self.wallet.pk, date(2026, 12, 12)),
                               (date(2026, 11, 1), D("500"), self.wallet.pk, date(2026, 12, 12))])
        self.client.post(self.url, {"month": ["2026-10", "2027-01", "junk"]})          # settled, future, nonsense: nothing
        self.assertEqual(AddonSettle.objects.count(), 2)

    def test_family_plans_paid_ahead(self):
        net = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=20, start=date(2026, 1, 1))
        net.share_with.set([self.rina])
        RepeatPart.objects.create(repeat=net, addon=self.rina, percent=D("50"))
        page = self.client.get(self.page)
        self.assertContains(page, "Paid ahead for family plans")
        self.assertContains(page, "Rina's part of 1 family plan comes to ৳600 a month.")
        r = self.client.post(self.url, {"ahead": "3", "date": "2026-12-14"}, follow=True)
        self.assertContains(r, "Rina paid ৳1,800 ahead for family plans: Jan 2027 – Mar 2027.")
        self.client.post(self.url, {"ahead": "1"})                                     # after the last one paid ahead
        months = list(AddonSettle.objects.order_by("month").values_list("month", "amount", "note"))
        self.assertEqual([m for m, _a, _n in months], [date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1), date(2027, 4, 1)])
        self.assertTrue(all(a == D("600") and n == "Paid ahead for family plans" for _m, a, n in months))
        page = self.client.get(self.page)
        self.assertContains(page, "Already paid ahead")
        self.assertContains(page, "April 2027 · ৳600")

    def test_nothing_picked_and_not_theirs(self):
        r = self.client.post(self.url, {}, follow=True)
        self.assertContains(r, "Pick at least one month.")
        AddonCard.objects.filter(pk=self.rina.pk).update(pays_back=False)            # theirs to pay: nothing recorded
        self.client.post(self.url, {"month": ["2026-10"]})
        self.assertFalse(AddonSettle.objects.exists())
        other = get_user_model().objects.create_user("other", password="pw")
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url, {"month": ["2026-10"]}).status_code, 404)


class DashboardTileTests(_Today):
    def test_subscriptions_tile_and_the_next_bill(self):
        CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=20, start=date(2026, 12, 1),
                                  last_made=date(2026, 12, 13))
        CardRepeat.objects.create(card=self.c, name="Domain", amount=D("1200"), day=27, every=12, start=date(2026, 12, 1),
                                  last_made=date(2026, 12, 13))
        self.buy("1000", date(2026, 12, 10))
        page = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(page, "Subscriptions")
        self.assertContains(page, '<dd class="stat-value">৳1,300<small class="stat-per">a month</small></dd>', html=True)
        self.assertContains(page, "2 repeating purchases")
        self.assertContains(page, f'href="{reverse("card_repeats")}" class="stat-a"')
        # no bill waiting, repeating purchases still to come: the bills panel shows the next bill so far (the list of
        # repeating purchases used to take its place, leaving it empty)
        self.assertContains(page, "No bill waiting")
        self.assertContains(page, ", ৳1,000 so far. The bill is made on")


class HoldBackupTests(MyBackupBase):
    def test_break_and_ticks_come_back(self):
        c = Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, limit=D("100000"), opening_date=date(2026, 1, 1))
        r = CardRepeat.objects.create(card=c, name="Gym", amount=D("2500"), day=28, start=date(2026, 1, 1), hold_until=date(2027, 2, 28))
        CardEntry.objects.create(card=c, kind=EntryKind.SPEND, amount=D("2500"), date=date(2026, 11, 28), repeat=r, on_statement=True)
        a = AddonCard.objects.create(card=c, name="Rina", last4="4321")
        AddonSettle.objects.create(addon=a, month=date(2027, 1, 1), amount=D("600"), date=date(2026, 12, 1), note="Paid ahead for family plans")
        new = get_user_model().objects.create_user("rahim6", password="pw")
        with mock.patch("django.utils.timezone.localdate", return_value=TODAY):
            pb.restore(new, pb.read(self.write(self.my_zip())), keep_copy=False)
        x = CardRepeat.objects.get(card__user=new)
        self.assertEqual(x.hold_until, date(2027, 2, 28))
        self.assertTrue(CardEntry.objects.get(card__user=new).on_statement)
        self.assertEqual(AddonSettle.objects.get(addon__card__user=new).month, date(2027, 1, 1))
