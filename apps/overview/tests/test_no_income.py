"""A month without income (overview/no_income.py): how long it lasts, what can't wait, whom to ask."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.debtors.models import Debtor, Transaction as DT
from apps.expense.models import Expense, RecurringExpense
from apps.household.models import Purchase
from apps.income.models import IncomeSource, RecurringIncome
from apps.wallets.models import Wallet

from ..no_income import Bill, _minimums, ask_first, lasts, usual_living
from .test_pay_back_more import TODAY, Base


class CountingTests(Base):
    def test_how_long_it_lasts(self):
        rent = Bill("bill:1", "Rent", "bill", "", [(TODAY + timedelta(days=5), D(500)), (TODAY + timedelta(days=35), D(500))])
        x = lasts(D(800), TODAY, TODAY + timedelta(days=30), D(0), [rent], [])
        self.assertEqual((x.until, x.days, x.need, x.left), (TODAY + timedelta(days=35), 35, 500, 300))
        x = lasts(D(800), TODAY, TODAY + timedelta(days=30), D(0), [rent], [(TODAY + timedelta(days=35), D(200))])      # in before out
        self.assertIsNone(x.until)
        x = lasts(D("304.40"), TODAY, TODAY + timedelta(days=5), D("3044"), [], [])                                     # 100 a day
        self.assertEqual(x.days, 4)

    def test_living_is_what_is_not_regular(self):
        self.assertEqual(usual_living(self.me, TODAY), (0, 0))
        r = RecurringExpense.objects.create(user=self.me, amount=D(9000), frequency="MONTHLY", next_run_date=date(2026, 12, 1))
        for day, amount, rule in ((date(2026, 9, 5), 3000, None), (date(2026, 10, 5), 5000, None), (date(2026, 10, 6), 9000, r), (date(2026, 11, 2), 700, None)):
            Expense.objects.create(user=self.me, amount=D(amount), date=day, recurring_source=rule)
        Purchase.objects.create(user=self.me, amount=D(1000), date=date(2026, 10, 9))
        self.assertEqual(usual_living(self.me, TODAY), (4500, 2))                 # September and October: this month isn't whole

    def test_the_biggest_is_asked_first(self):
        a, b, c = (Bill(n, n, "creditor", "", [(TODAY, D(1))], by=D(x)) for n, x in (("a", 100), ("b", 900), ("c", 300)))
        self.assertEqual(ask_first([a, b, c], D(1000)), ([b, c], [a]))
        self.assertEqual(ask_first([a, b, c], D(0)), ([], [b, c, a]))

    def test_a_cards_minimum_goes_on(self):
        c = self.card(interest_rate=D(24), min_due_rate=D(10), min_due_floor=D(500))
        out = _minimums(c, [(TODAY, D(10000))], TODAY + timedelta(days=70))
        self.assertEqual(out[0], (TODAY, 1000))
        self.assertEqual(out[1], (date(2026, 12, 10), 918))                       # 9000 and 2% of it
        self.assertEqual(len(out), 3)
        whole = _minimums(c, [(TODAY, D(400))], TODAY + timedelta(days=70))
        self.assertEqual(whole, [(TODAY, 400)])


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.page = reverse("no_income")

    def get(self, **q):
        return self.client.get(self.page, q)

    def fill(self):
        Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(10000))
        s = IncomeSource.objects.create(user=self.me, name="Office")
        RecurringIncome.objects.create(source=s, amount=D(50000), frequency="MONTHLY", next_run_date=TODAY + timedelta(days=3))
        self.rent = RecurringExpense.objects.create(user=self.me, amount=D(6000), frequency="MONTHLY", next_run_date=TODAY + timedelta(days=10), note="Rent")
        self.karim = self.borrow("Karim", 7000, TODAY + timedelta(days=5), phone="01710000000")
        self.small = self.borrow("Small", 500, TODAY + timedelta(days=6))
        self.far = self.borrow("Far", 9000, TODAY + timedelta(days=100))

    def test_nothing_written_yet(self):
        self.assertContains(self.get(), "Nothing to pay is known")

    def test_the_salary_is_not_counted(self):
        self.fill()
        c = self.get().context
        self.assertEqual([b.name for b in c["must"]], ["Regular spending (Rent)"])
        self.assertEqual([b.name for b in c["wait"]], ["Karim", "Small"])
        self.assertEqual((c["slow"].until, c["slow"].left), (date(2026, 12, 20), 4000))
        self.assertEqual(c["full"].until, date(2026, 11, 20))
        self.assertEqual((c["short"], c["still"]), (3500, 0))
        self.assertEqual([t.who.name for t in c["first"]], ["Karim"])             # the smallest number of people
        self.assertEqual([t.who.name for t in c["others"]], ["Small"])
        self.assertEqual(c["first"][0].day, date(2027, 1, 31))
        self.assertContains(self.get(), "wa.me")

    def test_asked_for_more_time(self):
        self.fill()
        t = self.get().context["first"][0]
        self.assertEqual(self.client.post(t.url).status_code, 204)
        c = self.get().context
        self.assertEqual([b.name for b in c["wait"]], ["Small"])
        self.assertEqual((c["short"], c["first"]), (0, []))

    def test_debtors_only_when_you_say_so(self):
        self.fill()
        d = Debtor.objects.create(user=self.me, name="Rahim", due_date=TODAY + timedelta(days=2))
        DT.objects.create(debtor=d, transaction_type=DT.LEND, amount=D(4000), date=TODAY)
        c = self.get().context
        self.assertEqual((c["back"], c["short"]), (4000, 3500))
        self.assertEqual(self.get(back="1").context["short"], 0)

    def test_moved_to_the_other_side(self):
        self.fill()
        save = reverse("no_income_save")
        r = self.client.post(save, {"key": f"bill:{self.rent.pk}", "side": "wait", "months": "2"})
        self.assertRedirects(r, self.page + "?months=2#list", fetch_redirect_response=False)
        self.client.post(save, {"key": f"creditor:{self.karim.pk}", "side": "must"})
        c = self.get().context
        self.assertEqual([b.name for b in c["must"]], ["Karim"])
        self.assertIn("Regular spending (Rent)", [b.name for b in c["wait"]])
        for bad in ({"key": "card:1", "side": "must"}, {"key": "bill:1", "side": "x"}, {"key": "bill:" + "9" * 50, "side": "must"}):
            self.client.post(save, bad)
        self.assertEqual(len(UserProfile.objects.get(user=self.me).pay_back["no_income"]["pick"]), 2)

    def test_your_own_figure_for_living(self):
        self.fill()
        save = reverse("no_income_save")
        self.client.post(save, {"living": "3044", "back": "1"})
        c = self.get().context
        self.assertEqual((c["living"], c["living_sum"]), (3044, 3000))            # 30 days until 10 December
        self.assertEqual(c["slow"].need, 9000)
        self.client.post(save, {"living": "abc"})
        self.assertEqual(self.get().context["living"], 3044)
        self.client.post(save, {"living": ""})
        self.assertEqual(self.get().context["living"], 0)

    def test_a_card_can_be_paid_its_minimum(self):
        self.fill()
        self.card(spent=30000, min_due_rate=D(5), min_due_floor=D(500))
        c = self.get(months="2").context
        notes = {b.note: b.by for b in c["must"] + c["wait"] if b.kind == "card"}
        self.assertEqual(notes["least"] + notes["rest"], 30000)
        self.assertLess(notes["least"], 5000)
        self.assertTrue(all(b.fixed for b in c["must"] + c["wait"] if b.kind == "card"))

    def test_without_wallets(self):
        self.borrow("Karim", 7000, TODAY)
        page = self.get(months="3")
        self.assertContains(page, "Add your wallets")
        self.assertEqual(page.context["short"], 0)

    def test_odd_addresses(self):
        for q in ({"months": "x"}, {"months": "99"}, {"back": "x"}, {"say": "zz"}):
            self.assertEqual(self.get(**q).status_code, 200)
        self.keep(no_income="odd")
        self.assertEqual(self.get().status_code, 200)
        self.keep(no_income={"pick": 3, "living": []})
        self.assertEqual(self.get().status_code, 200)

    def test_it_is_yours(self):
        self.fill()
        self.client.force_login(User.objects.create_user("other", password="pw-12345!"))
        self.assertNotContains(self.get(), "Karim")
