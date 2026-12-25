"""The pay plan's helpers around the merchant cycle (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB;
Rahim 1.5%; ৳30,000 of salary; ৳2,13,198 paid to Rahim on 1 Dec, the City bill of 5 Dec waiting):

  "Mark as done" on each step of the month · a reminder when a step's days begin (email + phone calendar)
  · "Be free of the cards sooner" (a bit more each month, and what it changes) · one month different
  · what a new amount changes, said when it's saved.
"""
import json
import re
from datetime import date
from decimal import Decimal as D

from django.contrib.messages import get_messages
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from .test_plan_cycle import CycleBase


class SoonerTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def sooner(self):
        profile = UserProfile.objects.get(user=self.me)
        monthly, overrides = pl.saved(profile, self.now)
        return pl.sooner(pl.prepare(self.me, self.now), monthly, overrides)

    def test_ten_thousand_more_a_month(self):
        """৳40,000 a month, by hand (Rahim's 1.5%: a charge c leaves c − 1.5% of it, ≥ what the bill needs):
        Dec  City ৳2,13,198 − 40,000 = 1,73,198 through UCB → 1,75,836 on UCB (cut 2,638)
        Jan  no bill: 40,000 kept
        Feb  UCB ৳1,75,836 − 80,000 = 95,836 through City → 97,296 (cut 1,460)
        Mar  City ৳97,296 − 40,000 = 57,296 through UCB → 58,169 (cut 873) — the last month a merchant is needed
        Apr  no bill: 40,000 kept · May: UCB ৳58,169 from 80,000 — clear by 10 May
        Cut: 2,638 + 1,460 + 873 = 4,971."""
        steps = self.sooner()
        extra, p = next((x, p) for x, p in steps if x == 10000)
        self.assertEqual([m.left_after for m in p.months[:6]], [D("175836"), D("175836"), D("97296"), D("58169"), D("58169"), D("0")])
        self.assertEqual((p.last_roll.start, p.free_by, p.cost), (date(2027, 3, 1), date(2027, 5, 10), D("4971")))
        base = steps[0][1]
        self.assertEqual((steps[0][0], base.last_roll.start, base.free_by, base.cost), (D("0"), date(2027, 6, 1), date(2027, 8, 10), D("6953")))

    def test_more_money_never_makes_it_worse(self):
        steps = self.sooner()
        self.assertGreater(len(steps), 3)
        for (x0, a), (x1, b) in zip(steps, steps[1:]):
            self.assertLess(x0, x1)
            self.assertLessEqual(b.last_roll.start if b.last_roll else date.min, a.last_roll.start)
            self.assertLessEqual(b.free_by, a.free_by)
            self.assertLessEqual(b.cost, a.cost)
            self.assertNotEqual((b.last_roll and b.last_roll.start, b.free_by, b.cost), (a.last_roll and a.last_roll.start, a.free_by, a.cost))
        # it ends where only this month still needs a merchant: more only makes December's step smaller
        last = steps[-1][1]
        self.assertTrue(last.last_roll is None or last.last_roll is last.months[0])
        self.assertTrue(all(p.last_roll is not p.months[0] for _x, p in steps[:-1]))

    def test_the_slider_on_the_page(self):
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "Be free of the cards sooner")
        data = json.loads(page.content.decode().split('<script id="so-data" type="application/json">')[1].split("</script>")[0])
        st = next(s for s in data["steps"] if s["label"] == "+৳10,000 a month")
        self.assertEqual((st["total"], st["use"], st["monthly"]), ("৳40,000 a month in all", "Use ৳40,000 a month", "40000"))
        self.assertEqual((st["until"], st["until_d"], st["free"], st["free_d"]), ("Mar 2027", "3 months sooner", "10 May 2027", "3 months sooner"))
        self.assertEqual((st["cost"], st["cost_d"]), ("৳4,971", "৳1,982 less"))
        self.assertEqual(st["tips"][:6], ["৳1,75,836", "৳1,75,836", "৳97,296", "৳58,169", "৳58,169", "৳0"])
        self.assertEqual(data["steps"][0]["bars"][0], 100.0)                       # the tallest month as it is now
        self.assertEqual(len(data["months"]), len(st["bars"]))
        # "Use ৳40,000 a month": saved, and what it changes is said
        r = self.client.post(reverse("card_plan"), {"action": "monthly", "amount": "40000", "to": "sooner"})
        self.assertEqual(r.url, reverse("card_plan") + "#sooner")
        said = " ".join(str(m) for m in get_messages(r.wsgi_request))
        self.assertIn("Merchants needed until Mar 2027 — was Jun 2027.", said)
        self.assertIn("Cards clear by 10 May 2027 — was 10 Aug 2027.", said)
        self.assertIn("Merchants' cut ৳4,971 — was ৳6,953.", said)

    def test_no_emi_no_emi_hint(self):
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "The last bill paid")
        self.assertNotContains(page, "The last EMI installment")


