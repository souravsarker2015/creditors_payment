"""Matching a card's records with the bank's list (match.py): ticks, what is different, and which record would explain it."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .. import match, services as sv
from ..models import BillCheck, Card, CardEntry, EntryKind

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="City Amex", statement_day=self.today.day if self.today.day < 28 else 27, due_day=20,
                                        limit=D("100000"), opening_date=self.today - timedelta(days=100))
        self.url = reverse("card_match", args=[self.card.pk])

    def add(self, amount, note="", kind=EntryKind.SPEND, days=0, **kw):
        return CardEntry.objects.create(card=self.card, kind=kind, amount=D(amount), note=note, date=self.today - timedelta(days=days), **kw)

    def now(self):
        """The records of the first period (since the last bill), all on one bill's day or after it."""
        return match.split_rows(self.state(), match.periods(self.state(), self.today)[0])

    def state(self):
        return sv.card_state(self.card, self.today)

    def send(self, bank, seen=(), shown=(), url=None, hx=True):
        return self.client.post(url or self.url, {"bank": bank, "seen": [e.pk for e in seen], "shown": [e.pk for e in shown]},
                                headers={"HX-Request": "true"} if hx else {})


class HintTests(Base):
    """The record that would explain the difference by itself."""

    def hint(self, entries, diff):
        return match.hints(entries, D(diff))

    def test_one_the_bank_does_not_have(self):
        a, b = self.add("500", "Daraz"), self.add("300", "Shwapno")
        got = self.hint([a, b], "-500")
        self.assertEqual([h.entries for h in got], [[a]])
        self.assertIn("exactly the difference", got[0].text)

    def test_written_twice_is_said_once(self):
        a, b = self.add("500", "Daraz"), self.add("500", "Daraz again", days=1)
        got = self.hint([a, b], "-500")
        self.assertEqual(len(got), 1)
        self.assertIn("twice", got[0].text)

    def test_two_together(self):
        a, b, c = self.add("500"), self.add("320"), self.add("75")
        self.assertEqual([h.entries for h in self.hint([a, b, c], "-575")], [[a, c]])

    def test_a_payment_the_bank_does_not_have(self):
        p = self.add("2000", kind=EntryKind.PAY)
        self.assertEqual([h.entries for h in self.hint([p], "2000")], [[p]])

    def test_digits_that_changed_places(self):
        e = self.add("1250", "Agora")                      # the bank: 1,520
        got = self.hint([e], "270")
        self.assertEqual([h.entries for h in got], [[e]])
        self.assertIn("1,520", got[0].text)

    def test_a_zero_too_many(self):
        self.assertIn("150", self.hint([self.add("1500")], "-1350")[0].text)

    def test_the_other_way_round(self):
        e = self.add("400", "Returned shoes")              # was a refund: the bank is 800 lower
        self.assertIn("other way", self.hint([e], "-800")[0].text)

    def test_ticked_ones_are_left_alone(self):
        e = self.add("500", on_statement=True)
        self.assertEqual(self.hint([e], "-500"), [])

    def test_nothing_under_a_taka(self):
        self.assertEqual(self.hint([self.add("0.40")], "-0.40"), [])

    def test_what_people_type(self):
        for text, want in (("12,500.50", "12500.50"), ("৳ 900", "900.00"), ("১২৫০", "1250.00"), ("−50", "-50.00"), ("abc", None), ("", None), ("nan", None), ("inf", None)):
            self.assertEqual(match.read_amount(text), D(want) if want else None, text)


