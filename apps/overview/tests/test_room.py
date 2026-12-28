"""Is the money there? (overview/room.py): what can leave the wallets on a day, with everything due after it still covered."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT
from apps.overview.room import AHEAD, room
from apps.wallets.models import Wallet


class RoomTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("me", password="pw-me-1")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        ServerSettings.objects.update_or_create(pk=1, defaults={"room_days": 14})
        self.cash = Wallet.objects.create(user=self.user, name="Cash", opening_balance=D(10000))
        self.karim = self.owe("Karim", 4000, 5)

    def day(self, n):
        return self.today + timedelta(days=n)

    def owe(self, name, amount, due):
        c = Creditor.objects.create(user=self.user, name=name, due_date=self.day(due))
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(amount), date=self.day(-30))
        return c

    def test_what_is_due_soon_is_kept_aside(self):
        r = room(self.user, self.today)
        self.assertEqual(len(r["free"]), AHEAD + 1)
        self.assertEqual({r["free"][n] for n in (0, 5, 40)}, {D(6000)})
        self.assertEqual((r["now"], r["after"], r["why"]["name"], r["why"]["amount"]), (D(10000), 14, "Karim", D(4000)))

    def test_only_as_far_as_the_admin_looks(self):
        self.owe("Salam", 3000, 20)
        r = room(self.user, self.today)
        self.assertEqual((r["free"][0], r["free"][5], r["free"][6]), (D(6000), D(6000), D(3000)))         # day 20 is within 14 days from day 6
        ServerSettings.objects.update(room_days=30)
        self.assertEqual(room(self.user, self.today)["free"][0], D(3000))

    def test_money_that_comes_counts_from_its_day(self):
        d = Debtor.objects.create(user=self.user, name="Rahim", due_date=self.day(8))
        DT.objects.create(debtor=d, transaction_type=DT.LEND, amount=D(5000), date=self.day(-3))
        r = room(self.user, self.today)
        self.assertEqual((r["free"][0], r["free"][7], r["free"][8]), (D(6000), D(6000), D(11000)))

    def test_what_you_pay_now_takes_the_place_of_what_is_due_to_them(self):
        r = room(self.user, self.today, reverse("creditor_detail", args=[self.karim.pk]))
        self.assertEqual((r["free"][0], r["why"]), (D(10000), None))
        self.assertEqual((r["line"][4], r["line"][5]), ([D(10000), D(0)], [D(10000), D(4000)]))           # only a part paid: the rest is still due on day 5

    def test_late_ones_count_today(self):
        self.owe("Late", 7000, -3)
        self.assertEqual(room(self.user, self.today)["free"][0], D(-1000))

    def test_asked_by_the_page(self):
        url = reverse("people_room")
        r = self.client.get(url, {"kind": "creditor", "pk": self.karim.pk}).json()
        self.assertEqual((r["tracked"], r["free"][0], r["days"][0], len(r["names"])), (True, 10000.0, self.today.isoformat(), AHEAD + 1))
        self.assertEqual(self.client.get(url).json()["free"][0], 6000.0)
        for junk in ({"kind": "nobody", "pk": "1"}, {"kind": "creditor", "pk": "x"}, {"kind": "creditor", "pk": "9" * 40}):
            self.assertEqual(self.client.get(url, junk).json()["free"][0], 6000.0)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_a_card_bill(self):
        """Paying a card's bill now: what's due on that card isn't counted twice, and the rest of it is still due after a part of it."""
        from apps.cards.models import Card, CardEntry

        last = self.today.replace(day=1) - timedelta(days=1)
        card = Card.objects.create(user=self.user, name="EBL", limit=D(50000), statement_day=last.day if last.day < 29 else 28, due_day=(self.today + timedelta(days=3)).day)
        CardEntry.objects.create(card=card, kind="spend", amount=D(2000), date=last - timedelta(days=5))
        url = reverse("people_room")
        other, own = (self.client.get(url, q).json() for q in ({}, {"kind": "card", "pk": card.pk}))
        self.assertGreaterEqual(own["free"][0] - other["free"][0], 2000)
        self.assertEqual(own["line"][0], [10000.0, 0.0])
        self.assertGreaterEqual(own["line"][-1][1], 2000)
        r = self.client.get(reverse("card_entry_new", args=["pay"]))
        self.assertContains(r, "data-room-card")
        self.assertNotContains(self.client.get(reverse("card_entry_new", args=["spend"])), "data-room-card")

    def test_nothing_is_said_without_wallets(self):
        Wallet.objects.all().delete()
        self.assertEqual(self.client.get(reverse("people_room")).json(), {"tracked": False})

    def test_where_its_said(self):
        r = self.client.get(reverse("creditor_detail", args=[self.karim.pk]))
        self.assertContains(r, 'data-room="REPAY"')
        self.assertContains(r, 'id="pb-room"')
        d = Debtor.objects.create(user=self.user, name="Rahim")
        r = self.client.get(reverse("debtor_detail", args=[d.pk]))
        self.assertContains(r, 'data-room="LEND"')
        self.assertContains(self.client.get(reverse("creditor_list")), 'id="pb-room"')
        self.assertNotContains(self.client.get(reverse("debtor_list")), 'id="pb-room"')       # their day, not yours
