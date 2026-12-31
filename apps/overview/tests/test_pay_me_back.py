"""When will they pay me back? (pay_me_back.py): the likely day for each debtor, from how they've paid so far."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.contact import What
from apps.debtors.models import Debtor, Transaction as DT
from apps.plans.models import InstallmentPlan
from apps.plans.services import add_months

from ..pay_me_back import by_month, mini, rows_for


class PayMeBackTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.url = reverse("pay_me_back")

    def ago(self, days):
        return self.today - timedelta(days=days)

    def lent(self, name, *moves, **more):
        """`moves`: (days ago, +lent or −back)."""
        d = Debtor.objects.create(user=self.me, name=name, **more)
        for days, amount in moves:
            DT.objects.create(debtor=d, transaction_type=DT.LEND if amount > 0 else DT.RECEIVE, amount=abs(D(amount)), date=self.ago(days))
        return d

    def row(self, name):
        return next(r for r in rows_for(self.me, self.today) if r.person.name == name)

    def test_nobody(self):
        self.lent("Clear", (20, 500), (10, -500))
        self.lent("Aside", (20, 500), is_active=False)
        self.assertContains(self.client.get(self.url), "Nobody owes you anything")
        self.assertIsNone(mini(self.me))
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_the_day_they_gave_else_the_due_date(self):
        d = self.lent("Karim", (20, 900), due_date=self.today + timedelta(days=9))
        r = self.row("Karim")
        self.assertEqual((r.how, r.done, r.late, r.after), ("day", self.today + timedelta(days=9), False, False))
        self.assertTrue(r.why.startswith("Due "))
        d.contacts.create(what=What.PROMISED, day=self.today + timedelta(days=15), amount=900)
        r = self.row("Karim")
        self.assertEqual(r.done, self.today + timedelta(days=15))
        self.assertTrue(r.why.startswith("They said "))

    def test_moved_by_how_late_they_usually_are(self):
        d = self.lent("Late", (200, 3000), (110, -1000), (50, -1000), due_date=self.today + timedelta(days=9))
        for said, made in ((120, 130), (60, 70)):                    # each came 10 days after the day they gave
            c = d.contacts.create(what=What.PROMISED, day=self.ago(said), amount=1000, date=self.ago(made))
            type(c).objects.filter(pk=c.pk).update(created_at=timezone.now() - timedelta(days=made))
        for t, days in zip(DT.objects.filter(transaction_type=DT.RECEIVE).order_by("date"), (110, 50)):
            DT.objects.filter(pk=t.pk).update(created_at=timezone.now() - timedelta(days=days))
        r = self.row("Late")
        self.assertEqual(r.done, self.today + timedelta(days=19))
        self.assertIn("usually 10 days late", r.why)

    def test_a_slower_pace_is_believed_over_the_day(self):
        self.lent("Slow", (100, 20000), (70, -1000), (40, -1000), (10, -1000), due_date=self.today + timedelta(days=9))
        r = self.row("Slow")
        self.assertEqual(r.how, "pace")
        self.assertTrue(r.after)
        self.assertEqual(sum(a for _d, a in r.parts), 17000)

    def test_as_long_as_it_usually_stays(self):
        self.lent("Tuhin", (300, 5000), (280, -5000), (200, 4000), (180, -4000), (6, 6000))
        r = self.row("Tuhin")
        self.assertEqual((r.how, r.done), ("usual", self.ago(6) + timedelta(days=20)))
        self.assertIn("in 20 days", r.why)

    def test_bit_by_bit(self):
        self.lent("Rahim", (61, 10000), (40, -2000), (9, -2000))
        r = self.row("Rahim")
        self.assertEqual((r.how, r.parts[0][0]), ("pace", add_months(self.today, 1)))
        self.assertEqual(sum(a for _d, a in r.parts), 6000)
        self.assertIn("a month", r.why)

    def test_a_pace_that_never_ends(self):
        self.lent("Forever", (170, 900000), (90, -100), (20, -100))
        r = self.row("Forever")
        self.assertTrue(r.slow)
        self.assertIsNone(r.done)
        self.assertContains(self.client.get(self.url), "over 5 years at this pace")

    def test_installments_and_a_missed_one_comes_with_the_next(self):
        start = add_months(self.today, -1)
        d = self.lent("Kisti", (45, 9000))
        InstallmentPlan.objects.create(user=self.me, debtor=d, amount=D(3000), start_date=start)
        r = self.row("Kisti")
        self.assertEqual((r.how, [a for _d, a in r.parts]), ("plan", [3000, 3000, 3000]))
        self.assertTrue(all(day >= self.today for day, _a in r.parts))
        self.assertEqual(r.parts[0][0], r.parts[1][0])

    def test_no_telling(self):
        self.lent("Quiet", (90, 700))
        self.lent("Gone", (90, 800), due_date=self.ago(30))
        self.assertEqual((self.row("Quiet").parts, self.row("Quiet").how), ([], "none"))
        self.assertIn("Ask them for a new one", self.row("Gone").why)
        m = mini(self.me)
        self.assertEqual((m["last"], m["unknown"], m["all"]), (None, 2, False))
        self.assertContains(self.client.get(self.url), "no telling when yet")

    def test_a_day_for_a_part_of_it(self):
        d = self.lent("Part", (61, 10000), (40, -2000), (9, -2000))
        d.contacts.create(what=What.PROMISED, day=self.today + timedelta(days=3), amount=1000)
        r = self.row("Part")
        self.assertEqual(r.parts[0], (self.today + timedelta(days=3), 1000))
        self.assertEqual(sum(a for _d, a in r.parts), 6000)

    def test_the_page_the_overview_and_the_plan_of_what_i_owe(self):
        from apps.creditors.models import Creditor, Transaction as CT

        day = add_months(self.today, 1)
        d = self.lent("Karim", (20, 9000), due_date=day, phone="01710000000")
        other = User.objects.create_user("other", password="pw-12345!")
        DT.objects.create(debtor=Debtor.objects.create(user=other, name="Stranger"), transaction_type=DT.LEND, amount=5, date=self.today)
        page = self.client.get(self.url + "?say=bn")
        self.assertContains(page, "Karim")
        self.assertContains(page, "wa.me/8801710000000")
        self.assertContains(page, reverse("people_promise", args=["debtor", d.pk]))
        self.assertNotContains(page, "Stranger")
        self.assertContains(self.client.get(reverse("debtor_dashboard")), "All of it should be back by")
        self.assertEqual(by_month(self.me), {day.replace(day=1): 9000})
        c = Creditor.objects.create(user=self.me, name="Salam")
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(12000), date=self.ago(60))
        page = self.client.post(reverse("pay_back_save"), {"monthly": "1000"}, follow=True)
        self.assertEqual(page.context["debtors"], {"months": 9, "sum": 9000})
        self.assertContains(page, "Pass on what debtors give back: clear 9 months sooner")

    def test_in_bangla(self):
        self.lent("Karim", (20, 900))
        self.client.cookies["django_language"] = "bn"
        self.assertContains(self.client.get(self.url), "কবে ফেরত পাব?")
