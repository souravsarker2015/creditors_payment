"""Bank charges you may not owe (watch.fee_flags), asking for a higher limit after 6 bills in a row paid on time
(watch.limit_nudge), and family members' add-on cards (AddonCard, CardEntry.holder)."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .. import alerts
from .. import review as rv
from .. import watch as wt
from .. import services as sv
from ..models import AddonCard, BillCovers, Card, CardEntry, ChargeType, EntryKind

PW = "Str0ng-pass-123"
TODAY = date(2026, 12, 14)


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        p = mock.patch("apps.cards.views._today", return_value=TODAY)
        p.start()
        self.addCleanup(p.stop)

    def card(self, name="EBL Visa", **kw):
        kw = {"statement_day": 5, "due_day": 25, "limit": D("100000"), "opening_date": date(2026, 1, 1),
              "bill_covers": BillCovers.DAY_BEFORE, **kw}
        return Card.objects.create(user=self.me, name=name, **kw)

    def add(self, card, kind, amount, day, **kw):
        if kind == EntryKind.PAY:
            kw.setdefault("route", "direct")
        return CardEntry.objects.create(card=card, kind=kind, amount=D(amount), date=day, **kw)

    def charge(self, card, kind, amount, day):
        return self.add(card, EntryKind.CHARGE, amount, day, charge_type=kind)

    def flags(self, card):
        return wt.fee_flags(sv.card_state(card, TODAY), TODAY)


class FeeFlagTests(Base):
    """A bill of ৳10,000 made on 5 Feb (minimum ৳500), to pay by 25 Feb."""

    def setUp(self):
        super().setUp()
        self.c = self.card()
        self.add(self.c, EntryKind.SPEND, "10000", date(2026, 1, 10))

    def test_a_late_fee_after_the_minimum_was_paid_on_time(self):
        self.add(self.c, EntryKind.PAY, "500", date(2026, 2, 20))
        fee = self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))
        interest = self.charge(self.c, ChargeType.INTEREST, "45", date(2026, 3, 4))       # interest is right: only the minimum was paid
        [f] = self.flags(self.c)
        self.assertEqual((f.entry, f.why), (fee, "late_paid"))
        self.assertEqual(f.title, "EBL Visa: a late fee of ৳500 you may not owe")
        self.assertIn("The minimum of the 5 Feb bill (৳500) was paid by its date (25 Feb), so there should be no late fee.", f.text)
        self.assertIn("ask them to take it off", f.text)
        self.assertIsNone(wt.flag_for(interest, TODAY))

    def test_before_any_bill_was_due(self):
        new = self.card("New Card", opening_date=date(2025, 6, 1))
        self.add(new, EntryKind.SPEND, "8000", date(2026, 1, 20))                       # on the 5 Feb bill, to pay by 25 Feb
        late = self.charge(new, ChargeType.LATE, "500", date(2026, 2, 12))
        interest = self.charge(new, ChargeType.INTEREST, "90", date(2026, 2, 13))
        self.assertEqual({f.entry.pk: f.why for f in self.flags(new)}, {late.pk: "too_early", interest.pk: "too_early"})
        self.assertIn("The first one, of 5 Feb, is to pay by 25 Feb.", wt.flag_for(late, TODAY).text)
        self.add(new, EntryKind.CASH, "1000", date(2026, 2, 1))                         # cash has interest from the first day
        self.assertIsNone(wt.flag_for(interest, TODAY))
        Card.objects.filter(pk=new.pk).update(opening_balance=D("300"))                 # something was owed before: it may be about that
        late.card.refresh_from_db()
        self.assertIsNone(wt.flag_for(late, TODAY))

    def test_no_flag_when_the_bill_really_was_missed(self):
        self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))
        self.charge(self.c, ChargeType.INTEREST, "47", date(2026, 3, 4))            # 7 days on ৳10,000, from the day after the pay-by date
        self.assertEqual(self.flags(self.c), [])

    def test_interest_after_a_bill_paid_in_full_on_time(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        i = self.charge(self.c, ChargeType.INTEREST, "210", date(2026, 3, 4))
        [f] = self.flags(self.c)
        self.assertEqual((f.entry, f.why), (i, "interest_paid"))
        self.assertIn("The 5 Feb bill was paid in full by its date (25 Feb), so there should be no interest.", f.text)

    def test_interest_can_be_right_after_cash_taken_out_or_a_bill_paid_late_before(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        self.add(self.c, EntryKind.CASH, "5000", date(2026, 2, 15), fee=D("75"))       # a cash advance: interest from day one
        self.charge(self.c, ChargeType.INTEREST, "62", date(2026, 3, 4))            # 18 days on ৳5,075: the payment was for the bill
        self.assertEqual(self.flags(self.c), [])
        other = self.card("City Amex")
        self.add(other, EntryKind.SPEND, "10000", date(2026, 1, 10))
        self.add(other, EntryKind.PAY, "10000", date(2026, 3, 1))                       # the Feb bill paid late…
        self.add(other, EntryKind.SPEND, "1000", date(2026, 2, 10))
        self.add(other, EntryKind.PAY, "1000", date(2026, 3, 20))                       # …the Mar one on time
        self.charge(other, ChargeType.INTEREST, "27", date(2026, 4, 4))                 # interest still owed from February
        self.assertEqual(self.flags(other), [])

    def test_an_annual_fee_the_bank_should_have_skipped_or_too_big(self):
        c = self.card("Waived", annual_fee=D("2000"), annual_fee_month=6, waive_count=3)
        for m in (2, 3, 4):
            self.add(c, EntryKind.SPEND, "1000", date(2026, m, 10))
            self.add(c, EntryKind.PAY, "1000", date(2026, m + 1, 20))
        fee = self.charge(c, ChargeType.ANNUAL, "2000", date(2026, 6, 5))
        [f] = self.flags(c)
        self.assertEqual((f.entry, f.why), (fee, "annual_waived"))
        self.assertIn("Between 5 Jun 2025 and 4 Jun 2026 you made 3 purchases on it, which reaches the bank's target", f.text)
        d = self.card("Dear", annual_fee=D("1000"))
        self.charge(d, ChargeType.ANNUAL, "1150", date(2026, 6, 5))                     # the fee + 15% VAT: fine
        self.assertEqual(self.flags(d), [])
        big = self.charge(d, ChargeType.ANNUAL, "3000", date(2027 - 1, 7, 5))
        [f] = self.flags(d)
        self.assertEqual((f.entry, f.why), (big, "annual_more"))
        self.assertIn("The fee set on this card is ৳1,000 (৳1,150 with 15% VAT).", f.text)

    def test_the_same_charge_twice_on_one_bill(self):
        self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))                  # the bill was missed: the first is right
        again = self.charge(self.c, ChargeType.LATE, "500", date(2026, 3, 1))
        [f] = self.flags(self.c)
        self.assertEqual((f.entry, f.why), (again, "twice"))
        self.assertEqual(f.title, "EBL Visa: Late fee charged twice — ৳500")
        self.assertIn("on 27 Feb and 1 Mar", f.text)
        self.charge(self.c, ChargeType.FOREIGN, "60", date(2026, 3, 2))                 # the automatic foreign fee: never "twice"
        self.charge(self.c, ChargeType.FOREIGN, "60", date(2026, 3, 3))
        self.assertEqual(len(self.flags(self.c)), 1)

    def test_its_vat_comes_back_with_it(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        fee = self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))
        vat = self.charge(self.c, ChargeType.VAT, "75", date(2026, 2, 27))
        [f] = self.flags(self.c)
        self.assertEqual((f.entry, f.vat, f.back), (fee, vat, D("575")))
        self.assertIn("The ৳75 VAT on it should come back with it.", f.text)

    def test_its_right_stops_the_warning(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        fee = self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))
        page = self.client.get(reverse("card_detail", args=[self.c.pk]))
        self.assertContains(page, "A bank charge to check")
        self.assertContains(page, "It's right")
        self.assertContains(page, f"?fee={fee.pk}")
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[fee.pk])), "This charge may be a mistake")
        keys = [a.key for a in alerts.build(self.me, TODAY)]
        self.assertIn(f"fee:{fee.pk}", keys)
        r = self.client.post(reverse("card_fee_ok", args=[fee.pk]), follow=True)
        self.assertContains(r, "Marked as right: the Late fee of ৳500.")
        fee.refresh_from_db()
        self.assertTrue(fee.fee_checked)
        self.assertEqual(self.flags(self.c), [])
        self.assertNotIn(f"fee:{fee.pk}", [a.key for a in alerts.build(self.me, TODAY)])

    def test_got_it_back_records_the_refund_with_the_vat(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        fee = self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))
        vat = self.charge(self.c, ChargeType.VAT, "75", date(2026, 2, 27))
        url = reverse("card_entry_add", args=[self.c.pk, "refund"]) + f"?fee={fee.pk}"
        page = self.client.get(url)
        self.assertContains(page, 'value="575.00"')
        self.assertContains(page, "Back: Late fee of 27 Feb")
        r = self.client.post(url, {"card": self.c.pk, "amount": "575", "date": "2026-12-10", "note": "Back: Late fee of 27 Feb"}, follow=True)
        self.assertContains(r, "marked as given back")
        back = CardEntry.objects.get(kind=EntryKind.REFUND)
        self.assertEqual((back.amount, back.card), (D("575"), self.c))
        fee.refresh_from_db(), vat.refresh_from_db()
        self.assertTrue(fee.fee_checked and vat.fee_checked)
        self.assertEqual(self.flags(self.c), [])

    def test_a_warning_right_after_recording_it(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        r = self.client.post(reverse("card_entry_add", args=[self.c.pk, "charge"]),
                             {"card": self.c.pk, "charge_type": "late", "amount": "500", "date": "2026-02-27"}, follow=True)
        self.assertContains(r, "a late fee of ৳500 you may not owe")

    def test_the_review_counts_them(self):
        self.add(self.c, EntryKind.PAY, "10000", date(2026, 2, 20))
        self.charge(self.c, ChargeType.LATE, "500", date(2026, 2, 27))
        [cy] = rv.review(self.me, 2026, TODAY).cards
        self.assertEqual(cy.tips[0][0], "1 bank charge (৳500) may be a mistake — ask the bank to take it off.")


class LimitNudgeTests(Base):
    def paid_months(self, card, months, amount="40000"):
        for m in range(1, months + 1):
            self.add(card, EntryKind.SPEND, amount, date(2026, m, 10))
            self.add(card, EntryKind.PAY, amount, date(2026, m + 1, 20))

    def test_six_bills_in_a_row_paid_on_time(self):
        c = self.card()
        self.paid_months(c, 6)
        n = wt.limit_nudge(sv.card_state(c, TODAY), TODAY)
        self.assertEqual((n.streak, n.milestone, n.peak_pct, n.peak_after, n.new_limit), (6, 6, 40, 26, D("150000.00")))
        page = self.client.get(reverse("card_detail", args=[c.pk]))
        self.assertContains(page, "6 bills in a row paid on time — ask for a higher limit")
        self.assertContains(page, "With ৳1,50,000")
        a = next(a for a in alerts.build(self.me, TODAY) if a.key == f"limit:{c.pk}:6")
        self.assertEqual(a.level, "info")
        self.assertIn("the 40% your bills took of it would be about 26%", a.text)

    def test_not_before_six_nor_on_a_card_hardly_used(self):
        c = self.card()
        self.paid_months(c, 5)
        self.assertIsNone(wt.limit_nudge(sv.card_state(c, TODAY), TODAY))
        low = self.card("Low")
        self.paid_months(low, 7, "5000")
        self.assertIsNone(wt.limit_nudge(sv.card_state(low, TODAY), TODAY))

    def test_i_asked_rests_it_six_months(self):
        c = self.card()
        self.paid_months(c, 6)
        r = self.client.post(reverse("card_limit_nudge", args=[c.pk]), {"did": "asked"}, follow=True)
        self.assertContains(r, "When the bank raises it, change the limit under Edit card")
        c.refresh_from_db()
        self.assertEqual(c.limit_nudged, TODAY)
        self.assertIsNone(wt.limit_nudge(sv.card_state(c, TODAY), TODAY))
        self.assertIsNotNone(wt.limit_nudge(sv.card_state(c, date(2027, 6, 20)), date(2027, 6, 20)))


class AddonTests(Base):
    def setUp(self):
        super().setUp()
        self.c = self.card(limit=D("50000"))

    def test_add_one_and_record_her_purchases(self):
        r = self.client.post(reverse("card_addon_add", args=[self.c.pk]),
                             {"name": "Rina", "last4": "4321", "month_cap": "10000", "note": ""}, follow=True)
        self.assertContains(r, "Added Rina&#x27;s add-on card.")
        a = AddonCard.objects.get()
        self.assertEqual((a.card, a.last4, a.month_cap, a.is_active), (self.c, "4321", D("10000"), True))
        page = self.client.get(reverse("card_entry_add", args=[self.c.pk, "spend"]))
        self.assertContains(page, "Who used it?")
        self.assertContains(page, '"holders": {"%s": [{"id": %s, "name": "Rina"' % (self.c.pk, a.pk))
        r = self.client.post(reverse("card_entry_add", args=[self.c.pk, "spend"]),
                             {"card": self.c.pk, "holder": a.pk, "amount": "8500", "date": "2026-12-10", "note": "Groceries"}, follow=True)
        self.assertContains(r, "Rina: ৳8,500 of the ৳10,000 cap used this month — ৳1,500 left.")
        e = CardEntry.objects.get(kind=EntryKind.SPEND)
        self.assertEqual(e.holder, a)
        r = self.client.post(reverse("card_entry_add", args=[self.c.pk, "spend"]),
                             {"card": self.c.pk, "holder": a.pk, "amount": "2000", "date": "2026-12-12"}, follow=True)
        self.assertContains(r, "Rina: ৳10,500 spent this month — ৳500 over the ৳10,000 cap.")
        self.add(self.c, EntryKind.SPEND, "3000", date(2026, 12, 11))                    # yours
        [row] = wt.addon_rows(self.c, TODAY)
        self.assertEqual((row.month, row.count, row.tone, row.over), (D("10500"), 2, "critical", D("500")))
        page = self.client.get(reverse("card_detail", args=[self.c.pk]))
        self.assertContains(page, "Family add-on cards")
        self.assertContains(page, "৳10,500 this month · ৳500 over the ৳10,000 cap")
        self.assertContains(page, "used by Rina")
        dash = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(dash, "Family add-on cards")
        recs = self.client.get(reverse("card_records") + f"?holder={a.pk}")
        self.assertEqual(recs.context["count"], 2)
        a_alert = next(x for x in alerts.build(self.me, TODAY) if x.key.startswith(f"addon:{a.pk}:"))
        self.assertEqual((a_alert.key, a_alert.level), (f"addon:{a.pk}:2026-12:over", "warn"))
        [cy] = rv.review(self.me, 2026, TODAY).cards
        self.assertEqual(cy.family, {"Rina": D("10500")})

    def test_her_purchases_still_need_room_on_the_card(self):
        a = AddonCard.objects.create(card=self.c, name="Rina")
        r = self.client.post(reverse("card_entry_add", args=[self.c.pk, "spend"]),
                             {"card": self.c.pk, "holder": a.pk, "amount": "60000", "date": "2026-12-10"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(CardEntry.objects.exists())
        self.assertContains(r, "limit")

    def test_another_cards_add_on_isnt_taken(self):
        other = self.card("City Amex")
        a = AddonCard.objects.create(card=other, name="Abba")
        self.client.post(reverse("card_entry_add", args=[self.c.pk, "spend"]),
                         {"card": self.c.pk, "holder": a.pk, "amount": "100", "date": "2026-12-10"})
        self.assertIsNone(CardEntry.objects.get().holder)
        stranger = User.objects.create_user("x", "x@example.com", PW)
        theirs = Card.objects.create(user=stranger, name="Theirs", statement_day=5, due_day=25, opening_date=date(2026, 1, 1))
        t = AddonCard.objects.create(card=theirs, name="T")
        self.assertEqual(self.client.get(reverse("card_addon_edit", args=[t.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("card_addon_delete", args=[t.pk])).status_code, 404)

    def test_same_name_twice_and_last_four(self):
        AddonCard.objects.create(card=self.c, name="Rina")
        r = self.client.post(reverse("card_addon_add", args=[self.c.pk]), {"name": "rina", "last4": "12a"})
        self.assertContains(r, "This card already has an add-on card for rina.")
        self.assertContains(r, "The last 4 digits, like 1234.")

    def test_delete_keeps_the_purchases_as_yours(self):
        a = AddonCard.objects.create(card=self.c, name="Rina")
        e = self.add(self.c, EntryKind.SPEND, "500", date(2026, 12, 1), holder=a)
        r = self.client.post(reverse("card_addon_delete", args=[a.pk]), follow=True)
        self.assertContains(r, "Their purchases stay on the card, as yours.")
        e.refresh_from_db()
        self.assertIsNone(e.holder)
        self.assertEqual(CardEntry.objects.count(), 1)

    def test_no_add_ons_no_question(self):
        page = self.client.get(reverse("card_entry_add", args=[self.c.pk, "spend"]))
        self.assertNotContains(page, "Who used it?")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.c.pk])), "Add a family member's card")
