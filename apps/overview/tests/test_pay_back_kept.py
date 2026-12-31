"""Did you keep to the plan? (pay_back_months.py), did they agree to the new day, and what if a debtor doesn't pay you (pay_back.py)."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile
from apps.core.contact import What
from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, DebtorContact, Transaction as DT
from apps.notifications.models import Notification
from apps.notifications.services import scan
from apps.shops.models import Shop, Transaction as ST

from ..pay_back import Owed, in_time, needed_for, now_plan, saved, simulate
from ..pay_back_months import Kept, note, reviews

NOV, DEC, JAN = date(2026, 11, 10), date(2026, 12, 2), date(2027, 1, 3)


class Who:
    def __init__(self, name):
        self.name = name


def o(name, left, due=None, **more):
    return Owed("creditor", Who(name), D(left), due, **more)


class FirmTests(SimpleTestCase):
    def test_a_day_they_insist_on_comes_before_the_others(self):
        rows = [o("Early", 5000, date(2026, 11, 20)), o("Firm", 4000, date(2026, 12, 31), firm=True)]
        for order in ("date", "interest", "small"):
            plan = simulate(rows, D(3000), order, NOV)
            self.assertEqual([(p.who.name, p.amount) for m in plan.months[:2] for p in m.pays], [("Firm", 3000), ("Firm", 1000), ("Early", 2000)], order)
            self.assertTrue(in_time(rows[1], plan))

    def test_installments_still_come_first(self):
        rows = [o("Plan", 6000, agreed=D(1000)), o("Firm", 4000, date(2026, 12, 31), firm=True)]
        first = simulate(rows, D(3000), "date", NOV).months[0]
        self.assertEqual({p.who.name: p.amount for p in first.pays}, {"Plan": 1000, "Firm": 2000})

    def test_what_it_takes(self):
        rows = [o("Early", 5000, date(2026, 11, 20)), o("Firm", 4000, date(2026, 12, 5), firm=True)]
        self.assertEqual(needed_for(rows, rows[1:], "date", NOV), 2000)
        self.assertFalse(in_time(rows[1], simulate(rows, D(1900), "date", NOV)))


class KeptWordsTests(SimpleTestCase):
    def test_how_the_clear_day_moved(self):
        def words(before, after):
            k = Kept(NOV, D(10), D(10), before, after)
            return k.words, k.tone

        self.assertEqual(words("2027-05-01", "2027-03-01"), ("Clear in March 2027, 2 months sooner than before.", "good"))
        self.assertEqual(words("2027-05-01", "2027-06-01"), ("Clear in June 2027, 1 month later than before.", "warn"))
        self.assertEqual(words("2027-05-01", "2027-05-01"), ("Still clear in May 2027.", "muted"))
        self.assertEqual(words("2027-05-01", "done"), ("You owe nobody now!", "good"))
        self.assertEqual(words("2027-05-01", ""), ("At this amount it no longer ends.", "warn"))
        self.assertEqual(words("", "2027-05-01"), ("Now you'll be clear in May 2027.", "muted"))
        self.assertEqual(words("2027-05-01", None), ("", "muted"))


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)
        self.today = NOV
        p = patch("django.utils.timezone.localdate", side_effect=lambda value=None, timezone=None: value.date() if value is not None else self.today)
        p.start()
        self.addCleanup(p.stop)
        self.url = reverse("pay_back")

    def borrow(self, name, amount, due=None, **more):
        c = Creditor.objects.create(user=self.me, name=name, due_date=due, **more)
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(amount), date=NOV - timedelta(days=60))
        return c

    def pay(self, c, amount, day):
        return CT.objects.create(creditor=c, transaction_type=CT.REPAY, amount=D(amount), date=day)

    def lend(self, name, amount, due=None, back=()):
        d = Debtor.objects.create(user=self.me, name=name, due_date=due)
        DT.objects.create(debtor=d, transaction_type=DT.LEND, amount=D(amount), date=NOV - timedelta(days=100))
        for day, a in back:
            DT.objects.create(debtor=d, transaction_type="RECEIVE", amount=D(a), date=day)
        return d

    def save(self, **data):
        return self.client.post(reverse("pay_back_save"), data, follow=True)

    def data(self):
        return UserProfile.objects.get(user=self.me).pay_back

    def setting(self, **values):
        ServerSettings.objects.update_or_create(pk=ServerSettings.load().pk, defaults=values)

    def bells(self, prefix):
        scan(self.me, self.today)
        return list(Notification.objects.filter(user=self.me, key__startswith=prefix, read_at__isnull=True))


class KeptTests(Base):
    def test_a_month_against_the_plan(self):
        c = self.borrow("Karim", 20000)
        self.save(monthly="5000")
        self.assertEqual(self.data()["months"], {"2026-11": {"meant": "5000.00", "owed": "20000.00", "clear": "2027-02-01", "with": "sc"}})
        self.assertNotContains(self.client.get(self.url), 'id="kept"')            # no month has gone by yet
        self.pay(c, 3000, date(2026, 11, 20))
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(4000), date=date(2026, 11, 25))
        self.today = DEC
        bell = self.bells("pay-month:")
        self.assertEqual([(n.key, n.title) for n in bell], [("pay-month:2026-11", "November: you paid back ৳3,000 of the ৳5,000 you meant to")])
        self.assertIn("Clear in April 2027, 2 months later than before. ৳4,000 was added", bell[0].body)
        page = self.client.get(self.url)
        k = page.context["kept"][0]
        self.assertEqual((k.meant, k.paid, k.added, k.moved, k.ok, k.pct), (5000, 3000, 4000, 2, False, 60))
        self.assertContains(page, 'id="kept"')
        # one written down later still counts in its month, and the bell says so
        self.pay(c, 2000, date(2026, 11, 30))
        self.assertEqual(self.bells("pay-month:")[0].title, "November: you kept to your plan and paid back ৳5,000")

    def test_only_at_the_start_of_the_month_and_only_if_wanted(self):
        self.borrow("Karim", 20000)
        self.save(monthly="5000")
        self.today = date(2026, 12, 8)
        self.assertEqual(self.bells("pay-month:"), [])
        self.today = DEC
        self.save(review="0")
        self.assertEqual(self.bells("pay-month:"), [])
        self.save(review="1")
        self.assertEqual(len(self.bells("pay-month:")), 1)
        self.setting(pay_month_days=0)
        self.assertEqual(self.bells("pay-month:"), [])

    def test_the_line_is_made_by_the_bell_and_once(self):
        c = self.borrow("Karim", 20000)
        UserProfile.objects.update_or_create(user=self.me, defaults={"pay_back": {"monthly": "5000"}})
        self.pay(c, 1000, date(2026, 11, 3))
        scan(self.me, self.today)
        line = self.data()["months"]["2026-11"]
        self.assertEqual((line["owed"], line["meant"], line["clear"]), ("20000.00", "5000.00", "2027-02-01"))      # what was paid is put back
        self.pay(c, 9000, NOV)
        scan(self.me, self.today)
        self.assertEqual(self.data()["months"]["2026-11"], line)

    def test_another_amount_in_the_month_is_what_was_meant(self):
        self.borrow("Karim", 20000)
        self.save(monthly="5000")
        self.save(monthly="10000")
        self.assertEqual((self.data()["months"]["2026-11"]["meant"], self.data()["months"]["2026-11"]["clear"]), ("10000.00", "2027-02-01"))

    def test_months_that_counted_other_things_are_not_compared(self):
        shop = Shop.objects.create(user=self.me, name="Store")
        ST.objects.create(shop=shop, transaction_type=ST.PURCHASE, amount=D(6000), date=NOV)
        c = self.borrow("Karim", 20000)
        self.save(monthly="5000")
        self.pay(c, 5000, NOV)
        self.today = DEC
        self.save(shops="0")
        k = reviews(self.me, saved(self.me), DEC)[0]
        self.assertEqual((k.ok, k.after, k.words), (True, None, ""))

    def test_the_last_month_asks_only_for_what_is_left_and_then_nobody_is_owed(self):
        c = self.borrow("Karim", 3000)
        self.save(monthly="5000")
        self.assertEqual(self.data()["months"]["2026-11"]["meant"], "3000.00")
        self.pay(c, 3000, date(2026, 11, 28))
        self.today = DEC
        n = self.bells("pay-month:")[0]
        self.assertEqual((n.title, n.body, n.level), ("November: you kept to your plan and paid back ৳3,000", "You owe nobody now!", "good"))
        self.assertContains(self.client.get(self.url), "You owe nobody now!")
        self.today = JAN
        self.assertEqual(self.bells("pay-month:"), [])                 # nothing more to say
        self.assertEqual(sorted(self.data()["months"]), ["2026-11", "2026-12"])

    def test_nobody_without_a_plan(self):
        self.borrow("Karim", 3000)
        note(self.me, NOV)
        self.assertEqual(saved(self.me).months, {})
        UserProfile.objects.update_or_create(user=self.me, defaults={"pay_back": {"monthly": "100", "months": "odd", "told": 3}})
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_pages_and_the_worker_keep_each_others(self):
        self.borrow("Karim", 20000)
        self.save(monthly="5000")
        self.save(order="small")
        self.assertEqual({"monthly", "order", "months", "cards"} - set(self.data()), set())


class AgreeTests(Base):
    def told(self):
        """Karim (due soon) is asked to wait until the plan gets to him."""
        self.karim = self.borrow("Karim", 6000, date(2026, 11, 30))
        self.other = self.borrow("Azad", 9000, date(2026, 11, 20))
        self.save(monthly="3000")
        t = next(t for t in self.client.get(self.url).context["tell"] if t.who.name == "Karim")
        self.assertEqual(self.client.post(t.url).status_code, 204)
        return t.day

    def answer(self, **data):
        return self.client.post(reverse("pay_back_agree", args=["creditor", self.karim.pk]), data, follow=True)

    def test_yes(self):
        day = self.told()
        self.assertEqual(day, date(2027, 3, 31))
        page = self.client.get(self.url)
        self.assertEqual([a["o"].name for a in page.context["asked"]], ["Karim"])
        self.assertContains(page, "asked on 10 Nov")
        page = self.answer(answer="yes")
        self.assertContains(page, "Good. Karim agreed to 31 March 2027.")
        self.assertContains(page, "(they agreed)")
        self.assertEqual((page.context["asked"], self.data()["told"][f"creditor:{self.karim.pk}"]), ([], ["2026-11-30", "2027-03-31", "yes"]))
        self.assertEqual(next(x.turn for x in page.context["rows"] if x.name == "Karim"), date(2026, 11, 30))       # and keeps the turn

    def test_they_want_it_sooner_and_the_plan_fits(self):
        self.told()
        page = self.answer(answer="no", day="2026-12-20")
        self.assertContains(page, "The plan now pays Karim by 20 December 2026. Later because of it: Azad (Mar 2027).")
        self.assertEqual([p.who.name for p in page.context["now"].pays], ["Karim"])
        self.assertContains(page, "the day they want")
        self.assertEqual(page.context["missed"], [])
        self.assertNotIn("Karim", [t.who.name for t in page.context["tell"]])
        line = self.karim.contacts.filter(what=What.PROMISED).order_by("pk").last()
        self.assertEqual((line.day, line.amount), (date(2026, 12, 20), 6000))

    def test_when_the_amount_is_not_enough_it_says_which_is(self):
        self.told()
        page = self.answer(answer="no", day="2026-11-25")
        self.assertContains(page, "enough for that. See below what is.")
        self.assertEqual((page.context["firm_needs"], [m["o"].name for m in page.context["missed"]]), (6000, ["Karim"]))
        self.assertContains(page, "?try=6000.00")
        self.assertEqual(self.client.get(self.url, {"try": "6000"}).context["missed"], [])

    def test_they_can_wait_longer(self):
        self.told()
        page = self.answer(answer="no", day="2027-05-01")
        self.assertContains(page, "Karim agreed to 1 May 2027")
        x = next(x for x in page.context["rows"] if x.name == "Karim")
        self.assertEqual((x.due, x.turn, x.agreed_to, x.firm), (date(2027, 5, 1), date(2026, 11, 30), True, False))

    def test_a_wrong_answer_changes_nothing(self):
        self.told()
        for day in ("", "2026-11-01", "2099-01-01", "x"):
            self.assertContains(self.answer(answer="no", day=day), "Pick the day they want.")
        self.assertEqual(len(self.data()["told"][f"creditor:{self.karim.pk}"]), 2)
        self.pay(self.karim, 6000, NOV)
        self.assertContains(self.answer(answer="yes"), "That&#x27;s settled already.")
        self.client.force_login(User.objects.create_user("other", password="pw-12345!"))
        self.assertEqual(self.client.post(reverse("pay_back_agree", args=["creditor", self.karim.pk]), {"answer": "yes"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("pay_back_agree", args=["debtor", self.karim.pk]), {"answer": "yes"}).status_code, 404)

    def test_asked_in_the_bell_a_few_days_later(self):
        self.told()
        self.today = NOV + timedelta(days=2)
        self.assertEqual(self.bells("agree:"), [])
        self.today = NOV + timedelta(days=3)
        n = self.bells("agree:")
        self.assertEqual([(x.title, x.key) for x in n], [("Did Karim agree to 31 March?", f"agree:creditor:{self.karim.pk}:2027-03-31")])
        self.assertIn("on 10 November", n[0].body)
        self.setting(agree_days=0)
        self.assertEqual(self.bells("agree:"), [])
        self.setting(agree_days=1)
        self.answer(answer="yes")
        self.assertEqual(self.bells("agree:"), [])


class UnpaidTests(Base):
    def debts(self):
        self.borrow("Karim", 30000)
        self.a = self.lend("Rahim", 10000, date(2026, 12, 15))
        self.b = self.lend("Shila", 4000, date(2027, 1, 10))
        self.lend("Nobody Knows", 500)
        self.save(monthly="4000")                                       # alone: 8 months, until June

    def test_who_makes_what_difference(self):
        self.debts()
        page = self.client.get(self.url)
        u = page.context["unpaid"]
        self.assertEqual((page.context["plan"].clear, u.clear, u.sooner, u.coming), (date(2027, 6, 1), date(2027, 2, 1), 4, 14000))
        self.assertEqual([(x["r"].person.name, x["sum"], x["later"]) for x in u.rows], [("Rahim", 10000, 3), ("Shila", 4000, 1)])
        self.assertEqual([r.person.name for r in u.unknown], ["Nobody Knows"])
        self.assertContains(page, "Clear in February 2027 if they all pay")
        self.assertEqual(page.context["debtors"], {"months": 4, "sum": 14000})
        self.assertContains(self.client.get(reverse("pay_me_back")), self.url + "#without")

    def test_without_those_picked(self):
        self.debts()
        page = self.client.get(self.url, {"without": self.a.pk})
        self.assertEqual((page.context["unpaid"].then, page.context["unpaid"].later, page.context["unpaid"].lost), (date(2027, 5, 1), 3, 10000))
        self.assertContains(page, "Clear in May 2027: 3 months later")
        page = self.client.get(self.url, {"without": self.b.pk})
        self.assertEqual([(x["r"].person.name, x["picked"]) for x in page.context["unpaid"].rows], [("Rahim", False), ("Shila", True)])      # in the same place
        page = self.client.get(self.url, {"without": [self.a.pk, self.b.pk], "try": "4000"})
        self.assertEqual(page.context["unpaid"].then, date(2027, 6, 1))
        self.assertEqual(self.client.get(self.url, {"without": ["x", "99999", "-1", "9" * 40]}).context["unpaid"].picked, [])

    def test_nothing_without_debtors_or_a_plan(self):
        self.borrow("Karim", 30000)
        self.save(monthly="4000")
        self.assertNotContains(self.client.get(self.url), 'id="without"')
        d = self.lend("Rahim", 10000, date(2026, 12, 15))
        DebtorContact.objects.create(person=d, what=What.PROMISED, day=date(2026, 12, 1), amount=D(10000))
        self.assertContains(self.client.get(self.url), 'id="without"')
        self.assertIsNone(now_plan(User.objects.create_user("new", password="pw-12345!"), NOV)[3])
