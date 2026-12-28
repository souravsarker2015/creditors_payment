"""The pay plan's round after "Card step today" (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim
1.5%; ৳30,000 of salary; ৳2,13,198 paid to Rahim on 1 Dec, the City bill of 5 Dec — due 25 Dec — waiting):

  "Did Rahim pay it?" — asked the day after a merchant's step, the answers fill in their record · your year on the
  cards (the card review, and the January word) · once the cards are clear, the monthly money to a savings goal ·
  "Thinking of buying something?" on the today page.
"""
from datetime import date, datetime, time
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.goals.models import AutoSave, SavingsGoal
from apps.income.models import RecurringFrequency
from apps.trash.models import DeletedItem

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import CardEntry, EntryKind, PayRoute
from .test_plan_cycle import CycleBase


def _at(d, hour=10):
    return timezone.make_aware(datetime.combine(d, time(hour)))


class AskTests(CycleBase):
    """23 Dec: ৳1,85,988 to Rahim by UCB, and he's to pay the City bill (৳1,83,198, due 25 Dec) — marked done that day."""

    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="30000")
        self.set_today(date(2026, 12, 23))
        self.add("merchant", self.ucb, merchant=self.rahim.pk, amount="185988", fee_rate="1.5", then="bill",
                 then_card=self.city.pk, then_amount="183198")
        self.paid = CardEntry.objects.get(card=self.city, kind=EntryKind.PAY, route=PayRoute.MERCHANT)
        CardEntry.objects.filter(pk=self.paid.pk).update(created_at=_at(date(2026, 12, 23)))

    def asks(self):
        return pl.merchant_asks(self.me, self.now, UserProfile.objects.get(user=self.me).card_plan)

    def answer(self, answer, **more):
        return self.client.post(reverse("card_merchant_ask", args=[self.paid.pk]), {"answer": answer, **more}, follow=True)

    def test_asked_from_the_day_after(self):
        self.assertEqual(self.asks(), [])                                       # the day itself: not yet
        self.set_today(date(2026, 12, 24))
        e, = self.asks()
        self.assertEqual((e.pk, e.due), (self.paid.pk, date(2026, 12, 25)))
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Did Rahim pay the City Amex bill?", page)
        self.assertIn("marked paid 23 Dec", page)
        self.assertIn("pay by 25 Dec", page)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Did Rahim pay the City Amex bill?")
        self.assertContains(self.client.get(reverse("card_plan")), "Did Rahim pay the City Amex bill?")
        a = next(x for x in al.build(self.me, self.now) if x.key == f"ask:{self.paid.pk}")
        self.assertEqual((a.level, a.action, a.dashboard, a.email), ("info", "Answer", False, True))
        self.assertEqual(a.action_url, reverse("card_today") + "#asks")

    def test_on_time(self):
        self.set_today(date(2026, 12, 26))
        r = self.answer("ontime")
        self.assertContains(r, "Good — Rahim paid on time.")
        self.assertEqual(UserProfile.objects.get(user=self.me).card_plan["asked"], [f"City Amex|2026-12-23|183198.00"])
        self.assertEqual(self.asks(), [])
        self.assertEqual(CardEntry.objects.get(pk=self.paid.pk).date, date(2026, 12, 23))
        rec = pl.merchant_record(sv.states(self.me, self.now), self.now)[self.rahim.pk]
        self.assertEqual((rec.on_time, rec.late), (1, []))

    def test_later(self):
        self.set_today(date(2026, 12, 28))
        r = self.answer("late", date="2026-12-27")
        self.assertContains(r, "the payment now shows on 27 Dec.")
        self.assertContains(r, "That&#x27;s after the pay-by date (25 Dec): from now on the plan asks Rahim a few days earlier.")
        self.assertEqual(CardEntry.objects.get(pk=self.paid.pk).date, date(2026, 12, 27))
        self.assertEqual(self.asks(), [])                                       # answered (asked under the new day)
        rec = pl.merchant_record(sv.states(self.me, self.now), self.now)[self.rahim.pk]
        self.assertEqual((rec.late, rec.lead), ([(self.city, date(2026, 12, 25), 2)], 4))

    def test_later_but_before_the_due_date(self):
        self.set_today(date(2026, 12, 28))
        r = self.answer("late", date="2026-12-24")
        self.assertContains(r, "the payment now shows on 24 Dec.")
        self.assertNotContains(r, "after the pay-by date")

    def test_later_needs_a_real_day(self):
        self.set_today(date(2026, 12, 28))
        for d in ("2026-12-23", "2026-12-29", ""):
            self.assertContains(self.answer("late", date=d), "Pick the day they paid: after 23 Dec and not after today.")
        self.assertEqual(CardEntry.objects.get(pk=self.paid.pk).date, date(2026, 12, 23))
        self.assertEqual(len(self.asks()), 1)

    def test_not_yet(self):
        self.set_today(date(2026, 12, 24))
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), 0)
        r = self.answer("notyet")
        self.assertContains(r, "Taken off: the City Amex bill shows ৳1,83,198 unpaid again, and Rahim owes you that.")
        self.assertFalse(CardEntry.objects.filter(pk=self.paid.pk).exists())
        self.assertTrue(DeletedItem.objects.filter(user=self.me).exists())         # Undo puts it back
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), D("183198"))
        self.assertEqual(sv.card_state(self.city, self.now).to_pay.left, D("183198"))
        self.assertEqual(self.asks(), [])

    def test_not_asked(self):
        self.set_today(date(2026, 12, 24))
        CardEntry.objects.filter(pk=self.paid.pk).update(created_at=_at(date(2026, 12, 24)))
        self.assertEqual(self.asks(), [])                                       # entered afterwards: they knew by then
        CardEntry.objects.filter(pk=self.paid.pk).update(created_at=_at(date(2026, 12, 23)))
        self.set_today(date(2027, 1, 2))
        self.assertEqual(len(self.asks()), 1)
        self.set_today(date(2027, 1, 3))                                        # ASK_DAYS later: not asked any more
        self.assertEqual(self.asks(), [])

    def test_someone_elses(self):
        from django.contrib.auth.models import User

        User.objects.create_user("other", "o@example.com", "x-pass-123")
        self.client.logout()
        self.client.login(username="other", password="x-pass-123")
        self.assertEqual(self.client.post(reverse("card_merchant_ask", args=[self.paid.pk]), {"answer": "notyet"}).status_code, 404)
        self.assertTrue(CardEntry.objects.filter(pk=self.paid.pk).exists())

    def test_answers_kept_are_few(self):
        data = {"asked": [f"x{i}" for i in range(pl.ASK_KEEP)]}
        kept = pl.remember_ask(data, self.paid)["asked"]
        self.assertEqual((len(kept), kept[-1], kept[0]), (pl.ASK_KEEP, pl.ask_key(self.paid), "x1"))


