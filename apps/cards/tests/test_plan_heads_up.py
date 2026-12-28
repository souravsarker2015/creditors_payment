"""The round after "Remind Rahim" (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim 1.5%; ৳30,000
of salary; ৳2,13,198 paid to Rahim on 1 Dec, ৳2,10,000 handed back that day):

  a record in dollars wears a blue "$ USD" badge · the day before a merchant step opens, a WhatsApp heads-up for them ·
  a savings goal's 25 / 50 / 75 % cheers · statement day: the new bill, and how the plan pays it · the guard names the
  add-on cards that built the debt back.
"""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.goals.models import SavingsGoal
from apps.goals.services import run_due_autosaves

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..models import AddonCard, CardEntry, CardRepeat, EntryKind
from .test_plan_cycle import CycleBase


class UsdBadgeTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.e = CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, date=date(2026, 12, 10), amount=D("12200"),
                                          usd=D("100"), usd_rate=D("122"), note="Netflix")
        self.taka = CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, date=date(2026, 12, 11), amount=D("500"), note="Tea")

    def test_on_the_records(self):
        page = self.client.get(reverse("card_records")).content.decode()
        self.assertEqual(page.count('class="badge usd-badge"'), 1)                 # the dollar one only
        self.assertIn('title="In dollars: $100 at ৳122 for $1"', page)

    def test_on_the_card_and_the_record(self):
        self.assertIn('class="badge usd-badge"', self.client.get(reverse("card_detail", args=[self.ebl.pk])).content.decode())
        page = self.client.get(reverse("card_entry_detail", args=[self.e.pk])).content.decode()
        self.assertIn("usd-badge is-big", page)
        self.assertIn("Paid in dollars · $100", page)
        self.assertNotIn("usd-badge", self.client.get(reverse("card_entry_detail", args=[self.taka.pk])).content.decode())

    def test_on_a_dollar_subscription(self):
        CardRepeat.objects.create(card=self.ebl, name="ChatGPT", amount=D("2440"), usd=D("20"), day=10)
        self.assertIn('title="In dollars: $20"', self.client.get(reverse("card_repeats")).content.decode())


class HeadsUpTests(CycleBase):
    """The City bill's UCB step: pay Rahim ৳1,85,988 between 20 and 23 Dec."""
    def setUp(self):
        super().setUp()
        self.take_cash()

    def test_the_glance(self):
        self.set_today(date(2026, 12, 19))
        g = next(g for g in self.plan().months[0].glance if g.kind == "roll")
        self.assertTrue(g.tells)
        self.assertEqual(g.tell_from, date(2026, 12, 19))
        self.assertEqual(g.tell_text, "Hi Rahim, heads-up: I'll pay you ৳1,85,988 by card by 23 Dec, for the City Amex bill "
                                      "(৳1,83,198) due 25 Dec. Please pay it the same day. Thanks!")
        self.assertTrue(g.tell_link.startswith("https://wa.me/?text=Hi%20Rahim%2C%20heads-up"))

    def test_the_day_before(self):
        self.set_today(date(2026, 12, 19))
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn("Tell Rahim it's coming tomorrow", page)
        self.assertIn("Tell Rahim it's coming tomorrow", self.client.get(reverse("card_today")).content.decode())   # "Coming next"
        a = next(x for x in al.build(self.me, self.now) if x.key.startswith("tell:"))
        self.assertEqual((a.key, a.level, a.dashboard), (f"tell:{self.ucb.pk}:{self.city.pk}:20261220", "info", False))
        self.assertEqual(a.title, "Tomorrow: UCB → Rahim — tell them it's coming")
        self.assertIn("From tomorrow you pay Rahim ৳1,85,988 by card for the City Amex bill ৳1,83,198.", a.text)
        self.assertTrue(a.action_url.startswith("https://wa.me/"))

    def test_while_it_is_open_and_not_before(self):
        self.set_today(date(2026, 12, 18))
        self.assertNotIn("pg-tell-link", self.client.get(reverse("card_plan")).content.decode())
        self.assertFalse([x for x in al.build(self.me, self.now) if x.key.startswith("tell:")])
        self.set_today(date(2026, 12, 21))
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Tell Rahim on WhatsApp", page)
        self.assertFalse([x for x in al.build(self.me, self.now) if x.key.startswith("tell:")])   # emailed once, the day before

    def test_straight_to_their_number(self):
        self.rahim.phone = "01711000000"
        self.rahim.save()
        self.set_today(date(2026, 12, 19))
        self.assertIn("https://wa.me/8801711000000?text=", self.client.get(reverse("card_plan")).content.decode())


class SaveMilestoneTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")
        self.client.post(reverse("card_plan_goal"), {"name": "Emergency fund", "target": "120000", "amount": "30000", "start": "2026-12-20"})

    def test_a_quarter(self):
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("A quarter of “Emergency fund” saved!", page)
        self.assertIn("৳30,000 of ৳1,20,000 put away", page)
        self.assertIn('class="pg-save-tick is-past" style="left: 25%"', page)
        self.assertIn('class="pg-save-tick" style="left: 50%"', page)
        self.assertIn("A quarter of", self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode())

    def test_thanks_then_halfway(self):
        key = "save:Emergency fund:120000.00@25"
        self.assertEqual(self.client.get(reverse("card_plan")).context["goal"]["key"], key)
        self.client.post(reverse("card_plan"), {"action": "cheered", "key": key, "to": "goal", "next": reverse("card_today")})
        self.assertIn(key, UserProfile.objects.get(user=self.me).card_plan["cheered"])
        self.assertNotIn("A quarter of", self.client.get(reverse("card_today")).content.decode())
        self.set_today(date(2027, 1, 20))
        run_due_autosaves(self.me, self.now)
        self.assertIn("Halfway to “Emergency fund”!", self.client.get(reverse("card_today")).content.decode())

    def test_three_quarters_and_not_when_full(self):
        self.set_today(date(2027, 2, 20))
        run_due_autosaves(self.me, self.now)                                   # 20 Jan, 20 Feb: ৳90,000
        self.assertIn("Three-quarters of “Emergency fund” — the last stretch!", self.client.get(reverse("card_plan")).content.decode())
        self.set_today(date(2027, 3, 20))
        run_due_autosaves(self.me, self.now)
        self.assertIsNotNone(SavingsGoal.objects.get().reached_at)
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertNotIn("the last stretch", page)
        self.assertIn("is full!", page)                                         # its own cheer


class FreshBillTests(CycleBase):
    def test_statement_day(self):
        self.take_cash()
        self.set_today(date(2026, 12, 6))                                      # the City bill was made yesterday
        fresh = pl.fresh_bills(sv.states(self.me, self.now), self.plan(), self.now)
        self.assertEqual([(f.card.name, f.made, f.due, f.amount, f.tone) for f in fresh],
                         [("City Amex", date(2026, 12, 5), date(2026, 12, 25), D("213198"), "info")])
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Your City Amex bill is ready: <strong>৳2,13,198</strong>", page)
        self.assertIn("<b>৳30,000</b> own money", page)
        self.assertIn("<b>৳1,83,198</b> via UCB + Rahim, from 20 Dec", page)
        self.assertIn("Your City Amex bill is ready", self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode())
        a = next(x for x in al.build(self.me, self.now) if x.key.startswith(f"bill:{self.city.pk}:"))
        self.assertIn("Your pay plan covers it: ৳30,000 from your own money, ৳1,83,198 through UCB and Rahim, from 20 Dec.", a.text)

    def test_all_from_your_own_money(self):
        self.set_today(date(2026, 12, 1))
        self.add("spend", self.ebl, amount="10000")
        self.set_today(date(2026, 12, 13))
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Your EBL Visa bill is ready", page)
        self.assertIn("Your plan covers it from your own money.", page)
        self.assertIn("Paid it already?", page)
        a = next(x for x in al.build(self.me, self.now) if x.key.startswith(f"bill:{self.ebl.pk}:"))
        self.assertIn("Your pay plan covers it from your own money.", a.text)

    def test_gone_after_a_few_days(self):
        self.take_cash()
        self.set_today(date(2026, 12, 9))
        self.assertEqual(pl.fresh_bills(sv.states(self.me, self.now), self.plan(), self.now), [])
        self.assertNotIn("bill is ready", self.client.get(reverse("card_today")).content.decode())


class GuardFamilyTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.mitu = AddonCard.objects.create(card=self.city, name="Mitu")
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")
        self.set_today(date(2026, 12, 22))

    def test_named(self):
        self.add("spend", self.city, amount="15000", holder=self.mitu.pk)
        self.add("spend", self.city, amount="5000")
        self.add("refund", self.city, amount="1000", holder=self.mitu.pk)
        g = pl.guard(sv.states(self.me, self.now), self.now, self.plan())
        self.assertEqual((g.owed, g.family), (D("19000"), [("Mitu", D("14000"))]))
        self.assertIn("<strong>৳14,000</strong> of it on Mitu's add-on card", self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode())

    def test_in_the_email(self):
        self.add("spend", self.city, amount="250000", holder=self.mitu.pk)
        a = next(x for x in al.build(self.me, self.now) if x.key == "guard:2026-12-20")
        self.assertTrue(a.text.endswith("Of it: ৳2,50,000 on Mitu's add-on card."))

    def test_not_before_the_clearing(self):
        CardEntry.objects.create(card=self.city, kind=EntryKind.SPEND, date=date(2026, 12, 2), amount=D("1000"), holder=self.mitu)
        self.add("spend", self.city, amount="8000")
        self.assertEqual(pl.family_since(sv.states(self.me, self.now), date(2026, 12, 20), self.now), [])
