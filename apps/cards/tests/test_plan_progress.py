"""The pay plan's round after "Clear sooner" (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim 1.5%;
৳30,000 of salary; ৳2,13,198 paid to Rahim on 1 Dec, the City bill of 5 Dec — due 25 Dec — waiting):

  your progress (% paid off since a day, a cheer for each step and each card cleared) · payday (own money only once
  it has come, a reminder that day, in the phone calendar) · a step whose planned day was missed (the way for today,
  said once; paying straight from a card first) · the pay plan in the monthly email.
"""
from datetime import date
from decimal import Decimal as D

from django.contrib.messages import get_messages
from django.core import mail
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..email import send_summary
from .test_plan_cycle import CycleBase


def _plan_data(user):
    return UserProfile.objects.get(user=user).card_plan


class PaydayTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def set_payday(self, day):
        return self.client.post(reverse("card_plan"), {"action": "payday", "payday": str(day), "to": "own"})

    def test_money_that_comes_after_the_bill_is_not_counted_for_it(self):
        """Payday 26: December's ৳30,000 comes after the City bill (due 25 Dec) — that bill goes through the cards in
        full, and the ৳30,000 pays UCB's bill of 10 Jan (January's money comes on 26 Jan, after it)."""
        self.set_payday(26)
        p = self.plan()
        city = p.bills[0]
        self.assertEqual((city.card, city.due, city.own), (self.city, date(2026, 12, 25), 0))
        self.assertEqual(city.rolled, D("213198"))
        jan = next(b for b in p.bills if b.card == self.ucb and b.due == date(2027, 2, 10))
        self.assertEqual(p.months[0].payday, date(2026, 12, 26))
        self.assertGreater(jan.own, 0)
        for m in p.months[:6]:                            # never planned past a card's limit
            self.assertTrue(all(over == 0 for _c, _r, over in m.rooms))

    def test_payday_the_20th(self):
        """Payday 20: the City bill of 25 Dec still gets December's ৳30,000. UCB's bill of 10 Feb is due before
        February's money comes (20 Feb): only January's, kept for it, pays it — ৳30,000, not ৳60,000."""
        before = self.plan()
        self.set_payday(20)
        after = self.plan()
        self.assertEqual([(b.own, b.rolled) for b in after.bills[:1]], [(b.own, b.rolled) for b in before.bills[:1]])
        self.assertEqual(after.bills[0].own, D("30000"))

        def feb(p):
            return next(b for b in p.bills if b.card == self.ucb and b.due == date(2027, 2, 10))

        self.assertEqual((feb(before).own, feb(after).own), (D("60000"), D("30000")))
        self.assertEqual(feb(after).own + feb(after).rolled, feb(before).own + feb(before).rolled)
        self.assertEqual(after.months[0].payday, date(2026, 12, 20))

    def test_saving_it(self):
        r = self.set_payday(40)
        self.assertIn("Pick a day from 1 to 31.", " ".join(str(m) for m in get_messages(r.wsgi_request)))
        self.assertNotIn("payday", _plan_data(self.me))
        r = self.set_payday(26)
        said = " ".join(str(m) for m in get_messages(r.wsgi_request))
        self.assertIn("Saved: your money comes on day 26.", said)
        self.assertIn("Merchants' cut", said)                        # what it changes is said
        self.assertEqual((_plan_data(self.me)["payday"], _plan_data(self.me)["monthly"]), (26, "30000"))
        self.assertEqual(r.url, reverse("card_plan") + "#own")
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn('<option value="26" selected>day 26</option>', page)
        self.set_payday("")
        self.assertNotIn("payday", _plan_data(self.me))

    def test_the_reminder_on_payday(self):
        self.set_payday(20)

        def step(d):
            self.set_today(d)
            return al.payday_step(d, self.plan())

        self.assertEqual(step(date(2026, 12, 19)), [])                # last payday (20 Nov) is long gone
        a, = step(date(2026, 12, 20))
        self.assertEqual(a.title, "Payday: put ৳30,000 on City Amex")
        self.assertIn("City Amex ৳30,000 by 25 Dec", a.text)
        self.assertEqual((a.key, a.level, a.email, a.dashboard, a.action), ("plan:payday:20261220", "info", True, True, "Paid it"))
        self.assertIn(reverse("card_entry_add", args=[self.city.pk, "pay"]) + "?amount=30000", a.action_url)
        self.assertEqual(step(date(2026, 12, 23))[0].key, a.key)      # the same reminder: emailed once
        self.assertIn(a.key, [x.key for x in al.build(self.me, date(2026, 12, 23))])
        # paid: nothing left to remind
        self.add("pay", self.city, amount="30000", source="wallet", wallet=self.bank.pk, route="direct")
        self.assertEqual(step(date(2026, 12, 23)), [])

    def test_the_phone_calendar(self):
        self.set_payday(20)
        ics = self.client.get(reverse("card_calendar")).content.decode().replace("\r\n ", "")
        self.assertIn("SUMMARY:Payday: put ৳30\\,000 on City Amex", ics)
        ev = ics.split("SUMMARY:Payday:")[0].rsplit("BEGIN:VEVENT", 1)[1]
        self.assertIn("UID:plan-payday-20261220@", ev)
        self.assertIn("DTSTART;VALUE=DATE:20261220", ev)


