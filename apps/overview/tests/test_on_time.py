"""Who pays on time (overview/on_time.py): what counts as a time for each kind of person, and what's said of them."""
from datetime import datetime, time, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.cards.models import AddonCard, AddonSettle, BillCovers, Card, CardEntry, EntryKind, Merchant, MerchantReturn
from apps.core.contact import What
from apps.debtors.models import Debtor, DebtorContact, Transaction
from apps.overview.on_time import scores, stays
from apps.plans.models import InstallmentPlan
from apps.plans.services import add_months


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("lender", password="pw-lender-1", email="lender@example.com")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.now = timezone.now()

    def day(self, n):
        return self.today + timedelta(days=n)

    def debtor(self, name="Rahim", **more):
        return Debtor.objects.create(user=self.user, name=name, **more)

    def move(self, who, kind, amount, n):
        t = Transaction.objects.create(debtor=who, transaction_type=kind, amount=D(amount), date=self.day(n))
        Transaction.objects.filter(pk=t.pk).update(created_at=self.now + timedelta(days=n, minutes=1))

    def lent(self, who, amount, n):
        self.move(who, Transaction.LEND, amount, n)

    def back(self, who, amount, n):
        self.move(who, Transaction.RECEIVE, amount, n)

    def said(self, who, made, day, amount=1000):
        DebtorContact.objects.create(person=who, what=What.PROMISED, date=self.day(made), day=self.day(day), amount=D(amount), created_at=self.now + timedelta(days=made))

    def one(self, kind="debtor"):
        s, = scores(self.user, self.today, (kind,))
        return s


class StaysTests(TestCase):
    def test_the_oldest_money_is_settled_first(self):
        d = timezone.localdate()
        at = lambda n: d + timedelta(days=n)
        self.assertEqual(stays([(at(0), D(100)), (at(5), D(100))], [(at(10), D(150)), (at(20), D(50))]), [10, 15])
        self.assertEqual(stays([(at(0), D(100)), (at(5), D(100))], [(at(10), D(150))]), [10])
        self.assertEqual(stays([(at(0), D(100))], []), [])


class DebtorTests(Base):
    def test_days_they_gave(self):
        r = self.debtor()
        self.lent(r, 5000, -90)
        self.said(r, -60, -55), self.back(r, 1000, -56)          # kept
        self.said(r, -40, -35), self.back(r, 1000, -30)          # 5 days late
        self.said(r, -20, -15)                                   # nothing came
        self.said(r, -1, 6)                                      # still to come: neither way
        s = self.one()
        self.assertEqual([(m.ok, m.late, m.open) for m in s.marks], [(False, 0, True), (False, 5, False), (True, 0, False)])
        self.assertEqual((s.kept, s.times, s.level, s.left), (1, 3, "poor", D(3000)))
        self.assertEqual([m.words for m in s.marks], ["not yet", "5 days late", "on time"])

    def test_installments(self):
        r = self.debtor()
        self.lent(r, 3000, -100)
        InstallmentPlan.objects.create(user=self.user, debtor=r, amount=D(1000), start_date=self.day(-70), frequency="weekly")
        self.back(r, 1000, -70), self.back(r, 1000, -60)
        s = self.one()
        self.assertEqual([(m.ok, m.late) for m in reversed(s.marks)], [(True, 0), (False, 3), (False, 0)])
        self.assertEqual(s.marks[0].words, "not yet")

    def test_only_a_due_date(self):
        a, b, c = self.debtor("A", due_date=self.day(-5)), self.debtor("B", due_date=self.day(-5)), self.debtor("C", due_date=self.day(5))
        for who in (a, b, c):
            self.lent(who, 100, -30)
        self.back(a, 100, -6)
        by = {s.person.name: s for s in scores(self.user, self.today, ("debtor",))}
        self.assertEqual({k: [m.ok for m in s.marks] for k, s in by.items()}, {"A": [True], "B": [False], "C": []})
        self.assertEqual({s.level for s in by.values()}, {"early"})             # once is too early to say

    def test_how_long_it_stays(self):
        r = self.debtor()
        self.lent(r, 100, -100), self.back(r, 100, -90), self.lent(r, 100, -50), self.back(r, 100, -30)
        s = self.one()
        self.assertEqual((s.usual, s.usual_words, s.left), (15, "Usually gives it back in 15 days", D(0)))

    def test_too_long_ago_no_longer_counts(self):
        r = self.debtor()
        self.lent(r, 5000, -900)
        self.said(r, -850, -840)
        self.assertEqual(self.one().marks, [])


