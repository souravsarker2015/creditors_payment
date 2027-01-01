"""A lost card step by step, asking for a higher limit (limit_ask.py), what closing a card would change (without.py), a new card on offer
(new_card.py) — and a blocked card isn't suggested anywhere."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import translation

from apps.accounts.models import ServerSettings
from apps.wallets.models import Wallet, WalletKind

from .. import alerts as al
from .. import limit_ask as la
from .. import new_card as nc
from .. import services as sv
from .. import without as wo
from ..models import AddonCard, Card, CardBank, CardChange, CardOffer, CardRepeat, EntryKind, MfsLink
from .test_fees_limit_addons import TODAY, Base as Cards
from .test_plan_wallets import PlanBase


class LostCard(Cards):
    def setUp(self):
        super().setUp()
        self.bank = CardBank.objects.create(user=self.me, name="EBL", hotline="16230", email="care@example.com")
        self.c = self.card(bank=self.bank, last4="1234")
        self.url = reverse("card_lost", args=[self.c.pk])

    def test_every_card_with_its_number(self):
        self.card("City")
        r = self.client.get(reverse("card_lost_any"))
        self.assertContains(r, "tel:16230")
        self.assertContains(r, self.url)
        self.assertContains(r, "City")
        from apps.core.offline import offline_pages_view  # noqa: F401 — kept on the phone

        pages = self.client.get(reverse("offline_pages")).json()["pages"]
        self.assertIn(reverse("card_lost_any"), [p["url"] for p in pages])

    def test_what_to_say_in_both_languages_and_never_a_secret(self):
        r = self.client.get(self.url)
        self.assertContains(r, "ending 1234. Please block it right now")
        self.assertEqual([x[0] for x in r.context["say"]], ["bn", "en"])
        self.assertContains(r, "They never need your PIN")
        self.assertContains(r, "Lost EBL Visa?")

    def test_the_steps_know_the_wallets_and_subscriptions(self):
        bkash = Wallet.objects.create(user=self.me, name="My bKash", kind=WalletKind.MOBILE)
        nagad = Wallet.objects.create(user=self.me, name="My Nagad", kind=WalletKind.MOBILE)
        Wallet.objects.create(user=self.me, name="My Rocket", kind=WalletKind.MOBILE)
        from django.utils import timezone

        MfsLink.objects.create(card=self.c, wallet=bkash, linked_at=timezone.now())
        self.add(self.c, EntryKind.CASH, "500", TODAY - timedelta(days=40), wallet=nagad)
        other = self.card("City")
        rep = CardRepeat.objects.create(card=self.c, name="Gym", amount=900, day=10, start=date(2026, 6, 1))
        usd = CardRepeat.objects.create(card=self.c, name="Netflix", amount=0, usd=D("9.99"), day=12, start=date(2026, 6, 1))
        r = self.client.get(self.url)
        self.assertContains(r, "Take the card out of My bKash")
        self.assertContains(r, "Take the card out of My Nagad")
        self.assertNotContains(r, "My Rocket")
        self.assertContains(r, "none of your other cards has a dollar part")
        self.assertContains(r, reverse("card_repeat_move", args=[rep.pk]))
        self.assertNotContains(r, reverse("card_repeat_move", args=[usd.pk]))
        r = self.client.post(reverse("card_repeat_move", args=[rep.pk]), {"card": other.pk, "next": self.url + "#subs"})
        self.assertEqual(r.url, self.url + "#subs")
        rep.refresh_from_db()
        self.assertEqual(rep.card, other)

    def test_blocked_then_the_new_one(self):
        r = self.client.post(self.url, {"action": "block", "on": TODAY.isoformat(), "next": self.url}, follow=True)
        self.assertContains(r, "EBL Visa is blocked")
        self.assertContains(r, "The new card came?")
        CardRepeat.objects.create(card=self.c, name="Gym", amount=900, day=10, start=date(2026, 6, 1))
        r = self.client.post(self.url, {"action": "new", "last4": "9876", "expiry": "08/31", "on": TODAY.isoformat(), "next": self.url}, follow=True)
        self.assertContains(r, "The new card is here")
        self.assertContains(r, "Gym")
        self.c.refresh_from_db()
        self.assertEqual((self.c.last4, self.c.lost_on), ("9876", None))

    def test_a_future_day_is_refused(self):
        r = self.client.post(self.url, {"action": "block", "on": "2099-01-01"}, follow=True)
        self.assertContains(r, "come yet")
        self.c.refresh_from_db()
        self.assertIsNone(self.c.lost_on)

    def test_the_letter(self):
        Card.objects.filter(pk=self.c.pk).update(lost_on=date(2026, 12, 12))
        r = self.client.get(self.url + "?lang=en")
        self.assertIn("I told your customer care on 12 December 2026", r.context["text"])
        self.assertIn("12(g)", r.context["text"])
        self.assertIn("ending 1234", r.context["subject"])
        r = self.client.post(self.url, {"action": "pdf", "text": r.context["text"], "subject": "x", "lang": "en"})
        self.assertEqual(r["Content-Type"], "application/pdf")

    def test_someone_elses_card(self):
        self.client.logout()
        from django.contrib.auth.models import User

        self.client.force_login(User.objects.create_user("other", password="x-Str0ng-1"))
        for name in ("card_lost", "card_limit_nudge", "card_close"):
            self.assertEqual(self.client.get(reverse(name, args=[self.c.pk])).status_code, 404)


class BlockedIsntSuggested(Cards):
    def test_no_best_day_no_room_no_expiry(self):
        c, other = self.card(expiry="01/27"), self.card("City", limit=D("50000"))
        states = lambda: [sv.card_state(x, TODAY) for x in Card.objects.filter(user=self.me)]  # noqa: E731
        kinds = lambda: {(x.kind, x.card.name) for x in sv.coming_dates(states(), TODAY) if x.kind in ("best", "expiry")}  # noqa: E731
        self.assertEqual(kinds(), {("best", "EBL Visa"), ("best", "City"), ("expiry", "EBL Visa")})
        self.assertEqual(self.client.get(reverse("card_list")).context["available"], D("150000"))
        Card.objects.filter(pk=c.pk).update(lost_on=TODAY)
        self.assertEqual(kinds(), {("best", "City")})
        r = self.client.get(reverse("card_list"))
        self.assertEqual((r.context["available"], r.context["limit"]), (D("50000"), D("50000")))
        self.assertContains(r, "What to do next")
        self.assertNotContains(r, reverse("card_entry_add", args=[c.pk, "cash"]))
        self.assertContains(r, reverse("card_entry_add", args=[other.pk, "cash"]))
        self.assertEqual(self.client.get(reverse("card_dashboard")).context["available"], D("50000"))
        self.assertFalse([a for a in al.build(self.me, TODAY) if a.key.startswith("expiry:")])

    def test_one_being_closed_neither(self):
        c, other = self.card(), self.card("City")
        self.assertEqual([r.card for r in sv.card_routes(self.me, other, D("1000"), TODAY)], [c])
        Card.objects.filter(pk=c.pk).update(close_asked=TODAY)
        self.assertEqual(sv.card_routes(self.me, other, D("1000"), TODAY), [])
        self.assertContains(self.client.get(reverse("card_list")), "Being closed")


class HigherLimit(Cards):
    def months(self, c, n, amount="40000"):
        for m in range(1, n + 1):
            self.add(c, EntryKind.SPEND, amount, date(2026, m, 10))
            self.add(c, EntryKind.PAY, amount, date(2026, m + 1, 20))

    def look(self, c):
        c = Card.objects.get(pk=c.pk)
        return la.look(sv.card_state(c, TODAY), TODAY)

    def test_a_good_time(self):
        c = self.card(opened_on=date(2025, 1, 1))
        self.months(c, 7)
        x = self.look(c)
        self.assertEqual((x.verdict, x.streak, x.peak, x.peak_pct, x.enough), (la.GOOD, 7, D("40000"), 40, False))
        # 40,000 at 30% needs 1,33,333: to the next 5,000
        self.assertEqual((x.best.limit, x.best.pct), (D("135000"), 30))
        self.assertEqual([t.limit for t in x.tries], [D("125000"), D("135000"), D("150000"), D("200000")])

    def test_only_time_is_needed(self):
        c = self.card(opened_on=date(2026, 9, 1))
        self.months(c, 7)
        x = self.look(c)
        self.assertEqual((x.verdict, x.when), (la.WAIT, date(2026, 9, 1) + timedelta(days=la.YOUNG)))
        Card.objects.filter(pk=c.pk).update(opened_on=None)
        CardChange.objects.create(card=c, kind=CardChange.LIMIT, date=date(2026, 11, 1), limit_was=50000, limit_now=100000)
        x = self.look(c)
        self.assertEqual((x.verdict, x.when), (la.WAIT, date(2026, 11, 1) + timedelta(days=la.REST)))

    def test_put_right_first(self):
        c = self.card()
        self.months(c, 7)
        self.add(c, EntryKind.SPEND, "85000", date(2026, 12, 8))
        x = self.look(c)
        self.assertEqual((x.verdict, x.when), (la.NO, None))
        self.assertIn("85% full", " ".join(k.title for k in x.checks))

    def test_a_streak_still_growing_says_which_day(self):
        c = self.card()
        self.months(c, 5)
        x = self.look(c)
        k = next(k for k in x.checks if k.ok is False)
        self.assertEqual(x.streak, 5)
        self.assertEqual(k.ready, sv.due_for(c, sv.card_state(c, TODAY).next_bill) + timedelta(days=1))

    def test_small_bills_dont_need_it(self):
        c = self.card()
        self.months(c, 7, "5000")
        x = self.look(c)
        self.assertEqual((x.verdict, x.enough, x.best.limit), (la.GOOD, True, D("125000")))
        self.assertIn("don't need to", x.headline)

    def test_no_limit_or_blocked_has_no_page(self):
        c = self.card(limit=None)
        self.assertEqual(self.client.get(reverse("card_limit_nudge", args=[c.pk])).url, reverse("card_edit", args=[c.pk]))
        b = self.card("B", lost_on=TODAY)
        self.assertEqual(self.client.get(reverse("card_limit_nudge", args=[b.pk])).url, reverse("card_detail", args=[b.pk]))
        self.assertContains(self.client.get(reverse("card_higher_limit")), "Add a card with its limit first")

    def test_asked_reminded_and_raised(self):
        c = self.card()
        self.months(c, 7)
        url = reverse("card_limit_nudge", args=[c.pk])
        r = self.client.get(url + "?to=180000&lang=en")
        self.assertEqual((r.context["want"], r.context["pick"].limit), (D("180000"), D("180000")))
        self.assertIn("৳1,80,000", r.context["text"])
        self.assertIn("last 7 bills in full and on time", r.context["text"])
        self.assertContains(self.client.post(url, {"did": "asked", "on": TODAY.isoformat(), "amount": "90000"}, follow=True), "not higher than the limit now")
        r = self.client.post(url, {"did": "asked", "on": TODAY.isoformat(), "amount": "150000"}, follow=True)
        self.assertContains(r, "What did the bank say?")
        key = lambda day: [a.key for a in al.build(self.me, day) if a.key.startswith(("limitask:", "limit:"))]  # noqa: E731
        every = ServerSettings.load().card_dispute_days
        self.assertEqual(key(TODAY), [])
        self.assertEqual(key(TODAY + timedelta(days=every)), [f"limitask:{c.pk}:{TODAY.isoformat()}:1"])
        self.assertContains(self.client.post(url, {"did": "raised", "limit": "100000"}, follow=True), "not higher than the limit now")
        self.client.post(url, {"did": "raised", "limit": "150000"})
        c.refresh_from_db()
        self.assertEqual((c.limit, c.limit_asked, c.limit_asked_for, c.limit_nudged), (D("150000"), None, None, TODAY))
        x = c.changes.get(kind=CardChange.LIMIT)
        self.assertEqual((x.limit_was, x.limit_now), (D("100000"), D("150000")))

    def test_they_said_no_or_never_asked(self):
        c = self.card()
        url = reverse("card_limit_nudge", args=[c.pk])
        self.client.post(url, {"did": "asked"})
        c.refresh_from_db()
        self.assertEqual((c.limit_asked, c.limit_asked_for), (TODAY, None))
        self.assertContains(self.client.post(url, {"did": "refused"}, follow=True), "ask again after")
        c.refresh_from_db()
        self.assertEqual((c.limit_asked, c.limit_nudged, c.limit), (None, TODAY, D("100000")))
        self.client.post(url, {"did": "asked"})
        self.client.post(url, {"did": "forget"})
        c.refresh_from_db()
        self.assertEqual((c.limit_asked, c.limit_nudged), (None, None))

    def test_the_worst_of_numbers(self):
        c = self.card()
        url = reverse("card_limit_nudge", args=[c.pk])
        for bad in ("abc", "-5", "NaN", "Infinity", "1e99", "5"):
            self.assertEqual(self.client.get(url, {"to": bad}).status_code, 200, bad)


class WithoutIt(PlanBase):
    def look(self, c):
        return wo.look(self.me, Card.objects.get(pk=c.pk), self.today)

    def test_the_plan_is_made_again_without_it(self):
        """EBL owes ৳40,000 and UCB Master, which is empty, carries it: without UCB it can't be paid."""
        Card.objects.filter(pk=self.card2.pk).update(limit=D("100000"))
        before = sv.states(self.me, self.today)
        x = self.look(self.card2)
        self.assertGreater(x.short, 0)
        self.assertEqual(x.tone, "critical")
        self.assertIn("couldn't be paid", x.headline)
        self.assertEqual(x.limit - x.limit_then, D("100000"))
        self.assertTrue(all(s.card.close_asked is None for s in before))          # nothing shared was changed
        self.assertFalse(Card.objects.filter(close_asked__isnull=False).exists())
        self.assertContains(self.client.get(reverse("card_close", args=[self.card2.pk])), "Keep it for now")

    def test_what_goes_with_it(self):
        Card.objects.filter(pk=self.card2.pk).update(points_per=1, points_opening=250, annual_fee=3000, fee_vat=15, usd_limit=500, lounge_free=4)
        CardOffer.objects.create(user=self.me, card=self.card2, shop="KFC", kind="off", rate=10)
        CardOffer.objects.create(user=self.me, card=self.card2, shop="Old", kind="off", rate=10, until=self.today - timedelta(days=1))
        CardRepeat.objects.create(card=self.card2, name="Gym", amount=900, day=10, start=self.today)
        x = self.look(self.card2)
        text = " | ".join(x.gone)
        self.assertIn("250 points", text)
        self.assertIn("1 offer", text)
        self.assertIn("1 subscription", text)
        self.assertIn("lounge", text)
        self.assertEqual(x.good, ["৳3,450 a year in annual fee"])

    def test_the_only_card_and_a_closed_one(self):
        Card.objects.exclude(pk=self.card.pk).delete()
        x = self.look(self.card)
        self.assertEqual((x.last, x.then, x.headline), (True, None, "It's your only card"))
        Card.objects.filter(pk=self.card.pk).update(closed_on=self.today, is_active=False)
        self.assertIsNone(self.look(self.card))


