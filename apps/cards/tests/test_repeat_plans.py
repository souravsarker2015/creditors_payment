"""Repeating purchases, how they're paid: every 3, 6 or 12 months; a free trial (nothing before it ends, a word a few
days before); set to stop (a word to cancel with the provider, then it pauses itself); every account of one service
paused at once; and a dollar subscription moved to a card with dollar room."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from .. import alerts as al
from .. import repeats as rp
from ..models import AddonCard, Card, CardEntry, CardRepeat
from .test_family_statement import TODAY            # 14 Dec 2026
from .test_split_repeat_summary import _Today


def _post(client, url, **data):
    return client.post(url, data, follow=True)


class YearlyTests(_Today):
    def test_charged_once_a_year_and_spread_in_the_totals(self):
        r = CardRepeat.objects.create(card=self.c, name="Claude Pro (yearly)", amount=D("24000"), day=10, every=12, start=date(2026, 3, 1))
        self.assertEqual(rp.due_days(r, TODAY), [date(2026, 3, 10)])
        self.assertEqual(rp.next_day(r, date(2026, 3, 11)), date(2027, 3, 10))
        self.assertEqual(rp.per_month(r), D("2000.00"))
        q = CardRepeat.objects.create(card=self.c, name="Insurance", amount=D("3000"), day=1, every=3, start=date(2026, 11, 1))
        self.assertEqual(rp.due_days(q, date(2027, 5, 2)), [date(2026, 11, 1), date(2027, 2, 1), date(2027, 5, 1)])
        rp.make_due(self.me, TODAY)
        self.assertEqual(CardEntry.objects.filter(repeat=r).count(), 1)
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Every year")
        self.assertContains(page, "Next: Wed, 10 Mar 2027")
        self.assertEqual(page.context["month_total"], D("3000.00"))       # 2,000 + 1,000 a month
        self.assertContains(page, "Those paid every few months or yearly are spread over the months.")

    def test_form_takes_how_often(self):
        r = _post(self.client, reverse("card_repeats"), name="Domain", card=self.c.pk, amount="1500", day="3", every="12", start="2026-12-01")
        self.assertContains(r, "Domain will be entered for you")
        self.assertEqual(CardRepeat.objects.get().every, 12)


class TrialTests(_Today):
    def add(self, **extra):
        data = {"name": "ChatGPT Plus", "card": self.c.pk, "amount": "2400", "every": "1", "start": "2026-12-14", **extra}
        return _post(self.client, reverse("card_repeats"), **data)

    def test_free_until_moves_the_start_and_gives_the_day(self):
        self.add(trial_until="2026-12-18")                  # no day: the trial's
        r = CardRepeat.objects.get()
        self.assertEqual((r.start, r.day, r.trial_until), (date(2026, 12, 18), 18, date(2026, 12, 18)))
        self.assertEqual(CardEntry.objects.count(), 0)
        self.assertEqual(rp.next_day(r, TODAY), date(2026, 12, 18))

    def test_a_passed_trial_day_is_refused(self):
        r = self.add(trial_until="2026-12-01", day="1")
        self.assertContains(r, "That day has passed.")

    def test_no_day_and_no_trial_asks_for_the_day(self):
        r = self.add()
        self.assertContains(r, "Which day of the month does the bank charge it?")

    def test_reminded_a_few_days_before_then_keep_or_cancel(self):
        r = CardRepeat.objects.create(card=self.c, name="ChatGPT Plus", usd=None, amount=D("2400"), day=18, start=date(2026, 12, 18),
                                      trial_until=date(2026, 12, 18))
        keys = [a.key for a in al.build(self.me, TODAY)]
        self.assertIn(f"trial:{r.pk}:2026-12-18", keys)
        a = next(a for a in al.build(self.me, TODAY) if a.key.startswith("trial:"))
        self.assertEqual(a.title, "Your free ChatGPT Plus ends in 4 days (Fri, 18 Dec)")
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Your free ChatGPT Plus ends Fri, 18 Dec")
        self.assertContains(page, "Free until 18 Dec")
        self.assertContains(page, "Cancelled ChatGPT Plus? It's paused here")
        res = _post(self.client, reverse("card_repeat_trial", args=[r.pk]), action="keep")
        self.assertContains(res, "Keeping ChatGPT Plus: it&#x27;s entered for you from 18 Dec.")
        r.refresh_from_db()
        self.assertIsNone(r.trial_until)
        self.assertTrue(r.is_active)
        r.trial_until = date(2026, 12, 18)
        r.save()
        _post(self.client, reverse("card_repeat_trial", args=[r.pk]), action="cancel")
        r.refresh_from_db()
        self.assertFalse(r.is_active)

    def test_not_too_early(self):
        CardRepeat.objects.create(card=self.c, name="Gemini", amount=D("2400"), day=28, start=date(2026, 12, 28), trial_until=date(2026, 12, 28))
        self.assertFalse(any(a.key.startswith("trial:") for a in al.build(self.me, TODAY)))


class StopTests(_Today):
    def setUp(self):
        super().setUp()
        self.r = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=20, start=date(2026, 10, 1), until=date(2026, 11, 30))

    def test_not_entered_after_its_last_one(self):
        self.assertEqual(rp.due_days(self.r, TODAY), [date(2026, 10, 20), date(2026, 11, 20)])
        self.assertIsNone(rp.next_day(self.r, TODAY))
        self.assertEqual(rp.cutoff(self.r), date(2026, 12, 20))

    def test_reminded_to_cancel_then_it_stops_by_itself(self):
        rp.make_due(self.me, TODAY)
        self.assertEqual(CardEntry.objects.filter(repeat=self.r).count(), 2)
        a = next(a for a in al.build(self.me, TODAY) if a.key.startswith("stop:"))
        self.assertEqual(a.key, f"stop:{self.r.pk}:2026-12-20")
        self.assertEqual(a.title, "Cancel Gym with the provider in 6 days (Sun, 20 Dec)")
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Cancel it with the provider before 20 Dec")
        done = rp.make_due(self.me, date(2026, 12, 20))
        self.assertEqual(done.ended, [self.r])
        self.r.refresh_from_db()
        self.assertFalse(self.r.is_active)
        self.assertEqual(CardEntry.objects.filter(repeat=self.r).count(), 2)       # 20 Dec isn't entered
        res = _post(self.client, reverse("card_repeat_pause", args=[self.r.pk]))   # back on: the old stop date goes
        self.assertContains(res, "The stop date you set is gone.")
        self.r.refresh_from_db()
        self.assertTrue(self.r.is_active)
        self.assertIsNone(self.r.until)

    def test_stop_before_start_is_refused(self):
        r = _post(self.client, reverse("card_repeats"), name="Spotify", card=self.c.pk, amount="299", day="5", every="1",
                  start="2026-12-14", until="2026-12-01")
        self.assertContains(r, "That&#x27;s before it starts")

    def test_an_old_one_can_still_be_changed(self):
        old = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1100"), day=5, start=date(2025, 1, 1), last_made=date(2026, 12, 5))
        r = _post(self.client, reverse("card_repeat_edit", args=[old.pk]), name="Netflix", card=self.c.pk, amount="1200", day="5", every="1",
                  start="2025-01-01")
        self.assertContains(r, "Netflix is changed.")


class GroupPauseTests(_Today):
    def test_pause_all_then_resume_all(self):
        for a in ("Work", "Home", "Rafi"):
            CardRepeat.objects.create(card=self.c, name="ChatGPT Plus", account=a, amount=D("2400"), day=20, start=date(2026, 12, 1))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Pause all 3 ChatGPT Plus accounts?")
        g = page.context["groups"][0]
        r = _post(self.client, reverse("card_repeat_group"), key=g.key, action="pause")
        self.assertContains(r, "ChatGPT Plus: all 3 accounts are paused.")
        self.assertFalse(CardRepeat.objects.filter(is_active=True).exists())
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "All paused")
        self.assertContains(page, "Resume all 3 ChatGPT Plus accounts?")
        r = _post(self.client, reverse("card_repeat_group"), key=g.key, action="resume")
        self.assertContains(r, "3 accounts are back on")
        self.assertEqual(CardRepeat.objects.filter(is_active=True).count(), 3)


class MoveTests(_Today):
    def setUp(self):
        super().setUp()
        self.c.usd_rate, self.c.usd_limit = D("120"), D("150")
        self.c.save()
        self.amex = Card.objects.create(user=self.me, name="City Amex", statement_day=10, due_day=28, limit=D("50000"),
                                        opening_date=date(2026, 1, 1), usd_rate=D("121"), usd_limit=D("300"))
        self.big = CardRepeat.objects.create(card=self.c, name="ChatGPT Pro", usd=D("200"), day=20, start=date(2027, 1, 1), holder=self.rina)
        self.small = CardRepeat.objects.create(card=self.c, name="Claude Pro", usd=D("20"), day=8, start=date(2027, 1, 1))

    def test_suggests_and_moves_one_to_a_card_with_room(self):
        d = rp.dollar_check(self.me, list(CardRepeat.objects.select_related("card")), TODAY)
        o = d.over[0]
        self.assertEqual((o.card, o.usd, o.move, o.to), (self.c, D("220"), self.big, self.amex))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Move ChatGPT Pro ($200) to City Amex")
        r = _post(self.client, reverse("card_repeat_move", args=[self.big.pk]), card=self.amex.pk)
        self.assertContains(r, "ChatGPT Pro is on City Amex now, instead of EBL Visa.")
        self.big.refresh_from_db()
        self.assertEqual((self.big.card, self.big.holder), (self.amex, None))        # Rina's add-on card is on EBL Visa
        self.assertIsNone(rp.dollar_check(self.me, list(CardRepeat.objects.select_related("card")), TODAY).over or None)

    def test_a_yearly_one_counts_in_its_own_month(self):
        self.big.delete()
        CardRepeat.objects.create(card=self.c, name="Domain", usd=D("140"), day=8, every=12, start=date(2027, 3, 1))
        o = rp.dollar_check(self.me, list(CardRepeat.objects.select_related("card")), TODAY).over[0]
        self.assertEqual(o.usd, D("160"))                    # March: $20 + $140

    def test_no_dollar_part_no_move(self):
        plain = Card.objects.create(user=self.me, name="Plain", statement_day=10, due_day=28, limit=D("50000"), opening_date=date(2026, 1, 1))
        r = _post(self.client, reverse("card_repeat_move", args=[self.small.pk]), card=plain.pk)
        self.assertContains(r, "Plain has no dollar part.")
        self.small.refresh_from_db()
        self.assertEqual(self.small.card, self.c)


class StopPassedTests(_Today):
    def test_its_last_one_past_says_cancel_now(self):
        CardRepeat.objects.create(card=self.c, name="Gemini", amount=D("2400"), day=27, start=date(2026, 10, 1), until=date(2026, 11, 30),
                                  last_made=date(2026, 11, 27))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Cancel it with the provider before 27 Dec")        # 13 days off, but its last one is past
        self.assertNotContains(page, "then it stops by itself")
        self.assertNotContains(page, 'class="rp-more"')                                # in taka, no account: not offered
