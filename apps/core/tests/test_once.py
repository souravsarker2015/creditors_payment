"""Asking the database once per page (core/once.py): never past a change, and nothing kept between pages."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.wallets.services import balances

from ..once import once, page, rows_of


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


class RowsTests(TestCase):
    """What belongs to a card, read once per page (rows_of)."""

    def setUp(self):
        from django.utils import timezone

        from apps.cards.models import Card, CardEntry

        self.today = timezone.localdate()
        self.me = User.objects.create_user("me", "me@example.com", "Str0ng-pass-123")
        self.card = Card.objects.create(user=self.me, name="City Visa", statement_day=5, due_day=25, limit=D("100000"), opening_date=self.today)
        self.Entry = CardEntry
        self.spend("100")

    def spend(self, amount):
        return self.Entry.objects.create(card=self.card, kind="spend", amount=D(amount), date=self.today)

    def test_a_list_of_your_own_and_never_past_a_change(self):
        with page():
            rows = rows_of(self.card, "entries", self.card.entries.all)
            with self.assertNumQueries(0):
                again = rows_of(self.card, "entries", self.card.entries.all)
            rows.clear()                                                   # somebody's own list
            self.assertEqual(len(again), 1)
            self.assertEqual(len(rows_of(self.card, "entries", self.card.entries.all)), 1)
            self.spend("50")
            self.assertEqual(len(rows_of(self.card, "entries", self.card.entries.all)), 2)

    def test_the_same_card_read_twice_keeps_its_own_rows(self):
        from apps.cards.models import Card

        with page():
            other = Card.objects.get(pk=self.card.pk)
            other.limit = D("1")                                           # tried out, not saved
            for c in (self.card, other):
                self.assertIs(rows_of(c, "entries", c.entries.all)[0].card, c)

    def test_what_a_card_owes_follows_a_record_added_on_the_same_page(self):
        from apps.cards.services import card_state

        with page():
            self.assertEqual(card_state(self.card, self.today).owed, D("100"))
            self.spend("40")
            self.assertEqual(card_state(self.card, self.today).owed, D("140"))


class IconTests(TestCase):
    """Icons come from a dictionary (core/icons.py) made of the drawings in icon_set.html."""

    def test_each_is_what_the_drawing_file_shows(self):
        from django.template.loader import render_to_string

        from ..icons import table

        self.assertGreater(len(table()), 130)
        for name in ("plus", "search", "music", "no-such-icon", ""):
            for a, b in (("partials/icon.html", "partials/icon_set.html"), ("business/partials/icon.html", "business/partials/icon_set.html")):
                with self.subTest(name=name, file=a):
                    self.assertHTMLEqual(render_to_string(a, {"name": name}), render_to_string(b, {"name": name}))
        self.assertIn("<svg", render_to_string("business/partials/icon.html", {"name": "fish"}))
        self.assertNotIn("fish", table())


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
