"""Bangladesh Bank's rules for cards (rules.py), the bank's changed rates in the card's history, and the rights page."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings

from .. import alerts as al
from .. import letter as lt
from .. import rules
from .. import services as sv
from .. import watch as wt
from ..models import Card, CardChange, CardEntry, ChargeType, EntryKind

TODAY = date(2026, 6, 20)


class Base(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rahim", password="pw-12345-x")
        self.client.force_login(self.user)
        self.card = Card.objects.create(user=self.user, name="EBL Visa", limit=200000, statement_day=5, due_day=25, interest_rate=24,
                                        late_fee=500, opening_date=date(2025, 12, 1))
        for where in ("apps.cards.views._today",):
            p = mock.patch(where, return_value=TODAY)
            p.start()
            self.addCleanup(p.stop)

    def entry(self, kind, amount, day, **kw):
        return CardEntry.objects.create(card=self.card, kind=kind, amount=Decimal(amount), date=day, **kw)

    def charge(self, amount, day, kind=ChargeType.LATE):
        return self.entry(EntryKind.CHARGE, amount, day, charge_type=kind)

    def why(self):
        return {f.entry.pk: f.why for f in wt.fee_flags(sv.card_state(self.card, TODAY), TODAY)}


class ChargeRuleTests(Base):
    def test_second_late_fee_for_the_same_bill(self):
        self.entry(EntryKind.SPEND, 40000, date(2026, 3, 20))          # on the 5 April bill, due 25 April, never paid
        first = self.charge(500, date(2026, 4, 27))
        again = self.charge(600, date(2026, 5, 20))                    # the same missed bill
        self.entry(EntryKind.SPEND, 2000, date(2026, 4, 20))           # something new, on the 5 May bill
        nxt = self.charge(500, date(2026, 5, 28))                      # the next bill's own late fee
        self.assertEqual(self.why(), {again.pk: "late_again"})
        self.assertNotIn(first.pk, self.why())
        self.assertNotIn(nxt.pk, self.why())
        flag = wt.flag_for(again, TODAY)
        self.assertIn("only once", flag.text)

    def test_another_late_fee_with_nothing_new_spent(self):
        """7(l)(i): once only, if there is no new transactional liability — on a later bill too."""
        self.entry(EntryKind.SPEND, 40000, date(2026, 3, 20))
        self.charge(500, date(2026, 4, 27))
        nxt = self.charge(500, date(2026, 5, 28))
        self.assertEqual(self.why(), {nxt.pk: "late_nonew"})
        flag = wt.flag_for(nxt, TODAY)
        self.assertIn("nothing new has gone on the card", flag.text)
        self.assertIn("7(l)(i)", lt.write(nxt, "rule", "en", TODAY, flag=flag.rule)[1])
        self.assertIn("7(l)(i)", lt.write(nxt, "rule", "bn", TODAY, flag=flag.rule)[1])

    def test_late_fee_when_only_the_banks_fees_were_unpaid(self):
        """7(k)(ii): no penalty when nothing bought or taken out is unpaid."""
        self.charge(3450, date(2026, 3, 20), ChargeType.ANNUAL)
        late = self.charge(500, date(2026, 4, 28))
        self.assertEqual(self.why(), {late.pk: "late_fees"})
        # the purchase was paid, the fee wasn't: still only a fee
        self.entry(EntryKind.SPEND, 1000, date(2026, 3, 21))
        self.assertEqual(self.why(), {})
        CardEntry.objects.create(card=self.card, kind=EntryKind.PAY, amount=Decimal(1000), date=date(2026, 4, 20))
        self.card.min_due_rate = Decimal(50)              # less than the minimum was paid
        self.card.save()
        self.assertEqual(self.why(), {late.pk: "late_fees"})

    def test_paid_on_the_working_day_after_a_closed_one(self):
        """10(f): 25 April 2026 is a Saturday, so Sunday the 26th is on time."""
        self.entry(EntryKind.SPEND, 40000, date(2026, 3, 20))
        self.entry(EntryKind.PAY, 40000, date(2026, 4, 26))
        late, interest = self.charge(500, date(2026, 4, 27)), self.charge(700, date(2026, 5, 5), ChargeType.INTEREST)
        self.assertEqual(self.why(), {late.pk: "late_paid", interest.pk: "interest_paid"})
        flag = wt.flag_for(late, TODAY)
        self.assertIn("next working day", flag.text)
        self.assertIn("10(f)", self.client.get(reverse("card_letter", args=[late.pk]) + "?lang=en").context["text"])
        CardEntry.objects.filter(kind=EntryKind.PAY).update(date=date(2026, 4, 27))      # a day more: late
        self.assertEqual(self.why(), {interest.pk: "interest_high"})                       # two days on ৳40,000 is ৳55, not ৳700

    def test_interest_over_the_most_allowed(self):
        """Counted from the day after the pay-by date (7f), never from the purchase."""
        self.entry(EntryKind.SPEND, 40000, date(2026, 3, 20))
        fair = self.charge(270, date(2026, 5, 5), ChargeType.INTEREST)       # 26 April to 5 May: 10 days, ৳273.97 at 25%
        self.assertEqual(self.why(), {})
        high = self.charge(1500, date(2026, 6, 5), ChargeType.INTEREST)      # one month more: 25% is about ৳860
        self.assertEqual(self.why(), {high.pk: "interest_high"})
        self.assertNotIn(fair.pk, self.why())
        CardEntry.objects.filter(pk=fair.pk).update(amount=1100)             # as if it ran from the day it was bought
        self.assertEqual(self.why()[fair.pk], "interest_high")
        ServerSettings.objects.update_or_create(pk=1, defaults={"card_rate_cap": 0})     # the admin turned the check off
        self.assertEqual(self.why(), {})

    def test_charge_from_before_the_card(self):
        self.card.opened_on = date(2026, 4, 1)
        self.card.save()
        early = self.charge(1150, date(2026, 3, 28), ChargeType.OTHER)
        self.charge(1150, date(2026, 4, 28), ChargeType.OTHER)
        self.assertEqual(self.why(), {early.pk: "before_card"})

    def test_letter_starts_with_the_reason_found(self):
        self.entry(EntryKind.SPEND, 40000, date(2026, 3, 20))
        self.charge(500, date(2026, 4, 27))
        again = self.charge(600, date(2026, 5, 20))
        r = self.client.get(reverse("card_letter", args=[again.pk]) + "?lang=en")
        self.assertContains(r, "may be charged only once")
        bought = self.entry(EntryKind.SPEND, 900, date(2026, 6, 1))
        r = self.client.get(reverse("card_letter", args=[bought.pk]) + "?lang=en&why=rule")     # not a reason for a purchase
        self.assertNotContains(r, "guidelines on credit cards")

    def test_no_interest_on_late_fees_or_on_what_is_not_due_yet(self):
        self.entry(EntryKind.SPEND, 10000, date(2026, 3, 20))
        self.charge(2000, date(2026, 4, 1))                                  # a big late fee on the same bill (7l-ii)
        self.entry(EntryKind.SPEND, 90000, date(2026, 4, 20))                # not due before 25 May
        i = self.charge(75, date(2026, 5, 5), ChargeType.INTEREST)
        st = sv.card_state(self.card, TODAY)
        most = rules.most_interest(st, i, wt._bill_before(st, i.date), Decimal(25))
        self.assertEqual(most, Decimal("68.49"))                             # 10 days on ৳10,000

    def test_cash_has_interest_from_the_day_it_was_taken(self):
        self.entry(EntryKind.CASH, 10000, date(2026, 4, 25))
        i = self.charge(70, date(2026, 5, 5), ChargeType.INTEREST)
        st = sv.card_state(self.card, TODAY)
        self.entry(EntryKind.SPEND, 100, date(2026, 3, 1))
        st = sv.card_state(self.card, TODAY)
        self.assertEqual(rules.most_interest(st, i, wt._bill_before(st, i.date), Decimal(25)), Decimal("78.15"))     # 11 days, and ৳100 unpaid since 25 March


class PaidAheadTests(Base):
    def test_more_than_a_tenth_of_the_limit(self):
        self.entry(EntryKind.PAY, 20000, date(2026, 6, 10))
        self.assertEqual(rules.credit_over(sv.card_state(self.card, TODAY)), 0)
        self.entry(EntryKind.PAY, 5000, date(2026, 6, 11))
        self.assertEqual(rules.credit_over(sv.card_state(self.card, TODAY)), 5000)
        a = next(a for a in al.build(self.user, TODAY) if a.key == f"ahead:{self.card.pk}:2026-06")
        self.assertIn("20,000", a.text)
        ServerSettings.objects.update_or_create(pk=1, defaults={"card_credit_cap": 0})
        self.assertEqual(rules.credit_over(sv.card_state(self.card, TODAY)), 0)


class TermsTests(Base):
    def test_changed_rates_stay_in_the_history(self):
        was = rules.terms_of(self.card)
        self.card.interest_rate, self.card.late_fee = Decimal(27), Decimal(400)
        self.card.save()
        self.assertEqual(len(rules.note_terms(self.card, was, TODAY)), 2)
        x = self.card.changes.get()
        self.assertEqual((x.kind, x.note), (CardChange.TERMS, "interest_rate:24>27;late_fee:500>400"))
        self.assertTrue(x.worse)
        self.assertEqual([t.worse for t in x.terms], [True, False])
        # a typo put right the same day: one line, from the morning's rate
        was = rules.terms_of(self.card)
        self.card.interest_rate, self.card.late_fee = Decimal(25), Decimal(500)
        rules.note_terms(self.card, was, TODAY)
        self.assertEqual(self.card.changes.get().note, "interest_rate:24>25")
        was = rules.terms_of(self.card)
        self.card.interest_rate = Decimal(24)
        rules.note_terms(self.card, was, TODAY)
        self.assertFalse(self.card.changes.exists())

    def test_first_time_filled_in_is_not_a_change(self):
        was = rules.terms_of(self.card)
        self.card.annual_fee = Decimal(3000)
        self.assertEqual(rules.note_terms(self.card, was, TODAY), [])
        self.assertFalse(self.card.changes.exists())

    def test_saving_the_form_tells_and_shows_it(self):
        page = self.client.get(reverse("card_edit", args=[self.card.pk]))
        form = page.context["form"]
        data = {}
        for name in form.fields:
            v = form[name].value()
            if v is not None and v is not False:
                data[name] = v
        data["interest_rate"] = "27"
        r = self.client.post(reverse("card_edit", args=[self.card.pk]), data, follow=True)
        self.assertRedirects(r, reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "24% → 27%")
        self.assertContains(r, "30 days before")

    def test_broken_note_is_harmless(self):
        x = CardChange.objects.create(card=self.card, kind=CardChange.TERMS, date=TODAY, note="nonsense;interest_rate:a>b;late_fee:1>2")
        self.assertEqual([t.name for t in x.terms], ["late_fee"])


class RightsPageTests(Base):
    def test_your_cards_against_the_rules(self):
        self.card.interest_rate, self.card.cash_limit = Decimal(27), Decimal(120000)
        self.card.save()
        r = self.client.get(reverse("card_rights"))
        self.assertContains(r, "over the 25% allowed")
        self.assertContains(r, "Cash up to 60% of the limit")
        self.assertEqual(r.context["over"], 2)
        keys = [a.key for a in al.build(self.user, TODAY)]
        self.assertIn(f"rate:{self.card.pk}:27%", keys)

    def test_only_your_own_cards_and_without_any(self):
        other = get_user_model().objects.create_user("karim", password="pw-12345-x")
        self.client.force_login(other)
        r = self.client.get(reverse("card_rights"))
        self.assertNotContains(r, "EBL Visa")
        self.assertContains(r, "16236")

    def test_admin_changes_the_numbers(self):
        ServerSettings.objects.update_or_create(pk=1, defaults={"card_rate_cap": Decimal("22.5"), "card_cash_cap": 0})
        r = self.client.get(reverse("card_rights"))
        self.assertContains(r, "Interest: 22.5% a year at most")
        self.assertContains(r, "Cash has its own limit")
