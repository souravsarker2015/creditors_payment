"""The round after "Who pays on time" (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim 1.5%;
৳30,000 of salary; ৳2,13,198 paid to Rahim on 1 Dec, ৳2,10,000 handed back that day):

  "Not yet" → a WhatsApp reminder, ready to send (and one on the merchant's page while they owe you) · a merchant's note
  wherever you're about to use them · a savings goal reached: a cheer, then raise it or start another · after every
  card was clear, debt building up again gets a word.
"""
from datetime import date, datetime, time
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.goals.models import AutoSave, SavingsGoal
from apps.goals.services import run_due_autosaves

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import CardEntry, EntryKind, MerchantReturn, PayRoute
from .test_plan_cycle import CycleBase


def _at(d):
    return timezone.make_aware(datetime.combine(d, time(10)))


class RemindTests(CycleBase):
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
        self.set_today(date(2026, 12, 24))

    def not_yet(self):
        return self.client.post(reverse("card_merchant_ask", args=[self.paid.pk]), {"answer": "notyet", "next": reverse("card_today")}, follow=True)

    def test_a_reminder_ready_to_send(self):
        r = self.not_yet()
        self.assertContains(r, "Send Rahim a reminder?")
        self.assertContains(r, "Hi Rahim, the City Amex bill (৳1,83,198) is due 25 Dec and it hasn&#x27;t reached the bank yet.")
        self.assertContains(r, "https://wa.me/?text=Hi%20Rahim")
        self.assertContains(r, "Add Rahim's number")
        self.assertNotContains(self.client.get(reverse("card_today")), "Send Rahim a reminder?")   # once

    def test_straight_to_their_number(self):
        self.rahim.phone = "01711-000000"
        self.rahim.save()
        r = self.not_yet()
        self.assertContains(r, "https://wa.me/8801711000000?text=")
        self.assertNotContains(r, "Add Rahim's number")

    def test_on_their_page_while_they_owe(self):
        self.not_yet()
        page = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])).content.decode()
        self.assertIn("Remind on WhatsApp", page)
        self.assertIn("you%20still%20have%20%E0%A7%B31%2C83%2C198%20of%20mine", page)   # ৳1,83,198, in the link

    def test_cash_not_handed_back(self):
        back = MerchantReturn.objects.get()
        r = self.client.post(reverse("card_merchant_ask_back", args=[back.pk]), {"answer": "notyet", "next": reverse("card_today")}, follow=True)
        self.assertContains(r, "Hi Rahim, I haven&#x27;t got the ৳2,10,000 yet.")


class NoteTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.rahim.note = "weekdays only"
        self.rahim.save()

    def test_wherever_you_use_them(self):
        self.assertContains(self.client.get(reverse("card_check")), "weekdays only")
        self.assertContains(self.client.get(reverse("card_plan")), "Rahim: weekdays only")      # the step that pays him
        self.assertContains(self.client.get(reverse("card_merchant_edit", args=[self.rahim.pk])), "Shown whenever you")


class GoalReachedTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")
        self.client.post(reverse("card_plan_goal"), {"name": "Emergency fund", "target": "60000", "amount": "30000", "start": "2026-12-20"})
        self.goal = SavingsGoal.objects.get()
        self.set_today(date(2027, 1, 20))
        run_due_autosaves(self.me, self.now)                                  # the second ৳30,000: full
        self.goal.refresh_from_db()

    def test_a_cheer_then_what_next(self):
        self.assertEqual(self.goal.reached_at, date(2027, 1, 20))
        self.assertFalse(AutoSave.objects.get().is_active)
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("You did it — “Emergency fund” is full!", page)
        self.assertIn("৳60,000 saved, reached on 20 Jan", page)
        self.assertIn('value="240000"', page)                                  # raise it: ৳60,000 + 6 × ৳30,000
        self.assertIn("Start a new goal", page)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "You did it — “Emergency fund” is full!")

    def test_raise_the_target(self):
        r = self.client.post(reverse("card_plan_goal_more", args=[self.goal.pk]), {"target": "240000"}, follow=True)
        self.assertContains(r, "Raised: “Emergency fund” now aims for ৳2,40,000 — ৳30,000 goes in every month from 20 Feb.")
        self.goal.refresh_from_db()
        a = AutoSave.objects.get()
        self.assertEqual((self.goal.target_amount, self.goal.reached_at, a.is_active, a.next_run_date), (D("240000"), None, True, date(2027, 2, 20)))
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("Your savings", page)
        self.assertIn("25%", page)

    def test_not_less_than_saved(self):
        r = self.client.post(reverse("card_plan_goal_more", args=[self.goal.pk]), {"target": "60000"}, follow=True)
        self.assertContains(r, "The new target should be more than what&#x27;s saved: ৳60,000.")
        self.assertEqual(SavingsGoal.objects.get().target_amount, D("60000"))

    def test_not_now(self):
        key = "goal:Emergency fund@2027-01-20"
        self.client.post(reverse("card_plan"), {"action": "cheered", "key": key, "to": "goal"})
        self.assertIn(key, UserProfile.objects.get(user=self.me).card_plan["cheered"])
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertNotIn("is full!", page)
        self.assertIn("keep the habit going", page)                             # a new goal, if you like

    def test_a_new_goal(self):
        self.client.post(reverse("card_plan_goal"), {"name": "Hajj", "target": "500000", "amount": "30000", "start": "2027-02-01"})
        self.assertEqual(AutoSave.objects.filter(is_active=True).get().goal.name, "Hajj")
        self.assertIn("Your savings", self.client.get(reverse("card_plan")).content.decode())


class GuardTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def clear_all(self):
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")

    def guard(self):
        states = sv.states(self.me, self.now)
        return pl.guard(states, self.now, self.plan())

    def test_never_cleared(self):
        self.assertIsNone(self.guard())
        self.clear_all()
        self.assertIsNone(self.guard())                                        # clear, nothing owed again

    def test_a_little_again(self):
        self.clear_all()
        self.set_today(date(2026, 12, 22))
        self.add("spend", self.ebl, amount="20000")
        g = self.guard()
        self.assertEqual((g.cleared_on, g.owed, g.needs_merchant, g.tone, g.due, g.bills), (date(2026, 12, 20), D("20000"), False, "info", date(2027, 2, 2), D("20000")))
        page = self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode()
        self.assertIn("Keep them clear", page)
        self.assertIn("<strong>৳20,000</strong> on your cards since you cleared them on 20 Dec.", page)
        self.assertIn("Pay ৳20,000 in full by 2 Feb and they stay clear", page)
        self.assertIn("Keep them clear", self.client.get(reverse("card_today")).content.decode())
        self.assertFalse([a for a in al.build(self.me, self.now) if a.key.startswith("guard:")])

    def test_more_than_your_money_covers(self):
        self.clear_all()
        self.set_today(date(2026, 12, 22))
        self.add("spend", self.city, amount="250000")
        g = self.guard()
        self.assertTrue(g.needs_merchant)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Card debt is building up again")
        a = next(x for x in al.build(self.me, self.now) if x.key == "guard:2026-12-20")
        self.assertEqual((a.level, a.dashboard), ("warn", False))
        self.assertIn("৳2,50,000 on your cards since you cleared them on 20 Dec", a.text)

    def test_not_without_a_plan(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.clear_all()
        self.set_today(date(2026, 12, 22))
        self.add("spend", self.ebl, amount="20000")
        self.assertIsNone(self.client.get(reverse("card_dashboard"), {"part": "all"}).context["guard"])