class PageTests(Base):
    def test_the_records_and_the_difference(self):
        e = self.add("500", "Daraz")
        page = self.client.get(self.url + "?bank=300")
        self.assertContains(page, "Daraz")
        self.assertContains(page, "৳200 less")
        self.assertContains(page, f'value="{e.pk}"')
        self.assertContains(self.client.get(self.url), 'value="300"')          # kept for today

    def test_a_tick_is_kept_and_the_rest_is_found(self):
        a, b = self.add("500", "Daraz"), self.add("300", "Shwapno")
        got = self.send("500", seen=[a], shown=[a, b])
        a.refresh_from_db(), b.refresh_from_db()
        self.assertTrue(a.on_statement)
        self.assertFalse(b.on_statement)
        self.assertContains(got, "Found:")
        self.assertContains(got, "Shwapno")
        self.assertNotContains(got, "<html")
        self.send("500", seen=[], shown=[a, b])
        a.refresh_from_db()
        self.assertFalse(a.on_statement)

    def test_only_what_is_shown_is_changed(self):
        a, b = self.add("500", on_statement=True), self.add("300")
        self.send("", seen=[b], shown=[])
        a.refresh_from_db(), b.refresh_from_db()
        self.assertTrue(a.on_statement)
        self.assertFalse(b.on_statement)

    def test_all_ticked_the_bank_has_something_more(self):
        a = self.add("500")
        got = self.send("620", seen=[a], shown=[a])
        self.assertContains(got, "The bank has ৳120")
        self.assertContains(got, "amount=120.00")

    def test_a_match_counts_as_checked_today(self):
        a = self.add("500")
        self.assertContains(self.send("500", shown=[a]), "It matches")
        self.card.refresh_from_db()
        self.assertEqual(self.card.checked_on, self.today)

    def test_a_figure_that_is_not_one(self):
        self.assertContains(self.send("abc"), "an amount")
        got = self.send("abc", hx=False)
        self.assertRedirects(got, self.url)

    def test_the_correction_waits_for_every_tick(self):
        a = self.add("500")
        fix = reverse("card_match_fix", args=[self.card.pk])
        self.client.post(fix, {"bank": "620", "bill": ""})
        self.assertFalse(CardEntry.objects.filter(kind=EntryKind.ADJUST).exists())
        CardEntry.objects.filter(pk=a.pk).update(on_statement=True)
        self.client.post(fix, {"bank": "620", "bill": ""})
        self.client.post(fix, {"bank": "620", "bill": ""})                    # a second tap: it matches already
        self.assertEqual([x.amount for x in CardEntry.objects.filter(kind=EntryKind.ADJUST)], [D("120.00")])
        self.assertEqual(self.state().owed, D("620"))

    def test_the_last_bill(self):
        self.add("900", "Old one", days=45)
        bill = self.state().bills[-1]
        e = self.add("250", "On the bill")
        CardEntry.objects.filter(pk=e.pk).update(date=sv.covers(self.card, bill.date)[1])
        url = f"{self.url}?bill={bill.date.isoformat()}"
        self.assertContains(self.client.get(url), "On the bill")
        app = self.state().bills[-1].closing
        got = self.send(str(app), shown=[e], url=url)
        self.assertContains(got, "It matches")
        self.assertEqual(BillCheck.objects.get().total, app)                  # the bill counts as checked too
        self.send(str(app), shown=[e], url=url)
        self.assertEqual(BillCheck.objects.count(), 1)

    def test_it_was_already_different_on_the_bill(self):
        self.add("900", "Old one", days=45)
        bill = self.state().bills[-1]
        BillCheck.objects.create(card=self.card, bill_date=bill.date, total=bill.closing + 70)
        self.assertContains(self.client.get(f"{self.url}?bank={self.state().owed + 70}"), "It was already that much")

    def test_somebody_elses_card(self):
        self.client.force_login(User.objects.create_user("other", "o@example.com", PW))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(reverse("card_match_fix", args=[self.card.pk])).status_code, 404)

    def test_which_card(self):
        start = reverse("card_match_start")
        self.assertContains(self.client.get(start), f'hx-post="{self.url}"')
        Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, opening_date=self.today)
        self.assertContains(self.client.get(start), "EBL Visa")

    def test_ways_in(self):
        self.add("500")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), self.url)
        self.assertContains(self.client.get(reverse("wallet_check")), self.url)