class NewCard(Cards):
    def read(self, **g):
        return nc.read({k: str(v) for k, v in g.items()})

    def test_by_hand(self):
        h = nc.Habit(D("10000"), 60, D("0.25"), 365)
        o, wrong = self.read(fee=3000, back=2, share=100)
        w = nc.weigh(o, h, [])
        # 1,20,000 a year: 2,400 back, 300 given already, 3,450 the fee with VAT
        self.assertEqual((wrong, w.moved, w.back, w.already, w.fee, w.net, w.tone), ([], D("120000"), D("2400"), D("300"), D("3450"), D("-1350"), "warn"))
        w = nc.weigh(self.read(fee=3000, back=2, share=100, count=18, free=1)[0], h, [])
        self.assertEqual((w.skipped, w.net, w.tone), (True, D("2100"), "good"))
        both = dict(fee=3000, back=2, share=50, count=18, spend=150000)
        self.assertFalse(nc.weigh(self.read(**both)[0], h, []).skipped)
        self.assertTrue(nc.weigh(self.read(**both, any=1)[0], h, []).skipped)
        self.assertEqual(nc.weigh(self.read(fee=0, back=5, share=100, most=100)[0], h, []).back, D("1200"))

    def test_late_or_nearly_full_first(self):
        c = self.card()
        self.add(c, EntryKind.SPEND, "80000", date(2026, 10, 10))
        w = nc.weigh(self.read(fee=0, back=5)[0], nc.Habit(D("10000"), 60, D(0), 365), sv.states(self.me, TODAY))
        self.assertEqual((w.headline, len(w.stop)), ("Not now", 2))

    def test_the_bill_day_in_the_widest_gap(self):
        self.assertEqual([nc.gap_day(d) for d in ([], [10], [5, 20], [1, 15], [28, 2], [5, 5])], [None, 24, 12, 8, 15, 19])

    def test_from_the_records_and_bad_numbers(self):
        c = self.card(points_per=1, points_value=D("0.25"))
        AddonCard.objects.create(card=c, name="Mitu")
        for n in range(10):
            self.add(c, EntryKind.SPEND, "1000", TODAY - timedelta(days=99 - 10 * n))
        h = nc.habit(self.me, TODAY)
        self.assertEqual((h.days, h.month, h.buys, h.back, h.known), (100, D("3040"), 36, D("0.25"), True))
        url = reverse("card_new_offer")
        self.assertContains(self.client.get(url), 'value="3040"')
        self.assertIsNone(self.client.get(url).context["w"])
        self.assertContains(self.client.get(url, {"fee": "1000", "back": "1"}), "In a usual year")
        for bad in ("abc", "-1", "NaN", "1e99"):
            self.assertContains(self.client.get(url, {"fee": bad, "back": "1"}), "be right")
        with translation.override("bn"):
            self.assertEqual(self.client.get(url, {"fee": "1000", "back": "1"}, headers={"accept-language": "bn"}).status_code, 200)
