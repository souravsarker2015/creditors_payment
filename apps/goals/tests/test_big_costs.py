"""The big costs of the year (goals/big_costs.py): how much a month is enough, the jar, and paying one."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.expense.models import Expense, ExpenseCategory, RecurringExpense
from apps.goals import big_costs as bc
from apps.goals.models import BigCost, GoalEntry, SavingsGoal
from apps.goals.services import add_months, saved_amount

TODAY = date(2027, 1, 1)


class PlanTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("big", password="x")

    def cost(self, name, amount, day, every="year"):
        return BigCost.objects.create(user=self.user, name=name, amount=amount, date=day, every=every)

    def holds(self, p):
        """Put aside as it says, the jar is never empty when something has to be paid."""
        for m in p.months:
            self.assertGreaterEqual(m.after, 0, m)

    def test_one_far_away(self):
        self.cost("School", 12000, date(2027, 12, 5))
        p = bc.plan(self.user, TODAY)
        self.assertEqual((p.a_month, p.left, p.total), (1000, 1000, 12000))
        self.assertEqual([m.put for m in p.months], [1000] * 12)
        self.holds(p)

    def test_one_close_by_asks_for_more_first(self):
        self.cost("Eid", 30000, date(2027, 3, 11), "moon")
        self.cost("Insurance", 9000, date(2027, 12, 1))
        p = bc.plan(self.user, TODAY)
        self.assertEqual((p.a_month, p.until.name, p.later), (10000, "Eid", 1000))
        self.assertEqual([m.put for m in p.months], [10000] * 3 + [1000] * 9)
        self.assertEqual((p.months[2].after, p.months[11].after), (0, 0))
        self.holds(p)

    def test_it_goes_down_again_after_each_big_one(self):
        for n, name, amount in ((0, "Fees", 18000), (2, "Eid", 25000), (7, "Insurance", 12500), (10, "Trip", 30000)):
            self.cost(name, amount, add_months(TODAY, n) + timedelta(days=27), "")
        p = bc.plan(self.user, TODAY)
        self.assertEqual([m.put for m in p.months], [18000] + [12500] * 2 + [5350] * 8 + [0])
        self.holds(p)

    def test_what_is_put_this_month_is_taken_off(self):
        self.cost("Eid", 30000, date(2027, 3, 11), "")
        jar = SavingsGoal.objects.create(user=self.user, name="Jar", target_amount=1, is_jar=True)
        jar.entries.create(kind=GoalEntry.DEPOSIT, amount=6000, date=date(2026, 12, 5))
        jar.entries.create(kind=GoalEntry.DEPOSIT, amount=3000, date=TODAY)
        p = bc.plan(self.user, TODAY)
        self.assertEqual((p.saved, p.put, p.a_month, p.left), (9000, 3000, 8000, 5000))
        self.assertEqual((p.rows[0].covered, p.rows[0].left), (9000, 21000))
        self.holds(p)

    def test_it_is_always_enough_and_no_more_than_needed(self):
        import random

        rnd = random.Random(7)
        for _round in range(60):
            BigCost.objects.all().delete()
            for n in range(rnd.randint(1, 6)):
                self.cost(f"C{n}", rnd.randint(1, 80) * 500, TODAY + timedelta(days=rnd.randint(0, 360)), rnd.choice(["", "half", "year", "moon"]))
            p = bc.plan(self.user, TODAY)
            self.holds(p)
            self.assertLessEqual(p.later, p.a_month)
            balance, short = D(0), False
            for m in p.months:                                     # a round step less a month, and it wouldn't be
                balance += max(p.a_month - bc.ROUND, 0) - m.cost
                short = short or balance < 0
            self.assertTrue(short)

    def test_the_days(self):
        half = self.cost("Fees", 100, date(2027, 1, 31), "half")
        self.assertEqual(bc.after(half, half.date), date(2027, 7, 31))
        self.assertEqual((bc.eid("fitr", TODAY), bc.eid("adha", TODAY), bc.eid("fitr", date(2027, 3, 12)).year), (date(2027, 3, 11), date(2027, 5, 18), 2028))
        self.assertEqual((bc.usual_day((12, 1), TODAY), bc.usual_day((1, 1), date(2027, 2, 1))), (date(2027, 12, 1), date(2028, 1, 1)))

    def test_a_yearly_repeating_expense_counts_too(self):
        RecurringExpense.objects.create(user=self.user, amount=6000, frequency="YEARLY", start_date=date(2026, 6, 1), next_run_date=date(2027, 6, 1), note="Car paper")
        RecurringExpense.objects.create(user=self.user, amount=100, frequency="MONTHLY", start_date=TODAY, next_run_date=TODAY)
        p = bc.plan(self.user, TODAY)
        self.assertEqual([(r.name, r.amount, r.cost) for r in p.rows], [("Car paper", 6000, None)])
        self.assertEqual(p.a_month, 1000)
        self.assertEqual(bc.items(self.user, TODAY, date(2027, 12, 1)), [])           # its own line is there by itself


class PageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("big", password="x")
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def cost(self, name="Eid", amount=9000, days=20, every="year"):
        return BigCost.objects.create(user=self.user, name=name, amount=amount, date=self.today + timedelta(days=days), every=every)

    def test_the_pages(self):
        r = self.client.get(reverse("big_costs"))
        self.assertContains(r, "Which big costs come every year?")
        for n in range(len(bc.IDEAS)):
            self.assertEqual(self.client.get(reverse("big_cost_create") + f"?idea={n}").status_code, 200)
        self.client.post(reverse("big_cost_create"), {"name": "School", "amount": "12000", "date": self.today + timedelta(days=40), "every": "year"})
        c = BigCost.objects.get()
        self.assertEqual((c.user, c.is_active), (self.user, True))
        self.assertContains(self.client.get(reverse("big_costs")), "School")
        self.assertEqual(self.client.get(reverse("big_cost_edit", args=[c.pk])).status_code, 200)
        r = self.client.post(reverse("big_cost_create"), {"name": "Old", "amount": "1", "date": self.today - timedelta(days=1), "every": ""})
        self.assertIn("date", r.context["form"].errors)

    def test_into_the_jar(self):
        self.cost()
        self.client.post(reverse("big_cost_put"), {"amount": "2500"})
        jar = SavingsGoal.objects.get()
        self.assertEqual((jar.is_jar, saved_amount(jar), jar.target_amount), (True, 2500, 9000))
        self.client.post(reverse("big_cost_put"), {"amount": "500"})
        self.assertEqual((SavingsGoal.objects.count(), saved_amount(jar)), (1, 3000))
        self.client.post(reverse("big_cost_put"), {"amount": "-5"})
        self.assertEqual(saved_amount(jar), 3000)

    def test_paying_one(self):
        cat = ExpenseCategory.objects.create(user=self.user, name="Festival")
        c = self.cost()
        BigCost.objects.filter(pk=c.pk).update(category=cat)
        self.client.post(reverse("big_cost_put"), {"amount": "5000"})
        r = self.client.post(reverse("big_cost_paid", args=[c.pk]), {f"p{c.pk}-amount": "9500", f"p{c.pk}-date": self.today, f"p{c.pk}-out": "on", f"p{c.pk}-same": "on"})
        self.assertRedirects(r, reverse("big_costs"))
        e, due = Expense.objects.get(), c.date
        self.assertEqual((e.amount, e.category, e.note), (9500, cat, "Eid"))
        c.refresh_from_db()
        self.assertEqual((c.date, c.amount, c.is_active), (add_months(due, 12), 9500, True))
        self.assertEqual(saved_amount(SavingsGoal.objects.get()), 0)
        self.assertEqual((c.paid.get().due, c.paid.get().expense), (due, e))

    def test_a_wrong_amount_stays_open(self):
        c = self.cost()
        r = self.client.post(reverse("big_cost_paid", args=[c.pk]), {f"p{c.pk}-amount": "", f"p{c.pk}-date": self.today})
        self.assertEqual((r.status_code, r.context["open"]), (200, c.pk))
        self.assertFalse(Expense.objects.exists())

    def test_skipping_and_the_one_time(self):
        c = self.cost(every="")
        self.client.post(reverse("big_cost_paid", args=[c.pk]), {"skip": "1"})
        c.refresh_from_db()
        self.assertEqual((c.is_active, c.paid.get().amount), (False, None))
        self.assertFalse(Expense.objects.exists())
        self.assertContains(self.client.get(reverse("big_costs")), "Paid and over")
        self.assertEqual(self.client.post(reverse("big_cost_paid", args=[c.pk]), {"skip": "1"}).status_code, 404)

    def test_the_bell(self):
        c = self.cost(days=10)
        s = ServerSettings.load()
        found = bc.bell(self.user, self.today, s)
        self.assertEqual([(f[2], f[3], f[5]) for f in found], [("Eid in 10 days: ৳9,000", "Nothing is put aside for it yet.", f"big:{c.pk}:{c.date}:soon")])
        self.client.post(reverse("big_cost_put"), {"amount": "9000"})
        self.assertEqual(bc.bell(self.user, self.today, s)[0][3], "All of it is in your jar.")
        self.assertIn("did you pay it", bc.bell(self.user, c.date + timedelta(days=2), s)[0][2])
        s.big_cost_days = 5
        self.assertEqual(bc.bell(self.user, self.today, s), [])
        s.big_cost_days = 0
        self.assertEqual(bc.bell(self.user, c.date, s), [])

    def test_deleted_and_back(self):
        from apps.trash.models import DeletedItem

        c = self.cost()
        self.client.post(reverse("big_cost_delete", args=[c.pk]))
        self.assertFalse(BigCost.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertTrue(BigCost.objects.filter(pk=c.pk).exists())

    def test_it_is_in_the_other_pages(self):
        self.cost(days=3)
        self.assertContains(self.client.get(reverse("upcoming")), "Big cost")
        self.assertContains(self.client.get(reverse("week")), "I paid it")
        self.assertContains(self.client.get(reverse("no_income")), "Big cost")
        r = self.client.get(reverse("home"))
        self.assertEqual([a["name"] for a in r.context["attention"]], ["Eid"])

    def test_only_yours(self):
        c = BigCost.objects.create(user=User.objects.create_user("else"), name="X", amount=1, date=self.today)
        self.assertEqual(self.client.get(reverse("big_cost_edit", args=[c.pk])).status_code, 404)
        for name in ("big_cost_paid", "big_cost_delete"):
            self.assertEqual(self.client.post(reverse(name, args=[c.pk]), {"skip": 1}).status_code, 404)
