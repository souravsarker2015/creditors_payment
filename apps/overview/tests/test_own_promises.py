"""The day you told a creditor or a shop you'd pay: saved with a tap like the days others give you, and you're reminded before it."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.core.contact import What
from apps.core.promises import open_for
from apps.creditors.models import Creditor, CreditorContact, Transaction as CT
from apps.notifications import services as bell
from apps.notifications.models import Notification
from apps.overview.upcoming import forecast
from apps.shops.models import Shop, ShopContact, Transaction as ST


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("payer", password="pw-payer-1", email="payer@example.com")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.karim = Creditor.objects.create(user=self.user, name="Karim", phone="01711000000", due_date=self.day(-10))
        CT.objects.create(creditor=self.karim, transaction_type=CT.BORROW, amount=D(5000), date=self.day(-30))
        self.shop = Shop.objects.create(user=self.user, name="Mama Store")
        ST.objects.create(shop=self.shop, transaction_type=ST.PURCHASE, amount=D(1200), date=self.day(-20))

    def day(self, n):
        return self.today + timedelta(days=n)

    def promise(self, kind, who, n, amount="", **more):
        return self.client.post(reverse("people_promise", args=[kind, who.pk]), {"day": self.day(n).isoformat(), "amount": amount, **more}, follow=True)

    def said(self, kind="creditor"):
        return open_for(self.user, kind, self.today).get((self.karim if kind == "creditor" else self.shop).pk)

    def move(self, n):
        for model in (CreditorContact, ShopContact):
            model.objects.filter(what=What.PROMISED).update(day=self.day(n), date=self.day(n - 5), created_at=timezone.now() - timedelta(days=5 - n))

    def pay(self, amount, n=0):
        return CT.objects.create(creditor=self.karim, transaction_type=CT.REPAY, amount=D(amount), date=self.day(n))


class SavingTests(Base):
    def test_a_creditor(self):
        r = self.promise("creditor", self.karim, 5)
        self.assertContains(r, "Noted: you pay Karim ৳5,000 on")
        self.assertContains(r, "You said you'll pay ৳5,000 on")
        p = self.said()
        self.assertEqual((p.day, p.left, p.mine), (self.day(5), D(5000), True))

    def test_a_shop_only_part(self):
        self.promise("shop", self.shop, 3, "700")
        self.assertEqual((self.said("shop").day, self.said("shop").left), (self.day(3), D(700)))
        self.assertIsNone(self.said())

    def test_never_more_than_you_owe_and_nothing_when_you_owe_nothing(self):
        self.promise("shop", self.shop, 3, "99999")
        self.assertEqual(self.said("shop").left, D(1200))
        self.pay(5000)
        self.assertContains(self.promise("creditor", self.karim, 3), "You don&#x27;t owe Karim anything now.")

    def test_taking_it_off(self):
        self.promise("creditor", self.karim, 5)
        r = self.client.post(reverse("people_promise", args=["creditor", self.karim.pk]), {"off": "1"}, follow=True)
        self.assertContains(r, "you have no day given to Karim now")
        self.assertIsNone(self.said())

    def test_only_yours_and_only_known_kinds(self):
        other = Shop.objects.create(user=User.objects.create_user("x"), name="Other")
        self.assertEqual(self.promise("shop", other, 1).status_code, 404)
        self.assertEqual(self.promise("wallet", other, 1).status_code, 404)

    def test_a_line_can_be_taken_out(self):
        self.promise("shop", self.shop, 3)
        self.client.post(reverse("people_contact_delete", args=["shop", ShopContact.objects.get().pk]))
        self.assertIsNone(self.said("shop"))

    def test_one_question_for_all_four_kinds(self):
        with self.assertNumQueries(1):
            open_for(self.user, "shop", self.today)


class CountsTests(Base):
    def test_not_late_until_that_day(self):
        url = reverse("creditor_list")
        self.assertEqual(self.client.get(url + "?due=late").context["totals"].count, 1)
        self.promise("creditor", self.karim, 5)
        self.assertEqual(self.client.get(url + "?due=late").context["totals"].count, 0)
        r = self.client.get(url)
        self.assertContains(r, "Which day will you pay?")
        self.assertContains(r, 'id="pb"', 1)
        self.move(-2)
        self.assertEqual(self.client.get(url + "?due=late").context["totals"].count, 1)

    def test_every_page_that_shows_it(self):
        self.promise("creditor", self.karim, 4), self.promise("shop", self.shop, 4)
        for n in (4, 0, -3):
            self.move(n)
            for name in ("dashboard", "shop_dashboard", "creditor_list", "shop_list", "people_remind"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, (name, n))
            self.assertEqual(self.client.get("/").status_code, 200)
            for name, who in (("creditor_detail", self.karim), ("shop_detail", self.shop)):
                r = self.client.get(reverse(name, args=[who.pk]))
                self.assertContains(r, 'class="card pb-said"')
                self.assertContains(r, 'id="contacts"')

    def test_the_message_says_the_same_day(self):
        from apps.core.nudges import you_owe

        self.promise("creditor", self.karim, 5)
        self.assertIn("I'll pay you ৳5,000 on", you_owe(self.karim, D(5000), promise=self.said()).text)
        self.move(0)
        self.assertIn("as I said, I'll pay you ৳5,000 today", you_owe(self.karim, D(5000), promise=self.said()).text)
        self.move(-1)
        self.assertIn("I'm late, sorry", you_owe(self.karim, D(5000), promise=self.said()).text)

    def test_the_forecast(self):
        self.promise("creditor", self.karim, 5, "2000")
        items = {(i.date, i.amount, i.kind) for i in forecast(self.user, self.today, 30).items}
        self.assertEqual(items, {(self.day(5), D(-2000), "mine")})
        Creditor.objects.update(due_date=self.day(20))
        items = {(i.date, i.amount, i.kind) for i in forecast(self.user, self.today, 30).items}
        self.assertEqual(items, {(self.day(5), D(-2000), "mine"), (self.day(20), D(-3000), "due")})

    def test_kept_or_not_on_their_page(self):
        now = timezone.now()
        CreditorContact.objects.create(person=self.karim, what=What.PROMISED, date=self.day(-20), day=self.day(-10), amount=D(1000), created_at=now - timedelta(days=20))
        tx = self.pay(1000, -12)
        CT.objects.filter(pk=tx.pk).update(created_at=now - timedelta(days=12))
        h = self.client.get(reverse("creditor_detail", args=[self.karim.pk])).context["history"]
        self.assertEqual((h.kept, h.promised), (1, 1))
        self.assertTrue(any("You kept your word" in str(f) for f in h.facts), h.facts)


class BellTests(Base):
    def bell(self):
        bell.scan(self.user, self.today)
        return [(n.title, n.body) for n in Notification.objects.filter(user=self.user, read_at__isnull=True, title__contains="You said")]

    def test_the_day_before_on_the_day_and_after(self):
        self.promise("creditor", self.karim, 3)
        self.assertEqual(self.bell(), [])
        self.move(1)
        (title, body), = self.bell()
        self.assertEqual(title, "You said you'd pay: Karim — ৳5,000")
        self.assertIn("That's tomorrow", body)
        self.move(0)
        (_t, body), = self.bell()
        self.assertIn("That's today, the day you gave them", body)
        self.move(-1)
        (_t, body), = self.bell()
        self.assertIn("Pay it, or tell them a new day", body)
        self.pay(5000)
        self.assertEqual(self.bell(), [])

    def test_told_again_on_the_day_itself(self):
        self.promise("shop", self.shop, 1)
        self.bell()
        Notification.objects.update(read_at=timezone.now())
        self.today = self.day(1)
        self.assertEqual(len(self.bell()), 1)

    def test_how_many_days_before_is_the_admins(self):
        ServerSettings.objects.update_or_create(pk=1, defaults={"promise_eve_days": 3})
        self.promise("creditor", self.karim, 3)
        (_t, body), = self.bell()
        self.assertIn("the day you gave them. Keep the money ready.", body)
        ServerSettings.objects.update(promise_eve_days=0)
        self.move(1)
        self.assertEqual(self.bell(), [])