class OneMonthTests(CycleBase):
    def test_a_month_with_less(self):
        """February: only ৳10,000 — the UCB bill of 10 Feb gets 30,000 (Jan) + 10,000 from salary, the rest through City."""
        self.take_cash()
        r = self.client.post(reverse("card_plan"), {"action": "month", "month": "2027-02", "amount": "10000", "to": "own"})
        self.assertEqual(r.url, reverse("card_plan") + "#own")
        self.assertEqual(UserProfile.objects.get(user=self.me).card_plan["months"], {"2027-02": "10000"})
        said = " ".join(str(m) for m in get_messages(r.wsgi_request))
        self.assertIn("— was", said)
        p = self.plan()
        ucb = next(b for b in p.bills if b.card == self.ucb)
        self.assertEqual(self.steps(ucb)[0], ("own", D("40000"), None, 0, 0))
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "One month different? Less, more or nothing")
        self.assertContains(page, "February 2027: ৳10,000")
        # back to the usual
        r = self.client.post(reverse("card_plan"), {"action": "reset", "month": "2027-02", "to": "own"})
        self.assertEqual(UserProfile.objects.get(user=self.me).card_plan["months"], {})

    def test_a_month_that_is_over(self):
        r = self.client.post(reverse("card_plan"), {"action": "month", "month": "2026-11", "amount": "0", "to": "own"}, follow=True)
        self.assertContains(r, "That month is over")


class DoneAndReminderTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()

    def test_mark_as_done_buttons(self):
        page = self.client.get(reverse("card_plan")).content.decode()
        glance = page.split('id="glance"')[1].split("</section>\n\n")[0]
        own = reverse("card_entry_add", args=[self.city.pk, "pay"]) + "?amount=30000"
        self.assertRegex(glance, f'href="{re.escape(own)}&amp;wallet=\\d+&amp;route=direct&amp;next=')     # (from the cheapest wallet that has it)
        self.assertEqual(glance.count('class="pg-done"'), 1)                  # UCB's step: its days haven't begun (20 Dec)
        self.set_today(date(2026, 12, 21))
        glance = self.client.get(reverse("card_plan")).content.decode().split('id="glance"')[1]
        roll = (reverse("card_entry_add", args=[self.ucb.pk, "merchant"]) + f"?amount=185988&amp;merchant={self.rahim.pk}&amp;then=bill"
                f"&amp;then_card={self.city.pk}&amp;then_amount=183198.00&amp;next=")
        self.assertIn(roll, glance)
        self.assertIn("any day until 23 Dec", glance)

    def test_reminder_when_the_days_begin(self):
        def steps(d):
            self.set_today(d)
            return al.plan_steps(self.me, d, sv.states(self.me, d), sv.merchant_rows(self.me, d))

        self.assertEqual([a.key for a in steps(date(2026, 12, 19))], [f"tell:{self.ucb.pk}:{self.city.pk}:20261220"])   # the heads-up for Rahim
        first, = steps(date(2026, 12, 20))
        self.assertEqual(first.title, "UCB: pay Rahim ৳1,85,988 by card, any day until 23 Dec")
        self.assertIn("They pay the City Amex bill ৳1,83,198", first.text)
        self.assertIn("Clear it with the UCB bill by 10 Feb.", first.text)
        self.assertEqual((first.email, first.dashboard, first.level, first.action), (True, False, "warn", "Done — they paid the bill"))
        self.assertIn("then_amount=183198", first.action_url)
        same, = steps(date(2026, 12, 22))
        self.assertEqual(same.key, first.key)                                   # not emailed again in between
        last, = steps(date(2026, 12, 23))
        self.assertEqual(last.key, first.key + ":last")
        self.assertEqual(last.title, "UCB: pay Rahim ৳1,85,988 by card, today")
        self.set_today(date(2026, 12, 20))
        built = [a for a in al.build(self.me, date(2026, 12, 20)) if a.key == first.key]   # what the email sends
        self.assertEqual([(a.title, a.email) for a in built], [(first.title, True)])

    def test_the_phone_calendar(self):
        ics = self.client.get(reverse("card_calendar")).content.decode().replace("\r\n ", "")
        self.assertIn("SUMMARY:UCB: pay Rahim ৳1\\,85\\,988 by card", ics)
        ev = ics.split("SUMMARY:UCB: pay Rahim")[0].rsplit("BEGIN:VEVENT", 1)[1]
        self.assertIn("DTSTART;VALUE=DATE:20261220", ev)
        self.assertIn("DTEND;VALUE=DATE:20261224", ev)
        rest = ics.split("SUMMARY:UCB: pay Rahim")[1].split("END:VEVENT")[0]
        self.assertIn("TRIGGER:PT9H", rest)
        self.assertIn("TRIGGER:P3DT9H", rest)                                   # 23 Dec, the last day
        self.assertIn("today is the last day", rest)