class YearTests(CycleBase):
    """City Amex paid off from your own money in January 2027: ৳1,00,000 on 10 Jan, ৳1,13,198 on 20 Jan."""

    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2027, 1, 10))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="100000")
        self.set_today(date(2027, 1, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="113198")
        self.set_today(date(2027, 1, 25))

    def journey(self, year):
        return pl.year_journey(self.me, year, self.now, sv.states(self.me, self.now))

    def test_the_year_cards_were_taken_up(self):
        j = self.journey(2026)
        self.assertEqual((j.then, j.now, j.down, j.up, j.own, j.cut, j.fees, j.charges), (0, D("213198"), D("-213198"), D("213198"), 0, D("3198"), 0, 0))
        self.assertEqual((len(j.months), j.best, j.wins, j.empty), (12, None, [], False))

    def test_the_year_they_were_paid_off(self):
        j = self.journey(2027)
        self.assertEqual((j.then, j.now, j.down, j.pct, j.own), (D("213198"), 0, D("213198"), 100, D("213198")))
        self.assertEqual(j.months, [(date(2027, 1, 1), D("213198"))])
        self.assertEqual(j.best, (date(2027, 1, 1), D("213198")))
        self.assertEqual([(d, k) for d, k, _v in j.wins], [(date(2027, 1, 20), "pct")] * 3 + [(date(2027, 1, 20), "card"), (date(2027, 1, 10), "pct")])
        page = self.client.get(reverse("card_review") + "?year=2027").content.decode()
        self.assertIn("2027: paying the cards off", page)
        self.assertIn("<strong>৳2,13,198</strong> paid off · 100%", page)
        self.assertIn("5 wins this year", page)
        self.assertIn("City Amex cleared", page)

    def test_the_review_page_of_last_year(self):
        page = self.client.get(reverse("card_review") + "?year=2026").content.decode()
        self.assertIn("2026: paying the cards off", page)
        self.assertIn("more owed than when the year began", page)
        self.assertIn("Moving the bills around cost ৳3,198 this year.", page)
        self.assertNotIn("Your own money, month by month", page)                 # none went in that year

    def test_a_year_to_come(self):
        self.assertIsNone(self.journey(2028))

    def test_the_january_word(self):
        a = next(x for x in al.build(self.me, date(2027, 1, 5)) if x.key == "review:2026")
        self.assertTrue(a.text.startswith("2026 on your cards: ৳2,13,198 more owed than in January, ৳3,198 to merchants. "))
        self.set_today(date(2028, 1, 5))
        a = next(x for x in al.build(self.me, date(2028, 1, 5)) if x.key == "review:2027")
        self.assertTrue(a.text.startswith("2027 on your cards: ৳2,13,198 paid off, 5 wins. "))

    def test_the_plan_links_to_it(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "since": "2027-01-01"})
        self.assertContains(self.client.get(reverse("card_plan")), reverse("card_year") + "?year=2027")


class GoalTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def clear_all(self):
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")

    def test_not_while_the_cards_need_it(self):
        r = self.client.get(reverse("card_plan"))
        self.assertIsNone(r.context["goal"])
        self.assertNotContains(r, "keep the habit going")

    def test_cards_clear_by_soon(self):
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="183198")
        g = self.client.get(reverse("card_plan")).context["goal"]
        self.assertEqual((g["free_by"], g["start"]), (date(2027, 2, 10), date(2027, 3, 1)))     # ৳30,000 left: January's own money
        self.assertContains(self.client.get(reverse("card_plan")), "Your cards are clear by 10 Feb — what next?")

    def test_cards_clear(self):
        self.clear_all()
        r = self.client.get(reverse("card_plan"))
        g = r.context["goal"]
        self.assertEqual((g["start"], g["amount"], g["target"], g["goals"]), (date(2027, 1, 1), D("30000"), D("180000"), []))
        self.assertContains(r, "Your cards are clear — keep the habit going")
        self.assertContains(r, "In six months that's ৳1,80,000")
        self.assertContains(self.client.get(reverse("card_today")), "keep the habit going")
        r = self.client.post(reverse("card_plan_goal"), {"name": "Emergency fund", "target": "180000", "amount": "30000", "start": "2027-01-01"})
        goal = SavingsGoal.objects.get(user=self.me)
        self.assertRedirects(r, reverse("goal_detail", args=[goal.pk]), fetch_redirect_response=False)
        a = goal.autosave
        self.assertEqual((goal.name, goal.target_amount, a.amount, a.frequency, a.next_run_date, a.is_active),
                         ("Emergency fund", D("180000"), D("30000"), RecurringFrequency.MONTHLY, date(2027, 1, 1), True))
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("Your savings", page)
        self.assertIn("৳30,000 goes in on 1 Jan", page)
        self.assertNotIn("keep the habit going", page)

    def test_on_payday(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "payday": 28})
        self.clear_all()
        self.assertEqual(self.client.get(reverse("card_plan")).context["goal"]["start"], date(2026, 12, 28))

    def test_into_a_goal_you_have(self):
        trip = SavingsGoal.objects.create(user=self.me, name="Cox's Bazar trip", target_amount=D("50000"))
        self.clear_all()
        self.assertEqual(self.client.get(reverse("card_plan")).context["goal"]["goals"], [trip])
        self.client.post(reverse("card_plan_goal"), {"goal": trip.pk, "amount": "20000", "start": "2027-01-01", "name": "", "target": ""})
        self.assertEqual(SavingsGoal.objects.filter(user=self.me).count(), 1)
        self.assertEqual(AutoSave.objects.get(goal=trip).amount, D("20000"))

    def test_checked(self):
        self.clear_all()
        r = self.client.post(reverse("card_plan_goal"), {"name": "Fund", "target": "180000", "amount": "30000", "start": "2026-12-19"}, follow=True)
        self.assertContains(r, "Pick the day of the first deposit: today or later.")
        r = self.client.post(reverse("card_plan_goal"), {"name": "Fund", "target": "", "amount": "30000", "start": "2027-01-01"}, follow=True)
        self.assertContains(r, "Enter how much you want to save")
        self.assertFalse(SavingsGoal.objects.exists())


class TryTodayTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def test_thinking_of_buying(self):
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Thinking of buying something?", page)
        self.assertIn(f'action="{reverse("card_today")}#try"', page)
        self.assertNotIn('class="td-try" open', page)
        r = self.client.get(reverse("card_today"), {"try_card": self.ebl.pk, "try_amount": "20000"})
        self.assertIsNotNone(r.context["whatif"])
        self.assertContains(r, '<details class="td-try" open>')
        self.assertContains(r, "Free on the card after")

    def test_asked_wrong(self):
        self.assertContains(self.client.get(reverse("card_today"), {"try_card": "", "try_amount": "20000"}), "Pick the card you&#x27;d buy it with.")
