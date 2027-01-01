from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.contributors.gifts import rows_of
from apps.contributors.models import Contribution, Contributor, Gift, GiftPerson
from apps.expense.models import Expense
from apps.trash.models import DeletedItem
from apps.wallets.models import Wallet
from apps.wallets.services import balances


class GiftTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", password="p")
        self.client.force_login(self.user)
        self.cash = Wallet.objects.create(user=self.user, name="Cash", opening_balance=10000, opening_date=date(2026, 1, 1))

    def give(self, **kw):
        data = {"way": "GAVE", "who": "Rahim", "kind": "MONEY", "amount": "2000", "occasion": "WEDDING", "event": "", "date": "2026-08-01", **kw}
        return self.client.post(reverse("gift_new"), data)

    def test_the_book_says_who_gave_more(self):
        self.assertContains(self.client.get(reverse("gift_book")), "Invited to a wedding?")
        self.give()
        self.give(way="GOT", who="rahim ", amount="5000", event="Our wedding", date="2025-03-05")
        self.give(way="GOT", who="Karim", kind="THING", thing="A sari", amount="")
        self.assertEqual(GiftPerson.objects.count(), 2)                      # whatever the capitals
        rows = {r.person.name: r for r in rows_of(self.user)}
        self.assertEqual((rows["Rahim"].gave, rows["Rahim"].got, rows["Rahim"].net), (2000, 5000, 3000))
        self.assertEqual((rows["Karim"].net, rows["Karim"].got_things), (0, ["A sari"]))
        self.assertEqual([r.person.name for r in self.client.get(reverse("gift_book") + "?show=back").context["rows"]], ["Rahim"])
        r = self.client.get(reverse("gift_person", args=[rows["Rahim"].person.pk]))
        self.assertContains(r, "They gave you more")
        self.assertContains(r, "৳3,000")
        self.assertEqual((Expense.objects.count(), Contribution.objects.count()), (0, 0))       # a note to remember, unless asked

    def test_what_they_gave_last_time_is_said(self):
        self.give(way="GOT", amount="1500.50", event="Our wedding", date="2025-03-05")
        known = self.client.get(reverse("gift_new")).context["known"]["rahim"]
        self.assertEqual(known["said"], "Last time they gave you ৳1,500.50: Our wedding, 5 Mar 2025.")
        self.assertEqual(known["amount"], "1500.5")

    def test_what_is_missing(self):
        self.assertContains(self.give(amount=""), "How much was it?")
        self.assertContains(self.give(kind="THING", thing=""), "What was it?")
        self.assertContains(self.give(kind="THING", thing="A sari", amount="", books="on"), "A price is needed")
        self.assertEqual(Gift.objects.count(), 0)

    def test_in_your_books_too(self):
        self.give(books="on", wallet=self.cash.pk)
        g = Gift.objects.get()
        self.assertEqual((g.expense.amount, g.expense.note, balances(self.user)[self.cash.pk]), (2000, "Gift for Wedding (Rahim)", 8000))
        url, data = reverse("gift_edit", args=[g.pk]), {"way": "GAVE", "who": "Rahim", "kind": "MONEY", "amount": "3000", "occasion": "WEDDING", "date": "2026-08-01"}
        self.client.post(url, {**data, "books": "on", "wallet": self.cash.pk})
        self.assertEqual((Expense.objects.get().amount, balances(self.user)[self.cash.pk]), (3000, 7000))
        self.client.post(url, {**data, "way": "GOT", "books": "on", "wallet": self.cash.pk})      # it was the other way round
        self.assertEqual((Expense.objects.count(), Contribution.objects.get().contributor.name, balances(self.user)[self.cash.pk]), (0, "Rahim", 13000))
        self.client.post(url, data)
        g.refresh_from_db()
        self.assertEqual((Contribution.objects.count(), g.contribution, balances(self.user)[self.cash.pk]), (0, None, 10000))

    def test_a_contributor_you_have_is_the_same_person(self):
        c = Contributor.objects.create(user=self.user, name="RAHIM", phone="017")
        self.give(way="GOT", books="on")
        self.assertEqual(Contribution.objects.get().contributor, c)
        self.assertEqual(GiftPerson.objects.get().phone, "017")

    def test_many_envelopes_from_one_day(self):
        r = self.give(way="GOT", event="Our wedding", books="on", wallet=self.cash.pk, again="1")
        form = self.client.get(r.url).context["form"]
        self.assertEqual([str(form[n].value()) for n in ("way", "event", "date", "books", "wallet")], ["GOT", "Our wedding", "2026-08-01", "True", str(self.cash.pk)])
        self.assertFalse(form["who"].value() or form["amount"].value())
        self.give(way="GOT", who="Karim", amount="1000", event="our wedding")
        r = self.client.get(reverse("gift_event") + "?name=OUR wedding")
        self.assertEqual((r.context["e"].got, r.context["e"].people_n), (Decimal(3000), 2))
        for fmt in ("xlsx", "pdf"):
            self.assertEqual(self.client.get(reverse("gift_event") + f"?name=Our wedding&export={fmt}").status_code, 200)
            self.assertEqual(self.client.get(reverse("gift_book") + f"?export={fmt}").status_code, 200)
        self.assertRedirects(self.client.get(reverse("gift_event") + "?name=nothing"), reverse("gift_book"))

    def test_delete_takes_the_record_and_undo_brings_both(self):
        self.give(books="on", wallet=self.cash.pk)
        self.client.post(reverse("gift_delete", args=[Gift.objects.get().pk]))
        self.assertEqual((Gift.objects.count(), Expense.objects.count()), (0, 0))
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(Gift.objects.get().expense, Expense.objects.get())
        p = GiftPerson.objects.get()
        self.client.post(reverse("gift_person_delete", args=[p.pk]))
        self.assertEqual((GiftPerson.objects.count(), Expense.objects.count()), (0, 0))

    def test_a_name_twice_is_refused(self):
        self.give()
        self.give(who="Karim")
        p = GiftPerson.objects.get(name="Karim")
        r = self.client.post(reverse("gift_person_edit", args=[p.pk]), {"name": "rahim"})
        self.assertContains(r, "in the book already")

    def test_nobody_elses(self):
        self.give()
        g = Gift.objects.get()
        self.client.force_login(User.objects.create_user("x", password="p"))
        for name, pk in (("gift_edit", g.pk), ("gift_person", g.person_id), ("gift_person_edit", g.person_id)):
            self.assertEqual(self.client.get(reverse(name, args=[pk])).status_code, 404)
        for name, pk in (("gift_delete", g.pk), ("gift_person_delete", g.person_id)):
            self.assertEqual(self.client.post(reverse(name, args=[pk])).status_code, 404)
        self.give()
        self.assertEqual(GiftPerson.objects.count(), 2)