class MerchantTests(Base):
    def setUp(self):
        super().setUp()
        self.card = Card.objects.create(user=self.user, name="EBL", statement_day=5, due_day=25, limit=D(500000), opening_date=self.day(-200), bill_covers=BillCovers.DAY_BEFORE)
        self.shop = Merchant.objects.create(user=self.user, name="Karim Traders")

    def give(self, n, said, missed=0):
        at = timezone.make_aware(datetime.combine(self.day(said), time(18)))
        CardEntry.objects.create(card=self.card, kind=EntryKind.MERCHANT, merchant=self.shop, amount=D(1000), fee=D(0), date=self.day(n), back_at=at, back_missed=missed)

    def test_times_they_gave(self):
        self.give(-40, -38), MerchantReturn.objects.create(merchant=self.shop, amount=D(1000), date=self.day(-38))
        self.give(-20, -18, missed=1), MerchantReturn.objects.create(merchant=self.shop, amount=D(1000), date=self.day(-15))
        self.give(-3, -1)
        self.give(0, 3)
        s = self.one("merchant")
        self.assertEqual((s.kept, s.times, s.left), (1, 4, D(2000)))
        self.assertEqual(sorted(m.late for m in s.marks), [0, 0, 0, 3])
        form = self.client.get(reverse("card_entry_new", args=["merchant"]))                 # said before you pay them more
        self.assertEqual(form.context["guide"]["merchants"][str(self.shop.pk)]["past"], "Often late · On time 1 of 4 times")


class FamilyTests(Base):
    def test_a_month_paid_back_soon_after_it_ended(self):
        ServerSettings.objects.update_or_create(pk=1, defaults={"on_time_days": 10})
        this = self.today.replace(day=1)
        card = Card.objects.create(user=self.user, name="EBL", statement_day=5, due_day=25, limit=D(500000), opening_date=add_months(this, -8), bill_covers=BillCovers.DAY_BEFORE)
        rina = AddonCard.objects.create(card=card, name="Rina")
        for back, paid in ((4, 5), (3, 20), (2, None), (0, None)):
            m = add_months(this, -back)
            CardEntry.objects.create(card=card, kind=EntryKind.SPEND, amount=D(500), date=m, holder=rina)
            if paid:
                AddonSettle.objects.create(addon=rina, month=m, amount=D(500), date=add_months(m, 1) + timedelta(days=paid - 1))
        s = self.one("family")
        self.assertEqual([(m.ok, m.late, m.open) for m in s.marks], [(False, 0, True), (False, 10, False), (True, 0, False)])
        self.assertEqual((s.usual, s.left), (12, D(1000)))
        self.assertIn("after the month ends", s.usual_words)
        AddonCard.objects.update(pays_back=False)
        self.assertEqual(scores(self.user, self.today), [])


