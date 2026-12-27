"""Asking the database once per page (core/once.py): never past a change, and nothing kept between pages."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.wallets.services import balances

from ..once import once, page


class OnceTests(TestCase):
    def setUp(self):
        self.asked = 0

    def ask(self):
        self.asked += 1
        return self.asked

    def test_outside_a_page_every_call_asks(self):
        self.assertEqual([once("k", self.ask), once("k", self.ask)], [1, 2])

    def test_on_a_page_it_asks_once(self):
        with page():
            self.assertEqual([once("k", self.ask), once("k", self.ask), once("other", self.ask)], [1, 1, 2])
        with page():
            self.assertEqual(once("k", self.ask), 3)              # the next page asks again

    def test_a_change_forgets_and_a_read_does_not(self):
        with page():
            once("k", self.ask)
            User.objects.count()
            self.assertEqual(once("k", self.ask), 1)
            u = User.objects.create_user("a", "a@example.com", "Str0ng-pass-123")
            self.assertEqual(once("k", self.ask), 2)
            User.objects.filter(pk=u.pk).update(first_name="B")
            self.assertEqual(once("k", self.ask), 3)
            u.delete()
            self.assertEqual(once("k", self.ask), 4)

    def test_nothing_and_no_are_answers_too(self):
        with page():
            self.assertIsNone(once("none", lambda: self.ask() and None))
            self.assertIsNone(once("none", lambda: self.ask() and None))
        self.assertEqual(self.asked, 1)

    def test_a_page_that_fails_leaves_nothing_behind(self):
        with self.assertRaises(ValueError), page():
            once("k", self.ask)
            raise ValueError
        self.assertEqual(once("k", self.ask), 2)

    def test_the_real_figures_follow_a_change_on_the_same_page(self):
        from apps.wallets.models import Wallet

        me = User.objects.create_user("me", "me@example.com", "Str0ng-pass-123")
        with page():
            self.assertEqual(sum(balances(me).values(), D(0)), D(0))
            w = Wallet.objects.create(user=me, name="Cash box", opening_balance=D("500"))
            self.assertEqual(balances(me)[w.pk], D("500"))
            balances(me)[w.pk] = D("1")                            # what somebody does with their copy is their own business
            self.assertEqual(balances(me)[w.pk], D("500"))
            s = ServerSettings.current()
            s.save()
            self.assertEqual(ServerSettings.current().pk, s.pk)

    def test_people_never_share_an_answer(self):
        from apps.wallets.models import Wallet

        a, b = (User.objects.create_user(n, f"{n}@example.com", "Str0ng-pass-123") for n in ("a", "b"))
        Wallet.objects.create(user=a, name="A", opening_balance=D("7"))
        with page():
            self.assertEqual(sum(balances(a).values()), D("7"))
            self.assertEqual(sum(balances(b).values(), D(0)), D(0))


class ReturnAddressTests(TestCase):
    """The small forms in the menus send people back to `next`: it's an address or nothing, on every page."""

    def test_next_is_an_address(self):
        import re

        from apps.core import page_bar as pb

        self.client.force_login(User.objects.create_superuser("me", "me@example.com", "Str0ng-pass-123"))
        urls = [p.url for area in pb.areas().values() for _t, pages in area.grouped() for p in pages if area.key != "farm"]
        for url in (*urls, reverse("home"), reverse("wallet_list")):
            html = self.client.get(url, follow=True).content.decode()
            for tag in re.findall(r"<input[^>]*name=\"next\"[^>]*>", html):
                value = re.search(r'value="([^"]*)"', tag)
                with self.subTest(url=url, tag=tag[:200]):
                    self.assertTrue(value is None or value[1] == "" or value[1].startswith("/"))
