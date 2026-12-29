"""Your own serial numbers (core/serials.py): nothing changes until one is given; then the list and its files follow them."""
import io

import openpyxl
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.core import serials
from apps.creditors.models import Creditor, CreditorCategory, Transaction
from apps.debtors.models import Debtor
from apps.shops.models import Shop


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ser", password="pw")
        self.client.force_login(self.user)
        self.people = {}
        for name, amount in (("Asha", 100), ("Bimal", 300), ("Chitra", 200)):
            c = self.people[name] = Creditor.objects.create(user=self.user, name=name, category=CreditorCategory.objects.get_or_create(user=self.user, name="Friends")[0])
            Transaction.objects.create(creditor=c, transaction_type=Transaction.BORROW, amount=amount, date="2026-12-01")

    def order(self, **get):
        return [p.name for p in self.client.get(reverse("creditor_list"), get).context["page_obj"]]

    def sheet(self, **get):
        r = self.client.get(reverse("creditor_list"), {"export": "xlsx", **get})
        rows = list(openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        at = next(i for i, row in enumerate(rows) if row[0] == "#")
        return [(row[0], row[1]) for row in rows[at + 1:] if isinstance(row[0], int)], rows

    def give(self, **numbers):
        for name, n in numbers.items():
            Creditor.objects.filter(pk=self.people[name].pk).update(serial=n)

    def serials(self):
        return dict(Creditor.objects.filter(user=self.user).values_list("name", "serial"))


class ListTests(Base):
    def test_without_numbers_nothing_changes(self):
        before = self.order()
        r = self.client.get(reverse("creditor_list"))
        self.assertFalse(r.context["numbered"])
        self.assertNotIn("serial", [k for k, _name in r.context["sort_options"]])
        self.assertEqual([name for _n, name in self.sheet()[0]], before)
        self.assertEqual([n for n, _name in self.sheet()[0]], [1, 2, 3])

    def test_the_list_and_the_files_follow_the_numbers(self):
        self.give(Chitra=1, Asha=5)
        self.assertEqual(self.order(), ["Chitra", "Asha", "Bimal"])
        numbered, rows = self.sheet()
        self.assertEqual(numbered, [(1, "Chitra"), (5, "Asha"), (6, "Bimal")])
        self.assertTrue(any("My own order" in str(row[0]) for row in rows))
        self.assertEqual(self.client.get(reverse("creditor_list"), {"export": "pdf"})["Content-Type"], "application/pdf")

    def test_another_sort_still_works_and_then_it_counts(self):
        self.give(Chitra=1, Asha=5)
        self.assertEqual(self.sheet(sort="name")[0], [(1, "Asha"), (2, "Bimal"), (3, "Chitra")])


class FormTests(Base):
    def edit(self, name, serial):
        c = self.people[name]
        return self.client.post(reverse("creditor_edit", args=[c.pk]), {"name": c.name, "category": c.category_id, "serial": serial}, follow=True)

    def test_a_taken_number_moves_the_others_down(self):
        self.give(Asha=1, Bimal=2, Chitra=9)
        c = self.client.post(reverse("creditor_create"), {"name": "Dipa", "category": self.people["Asha"].category_id, "serial": "1"}, follow=True)
        self.assertEqual(self.serials(), {"Dipa": 1, "Asha": 2, "Bimal": 3, "Chitra": 9})
        self.assertContains(c, "moved down by one")

    def test_it_can_be_taken_off_again(self):
        self.give(Asha=1)
        self.edit("Asha", "")
        self.assertIsNone(self.serials()["Asha"])

    def test_zero_and_words_are_refused(self):
        for bad in ("0", "-2", "abc", "10000"):
            r = self.edit("Asha", bad)
            self.assertIn("serial", r.context["form"].errors, bad)

    def test_someone_elses_numbers_are_theirs(self):
        other = Creditor.objects.create(user=User.objects.create_user("o2", password="pw"), name="Theirs", serial=1)
        self.edit("Asha", "1")
        other.refresh_from_db()
        self.assertEqual((other.serial, self.serials()["Asha"]), (1, 1))


class OrderPageTests(Base):
    def url(self, kind="creditor"):
        return reverse("people_order", args=[kind])

    def test_the_page_opens_for_all_three(self):
        Debtor.objects.create(user=self.user, name="Dada")
        for kind in ("creditor", "debtor", "shop"):
            self.assertEqual(self.client.get(self.url(kind)).status_code, 200, kind)
        self.assertEqual(self.client.get(self.url("nobody")).status_code, 404)

    def test_saving_and_clearing(self):
        p = {f"n_{self.people[n].pk}": v for n, v in (("Bimal", "1"), ("Asha", "2"), ("Chitra", ""))}
        self.assertRedirects(self.client.post(self.url(), p), reverse("creditor_list"))
        self.assertEqual(self.order(), ["Bimal", "Asha", "Chitra"])
        r = self.client.post(self.url(), {k: "" for k in p}, follow=True)
        self.assertContains(r, "The numbers are gone")
        self.assertFalse(serials.any_numbered(Creditor, self.user))

    def test_the_same_number_twice_is_put_right(self):
        self.client.post(self.url(), {f"n_{c.pk}": "3" for c in self.people.values()})
        self.assertEqual(sorted(self.serials().values()), [3, 4, 5])

    def test_nobody_elses(self):
        other = Creditor.objects.create(user=User.objects.create_user("o3", password="pw"), name="Theirs")
        self.client.post(self.url(), {f"n_{other.pk}": "1"})
        other.refresh_from_db()
        self.assertIsNone(other.serial)

    def test_the_list_links_to_it(self):
        self.assertContains(self.client.get(reverse("creditor_list")), self.url())


class ImportTests(Base):
    def test_a_sheet_can_bring_the_number_but_not_the_files_running_count(self):
        c = Creditor.objects.create(user=self.user, name="New")
        self.give(Asha=2)
        for raw, want in (("", None), ("x", None), ("0", None), ("2.0", 2)):
            serials.imported(c, raw)
            c.refresh_from_db()
            self.assertEqual(c.serial, want, raw)
        self.assertEqual(self.serials()["Asha"], 3)

    def test_other_kinds_have_it_too(self):
        for model, name in ((Debtor, "debtor_list"), (Shop, "shop_list")):
            model.objects.create(user=self.user, name="B one")
            model.objects.create(user=self.user, name="A two", serial=7)
            r = self.client.get(reverse(name))
            self.assertEqual([p.name for p in r.context["page_obj"]], ["A two", "B one"])
            self.assertContains(r, 'class="pl-no num"')


class NumbersTests(SimpleTestCase):
    def test_those_without_come_after_the_highest(self):
        rows = [Creditor(serial=n) for n in (4, 9, None, None)]
        self.assertEqual(serials.numbers(rows), [4, 9, 10, 11])