class HowYouPayTests(Base):
    """The same the other way round (/people/on-time/me/)."""

    def setUp(self):
        super().setUp()
        self.url = reverse("people_on_time_me")

    def test_creditors_and_shops(self):
        from apps.creditors.models import Creditor, CreditorContact, Transaction as CT
        from apps.shops.models import Shop, Transaction as ST

        c = Creditor.objects.create(user=self.user, name="Karim")
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(3000), date=self.day(-60))
        for made, day, paid in ((-50, -40, -42), (-30, -20, -14)):
            CreditorContact.objects.create(person=c, what=What.PROMISED, date=self.day(made), day=self.day(day), amount=D(1000), created_at=self.now + timedelta(days=made))
            t = CT.objects.create(creditor=c, transaction_type=CT.REPAY, amount=D(1000), date=self.day(paid))
            CT.objects.filter(pk=t.pk).update(created_at=self.now + timedelta(days=paid))
        shop = Shop.objects.create(user=self.user, name="Mama Store", due_date=self.day(-5))
        ST.objects.create(shop=shop, transaction_type=ST.PURCHASE, amount=D(500), date=self.day(-20))
        r = self.client.get(self.url)
        by = {s.person.name: s for s in r.context["rows"]}
        self.assertEqual([(m.ok, m.late, m.what) for m in by["Karim"].marks], [(False, 6, "the day you gave"), (True, 0, "the day you gave")])
        self.assertEqual([m.open for m in by["Mama Store"].marks], [True])
        self.assertEqual((r.context["times"], r.context["kept"], r.context["run"], r.context["pct"]), (3, 1, 0, 33))
        self.assertContains(r, "you owe ৳1,000 now")
        self.assertEqual(scores(self.user, self.today), [])                              # nobody owes you

    def test_card_bills(self):
        from apps.cards import services as sv

        card = Card.objects.create(user=self.user, name="EBL", statement_day=5, due_day=25, limit=D(500000), opening_date=self.day(-200), bill_covers=BillCovers.DAY_BEFORE)
        CardEntry.objects.create(card=card, kind=EntryKind.SPEND, amount=D(900), date=self.day(-150))
        CardEntry.objects.create(card=card, kind=EntryKind.CHARGE, charge_type="late", amount=D(575), date=self.day(-60))
        st, = sv.states(self.user, self.today)
        record = sv.pay_record([st], self.today, days=730)
        s = self.one("card")
        self.assertEqual((s.times, s.kept), (record.total, record.on_time))
        self.assertGreater(s.times, 2)
        r = self.client.get(self.url)
        self.assertContains(r, "Late fees and card interest cost you ৳575 in 2 years.")
        self.assertContains(r, "not paid")
        self.assertContains(self.client.get(reverse("card_detail", args=[card.pk])), self.url)

    def test_nothing_yet_and_the_way_there(self):
        self.assertContains(self.client.get(self.url), "Nothing to count yet")
        self.assertContains(self.client.get(reverse("people_on_time")), self.url)
        self.assertContains(self.client.get(reverse("creditor_list")), self.url)


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.url = reverse("people_on_time")

    def people(self):
        good, poor = self.debtor("Good"), self.debtor("Poor")
        for who, came in ((good, True), (poor, False)):
            self.lent(who, 5000, -90)
            for n in (-60, -40, -20):
                self.said(who, n, n + 5)
                if came:
                    self.back(who, 1000, n + 3)
        return good, poor

    def test_side_by_side_the_best_first(self):
        self.people()
        r = self.client.get(self.url)
        self.assertEqual([(s.person.name, s.level, s.pct) for s in r.context["rows"]], [("Good", "good", 100), ("Poor", "poor", 0)])
        self.assertContains(r, "৳5,000 of your money is with 1 person who is often late.")
        self.assertEqual([s.person.name for s in self.client.get(self.url + "?show=poor").context["rows"]], ["Poor"])
        self.assertEqual(len(self.client.get(self.url + "?show=junk").context["rows"]), 2)

    def test_where_you_lend_again(self):
        good, poor = self.people()
        self.assertContains(self.client.get(reverse("debtor_detail", args=[poor.pk])), "Often late")
        self.assertContains(self.client.get(reverse("debtor_detail", args=[good.pk])), "On time 3 of 3 times")
        self.assertContains(self.client.get(reverse("pick", args=["lend"])), "Often late")

    def test_nobody_yet(self):
        self.assertContains(self.client.get(self.url), "Nobody to compare yet")

    def test_only_yours_and_signed_in(self):
        self.people()
        self.client.force_login(User.objects.create_user("other"))
        self.assertEqual(self.client.get(self.url).context["rows"], [])
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_found_from_other_pages(self):
        self.assertContains(self.client.get(reverse("people_remind")), self.url)
        self.assertContains(self.client.get(reverse("debtor_list")), self.url)
        self.assertContains(self.client.get(reverse("card_merchants")), self.url)
