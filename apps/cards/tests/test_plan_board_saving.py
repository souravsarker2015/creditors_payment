"""The round after "Your year on the cards" (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim 1.5%;
৳30,000 of salary; ৳2,13,198 paid to Rahim on 1 Dec and ৳2,10,000 handed back into the bank account that day):

  "Did Rahim hand you the ৳2,10,000?" — the same one-tap question for cash a merchant was to hand back · "Who pays on
  time" on the check page · a word in the last week of December, with a goal for the next year · once the cards are
  clear, your savings on the card pages instead of the debt bar.
"""
from datetime import date, datetime, time
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.goals.models import AutoSave, SavingsGoal
from apps.trash.models import DeletedItem

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import Merchant, MerchantReturn
from .test_plan_cycle import CycleBase


def _at(d):
    return timezone.make_aware(datetime.combine(d, time(10)))


def data(user):
    return UserProfile.objects.get(user=user).card_plan


class CashAskTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.back = MerchantReturn.objects.get()
        MerchantReturn.objects.filter(pk=self.back.pk).update(created_at=_at(date(2026, 12, 1)))
        self.set_today(date(2026, 12, 2))

    def asks(self):
        return [x for x in pl.merchant_asks(self.me, self.now, data(self.me)) if x.ask == "back"]

    def answer(self, answer, **more):
        return self.client.post(reverse("card_merchant_ask_back", args=[self.back.pk]), {"answer": answer, **more}, follow=True)

    def test_asked_the_day_after(self):
        r, = self.asks()
        self.assertEqual(r.pk, self.back.pk)
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Did Rahim hand you the ৳2,10,000?", page)
        self.assertIn("into Bank account · marked received 1 Dec", page)
        a = next(x for x in al.build(self.me, self.now) if x.key == f"askback:{self.back.pk}")
        self.assertEqual((a.title, a.dashboard), ("Did Rahim hand you the ৳2,10,000?", False))
        self.assertIn("Marked received on 1 Dec, into Bank account.", a.text)
        self.set_today(date(2026, 12, 1))
        self.assertEqual(self.asks(), [])                                       # not on the day itself

    def test_on_time(self):
        self.assertContains(self.answer("ontime"), "Good — Rahim handed it over on time.")
        self.assertIn("back|Rahim|2026-12-01|210000.00", data(self.me)["asked"])
        self.assertNotIn("cash_late", data(self.me))
        self.assertEqual(self.asks(), [])

    def test_later(self):
        self.set_today(date(2026, 12, 4))
        r = self.answer("late", date="2026-12-03")
        self.assertContains(r, "the payment now shows on 3 Dec. Rahim&#x27;s record shows the cash came 2 days late.")
        self.assertEqual(MerchantReturn.objects.get().date, date(2026, 12, 3))
        self.assertEqual(data(self.me)["cash_late"], [["Rahim", "2026-12-01", 2]])
        self.assertEqual(pl.cash_late(data(self.me), "Rahim", self.now), [(date(2026, 12, 1), 2)])
        self.assertEqual(self.asks(), [])
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), "Cash of 1 Dec 2026 — 2 days late")
        self.assertEqual(pl.cash_late(data(self.me), "Rahim", date(2027, 7, 1)), [])   # LATE_DAYS later: not counted

    def test_not_yet(self):
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), 0)
        self.assertContains(self.answer("notyet"), "Taken off: Rahim owes you ৳2,10,000 again.")
        self.assertFalse(MerchantReturn.objects.exists())
        self.assertTrue(DeletedItem.objects.filter(user=self.me).exists())
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), D("210000"))

    def test_someone_elses(self):
        User.objects.create_user("other", "o@example.com", "x-pass-123")
        self.client.force_login(User.objects.get(username="other"))
        self.assertEqual(self.client.post(reverse("card_merchant_ask_back", args=[self.back.pk]), {"answer": "notyet"}).status_code, 404)
        self.assertTrue(MerchantReturn.objects.exists())


