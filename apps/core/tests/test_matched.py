"""What was matched is remembered: the next check starts from there, and says when an earlier record was changed after it."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cards.models import Card, CardEntry
from apps.core import matched
from apps.expense.models import Expense, ExpenseCategory
from apps.wallets.models import Wallet


class Base(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("m", password="x")
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def ago(self, n):
        return self.today - timedelta(days=n)

    def back(self, thing, days):
        """As if it had matched `days` ago."""
        thing.refresh_from_db()
        thing.matched["day"] = self.ago(days).isoformat()
        type(thing).objects.filter(pk=thing.pk).update(matched=thing.matched, checked_on=self.ago(days))
        s = self.client.session
        s.pop("wallet_match", None), s.pop("card_match", None)
        s.save()


class NoteTests(TestCase):
    """core/matched.py by itself."""

    def moves(self, *rows):
        day = timezone.localdate()
        return [matched.Move(day - timedelta(days=n), D(a), t, object()) for n, a, t in rows]

    def test_new_changed_removed(self):
        a = self.moves((9, 100, "A"), (8, -30, "B"), (7, -20, "C"))
        kept = matched.note(a, D(550), timezone.localdate())
        self.assertEqual(kept["before"], "500")
        b = [a[0], *self.moves((8, -35, "B")), *self.moves((7, -5, "New"))]
        s = matched.since(kept, b, D(560))
        self.assertEqual([m.title for m in s.new], ["B", "New"])
        self.assertEqual([(c.was.title, c.now and c.now.amount, c.change) for c in s.changed], [("B", D(-35), D(-5)), ("C", None, D(20))])
        self.assertEqual(s.older, 0)
        self.assertEqual(s.balance + s.total - sum(c.was.amount for c in s.changed) + s.older, D(560))      # it always adds up

    def test_two_alike(self):
        a = self.moves((3, -50, "Rice"), (3, -50, "Rice"))
        kept = matched.note(a, D(0), timezone.localdate())
        self.assertEqual(len(matched.since(kept, a[:1], D(50)).changed), 1)
        self.assertEqual(len(matched.since(kept, a + self.moves((3, -50, "Rice")), D(-50)).new), 1)

    def test_older_is_one_sum_and_the_note_stays_small(self):
        a = self.moves((400, 1000, "Old"), *[(100 - n // 4, -1, "x") for n in range(300)])
        kept = matched.note(a, D(700), timezone.localdate())
        self.assertLessEqual(len(kept["last"]), matched.KEEP)
        a[0].amount = D(900)
        s = matched.since(kept, a, D(600))
        self.assertEqual((s.new, s.changed, s.older), ([], [], D(-100)))
        self.assertIn("older", matched.reasons(s, D(100))[0][1])

    def test_never_matched(self):
        self.assertIsNone(matched.since(None, [], D(0)))
        self.assertEqual(matched.reasons(None, D(5)), [])


class WalletTests(Base):
    def setUp(self):
        super().setUp()
        self.w = Wallet.objects.create(user=self.user, name="bKash", kind="mobile", opening_balance=5000, opening_date=self.ago(200))
        self.cat = ExpenseCategory.objects.create(user=self.user, name="Food")
        self.url = reverse("wallet_match", args=[self.w.pk])

    def spend(self, amount, days, note=""):
        return Expense.objects.create(user=self.user, wallet=self.w, category=self.cat, amount=amount, date=self.ago(days), note=note)

    def test_matching_is_remembered_and_the_next_check_starts_there(self):
        old = self.spend(500, 10, "Rent-of-May")
        self.client.post(self.url, {"bank": "4500"})
        self.w.refresh_from_db()
        self.assertEqual((self.w.checked_on, self.w.matched["balance"]), (self.today, "4500.00"))
        self.back(self.w, 6)
        self.spend(120, 9, "Forgotten till now")                    # an earlier day, but written down after it matched
        self.spend(80, 1, "Tea")
        page = self.client.get(self.url)
        self.assertEqual([e.detail for e in page.context["entries"]], ["Tea", "Forgotten till now"])
        self.assertContains(page, "2 records are new since then: −৳200")
        self.assertNotContains(page, old.note)
        self.assertEqual(len(self.client.get(self.url + "?days=30").context["entries"]), 3)

    def test_a_removed_or_changed_record_is_named(self):
        a, b = self.spend(500, 10, "Rent"), self.spend(300, 9, "Fish")
        self.client.post(self.url, {"bank": "4200"})
        self.back(self.w, 6)
        b.delete()
        page = self.client.get(self.url + "?bank=4200")
        self.assertIn("was removed after that", page.context["hints"][0].text)
        self.assertContains(page, reverse("trash_list"))
        Expense.objects.filter(pk=a.pk).update(amount=50)
        page = self.client.get(self.url + "?bank=4350")              # Fish back in the sum would be 4,650: only Rent explains 450 less
        self.spend(300, 9, "Fish")
        page = self.client.get(self.url + "?bank=4200")
        self.assertIn("Now it's ৳50", page.context["hints"][0].text)
        self.assertEqual(page.context["hints"][0].entries[0].amount, 50)

    def test_the_list_doesnt_empty_itself_when_it_matches(self):
        self.spend(100, 3)
        self.client.post(self.url, {"bank": "4900"})
        self.assertEqual(len(self.client.get(self.url).context["entries"]), 1)

    def test_every_way_of_checking_is_remembered(self):
        self.client.post(reverse("wallet_correct", args=[self.w.pk]), {"actual": "4000"})
        self.w.refresh_from_db()
        self.assertEqual(self.w.matched["balance"], "4000.00")
        self.client.post(reverse("wallet_check"), {f"w{self.w.pk}": "3500"})
        self.w.refresh_from_db()
        self.assertEqual(D(self.w.matched["balance"]), 3500)
        self.assertEqual(self.client.get(self.url).context["new"].new, [])


class CardTests(Base):
    def setUp(self):
        super().setUp()
        self.c = Card.objects.create(user=self.user, name="EBL", limit=100000, statement_day=5, due_day=20, opening_date=self.ago(90))
        self.url = reverse("card_match", args=[self.c.pk])

    def spend(self, amount, days, note=""):
        return CardEntry.objects.create(card=self.c, kind="spend", amount=amount, date=self.ago(days), note=note)

    def test_next_check_starts_from_the_last(self):
        a = self.spend(1000, 3, "Shoes")
        self.client.post(self.url, {"bank": "1000"})
        self.c.refresh_from_db()
        self.assertEqual(D(self.c.matched["balance"]), 1000)
        self.assertEqual(len(self.client.get(self.url).context["entries"]), 1)      # still today's list
        self.back(self.c, 2)
        self.spend(400, 3, "Written late")
        page = self.client.get(self.url)
        self.assertEqual([e.note for e in page.context["entries"]], ["Written late"])
        self.assertEqual(page.context["periods"][1].key, "all")
        self.assertEqual(self.client.get(self.url + "?bill=all").status_code, 200)
        CardEntry.objects.filter(pk=a.pk).update(amount=100)
        page = self.client.get(self.url + "?bank=1400")
        self.assertIn("Shoes", page.context["hints"][0].text)
        a.delete()
        self.assertContains(self.client.get(self.url + "?bank=1400"), "was removed after that")

    def test_correcting_is_remembered(self):
        self.spend(1000, 3)
        self.client.post(reverse("card_correct", args=[self.c.pk]), {"actual": "1100"})
        self.c.refresh_from_db()
        self.assertEqual(D(self.c.matched["balance"]), 1100)
        self.client.post(reverse("wallet_check"), {f"c{self.c.pk}": "1250"})
        self.c.refresh_from_db()
        self.assertEqual(D(self.c.matched["balance"]), 1250)
        self.assertEqual(self.client.get(self.url).context["new"].new, [])


class PastChecksTests(Base):
    """"Earlier checks": a line for each day it was checked, with what it took to put it right."""

    def setUp(self):
        super().setUp()
        self.w = Wallet.objects.create(user=self.user, name="Cash", opening_balance=D(1000), opening_date=self.ago(90))

    def past(self, thing):
        thing.refresh_from_db()
        return matched.past(thing)

    def test_a_wallet_corrected_then_matched_by_itself(self):
        self.assertIsNone(self.past(self.w))
        self.client.post(reverse("wallet_correct", args=[self.w.pk]), {"actual": "900"})
        self.client.post(reverse("wallet_correct", args=[self.w.pk]), {"actual": "850"})          # the same day: one line, both together
        [c] = self.past(self.w).checks
        self.assertEqual((c.day, c.balance, c.fixed), (self.today, D(850), D(-150)))
        self.w.match_log[0]["day"] = self.ago(30).isoformat()
        Wallet.objects.filter(pk=self.w.pk).update(match_log=self.w.match_log)
        self.client.post(reverse("wallet_correct", args=[self.w.pk]), {"actual": "850"})
        p = self.past(self.w)
        self.assertEqual([c.fixed for c in p.checks], [D(0), D(-150)])
        self.assertEqual((p.clean, p.off), (1, D(150)))
        for page in ("wallet_detail", "wallet_match"):
            self.assertContains(self.client.get(reverse(page, args=[self.w.pk])), "1 of 2 matched without a correction")

    def test_check_your_balances_and_a_card(self):
        card = Card.objects.create(user=self.user, name="Visa", statement_day=5, due_day=25, limit=D(50000), opening_date=self.ago(60), opening_balance=D(500))
        self.client.post(reverse("wallet_check"), {f"w{self.w.pk}": "1000", f"c{card.pk}": "620"})
        self.assertEqual(self.past(self.w).checks[0].fixed, 0)
        self.assertEqual(self.past(card).checks[0].fixed, D(120))
        self.assertContains(self.client.get(reverse("card_match", args=[card.pk])), "Earlier checks")

    def test_not_more_than_three_years_of_months(self):
        log = []
        for n in range(50):
            log = matched._logged(log, D(1), self.ago(50 - n), D(0))
        self.assertEqual(len(log), matched.LOG)
        self.assertEqual(log[0]["day"], self.ago(1).isoformat())
