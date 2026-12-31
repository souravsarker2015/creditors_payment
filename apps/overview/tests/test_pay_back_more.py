"""When will you be clear? with cards in it, the new day for those who wait (pay_back.tell), and what's said when money comes in (pay_day.py)."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile
from apps.cards.models import Card, CardEntry, EntryKind, Merchant, PayRoute
from apps.core.contact import What
from apps.creditors.models import Creditor, Transaction as CT
from apps.income.models import IncomeSource, IncomeTransaction
from apps.notifications.models import Notification
from apps.notifications.services import scan
from apps.shops.models import Shop, Transaction as ST

from .. import pay_back_cards as pc, pay_day
from ..pay_back import Owed, needed, now_plan, simulate

TODAY = date(2026, 11, 10)


class Who:
    def __init__(self, name):
        self.name = name


def o(name, left, due=None, **more):
    return Owed("creditor", Who(name), D(left), due, **more)


def card(name, *comes, rate="0.015", least=("0.05", 500)):
    comes = tuple((d, D(a), early) for d, a, early in comes)
    return Owed("card", Who(name), sum(a for _d, a, _e in comes), comes[0][0], rate=D(rate), comes=comes, least=(D(least[0]), D(least[1])))


def said(plan):
    return [([(p.who.name, p.amount) for p in m.pays], m.left) for m in plan.months]


class CardSimulateTests(SimpleTestCase):
    def test_a_bill_costs_nothing_until_its_month_is_over(self):
        c = card("Visa", (date(2026, 12, 8), 10000, True))
        plan = simulate([c], D(4000), "date", TODAY)
        # 4000 early in Nov; 4000 in Dec; 2000 left over December costs 30
        self.assertEqual(said(plan), [([("Visa", 4000)], 6000), ([("Visa", 4000)], 2000), ([("Visa", D("2030.00"))], 0)])
        self.assertEqual(plan.interest, 30)

    def test_the_minimum_comes_before_everyone(self):
        rows = [o("Karim", 50000, date(2026, 11, 12)), card("Visa", (date(2026, 11, 28), 20000, True)), card("Small", (date(2026, 11, 29), 3000, True))]
        first = simulate(rows, D(5000), "date", TODAY, upto=1).months[0]
        self.assertEqual({p.who.name: p.amount for p in first.pays}, {"Karim": 3500, "Visa": 1000, "Small": 500})

    def test_each_bill_takes_its_place_by_its_date(self):
        rows = [o("March", 5000, date(2027, 3, 1)), card("Visa", (date(2026, 11, 28), 1000, True), (date(2027, 1, 5), 4000, True), (date(2027, 4, 5), 900, True)), o("Whenever", 100)]
        first = simulate(rows, D(6000), "date", TODAY, upto=1).months[0]
        self.assertEqual([(p.who.name, p.amount) for p in first.pays], [("Visa", 5000), ("March", 1000)])

    def test_an_emi_is_never_paid_before_its_bill(self):
        c = card("Visa", (date(2026, 11, 28), 1000, True), (date(2027, 1, 5), 1000, False), (date(2027, 2, 5), 1000, False))
        for order in ("date", "interest", "small"):
            plan = simulate([c], D(9000), order, TODAY)
            self.assertEqual([m.paid for m in plan.months], [1000, 0, 1000, 1000], order)
            self.assertEqual((plan.clear, plan.interest), (date(2027, 2, 1), 0))
        self.assertIsNone(needed([c], 3, today=TODAY))                # the EMI goes on for longer than that
        self.assertEqual(needed([c], 4, today=TODAY), 1000)

    def test_someone_told_a_later_day_keeps_their_place(self):
        a, b = o("Told", 5000, date(2027, 2, 28), turn=date(2026, 11, 20)), o("Other", 5000, date(2027, 1, 10))
        self.assertEqual(simulate([b, a], D(1000), "date", TODAY, upto=1).months[0].pays[0].who.name, "Told")

    def test_more_money_some_month(self):
        plan = simulate([o("A", 10000)], D(2000), today=TODAY, extra={date(2026, 12, 1): D(6000)})
        self.assertEqual([m.paid for m in plan.months], [2000, 8000])


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)
        for where in ("django.utils.timezone.localdate",):
            p = patch(where, side_effect=lambda value=None, timezone=None: value.date() if value is not None else TODAY)
            p.start()
            self.addCleanup(p.stop)
        self.url = reverse("pay_back")

    def borrow(self, name, amount, due=None, **more):
        c = Creditor.objects.create(user=self.me, name=name, due_date=due, **more)
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(amount), date=TODAY - timedelta(days=60))
        return c

    def card(self, name="Visa", spent=10000, **more):
        c = Card.objects.create(user=self.me, name=name, limit=100000, statement_day=20, due_day=5, opening_date=date(2026, 9, 1), **more)
        CardEntry.objects.create(card=c, kind=EntryKind.SPEND, amount=D(spent), date=date(2026, 11, 1))
        return c

    def keep(self, **data):
        UserProfile.objects.update_or_create(user=self.me, defaults={"pay_back": data})

    def save(self, **data):
        return self.client.post(reverse("pay_back_save"), data, follow=True)


class CardPageTests(Base):
    def test_cards_are_counted_from_the_start(self):
        c = self.card()
        self.borrow("Karim", 3000)
        page = self.save(monthly="5000")
        self.assertEqual(sorted(x.name for x in page.context["rows"]), ["Karim", c.name])
        self.assertIs(UserProfile.objects.get(user=self.me).pay_back["cards"], True)
        self.assertContains(page, reverse("card_entry_add", args=[c.pk, "pay"]) + "?amount=5000.00")
        self.assertContains(page, "Leave the cards out")
        self.assertContains(page, reverse("card_plan"))
        self.assertNotIn("Visa", [x["o"].name for x in self.save(cards="0").context["line"]])

    def test_an_amount_said_before_cards_were_counted_is_asked_about(self):
        self.card()
        self.borrow("Karim", 3000)
        self.keep(monthly="1000")
        page = self.client.get(self.url)
        self.assertEqual([x.name for x in page.context["rows"]], ["Karim"])
        self.assertContains(page, "Count your cards too: ৳10,000")
        self.save(monthly="2000")                                    # another amount doesn't bring them in by itself
        self.assertEqual([x.name for x in self.client.get(self.url).context["rows"]], ["Karim"])
        self.assertEqual(len(self.save(cards="1").context["rows"]), 2)

    def test_only_cards(self):
        self.card()
        page = self.client.get(self.url)
        self.assertEqual(page.context["total"], 10000)
        self.assertNotContains(self.client.get(reverse("dashboard")), "pyb-link")       # nobody owed there
        self.assertContains(self.save(cards="0"), "Count the cards too")

    def test_what_merchants_hold_is_taken_off_and_moving_on_costs_their_cut(self):
        a, b = self.card("Amex"), self.card("Visa", interest_rate=D(24))
        self.assertEqual({r.name: r.rate for r in pc.read(self.me, TODAY).rows}["Visa"], D("0.02"))
        m = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1.5"))
        CardEntry.objects.create(card=a, kind=EntryKind.MERCHANT, merchant=m, amount=D(4000), fee_rate=D("1.5"), fee=D(60), date=TODAY)
        got = pc.read(self.me, TODAY)
        self.assertEqual((got.held, got.cut, sum(r.left for r in got.rows)), (3940, D("1.5"), 24000 - 3940))
        self.assertEqual({r.rate for r in got.rows}, {D("0.015")})
        self.assertEqual(b.name, "Visa")

    def test_own_money_paid_to_a_card_counts(self):
        from apps.wallets.models import Wallet

        c = self.card()
        w = Wallet.objects.create(user=self.me, name="Bank", kind="bank", opening_balance=50000)
        CardEntry.objects.create(card=c, kind=EntryKind.PAY, amount=D(2000), date=TODAY, wallet=w, route=PayRoute.DIRECT)
        self.assertEqual(self.save(monthly="5000").context["paid"], 2000)

    def test_someone_elses_cards_stay_out(self):
        other = User.objects.create_user("other", password="pw-12345!")
        Card.objects.create(user=other, name="Theirs", limit=1000, statement_day=1, due_day=20, opening_balance=500, opening_date=date(2026, 9, 1))
        self.assertEqual(pc.read(self.me, TODAY).rows, [])
        self.assertContains(self.client.get(self.url), "You owe nobody anything")


class TellTests(Base):
    def told(self, kind, pk, day="2027-01-31", **data):
        return self.client.post(reverse("pay_back_told", args=[kind, pk]) + f"?day={day}", data)

    def test_a_message_with_the_plans_day_and_it_is_kept(self):
        self.borrow("First", 8000, date(2026, 11, 20))
        c = self.borrow("Karim", 4000, date(2026, 12, 5), phone="01710000000")
        self.keep(monthly="4000")
        page = self.client.get(self.url)
        first, karim = page.context["tell"]
        self.assertEqual((first.who.name, first.day, first.part), ("First", date(2026, 12, 31), 4000))
        self.assertEqual((karim.day, karim.part), (date(2027, 1, 31), 0))
        self.assertEqual(first.message.text, "Hello First, about the ৳8,000 I owe you: I need a little more time. I'll give you ৳4,000 this month, and all of it by 31 December 2026. Thank you for waiting!")
        self.assertIn("I'll pay all of it by 31 January 2027.", karim.message.text)
        self.assertContains(page, "wa.me/8801710000000")
        for _twice in range(2):
            self.assertEqual(self.client.post(karim.url, {"how": "whatsapp"}).status_code, 204)
        self.assertEqual([(x.day, x.amount) for x in c.contacts.all()], [(date(2027, 1, 31), 4000)])
        page = self.client.get(self.url)
        self.assertEqual([t.who.name for t in page.context["tell"]], ["First"])
        self.assertEqual([x["o"].name for x in page.context["line"]], ["First", "Karim"])
        self.assertContains(page, "you said 31 Jan")

    def test_telling_one_doesnt_put_them_behind_the_others(self):
        a = self.borrow("A", 8000, date(2026, 11, 20))
        self.borrow("B", 4000, date(2026, 12, 5))
        self.keep(monthly="4000")
        self.told("creditor", a.pk, "2026-12-31")
        self.assertEqual([p.who.name for p in now_plan(self.me, TODAY)[3].months[0].pays], ["A"])
        a.contacts.create(what=What.PROMISED, day=date(2027, 5, 1), amount=8000)       # a day they agreed on elsewhere counts as it is
        self.assertEqual([p.who.name for p in now_plan(self.me, TODAY)[3].months[0].pays], ["B"])

    def test_not_sent_after_all(self):
        c = self.borrow("Karim", 4000, date(2026, 11, 12))
        old = c.contacts.create(what=What.PROMISED, day=date(2026, 11, 12), amount=4000, date=date(2026, 11, 1))
        self.told("creditor", c.pk)
        self.assertEqual(c.contacts.count(), 2)
        self.told("creditor", c.pk, off="1")
        self.assertEqual(list(c.contacts.all()), [old])
        self.assertEqual(UserProfile.objects.get(user=self.me).pay_back["told"], {})

    def test_a_shop_and_the_late(self):
        s = Shop.objects.create(user=self.me, name="Store", due_date=date(2026, 11, 1))
        ST.objects.create(shop=s, transaction_type=ST.PURCHASE, amount=D(700), date=date(2026, 10, 1))
        self.keep(monthly="1000")
        t = self.client.get(self.url).context["tell"][0]
        self.assertIn("sorry, I'm late with the ৳700", t.message.text)
        self.assertEqual(self.client.post(t.url).status_code, 204)
        self.assertEqual(s.contacts.get().day, date(2026, 11, 30))

    def test_refused(self):
        mine = self.borrow("Mine", 100, date(2026, 11, 12))
        other = Creditor.objects.create(user=User.objects.create_user("other", password="pw-12345!"), name="X")
        self.assertEqual(self.told("creditor", other.pk).status_code, 404)
        self.assertEqual(self.told("debtor", mine.pk).status_code, 404)
        for day in ("", "rubbish", "2026-11-10", "2001-01-01"):
            self.assertEqual(self.told("creditor", mine.pk, day).status_code, 400)
        self.assertEqual(self.client.get(reverse("pay_back_told", args=["creditor", mine.pk])).status_code, 405)
        self.assertFalse(mine.contacts.exists())

    def test_your_own_words_and_their_language(self):
        from apps.core.models import MessageText

        self.borrow("Karim", 4000, date(2026, 11, 12), language="bn", name_bn="করিম")
        self.keep(monthly="1000")
        MessageText.objects.create(user=self.me, key="new_day", lang="bn", text="{name}, {amount} দেব {date}")
        t = self.client.get(self.url).context["tell"][0]
        self.assertTrue(t.message.text.startswith("করিম, "))
        self.assertContains(self.client.get(reverse("message_words")), "I need more time")


class PayDayTests(Base):
    def income(self, amount, day=TODAY):
        s, _new = IncomeSource.objects.get_or_create(user=self.me, name="Office")
        return IncomeTransaction.objects.create(source=s, amount=D(amount), date=day)

    def bell(self):
        scan(self.me, TODAY)
        return list(Notification.objects.filter(user=self.me, key__startswith="pay-day:").order_by("pk"))

    def test_who_to_pay_from_it_once_and_gone_when_paid(self):
        c = self.borrow("Karim", 12000)
        self.keep(monthly="5000")
        self.assertEqual(self.bell(), [])
        t = self.income(50000)
        n, = self.bell()
        self.assertEqual((n.title, n.url), ("৳50,000 came in. ৳5,000 of it is to pay back this month", self.url + "#now"))
        self.assertIn("Karim ৳5,000", n.body)
        self.assertEqual(len(self.bell()), 1)
        self.assertContains(self.client.get(reverse("income_source_detail", args=[t.source_id])), "Pay back ৳5,000 from it this month")
        CT.objects.create(creditor=c, transaction_type=CT.REPAY, amount=D(5000), date=TODAY)
        n, = self.bell()
        self.assertIsNotNone(n.read_at)

    def test_small_old_or_turned_off(self):
        self.borrow("Karim", 12000)
        self.keep(monthly="5000")
        self.income(900)
        self.income(50000, TODAY - timedelta(days=5))
        self.assertEqual(self.bell(), [])
        self.income(600)                                              # 1500 now: under a third of 5000
        self.assertEqual(self.bell(), [])
        self.income(20000)
        self.save(payday="0")
        self.assertEqual(self.bell(), [])
        self.save(payday="1")
        ServerSettings.objects.update_or_create(pk=ServerSettings.current().pk, defaults={"pay_day_days": 0})
        self.assertIsNone(pay_day.find(self.me, TODAY))
        ServerSettings.objects.update(pay_day_days=6)
        self.assertEqual(pay_day.find(self.me, TODAY, 6).came, 71500)

    def test_less_than_the_part(self):
        self.borrow("Karim", 12000)
        self.keep(monthly="5000")
        self.income(3000)
        self.assertEqual(self.bell()[0].title, "৳3,000 came in. This month there's ৳5,000 to pay back")

    def test_without_a_plan_it_offers_one(self):
        self.borrow("Karim", 12000)
        self.income(30000)
        n, = self.bell()
        self.assertEqual((n.title, n.url), ("৳30,000 came in. Pay some of it back?", self.url))
        self.assertIn("You owe ৳12,000 to 1 person.", n.body)
