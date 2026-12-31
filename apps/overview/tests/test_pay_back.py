"""When will you be clear? (pay_back.py): the plan of paying everyone back from one amount a month."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.creditors.models import Creditor, InterestBasis, InterestType, Transaction as CT
from apps.plans.models import InstallmentPlan
from apps.shops.models import Shop, Transaction as ST

from ..pay_back import Owed, about, amount_of, mini, needed, owed, simulate


class Who:
    def __init__(self, name):
        self.name = name


def o(name, left, **more):
    return Owed("creditor", Who(name), D(left), **{k: D(v) if isinstance(v, (int, str)) else v for k, v in more.items()})


DAY = date(2026, 11, 10)


def said(plan):
    return [(m.first.strftime("%m"), [(p.who.name, p.amount, p.done) for p in m.pays], m.left) for m in plan.months]


class SimulateTests(SimpleTestCase):
    def test_one_after_another_by_their_dates(self):
        rows = [o("Late", 3000, due=date(2027, 3, 1)), o("Soon", 5000, due=date(2026, 11, 20)), o("Never", 1000)]
        plan = simulate(rows, D(4000), "date", DAY)
        self.assertEqual(said(plan), [("11", [("Soon", 4000, False)], 5000), ("12", [("Soon", 1000, True), ("Late", 3000, True)], 1000), ("01", [("Never", 1000, True)], 0)])
        self.assertEqual((plan.clear, plan.interest, plan.n), (date(2027, 1, 1), 0, 3))
        self.assertEqual(plan.done[rows[0]], date(2026, 12, 1))

    def test_the_orders(self):
        rows = [o("A", 5000, due=date(2026, 11, 20)), o("B", 9000, rate="0.02"), o("C", 100)]
        first = lambda order: simulate(rows, D(50), order, DAY, upto=1).months[0].pays[0].who.name
        self.assertEqual([first(k) for k in ("date", "interest", "small", "nonsense")], ["A", "B", "C", "A"])

    def test_interest_each_month_on_whats_left_and_paid_first(self):
        plan = simulate([o("S", 10000, rate="0.02", built=300)], D(5000), today=DAY)
        # 5000 of it pays the 300 built up, then 4700: left 5300; +106; pays 5000: left 406; +8 (2% of 406 = 8.12)
        self.assertEqual([m.left for m in plan.months], [D(5300), D("406.00"), D(0)])
        self.assertEqual((plan.interest, plan.months[-1].paid), (D("414.12"), D("414.12")))
        self.assertEqual(sum(m.paid for m in plan.months), D(10000) + plan.interest)

    def test_flat_interest(self):
        plan = simulate([o("S", 2000, flat=100)], D(1000), today=DAY)
        self.assertEqual((plan.n, plan.interest), (3, D(200)))

    def test_installments_agreed_on_come_first(self):
        rows = [o("Soon", 5000, due=date(2026, 11, 20)), o("Kisti", 6000, agreed=1000)]
        plan = simulate(rows, D(3000), "date", DAY)
        self.assertEqual([(p.who.name, p.amount) for p in plan.months[0].pays], [("Soon", 2000), ("Kisti", 1000)])

    def test_whats_paid_this_month_counts_and_the_next_month_is_whole(self):
        plan = simulate([o("A", 10000)], D(4000), today=DAY, paid=D(3000))
        self.assertEqual([m.paid for m in plan.months], [1000, 4000, 4000, 1000])
        self.assertEqual(simulate([o("A", 100)], D(4000), today=DAY, paid=D(9000)).months[0].pays, [])

    def test_interest_that_grows_faster_never_ends(self):
        plan = simulate([o("S", 100000, rate="0.02")], D(1000), today=DAY)
        self.assertIsNone(plan.clear)

    def test_the_least_a_month(self):
        rows = [o("S", 50000, rate="0.02"), o("A", 23450)]
        for months in (1, 6, 24):
            a = needed(rows, months, "date", DAY)
            self.assertEqual(a % 100, 0)
            self.assertTrue(simulate(rows, a, "date", DAY, upto=months).clear)
            self.assertIsNone(simulate(rows, a - 100, "date", DAY, upto=months).clear)
        self.assertEqual(needed([o("A", 6000)], 6, today=DAY), 1000)

    def test_small_things(self):
        self.assertEqual((about(D("6418.4")), about(D(5)), amount_of("1,50,000"), amount_of("-5"), amount_of("x"), amount_of(None)), (6420, 10, 150000, None, None, None))


class PageTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.url = reverse("pay_back")

    def borrow(self, name, amount, user=None, **more):
        c = Creditor.objects.create(user=user or self.me, name=name, **more)
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(amount), date=self.today - timedelta(days=60))
        return c

    def shop(self, name, amount):
        s = Shop.objects.create(user=self.me, name=name)
        ST.objects.create(shop=s, transaction_type=ST.PURCHASE, amount=D(amount), date=self.today - timedelta(days=60))
        return s

    def save(self, **data):
        return self.client.post(reverse("pay_back_save"), data, follow=True)

    def test_nobody_owed(self):
        self.assertContains(self.client.get(self.url), "You owe nobody anything")
        self.assertIsNone(mini(self.me))
        self.assertNotContains(self.client.get(reverse("dashboard")), "pyb-link")

    def test_login_and_post_only(self):
        self.assertEqual(self.client.get(reverse("pay_back_save")).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_only_mine_and_only_active(self):
        other = User.objects.create_user("other", password="pw-12345!")
        self.borrow("Stranger", 900, user=other)
        self.borrow("Aside", 800, is_active=False)
        self.borrow("Karim", 5000)
        self.shop("Bismillah", 700)
        self.assertEqual(sorted(r.name for r in owed(self.me)), ["Bismillah", "Karim"])
        page = self.client.get(self.url)
        self.assertContains(page, "৳5,700")
        self.assertNotContains(page, "Stranger")

    def test_saving_the_amount_shows_the_plan(self):
        c = self.borrow("Karim", 5000)
        page = self.save(monthly="2,000")
        self.assertEqual(D(UserProfile.objects.get(user=self.me).pay_back["monthly"]), 2000)
        self.assertEqual((page.context["plan"].n, page.context["typed"]), (3, "2000"))
        self.assertContains(page, f'{reverse("creditor_detail", args=[c.pk])}?record=REPAY&amp;amount=2000.00#record')
        over = self.client.get(reverse("dashboard"))
        self.assertContains(over, self.url)
        self.assertContains(over, "be clear in")

    def test_a_bad_amount_is_refused_and_keeps_the_old(self):
        self.borrow("Karim", 5000)
        self.save(monthly="2000")
        for bad in ("0", "-4", "abc", ""):
            self.assertContains(self.save(monthly=bad), "Enter an amount above zero.")
        self.assertEqual(self.client.get(self.url).context["monthly"], 2000)

    def test_trying_an_amount_keeps_nothing(self):
        self.borrow("Karim", 5000)
        self.save(monthly="1000")
        page = self.client.get(self.url + "?try=2500")
        self.assertEqual((page.context["amount"], page.context["plan"].n), (2500, 2))
        self.assertContains(page, "your plan is still ৳1,000 a month")
        self.assertEqual(self.client.get(self.url).context["monthly"], 1000)
        self.assertEqual(self.client.get(self.url + "?try=rubbish").context["amount"], 1000)

    def test_paid_this_month_counts(self):
        c = self.borrow("Karim", 5000)
        CT.objects.create(creditor=c, transaction_type=CT.REPAY, amount=D(1500), date=self.today)
        page = self.save(monthly="1500")
        self.assertContains(page, "Well done!")
        self.assertEqual(page.context["now"].pays, [])
        self.assertContains(self.client.get(reverse("dashboard")), "part is paid. Well done!")

    def test_order_and_shops_are_kept(self):
        self.borrow("Karim", 5000, due_date=self.today + timedelta(days=5))
        self.shop("Bismillah", 700)
        self.save(monthly="600")
        self.assertEqual(self.client.get(self.url).context["now"].pays[0].who.name, "Karim")
        self.assertEqual(self.save(order="small").context["now"].pays[0].who.name, "Bismillah")
        self.assertEqual(self.save(order="nonsense").context["order"], "small")
        page = self.save(shops="0")
        self.assertEqual([r.name for r in page.context["rows"]], ["Karim"])
        self.assertContains(page, "Count the shops too")
        self.assertEqual((page.context["monthly"], page.context["order"]), (600, "small"))      # the rest stays

    def test_only_shops_owed_and_left_out(self):
        self.shop("Bismillah", 700)
        self.assertContains(self.save(shops="0"), "Only what you left out")
        self.assertEqual(len(self.save(shops="1").context["rows"]), 1)

    def test_interest_installments_and_a_better_order(self):
        self.borrow("Free", 40000, due_date=self.today + timedelta(days=5))
        s = self.borrow("Samity", 50000, interest_type=InterestType.MONTHLY, interest_basis=InterestBasis.PERCENTAGE, interest_rate=D(2))
        InstallmentPlan.objects.create(user=self.me, creditor=self.borrow("Kisti", 6000), amount=D(500))
        rows = {r.name: r for r in owed(self.me)}
        self.assertEqual((rows["Samity"].rate, rows["Samity"].built, rows["Kisti"].agreed), (D("0.02"), s.accrued_interest, 500))
        page = self.save(monthly="10000")
        self.assertEqual(page.context["better"]["key"], "interest")
        self.assertContains(page, "less interest")
        self.assertContains(page, "takes interest")
        self.assertContains(page, "installments, ৳500 a month")

    def test_not_enough_for_the_interest(self):
        self.borrow("Samity", 100000, interest_type=InterestType.MONTHLY, interest_basis=InterestBasis.PERCENTAGE, interest_rate=D(2))
        page = self.save(monthly="1000")
        self.assertContains(page, "This isn't enough")
        least = page.context["least"]
        self.assertTrue(simulate(page.context["rows"], least, upto=60).clear)
        self.assertContains(self.client.get(reverse("dashboard")), "The interest grows faster than you pay")

    def test_someone_paid_after_the_day_they_expect(self):
        first = self.today.replace(day=1)
        soon = (first + timedelta(days=32)).replace(day=1)
        self.borrow("Big", 90000, due_date=soon)
        self.borrow("Late", 1000, due_date=self.today - timedelta(days=3))
        page = self.save(monthly="10000")
        self.assertEqual([x["o"].name for x in page.context["line"] if x["after"]], ["Big"])
        self.assertEqual([x["o"].name for x in page.context["line"] if x["late"]], ["Late"])

    def test_in_bangla(self):
        self.borrow("Karim", 5000)
        self.save(monthly="2000")
        self.client.cookies["django_language"] = "bn"
        self.assertContains(self.client.get(self.url), "কবে ঋণমুক্ত হবেন?")
