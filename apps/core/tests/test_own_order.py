"""Your own order for wallets, cards, merchants, contributors and family members (core/serials.LISTS): without a number all is as it was."""
import io
from datetime import timedelta
from decimal import Decimal as D

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cards import services as sv
from apps.cards.models import Card, CardEntry, EntryKind, Merchant
from apps.cards.views import _wallets_by_kind
from apps.contributors.models import Contribution, Contributor
from apps.core import serials
from apps.household.models import HouseholdMember, Purchase
from apps.wallets.models import Wallet


class OwnOrderTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("ord", password="pw")
        self.client.force_login(self.me)
        self.today = timezone.localdate()

    def order(self, kind, *people):
        """Numbers them on the page, in the order given."""
        return self.client.post(reverse("people_order", args=[kind]), {f"n_{p.pk}": str(i) for i, p in enumerate(people, 1)}, follow=True)

    def sheet(self, url):
        rows = list(openpyxl.load_workbook(io.BytesIO(self.client.get(url, {"export": "xlsx"}).content)).active.iter_rows(values_only=True))
        at = next(i for i, row in enumerate(rows) if row[0] == "#")
        return [(row[0], row[1]) for row in rows[at + 1:] if isinstance(row[0], int)]

    def test_every_page_opens_with_and_without_anyone(self):
        for kind in serials.LISTS:
            self.assertEqual(self.client.get(reverse("people_order", args=[kind])).status_code, 200, kind)
        for model in (Wallet, Merchant, Contributor, HouseholdMember):
            model.objects.create(user=self.me, name="One")
        Card.objects.create(user=self.me, name="One", statement_day=5, due_day=20)
        for kind in serials.LISTS:
            self.assertContains(self.client.get(reverse("people_order", args=[kind])), "One", msg_prefix=kind)

    def test_wallets(self):
        a, b = Wallet.objects.create(user=self.me, name="Alpha"), Wallet.objects.create(user=self.me, name="Beta", kind="mobile")
        c = Wallet.objects.create(user=self.me, name="City", kind="bank", is_default=True)
        names = lambda: [w.name for w in Wallet.objects.filter(user=self.me)]
        self.assertEqual(names(), ["City", "Alpha", "Beta"])
        self.assertEqual([w.name for w in _wallets_by_kind(self.me)], ["Alpha", "City", "Beta"])
        self.assertContains(self.order("wallet", b, a), "Every box you pick one from")
        self.assertEqual(names(), ["Beta", "Alpha", "City"])
        self.assertEqual([w.name for w in _wallets_by_kind(self.me)], ["Beta", "Alpha", "City"])
        self.assertEqual([w.name for w in self.client.get(reverse("wallet_list")).context["wallets"]], ["Beta", "Alpha", "City"])
        form = self.client.get(reverse("expense_create")).context["form"]
        self.assertEqual([w.name for w in form.fields["wallet"].queryset], ["Beta", "Alpha", "City"])
        c.refresh_from_db()
        self.assertTrue(c.is_default)

    def test_cards_and_their_files(self):
        a, b = (Card.objects.create(user=self.me, name=n, statement_day=5, due_day=20, limit=D(1000)) for n in ("Amex", "Brac"))
        gone = Card.objects.create(user=self.me, name="Aold", statement_day=5, due_day=20, is_active=False)
        CardEntry.objects.create(card=a, kind=EntryKind.SPEND, amount=D(100), date=self.today)
        url = reverse("card_list")
        self.assertNotContains(self.client.get(url), 'value="mine"')
        self.assertEqual([n for n, _name in self.sheet(url)], [1, 2, 3])
        r = self.order("card", gone, b, a)
        self.assertContains(r, 'value="mine"')
        self.assertEqual(r.redirect_chain, [(url + "?sort=mine", 302)])
        self.assertEqual([c.name for c in sv.user_cards(self.me)], ["Brac", "Amex", "Aold"])              # one you stopped using still comes last
        self.assertEqual(self.sheet(url), [(2, "Brac"), (3, "Amex"), (1, "Aold")])

    def test_merchants(self):
        a, b = (Merchant.objects.create(user=self.me, name=n) for n in ("Akash", "Bilal"))
        c = Card.objects.create(user=self.me, name="Amex", statement_day=5, due_day=20)
        CardEntry.objects.create(card=c, kind=EntryKind.MERCHANT, merchant=a, amount=D(500), date=self.today)
        url = reverse("card_merchants")
        shown = lambda **q: [r.merchant.name for r in self.client.get(url, q).context["rows"]]
        self.assertEqual(shown(), ["Akash", "Bilal"])
        self.assertEqual(shown(sort="serial"), ["Akash", "Bilal"])                 # offered only once there is a number
        self.client.get(url, {"sort": "name"})
        self.order("merchant", b, a)
        self.assertEqual(shown(), ["Bilal", "Akash"])                              # the way it was sorted before is forgotten
        self.assertEqual(shown(sort="owed"), ["Akash", "Bilal"])
        self.assertEqual(shown(), ["Akash", "Bilal"])                              # …and another way still stays

    def test_contributors(self):
        a, b = (Contributor.objects.create(user=self.me, name=n) for n in ("Anis", "Bina"))
        Contribution.objects.create(contributor=a, amount=D(10), date=self.today)
        url = reverse("contributor_list")
        self.assertEqual(self.sheet(url), [(1, "Anis"), (2, "Bina")])
        self.order("contributor", b)
        self.assertEqual([p.name for p in self.client.get(url).context["page_obj"]], ["Bina", "Anis"])
        self.assertEqual(self.sheet(url), [(1, "Bina"), (2, "Anis")])
        self.assertEqual([p.name for p in self.client.get(url, {"sort": "name"}).context["page_obj"]], ["Anis", "Bina"])

    def test_family_members(self):
        a, b = (HouseholdMember.objects.create(user=self.me, name=n) for n in ("Asma", "Babu"))
        Purchase.objects.create(user=self.me, buyer=a, amount=D(300), date=self.today - timedelta(days=1))
        url = reverse("household_member_list")
        self.assertEqual([m.name for m in self.client.get(url).context["page_obj"]], ["Asma", "Babu"])
        self.order("member", b, a)
        self.assertEqual([m.name for m in self.client.get(url).context["page_obj"]], ["Babu", "Asma"])
        self.assertEqual(self.sheet(url), [(1, "Babu"), (2, "Asma")])
        self.assertEqual([m.name for m in self.client.get(url, {"sort": "-balance"}).context["page_obj"]], ["Asma", "Babu"])

    def test_nobody_elses(self):
        theirs = Wallet.objects.create(user=User.objects.create_user("o9", password="pw"), name="Theirs")
        self.order("wallet", theirs)
        theirs.refresh_from_db()
        self.assertIsNone(theirs.serial)
