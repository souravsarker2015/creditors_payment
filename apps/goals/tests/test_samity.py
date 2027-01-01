"""Samity (goals/samity.py): what stands between you and it, each kind, and where else it's counted."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.goals import samity as sm
from apps.goals.models import Samity, SamityEntry
from apps.trash.models import DeletedItem
from apps.wallets.models import Wallet
from apps.wallets.services import balances as wallet_balances, movements

TODAY = date(2027, 5, 10)


class SamityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("sam", password="x")
        self.client.force_login(self.user)
        self.wallet = Wallet.objects.create(user=self.user, name="Cash", opening_balance=100000, opening_date=date(2026, 1, 1))

    def make(self, **kw):
        return Samity.objects.create(user=self.user, **{"name": "Office", "kind": "turns", "amount": D(5000), "members": 12, "start_date": date(2027, 1, 5), **kw})

    def pay(self, s, n=1, **kw):
        for _ in range(n):
            s.entries.create(transaction_type="PAY", amount=s.amount * s.shares, date=TODAY, **kw)

    def get(self, s, amount, turn=None, **kw):
        return s.entries.create(transaction_type="GET", amount=amount, turn=turn, date=TODAY, **kw)

    def st(self, s, today=TODAY):
        return sm.state(s, today)

    def test_before_the_turn_the_money_is_yours(self):
        s = self.make()
        s.turns.create(number=8, mine=True)
        self.pay(s, 5)
        st = self.st(s)
        self.assertEqual((st.each, st.pot, st.total, st.paid_n, st.due_n, st.behind), (5000, 60000, 60000, 5, 5, 0))
        self.assertEqual((st.next_day, st.next_amount, st.late), (date(2027, 6, 5), 5000, False))
        self.assertEqual((st.held, st.owe, st.my_turn.day, st.unknown), (25000, 0, date(2027, 8, 5), 0))

    def test_after_the_turn_the_rest_is_owed_whatever_the_organiser_kept(self):
        s = self.make()
        self.pay(s, 5)
        self.get(s, D(59500), 3)
        st = self.st(s)
        self.assertEqual((st.held, st.owe), (-35000, 35000))       # 7 payments left
        self.pay(s, 7)
        st = self.st(s)
        self.assertTrue(st.over)
        self.assertEqual((st.held, st.owe, st.result, st.next_day), (0, 0, -500, None))

    def test_a_part_of_the_turns_money(self):
        s = self.make()
        self.pay(s, 5)
        self.get(s, D(40000), 5, more=True)
        st = self.st(s)
        self.assertEqual((st.held, st.my_turn.number, st.my_turn.got), (-15000, 5, 40000))
        turn = [i for i in sm.items(self.user, TODAY, TODAY + timedelta(days=30)) if i.amount > 0]
        self.assertEqual([(i.amount, i.date) for i in turn], [(20000, date(2027, 5, 5))])

    def test_two_shares_get_two_turns(self):
        s = self.make(shares=2)
        self.pay(s, 5)
        self.get(s, D(60000), 2)
        st = self.st(s)
        self.assertEqual((st.each, st.total, st.held, st.unknown, st.over), (10000, 120000, -10000, 1, False))

    def test_late_payments_are_one_line(self):
        s = self.make()
        self.pay(s, 2)
        st = self.st(s)
        self.assertEqual((st.missed, st.behind, st.next_day, st.late), (3, 15000, date(2027, 3, 5), True))
        found = [(i.date, i.amount) for i in sm.items(self.user, TODAY, date(2027, 7, 10))]
        self.assertEqual(found, [(date(2027, 3, 5), -15000), (date(2027, 6, 5), -5000), (date(2027, 7, 5), -5000)])

    def test_paid_a_part_of_one(self):
        s = self.make()
        self.pay(s, 5)
        s.entries.create(transaction_type="PAY", amount=2000, date=TODAY)
        st = self.st(s)
        self.assertEqual((st.next_day, st.next_amount, st.paid_n), (date(2027, 6, 5), 3000, 5))
        self.assertEqual([i.amount for i in sm.items(self.user, TODAY, date(2027, 7, 10))], [-3000, -5000])

    def test_back_at_the_end(self):
        s = self.make(kind="end", members=None, frequency="WEEKLY", amount=D(500), start_date=date(2027, 5, 1))
        self.pay(s, 2)
        st = self.st(s)
        self.assertEqual((st.due_n, st.behind, st.next_day, st.total, st.held, st.turns), (2, 0, date(2027, 5, 15), None, 1000, []))
        self.get(s, D(1100))
        st = self.st(s)
        self.assertEqual((st.over, st.held, st.result), (True, 0, 100))

    def test_the_last_day_of_a_month(self):
        s = self.make(start_date=date(2027, 1, 31))
        self.assertEqual([sm.nth(s, k) for k in range(3)], [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)])
        self.assertEqual([sm.times_by(s, d) for d in (date(2027, 1, 30), date(2027, 2, 27), date(2027, 2, 28), date(2027, 3, 30))], [0, 1, 2, 2])

    def test_it_moves_the_wallet_and_counts_in_the_balances(self):
        s = self.make()
        self.pay(s, 2, wallet=self.wallet)
        self.get(s, D(60000), 1, wallet=self.wallet)
        self.assertEqual(wallet_balances(self.user)[self.wallet.pk], 150000)
        self.assertEqual(sum(m.amount for m in movements(self.user, self.wallet)), 50000)
        self.assertEqual(sm.balances(self.user, TODAY), (0, 50000))
        self.assertEqual(sm.moved(self.user, TODAY, TODAY), (10000, 60000))

    def test_making_one_that_runs_already(self):
        start = timezone.localdate() - timedelta(days=70)
        r = self.client.post(reverse("samity_create"), {"name": "Bazar", "kind": "turns", "amount": "1000", "frequency": "WEEKLY", "start_date": start, "members": "20", "shares": "",
                                                        "my_turn": "4", "had": "on", "before": "10000"})
        s = Samity.objects.get()
        self.assertRedirects(r, reverse("samity_detail", args=[s.pk]))
        st = sm.state(s)
        self.assertEqual((s.shares, st.paid, st.got, st.owe, st.turns[3].mine, st.turns[3].done), (1, 10000, 20000, 10000, True, True))
        self.assertIsNone(s.entries.first().wallet)

    def test_what_the_form_refuses(self):
        base = {"name": "B", "kind": "turns", "amount": "1000", "frequency": "MONTHLY", "start_date": "2027-01-01", "members": "10", "shares": "1"}
        for change, field in (({"members": ""}, "members"), ({"shares": "11"}, "shares"), ({"my_turn": "11"}, "my_turn"), ({"had": "on"}, "my_turn"),
                              ({"start_date": "2030-01-01", "my_turn": "3", "had": "on"}, "had"), ({"amount": "0"}, "amount")):
            r = self.client.post(reverse("samity_create"), {**base, **change})
            self.assertIn(field, r.context["form"].errors, change)
        self.assertFalse(Samity.objects.exists())

    def test_the_pages_and_an_entry(self):
        s = self.make()
        for url in (reverse("samity_list"), reverse("samity_create"), reverse("samity_detail", args=[s.pk]), reverse("samity_edit", args=[s.pk]),
                    reverse("samity_detail", args=[s.pk]) + "?record=GET&amount=60000&turn=2"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.post(reverse("samity_detail", args=[s.pk]), {"transaction_type": "GET", "amount": "60000", "turn": "2", "date": "2027-02-05", "wallet": self.wallet.pk})
        self.assertRedirects(r, reverse("samity_detail", args=[s.pk]))
        self.assertTrue(s.turns.get(number=2).mine)                    # the turn is yours now
        e = s.entries.get()
        # another turn isn't yours, with one share
        r = self.client.post(reverse("samity_detail", args=[s.pk]), {"transaction_type": "GET", "amount": "60000", "turn": "3", "date": "2027-02-05"})
        self.assertIn("turn", r.context["form"].errors)
        # money came: it stays the kind it is
        self.assertNotIn("kind", self.client.get(reverse("samity_edit", args=[s.pk])).context["form"].fields)
        self.assertEqual(self.client.get(reverse("samity_entry_edit", args=[e.pk])).status_code, 200)
        self.client.post(reverse("samity_entry_edit", args=[e.pk]), {"transaction_type": "GET", "amount": "59000", "turn": "2", "date": "2027-02-05"})
        e.refresh_from_db()
        self.assertEqual(e.amount, 59000)
        self.client.post(reverse("samity_entry_delete", args=[e.pk]))
        self.assertFalse(s.entries.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertTrue(s.entries.exists())

    def test_the_list_of_turns(self):
        s = self.make(members=4)
        url = reverse("samity_turns", args=[s.pk])
        self.client.post(url, {"name-1": "Karim", "name-2": " Rina  Begum ", "mine": "3"})
        self.assertEqual(list(s.turns.values_list("number", "name", "mine")), [(1, "Karim", False), (2, "Rina Begum", False), (3, "", True)])
        self.client.post(url, {"name-1": "", "name-2": "Rina Begum", "mine": ["3", "4"]})             # two turns, one share: refused
        self.assertEqual(s.turns.count(), 3)
        self.client.post(url, {"name-1": "", "name-2": "Rina Begum", "mine": "4"})
        self.assertEqual(list(s.turns.values_list("number", "mine")), [(2, False), (4, True)])

    def test_set_aside_and_deleted(self):
        s = self.make()
        self.pay(s, 2)
        self.client.post(reverse("samity_toggle", args=[s.pk]))
        self.assertEqual((sm.balances(self.user), sm.items(self.user, TODAY, TODAY + timedelta(days=60))), ((0, 0), []))
        self.client.post(reverse("samity_delete", args=[s.pk]))
        self.assertFalse(Samity.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(SamityEntry.objects.count(), 2)

    def test_only_yours(self):
        other = Samity.objects.create(user=User.objects.create_user("else"), name="X", amount=1, members=2, start_date=TODAY)
        for name in ("samity_detail", "samity_edit"):
            self.assertEqual(self.client.get(reverse(name, args=[other.pk])).status_code, 404)
        for name in ("samity_toggle", "samity_delete", "samity_turns"):
            self.assertEqual(self.client.post(reverse(name, args=[other.pk])).status_code, 404)

    def test_the_other_pages_know_it(self):
        today = timezone.localdate()
        s = self.make(start_date=today - timedelta(days=1), members=6, frequency="WEEKLY", holder="Mr. Rahman")
        s.turns.create(number=1, mine=True)
        r = self.client.get(reverse("home"))
        self.assertIn("Office", [a["name"] for a in r.context["attention"]])
        self.assertEqual((r.context["samity_held"], r.context["samity_owed"], r.context["to_remind"]), (0, 0, False))
        self.pay(s, 1)
        r = self.client.get(reverse("home"))
        self.assertEqual((r.context["samity_held"], r.context["receivables"], r.context["settled"]), (5000, 5000, 105000))
        self.assertContains(self.client.get(reverse("upcoming")), "Your turn in the samity")
        self.assertContains(self.client.get(reverse("week")), "Office")
        self.assertContains(self.client.get(reverse("no_income")), "Samity payment")
        self.assertContains(self.client.get(reverse("zakat")), "Your money in samities")
        self.assertContains(self.client.get(reverse("search") + "?q=rahman"), "Office")
        s.entries.update(date=today)
        self.assertContains(self.client.get(reverse("money_report")), "Paid into samities")
        for q in ("?export=pdf", "?export=xlsx", "?format=xlsx"):
            self.assertEqual(self.client.get(reverse("money_report") + q).status_code, 200)

    def test_the_bell_tells_the_payment_and_the_turn_apart(self):
        from apps.notifications.models import Notification
        from apps.notifications.services import scan

        today = timezone.localdate()
        s = self.make(start_date=today, frequency="WEEKLY")
        s.turns.create(number=1, mine=True)
        scan(self.user, today)
        titles = set(Notification.objects.filter(user=self.user).values_list("title", flat=True))
        self.assertTrue(any(t.startswith("Samity payment: Office") for t in titles), titles)
        self.assertTrue(any(t.startswith("Your turn in the samity: Office") for t in titles), titles)


class YearTests(TestCase):
    def test_the_year_page_counts_it(self):
        from apps.goals.samity import balances_on
        from apps.overview.year import debts

        user = User.objects.create_user("yr", password="x")
        s = Samity.objects.create(user=user, name="Office", amount=1000, members=10, start_date=date(2026, 6, 5))
        for m in range(6, 11):
            s.entries.create(transaction_type="PAY", amount=1000, date=date(2026, m, 5))
        self.assertEqual(balances_on(user, date(2026, 8, 31)), (3000, 0))
        s.entries.create(transaction_type="GET", amount=10000, turn=6, date=date(2026, 11, 5))
        self.assertEqual(balances_on(user, date(2026, 12, 31)), (0, 5000))
        rows = [(d.before, d.now, d.mine) for d in debts(user, date(2026, 1, 1), date(2026, 12, 31))]
        self.assertEqual(rows, [(0, 5000, True)])