class MissedTests(CycleBase):
    """The UCB step for the City bill was planned for 20–23 Dec (the merchant needs a day before the 25th)."""

    def setUp(self):
        super().setUp()
        self.take_cash()

    def roll(self, p):
        return next(g for g in p.months[0].glance if g.kind == "roll")

    def test_the_way_for_today(self):
        self.set_today(date(2026, 12, 23))
        self.assertFalse(self.roll(self.plan()).missed)              # the last planned day: not missed yet
        self.set_today(date(2026, 12, 24))
        g = self.roll(self.plan())
        self.assertEqual((g.missed, g.late, g.planned, g.due, g.on), (True, False, date(2026, 12, 23), date(2026, 12, 25), date(2026, 12, 24)))
        page = self.client.get(reverse("card_plan")).content.decode().split('id="glance"')[1]
        self.assertIn("Due 25 Dec — do it today", page)
        self.assertIn("It was planned for 23 Dec. This is the safe way now:", page)
        self.assertIn("Tell them it has to reach the bank by 25 Dec.", page)
        self.assertIn("Paid the City Amex bill another way?", page)
        self.assertIn('class="pg-step is-missed"', page)

    def test_said_once(self):
        def steps(d):
            self.set_today(d)
            return [a for a in al.plan_steps(self.me, d, sv.states(self.me, d), sv.merchant_rows(self.me, d)) if "missed" in a.key]

        a, = steps(date(2026, 12, 24))
        self.assertEqual(a.key, f"plan:missed:{self.city.pk}:20261225")
        self.assertEqual(a.level, "critical")
        self.assertTrue(a.title.startswith("Missed the day — today: UCB, pay Rahim ৳"))
        self.assertTrue(a.title.endswith("by card for the City Amex bill (due 25 Dec)"))
        self.assertIn("It was planned for 23 Dec.", a.text)
        self.assertIn("tell them it has to reach the bank by 25 Dec", a.text)
        late, = steps(date(2026, 12, 27))
        self.assertEqual(late.key, a.key)                              # not every day until it's done
        self.assertTrue(late.title.endswith("(was due 25 Dec)"))

    def test_straight_from_a_card_first_once_the_day_is_missed(self):
        """When paying the bill from a card is known (its fee: 2%, dearer than Rahim's 1.5%), the plan keeps Rahim on
        the planned days and pays straight from the card once they're missed — a merchant may not make it in time."""
        def setup(d):
            self.set_today(d)
            s = pl.prepare(self.me, d)
            for pk in s.ways:
                s.ways[pk].append(pl.Way("card", D("2")))
            return s

        profile = UserProfile.objects.get(user=self.me)
        on_time = pl.simulate(setup(date(2026, 12, 20)), *pl.saved(profile, self.now))
        self.assertEqual({p.route for p in on_time.bills[0].parts if p.kind == "roll"}, {"merchant"})
        missed = pl.simulate(setup(date(2026, 12, 24)), *pl.saved(profile, self.now))
        rolls = [p for p in missed.bills[0].parts if p.kind == "roll"]
        self.assertEqual({p.route for p in rolls}, {"card"})
        self.assertEqual(sum(p.amount for p in rolls), D("183198"))


class ProgressTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def since(self, d):
        return self.client.post(reverse("card_plan"), {"action": "since", "since": d.isoformat()})

    def prog(self):
        return pl.progress(self.me, self.now, sv.states(self.me, self.now), pl.since_from(_plan_data(self.me), self.now))

    def test_counting_from_a_day(self):
        self.assertIsNone(self.prog())                                # 1 Nov (the default): nothing was owed then
        self.since(date(2026, 12, 2))
        self.add("pay", self.city, amount="30000", source="wallet", wallet=self.bank.pk, route="direct")
        p = self.prog()
        self.assertEqual((p.then, p.now, p.down, p.own, p.pct, p.milestone), (D("213198"), D("183198"), D("30000"), D("30000"), 14, 0))
        self.assertEqual(p.next_goal, (25, D("23299.50")))            # 1,83,198 − 75% of 2,13,198 = 23,299.50
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertIn('id="progress"', page)
        self.assertIn("<strong>14%</strong>", page)
        self.assertIn("৳23,299.50 less owed and you reach 25%.", page)
        self.assertIn("৳30,000 of your own money went to the cards since then.", page)
        dash = self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode()
        self.assertIn('class="pp-link"', dash)

    def test_the_first_amount_starts_the_count_today(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.client.post(reverse("card_plan"), {"action": "monthly", "amount": "30000"})
        self.assertEqual(_plan_data(self.me)["since"], self.now.isoformat())
        self.client.post(reverse("card_plan"), {"action": "monthly", "amount": "35000"})
        self.assertEqual(_plan_data(self.me)["since"], self.now.isoformat())      # not moved by a later change

    def test_a_day_that_is_not_allowed(self):
        r = self.since(date(2027, 1, 1))
        self.assertIn("Pick a day from the list.", " ".join(str(m) for m in get_messages(r.wsgi_request)))
        self.assertNotIn("since", _plan_data(self.me))

    def test_cheers(self):
        self.since(date(2026, 12, 2))
        self.add("pay", self.city, amount="110000", source="wallet", wallet=self.bank.pk, route="direct")
        p = self.prog()
        self.assertEqual((p.pct, p.milestone), (51, 50))
        key = "pct:50@2026-12-02"
        self.assertEqual(pl.cheers(p, _plan_data(self.me)), [(key, "pct", 50)])
        self.assertContains(self.client.get(reverse("card_plan")), "Halfway there!")
        r = self.client.post(reverse("card_plan"), {"action": "cheered", "key": key, "to": "progress"})
        self.assertEqual(r.url, reverse("card_plan") + "#progress")
        self.assertEqual(pl.cheers(self.prog(), _plan_data(self.me)), [])
        self.assertNotContains(self.client.get(reverse("card_plan")), "Halfway there!")
        # the rest paid: every card clear
        self.add("pay", self.city, amount="103198", source="wallet", wallet=self.bank.pk, route="direct")
        p = self.prog()
        self.assertTrue(p.all_clear)
        self.assertEqual(p.cleared, [self.city])
        self.assertEqual(pl.cheers(p, _plan_data(self.me)), [("all@2026-12-02", "all", None)])


class EmailTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def test_the_plan_in_the_monthly_email(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "payday": 20, "since": "2026-12-02"})
        self.add("pay", self.city, amount="10000", source="wallet", wallet=self.bank.pk, route="direct")
        self.assertEqual(send_summary(self.me, self.now, force=True), "sent")
        body = mail.outbox[-1].body
        self.assertIn("Your pay plan for December", body)
        self.assertIn("4% paid off since 2 Dec · ৳2,13,198 → ৳2,03,198", body)
        self.assertIn("৳20,000 from your own money → City Amex bill ৳20,000, by 25 Dec", body)
        self.assertIn("UCB: pay Rahim ৳1,85,988 by card, between 20 Dec and 23 Dec → they pay the City Amex bill ৳1,83,198", body)
        self.assertIn("Your own money: ৳30,000 a month · comes on day 20 · Cards clear by 10 Aug 2027", body)
        html = mail.outbox[-1].alternatives[0][0]
        self.assertIn("Your pay plan for December", html)

    def test_no_plan_no_section(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        send_summary(self.me, self.now, force=True)
        self.assertNotIn("Your pay plan", mail.outbox[-1].body)