class BoardTests(CycleBase):
    """Karim takes 1.2% and has done nothing yet; Rahim paid the City bill of 25 Dec on 23 Dec."""

    def setUp(self):
        super().setUp()
        self.take_cash()
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D("1.2"))
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="30000")
        self.set_today(date(2026, 12, 23))
        self.add("merchant", self.ucb, merchant=self.rahim.pk, amount="185988", fee_rate="1.5", then="bill",
                 then_card=self.city.pk, then_amount="183198")
        self.set_today(date(2026, 12, 28))

    def board(self):
        return self.client.get(reverse("card_check")).context["board"]

    def test_on_time_first(self):
        rahim, karim = self.board()
        self.assertEqual((rahim.merchant, rahim.tone, rahim.best, rahim.on_time, rahim.cash), (self.rahim, "good", True, 1, 1))
        self.assertEqual((karim.merchant, karim.tone, karim.best), (self.karim, "muted", False))
        r = self.client.get(reverse("card_check"))
        self.assertEqual(r.context["merchant"], self.rahim)                    # picked for you: never late
        self.assertContains(r, "Who pays on time")
        self.assertContains(r, "Best pick")
        self.assertContains(r, "1 bill on time · cash back 1 time")
        self.assertContains(r, "Nothing paid through them yet")

    def test_late_goes_last(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "cash_late": [["Rahim", "2026-12-01", 3]]})
        karim, rahim = self.board()
        self.assertEqual((karim.merchant, karim.best, rahim.tone, rahim.worst), (self.karim, False, "warn", 3))
        self.assertContains(self.client.get(reverse("card_check")), "Cash of 1 Dec came 3 days late")

    def test_one_new_merchant_needs_no_board(self):
        self.rahim.delete()
        self.assertEqual(self.board(), [])


class YearEndTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def year_end(self, d):
        self.set_today(d)
        return next((a for a in al.build(self.me, d) if a.key.startswith("yearend:")), None)

    def test_the_last_week_of_december(self):
        self.assertIsNone(self.year_end(date(2026, 12, 23)))
        a = self.year_end(date(2026, 12, 24))
        free_by = self.plan().free_by
        self.assertEqual((a.key, a.level, a.title, a.action, a.dashboard), ("yearend:2026", "info", "Your 2026 on the cards", "See your year", True))
        self.assertEqual(a.url, reverse("card_year") + "?year=2026")
        self.assertTrue(a.text.startswith("2026 on your cards: ৳2,13,198 more owed than in January, ৳3,198 to merchants. 2027 goal: "))
        self.assertTrue(a.text.endswith(f"the cards are clear by {free_by:%B %Y}.") or f"every card clear by {free_by:%B %Y}" in a.text, a.text)
        page = self.client.get(reverse("card_review")).content.decode()
        self.assertIn("2027 goal:", page)
        self.set_today(date(2026, 11, 30))
        self.assertNotIn("2027 goal:", self.client.get(reverse("card_review")).content.decode())

    def test_goals(self):
        self.set_today(date(2026, 12, 24))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")
        self.assertEqual(al.next_year_goal(self.me, self.plan(), self.now),
                         "2027 goal: keep the cards clear, and put ৳30,000 a month into savings — ৳3,60,000 by the end of the year.")
        goal = SavingsGoal.objects.create(user=self.me, name="Emergency fund", target_amount=D("180000"))
        AutoSave.objects.create(goal=goal, amount=D("30000"), next_run_date=date(2027, 1, 1), start_date=date(2027, 1, 1))
        self.assertEqual(al.next_year_goal(self.me, self.plan(), self.now), "2027 goal: ৳3,60,000 into “Emergency fund” — ৳30,000 a month.")

    def test_no_monthly_amount(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.set_today(date(2026, 12, 24))
        self.assertIn("2027 goal: tell the pay plan how much", al.next_year_goal(self.me, self.plan(), self.now))


class SavingTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def clear_all(self):
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")

    def test_not_while_the_cards_need_it(self):
        self.assertIsNone(self.client.get(reverse("card_dashboard"), {"part": "all"}).context["goal"])

    def test_the_offer_on_the_dashboard(self):
        self.clear_all()
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Cards clear — save ৳30,000 a month now?")
        self.assertContains(r, reverse("card_plan") + "#goal")

    def test_your_savings_instead_of_the_debt_bar(self):
        self.clear_all()
        self.client.post(reverse("card_plan_goal"), {"name": "Emergency fund", "target": "180000", "amount": "30000", "start": "2026-12-20"})
        goal = SavingsGoal.objects.get()
        self.assertEqual(goal.entries.count(), 1)                               # the first deposit, today
        for name in ("card_dashboard", "card_today", "card_plan"):
            page = self.client.get(reverse(name), {"part": "all"}).content.decode()
            self.assertIn("Your savings", page, name)
            self.assertIn("16%", page, name)
            self.assertIn("<b>৳30,000</b> of ৳1,80,000", page, name)
            self.assertIn("৳30,000 goes in on 20 Jan", page, name)
            self.assertIn(reverse("goal_detail", args=[goal.pk]), page, name)
        self.assertNotIn("paid off", self.client.get(reverse("card_today")).content.decode().split('class="td-links"')[0].split("Your savings")[1])
