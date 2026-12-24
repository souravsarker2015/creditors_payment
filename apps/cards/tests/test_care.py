"""Looking after a card (cards/care.py): complaints to the bank, a lost card and the new one, the limit's history, the
auto-debit written down, the annual fee's VAT / first year / January–December, and what the reminders say about them."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.wallets.models import Wallet

from .. import alerts as al
from .. import care, repeats as rp, services as sv
from ..forms import CardForm
from ..models import Card, CardChange, CardEntry, CardRepeat


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", "x-long-pass-1")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.card = self.make("City Visa", last4="1111", expiry="08/28")

    def make(self, name, **kw):
        kw = {"limit": D("200000"), "statement_day": 5, "due_day": 20, "opening_date": date(2026, 1, 1), **kw}
        return Card.objects.create(user=self.me, name=name, **kw)

    def entry(self, kind="spend", amount="3000", days=10, **kw):
        return CardEntry.objects.create(card=kw.pop("card", self.card), kind=kind, amount=D(amount), date=self.today - timedelta(days=days), **kw)

    def alerts(self, prefix, day=None):
        return [a for a in al.build(self.me, day or self.today) if a.key.startswith(prefix)]


class ComplaintTests(Base):
    def post(self, e, **data):
        return self.client.post(reverse("card_dispute", args=[e.pk]), data, follow=True)

    def test_told_the_bank_and_reminded_every_so_many_days(self):
        e = self.entry(note="Unknown shop", days=20)
        page = self.client.get(reverse("card_entry_detail", args=[e.pk]))
        self.assertContains(page, "Is this one wrong?")
        r = self.post(e, action="told", on=(self.today - timedelta(days=16)).isoformat(), ref="SR-77")
        self.assertContains(r, "you&#x27;ll be reminded to ask again")
        self.assertContains(r, "Waiting on the bank for 16 days")
        self.assertContains(r, "SR-77")
        e.refresh_from_db()
        self.assertTrue(e.disputing)
        [a] = self.alerts("dispute:")
        self.assertIn("SR-77", a.text)
        self.assertTrue(a.key.endswith(":1"))
        self.assertIn(f"refund_of={e.pk}", a.action_url)
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), "Waiting on the bank")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=records"), "Told the bank")

    def test_it_still_counts_on_the_bill(self):
        e = self.entry(amount="3000")
        before = sv.card_state(self.card, self.today).owed
        care.told_bank(e, self.today)
        self.assertEqual(sv.card_state(self.card, self.today).owed, before)

    def test_the_admin_can_turn_the_reminder_off(self):
        from apps.accounts.models import ServerSettings

        s = ServerSettings.load()
        s.card_dispute_days = 0
        s.save()
        care.told_bank(self.entry(days=60), self.today - timedelta(days=50))
        self.assertEqual(self.alerts("dispute:"), [])

    def test_money_back_settles_it(self):
        for kind, q in (("spend", "refund_of"), ("cash", "fee")):
            e = self.entry(kind, amount="900")
            care.told_bank(e, self.today)
            url = care.back_url(e)
            self.assertIn(f"{q}={e.pk}", url)
            page = self.client.get(url)
            self.assertEqual(page.context["form"].initial["amount"], D("900"))
            r = self.client.post(url, {"card": self.card.pk, "currency": "bdt", "amount": "900", "date": self.today.isoformat()}, follow=True)
            self.assertContains(r, "Your complaint about it is settled")
            e.refresh_from_db()
            self.assertEqual((e.dispute_result, e.dispute_closed), ("back", self.today))
            self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), "Got the money back")

    def test_the_bank_says_its_right_and_taking_it_back(self):
        e = self.entry("charge", amount="575", charge_type="late")
        care.told_bank(e, self.today)
        self.post(e, action="kept")
        e.refresh_from_db()
        self.assertEqual(e.dispute_result, "kept")
        self.assertTrue(e.fee_checked)
        x = self.entry()
        care.told_bank(x, self.today, "A1")
        self.post(x, action="forget")
        x.refresh_from_db()
        self.assertEqual((x.disputed_on, x.dispute_ref), (None, ""))

    def test_wrong_days_and_other_people(self):
        e = self.entry(days=5)
        self.assertContains(self.post(e, action="told", on=(self.today + timedelta(days=1)).isoformat()), "hasn&#x27;t come yet")
        self.assertContains(self.post(e, action="told", on=(self.today - timedelta(days=9)).isoformat()), "before the charge itself")
        e.refresh_from_db()
        self.assertIsNone(e.disputed_on)
        pay = self.entry("pay", amount="100")
        self.post(pay, action="told", on=self.today.isoformat())
        pay.refresh_from_db()
        self.assertIsNone(pay.disputed_on)
        self.client.force_login(User.objects.create_user("other", password="x-long-pass-2"))
        self.assertEqual(self.client.post(reverse("card_dispute", args=[e.pk]), {"action": "forget"}).status_code, 404)


class LostCardTests(Base):
    def setUp(self):
        super().setUp()
        self.rep = CardRepeat.objects.create(card=self.card, name="Netflix", amount=D("500"), day=self.today.day, start=self.today)

    def post(self, **data):
        return self.client.post(reverse("card_lost", args=[self.card.pk]), data, follow=True)

    def test_blocked_until_the_new_one_comes(self):
        self.entry(amount="4000", days=40)
        owed = sv.card_state(self.card, self.today).owed
        r = self.post(action="block", on=(self.today - timedelta(days=8)).isoformat())
        self.assertContains(r, "Blocked since")
        self.assertContains(r, "Netflix")
        self.card.refresh_from_db()
        self.assertEqual(sv.card_state(self.card, self.today).owed, owed)            # what's owed goes on
        self.assertNotIn(self.card.pk, [x.card.pk for x in sv.card_routes(self.me, self.make("B"), D("100"), self.today)])
        self.assertEqual(len(self.alerts("lost:")), 1)
        done = rp.make_due(self.me, self.today)                                     # its purchases wait
        self.assertEqual(done.made, [])
        self.rep.refresh_from_db()
        self.assertEqual(self.rep.missed_on, self.today)
        self.assertIn("the card is blocked", self.alerts("repeat:")[0].text)

        r = self.post(action="new", last4="2222", expiry="09/31", on=self.today.isoformat())
        self.assertContains(r, "Give these the new card's number")
        self.card.refresh_from_db()
        self.assertEqual((self.card.last4, self.card.expiry, self.card.lost_on), ("2222", "09/31", None))
        self.assertTrue(CardEntry.objects.filter(card=self.card, repeat=self.rep).exists())     # the waiting one goes in
        self.assertEqual([c.kind for c in self.card.changes.all()], ["new", "lost"])
        self.assertIn("1111", self.card.changes.get(kind="new").note)
        self.assertEqual(len(self.alerts("newnum:")), 1)
        self.assertEqual(self.alerts("newnum:", self.today + timedelta(days=20)), [])

    def test_nothing_is_still_to_come_on_a_blocked_card(self):
        day = self.today + timedelta(days=1)
        rep = CardRepeat.objects.create(card=self.card, name="Yearly host", amount=D("6000"), start=day, day=day.day, every=12)
        end = day + timedelta(days=20)

        def counts(card):
            r = CardRepeat.objects.select_related("card").get(pk=rep.pk)
            mine = lambda rows: len([1 for x in rows if x[0].pk == rep.pk])
            return (len([1 for x in rp.before_bill(card, self.today, end) if x.rep.pk == rep.pk]), mine(rp.coming_charges(self.me, self.today)),
                    mine(rp.renewals([r], self.today)), mine(rp.coming(self.me, self.today)))

        month = int(day.month == self.today.month)        # `coming` looks at this month only
        self.card.refresh_from_db()
        self.assertEqual(counts(self.card), (1, 1, 1, month))
        care.block(self.card, self.today)
        self.card.refresh_from_db()
        self.assertEqual(counts(self.card), (0, 0, 0, 0))

    def test_found_again(self):
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=details"), "Card lost or stolen?")
        care.block(self.card, self.today)
        self.assertFalse(care.block(self.card, self.today))
        self.post(action="found")
        self.card.refresh_from_db()
        self.assertIsNone(self.card.lost_on)
        self.assertEqual(self.card.changes.count(), 0)

    def test_wrong_input_changes_nothing(self):
        self.post(action="block", on=(self.today + timedelta(days=2)).isoformat())
        self.card.refresh_from_db()
        self.assertIsNone(self.card.lost_on)
        care.block(self.card, self.today - timedelta(days=3))
        self.assertContains(self.post(action="new", last4="12", on=self.today.isoformat()), "last 4 digits only")
        self.assertContains(self.post(action="new", last4="", on=(self.today - timedelta(days=9)).isoformat()), "before the old one was blocked")
        self.card.refresh_from_db()
        self.assertIsNotNone(self.card.lost_on)


class HistoryTests(Base):
    def data(self, **kw):
        form = CardForm(instance=self.card, user=self.me)
        data = {k: v for k, v in ((n, form[n].value()) for n in form.fields) if v not in (None, False, "")}
        return {**data, **kw}

    def test_a_new_limit_is_kept_and_a_wrong_line_taken_out(self):
        url = reverse("card_edit", args=[self.card.pk])
        self.assertEqual(self.client.post(url, self.data(limit="300000")).status_code, 302)
        [x] = self.card.changes.all()
        self.assertEqual((x.limit_was, x.limit_now, x.pct, x.raised), (D("200000"), D("300000"), 50, True))
        self.client.post(url, self.data(limit="300000"))                             # the same: no second line
        self.assertEqual(self.card.changes.count(), 1)
        page = self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=details")
        self.assertContains(page, "Limit raised")
        self.assertContains(page, "(+50%)")
        self.client.post(reverse("card_change_delete", args=[x.pk]))
        self.assertEqual(self.card.changes.count(), 0)
        self.card.refresh_from_db()
        self.assertEqual(self.card.limit, D("300000"))

    def test_the_first_year_needs_the_day(self):
        form = CardForm(self.data(annual_fee="1000", annual_fee_month="6", first_year_free="on"), instance=self.card, user=self.me)
        self.assertFalse(form.is_valid())
        self.assertIn("opened_on", form.errors)


class AnnualFeeTests(Base):
    def fee(self, **kw):
        for k, v in {"annual_fee": D("2000"), "annual_fee_month": 6, "waive_count": 3, **kw}.items():
            setattr(self.card, k, v)
        self.card.save()
        return self.card

    def test_vat_is_part_of_what_the_bank_takes(self):
        c = self.fee(fee_vat=D("15"))
        self.assertEqual(c.annual_due, D("2300.00"))
        self.assertEqual(self.fee(fee_vat=None).annual_due, D("2000.00"))

    def test_free_in_the_first_year(self):
        c = self.fee(opened_on=date(2026, 3, 10), first_year_free=True)
        self.assertTrue(sv.fee_free(c, date(2026, 6, 5)))
        self.assertFalse(sv.fee_free(c, date(2027, 6, 5)))
        self.assertIsNone(sv.waiver(c, date(2026, 4, 1)))
        self.assertIsNotNone(sv.waiver(c, date(2026, 8, 1)))

    def test_january_to_december(self):
        c = self.fee(waive_window="year")
        self.assertEqual(sv.waive_days(c, date(2027, 6, 5)), (date(2026, 1, 1), date(2026, 12, 31)))
        for d in (date(2025, 12, 30), date(2026, 1, 2), date(2026, 12, 30)):
            CardEntry.objects.create(card=c, kind="spend", amount=D("100"), date=d)
        self.assertEqual(sv.waiver_for(c, date(2027, 6, 5), date(2027, 2, 1)).count, 2)
        c = self.fee(waive_window="fee")
        self.assertEqual(sv.waive_days(c, date(2027, 6, 5)), (date(2026, 6, 5), date(2027, 6, 4)))


class AutoDebitTests(Base):
    def setUp(self):
        super().setUp()
        self.bank = Wallet.objects.create(user=self.me, name="DBBL", kind="bank", opening_balance=D("50000"), opening_date=date(2026, 1, 1))
        Card.objects.filter(pk=self.card.pk).update(auto_pay="full", auto_pay_wallet=self.bank)
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("30000"), date=date(2026, 11, 20))

    def test_written_down_once_on_the_pay_by_day(self):
        self.assertEqual(care.record_auto_pay(self.me, date(2026, 12, 20)), [])        # the day itself: not yet
        [e] = care.record_auto_pay(self.me, date(2026, 12, 21))
        self.assertEqual((e.kind, e.route, e.wallet, e.amount, e.date), ("pay", "direct", self.bank, D("30000"), date(2026, 12, 20)))
        self.card.refresh_from_db()
        self.assertEqual([b.status for b in sv.card_state(self.card, date(2026, 12, 21)).bills][-1], sv.PAID)
        e.delete()                                                                    # the bank didn't take it: never again
        self.assertEqual(care.record_auto_pay(self.me, date(2026, 12, 21)), [])

    def test_too_little_there_or_turned_off_writes_nothing(self):
        Wallet.objects.filter(pk=self.bank.pk).update(opening_balance=D("100"))
        self.assertEqual(care.record_auto_pay(self.me, date(2026, 12, 21)), [])
        Wallet.objects.filter(pk=self.bank.pk).update(opening_balance=D("50000"))
        self.assertEqual(care.record_auto_pay(self.me, date(2026, 12, 31)), [])        # too long ago
        Card.objects.filter(pk=self.card.pk).update(auto_pay_write=False)
        self.assertEqual(care.record_auto_pay(self.me, date(2026, 12, 21)), [])

    def test_only_the_minimum(self):
        Card.objects.filter(pk=self.card.pk).update(auto_pay="min")
        [e] = care.record_auto_pay(self.me, date(2026, 12, 21))
        self.assertEqual(e.amount, D("1500"))

    def test_turning_it_on_leaves_older_bills_alone(self):
        self.card.refresh_from_db()
        care.start_auto_pay(self.card, date(2026, 12, 21))
        self.assertEqual(care.record_auto_pay(self.me, date(2026, 12, 21)), [])

    def test_from_the_worker_with_a_word_in_the_bell(self):
        from apps.core import jobs
        from apps.notifications.models import Notification

        jobs.keep_records(date(2026, 12, 21))
        n = Notification.objects.get(user=self.me, key__startswith="autopay:")
        self.assertIn("Auto-debit entered: ৳30,000 to City Visa", n.title)
        jobs.keep_records(date(2026, 12, 21))
        self.assertEqual(CardEntry.objects.filter(card=self.card, kind="pay").count(), 1)

    def test_a_page_does_it_without_the_worker(self):
        with mock.patch("apps.cards.views._today", return_value=date(2026, 12, 21)):
            self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), "Auto-debit entered")
        self.assertEqual(CardEntry.objects.filter(card=self.card, kind="pay").count(), 1)


class SubscriptionTests(Base):
    TODAY = date(2026, 12, 10)

    def rep(self, name, **kw):
        return CardRepeat.objects.create(card=self.card, name=name, amount=D("500"), day=15, start=date(2026, 9, 15), **kw)

    def charge(self, rep, day, seen=False):
        return CardEntry.objects.create(card=self.card, kind="spend", amount=rep.amount, date=day, repeat=rep, on_statement=seen)

    def test_a_trial_that_became_paid(self):
        r = self.rep("Canva", trial_until=date(2026, 12, 1))
        self.assertEqual(self.alerts("paidnow:", self.TODAY), [])
        self.charge(r, date(2026, 12, 5))
        [a] = self.alerts("paidnow:", self.TODAY)
        self.assertIn("Canva is paid now", a.title)

    def test_not_on_the_statement_twice(self):
        gone, live = self.rep("Old gym"), self.rep("Netflix")
        for day in (date(2026, 10, 15), date(2026, 11, 15)):
            self.charge(gone, day)
            self.charge(live, day, seen=True)
        [a] = self.alerts("unseen:", self.TODAY)
        self.assertIn("Old gym", a.title)
        CardEntry.objects.filter(repeat=live, date=date(2026, 10, 15)).update(on_statement=False)     # that bill wasn't gone through
        self.assertEqual(self.alerts("unseen:", self.TODAY), [])
