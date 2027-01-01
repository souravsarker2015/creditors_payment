import random
from datetime import date
from decimal import Decimal
from itertools import combinations

from django.contrib.auth.models import User
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from apps.core.models import MessageText
from apps.creditors.models import Creditor
from apps.debtors.models import Debtor, Transaction, Trip, TripBill, TripRecord
from apps.debtors.trips import board, even_parts, settle
from apps.expense.models import Expense
from apps.trash.models import DeletedItem
from apps.wallets.models import Wallet
from apps.wallets.services import balances

D = Decimal


class SumsTests(TestCase):
    def test_even_parts_always_add_up(self):
        self.assertEqual(even_parts(D(1000), [1, 1, 1]), [D(334), D(333), D(333)])
        self.assertEqual(even_parts(D(1000), [1, 1, 1], first=2), [D(333), D(333), D(334)])
        self.assertEqual(even_parts(D("100.01"), [1, 1]), [D("50.01"), D("50.00")])
        self.assertEqual(even_parts(D(900), [1, 2]), [D(300), D(600)])
        rnd = random.Random(4)
        for _n in range(300):
            heads = [rnd.randint(1, 5) for _ in range(rnd.randint(1, 9))]
            amount = D(rnd.randint(1, 999999)) / (1 if rnd.random() < 0.5 else 100)
            parts = even_parts(amount, heads, rnd.randrange(len(heads)))
            self.assertEqual(sum(parts), amount)
            self.assertTrue(all(p >= 0 for p in parts))

    @staticmethod
    def _fewest(values):
        """The long way: people minus the most groups that come to nothing."""
        def most(left):
            if not left:
                return 0
            first, rest = left[0], left[1:]
            best = -99
            for n in range(len(rest) + 1):
                for pick in combinations(range(len(rest)), n):
                    if first + sum(rest[i] for i in pick) == 0:
                        best = max(best, 1 + most([v for i, v in enumerate(rest) if i not in pick]))
            return best
        values = [v for v in values if v]
        return len(values) - most(values)

    def test_the_fewest_payments_and_everyone_even(self):
        rnd = random.Random(7)
        for _n in range(150):
            nets = [rnd.randint(-6, 6) for _ in range(rnd.randint(2, 7))]
            nets[-1] -= sum(nets)
            pays = settle({i: D(v) for i, v in enumerate(nets)})
            self.assertEqual(len(pays), self._fewest(nets), nets)
            left = list(nets)
            for a, b, amount in pays:
                self.assertGreater(amount, 0)
                left[a] += amount
                left[b] -= amount
            self.assertEqual(set(left), {0})

    def test_the_greedy_way_would_need_more(self):
        """3 and 3 against 2+2+2, 5 against 5…: the biggest to the biggest isn't always the fewest."""
        self.assertEqual(len(settle({0: D(4), 1: D(3), 2: D(5), 3: D(-6), 4: D(-6)})), 4)
        self.assertEqual(len(settle({0: D(6), 1: D(4), 2: D(4), 3: D(-7), 4: D(-7)})), 4)
        self.assertEqual(len(settle({0: D(7), 1: D(5), 2: D(-4), 3: D(-3), 4: D(-3), 5: D(-2)})), 4)

    def test_a_crowd_is_settled_too(self):
        nets = {i: D(i + 1) for i in range(20)}
        nets[20] = -sum(nets.values())
        self.assertEqual(len(settle(nets)), 20)
        self.assertEqual(settle({}), [])
        self.assertEqual(settle({1: D(0)}), [])


class TripTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", password="p")
        self.client.force_login(self.user)
        self.cash = Wallet.objects.create(user=self.user, name="Cash", opening_balance=20000, opening_date=date(2026, 1, 1), is_default=True)
        Debtor.objects.create(user=self.user, name="Rahim", phone="01711000000")
        r = self.client.post(reverse("trip_new"), {"title": "Sajek", "date": "2026-08-01", "id": ["", ""], "name": ["Rahim", "Karim"], "phone": ["", "01811000000"], "unit": ["1", "1"], "my_heads": "1"})
        self.trip = Trip.objects.get()
        self.assertRedirects(r, reverse("trip_detail", args=[self.trip.pk]))
        self.me, self.rahim, self.karim = self.trip.people.all()

    def bill(self, title, amount, payer, who=None, **more):
        data = {"title": title, "amount": amount, "payer": payer.pk, "date": "2026-08-02", "how": "even", "in": [p.pk for p in who or (self.me, self.rahim, self.karim)], **more}
        return self.client.post(reverse("trip_bill_new", args=[self.trip.pk]), data)

    def spent(self):
        return Expense.objects.filter(user=self.user).aggregate(t=Sum("amount"))["t"] or 0

    def test_the_people(self):
        self.assertTrue(self.me.me)
        self.assertEqual(self.rahim.phone, "01711000000")                    # from the debtor of that name
        r = self.client.get(reverse("trip_detail", args=[self.trip.pk]))
        self.assertContains(r, "No bills yet")

    def test_several_pay_and_two_payments_settle_it(self):
        self.bill("Hotel", 6000, self.me)
        self.bill("Bus", 1500, self.rahim)
        r = self.bill("Lunch", 900, self.karim, who=(self.rahim, self.karim))
        self.assertRedirects(r, reverse("trip_detail", args=[self.trip.pk]))
        b = board(self.trip)
        self.assertEqual([(x.p.name, x.paid, x.part, x.net) for x in b.rows],
                         [("u", D(6000), D(2500), D(3500)), ("Rahim", D(1500), D(2950), D(-1450)), ("Karim", D(900), D(2950), D(-2050))])
        r = self.client.get(reverse("trip_detail", args=[self.trip.pk]))
        self.assertContains(r, "2 payments settle it all")
        texts = [x.message.text for x in r.context["b"].pays]
        self.assertIn("Hello Karim, the sums of “Sajek” are done (৳8,400 in all). You have ৳2,050 left to give me. Please send it when you can. Thank you!", texts)
        self.assertEqual(self.spent(), 0)                                    # nothing in the books yet
        self.assertEqual(Transaction.objects.count(), 0)

    def test_finishing_writes_your_side_to_the_taka(self):
        self.bill("Hotel", 6000, self.me)
        self.bill("Bus", 1500, self.rahim)
        r = self.client.get(reverse("trip_finish", args=[self.trip.pk]))
        self.assertEqual(r.context["form"]["wallet"].value(), self.cash.pk)
        for _twice in range(2):
            self.client.post(reverse("trip_finish", args=[self.trip.pk]), {"date": "2026-08-03", "wallet": self.cash.pk})
        self.assertEqual(self.spent(), 2500)                                 # exactly your part…
        self.assertEqual(balances(self.user)[self.cash.pk], 14000)           # …and the wallet by exactly what you paid
        self.assertEqual(Debtor.objects.get(name="Rahim").remaining, 1000)
        self.assertEqual(Debtor.objects.get(name="Karim").remaining, 2500)
        self.assertEqual(Debtor.objects.get(name="Karim").phone, "01811000000")
        r = self.client.get(reverse("trip_detail", args=[self.trip.pk]))
        self.assertContains(r, "still gives you ৳2,500")
        self.assertEqual(self.bill("Late", 10, self.me).status_code, 302)
        self.assertEqual(self.trip.bills.count(), 2)                         # finished: the bills stand

    def test_when_you_owe(self):
        self.bill("Hotel", 6000, self.rahim)
        self.bill("Tea", 300, self.me)
        self.client.post(reverse("trip_finish", args=[self.trip.pk]), {"date": "2026-08-03", "wallet": self.cash.pk})
        self.assertEqual(self.spent(), 2100)
        self.assertEqual(balances(self.user)[self.cash.pk], 19700)
        self.assertEqual(Creditor.objects.get(name="Rahim").remaining, 1800)
        self.assertEqual(Transaction.objects.count(), 0)

    def test_open_again_takes_the_records_back_but_not_what_was_paid(self):
        self.bill("Hotel", 6000, self.me)
        self.client.post(reverse("trip_finish", args=[self.trip.pk]), {"date": "2026-08-03", "wallet": self.cash.pk})
        karim = Debtor.objects.get(name="Karim")
        Transaction.objects.create(debtor=karim, transaction_type="RECEIVE", amount=500, date=date(2026, 8, 4))
        self.client.post(reverse("trip_reopen", args=[self.trip.pk]))
        self.assertEqual((self.spent(), Transaction.objects.count(), TripRecord.objects.count()), (0, 1, 0))
        b = TripBill.objects.get()
        self.client.post(reverse("trip_bill_edit", args=[b.pk]), {"title": "Hotel", "amount": 9000, "payer": self.me.pk, "date": "2026-08-02", "how": "even", "in": [self.me.pk, self.rahim.pk, self.karim.pk]})
        self.client.post(reverse("trip_finish", args=[self.trip.pk]), {"date": "2026-08-03", "wallet": self.cash.pk})
        self.assertEqual(Debtor.objects.get(name="Karim").remaining, 2500)   # 3,000 less the 500

    def test_each_their_own(self):
        own = {f"part-{self.me.pk}": "100", f"part-{self.rahim.pk}": "250"}
        self.assertContains(self.bill("Food", 400, self.me, who=(self.me, self.rahim), **{**own, "how": "own"}), "৳50 of the bill isn")
        self.assertContains(self.bill("Food", 300, self.me, who=(self.me, self.rahim), **{**own, "how": "own"}), "৳50 more than the bill")
        self.assertEqual(self.bill("Food", 350, self.me, who=(self.me, self.rahim), **{**own, "how": "own"}).status_code, 302)
        self.assertEqual([s.amount for s in TripBill.objects.get().shares.all()], [D(100), D(250)])
        self.assertContains(self.client.post(reverse("trip_bill_new", args=[self.trip.pk]), {"title": "X", "amount": 5, "payer": self.me.pk, "date": "2026-08-02"}), "at least one who shares it")

    def test_a_family_counts_for_more(self):
        self.bill("Hotel", 4000, self.me)
        url = reverse("trip_edit", args=[self.trip.pk])
        data = {"title": "Sajek", "date": "2026-08-01", "id": [self.rahim.pk, self.karim.pk], "name": ["Rahim", "Karim"], "phone": ["", ""], "unit": ["2", "1"], "my_heads": "1"}
        self.client.post(url, data)
        self.assertEqual([s.amount for s in TripBill.objects.get().shares.all()], [D(1000), D(2000), D(1000)])      # split again
        r = self.client.post(url, {**data, "id": [self.rahim.pk], "name": ["Rahim"], "phone": [""], "unit": ["1"]})
        self.assertContains(r, "Karim is on a bill of this trip")
        self.assertEqual(self.trip.people.count(), 3)

    def test_the_group_text_and_your_own_words(self):
        self.bill("Hotel", 3000, self.me)
        r = self.client.get(reverse("trip_detail", args=[self.trip.pk]) + "?say=en")
        self.assertIn("Karim%20gives%20u%20%E0%A7%B31%2C000", r.context["group"])
        MessageText.objects.create(user=self.user, key="trip", lang="en", text="{name} > {to}: {amount} ({title}, {total})")
        r = self.client.get(reverse("trip_detail", args=[self.trip.pk]))
        self.assertIn("Karim > me: ৳1,000 (Sajek, ৳3,000)", [x.message.text for x in r.context["b"].pays])

    def test_delete_and_bring_back_with_its_records(self):
        self.bill("Hotel", 3000, self.me)
        self.client.post(reverse("trip_finish", args=[self.trip.pk]), {"date": "2026-08-03", "wallet": self.cash.pk})
        self.client.post(reverse("trip_delete", args=[self.trip.pk]))
        self.assertEqual((Trip.objects.count(), self.spent(), Transaction.objects.count()), (0, 0, 0))
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual((self.spent(), Transaction.objects.count(), board(Trip.objects.get()).total), (1000, 2, 3000))
        self.assertEqual(TripRecord.objects.exclude(expense=None).count() + TripRecord.objects.exclude(lent=None).count(), 3)

    def test_nobody_elses(self):
        self.bill("Hotel", 3000, self.me)
        b = TripBill.objects.get()
        stranger = User.objects.create_user("x", password="p")
        other = Trip.objects.create(user=stranger, title="T", date=date(2026, 8, 1))
        outside = other.people.create(name="Z")
        self.assertEqual(self.bill("X", 10, outside).status_code, 200)       # a payer from another trip isn't a choice
        self.client.force_login(stranger)
        for name, pk in (("trip_detail", self.trip.pk), ("trip_edit", self.trip.pk), ("trip_bill_new", self.trip.pk), ("trip_finish", self.trip.pk), ("trip_bill_edit", b.pk)):
            self.assertEqual(self.client.get(reverse(name, args=[pk])).status_code, 404, name)
        for name, pk in (("trip_delete", self.trip.pk), ("trip_reopen", self.trip.pk), ("trip_bill_delete", b.pk)):
            self.assertEqual(self.client.post(reverse(name, args=[pk])).status_code, 404, name)

    def test_the_list_and_the_same_people_again(self):
        self.bill("Hotel", 3000, self.me)
        self.assertContains(self.client.get(reverse("trip_list")), "You get back")
        r = self.client.get(reverse("trip_new") + f"?like={self.trip.pk}")
        self.assertEqual([p["name"] for p in r.context["state"]["people"]], ["Rahim", "Karim"])
