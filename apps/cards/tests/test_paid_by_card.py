"""Paid with a credit card (paid_by_card.py): a bazar purchase or an expense written down once, with "Credit card"
picked under "Paid with", lands on the card by itself — follows every change, goes with it, is counted as spent once,
and never takes the card over its limit."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.expense.models import Expense, ExpenseCategory
from apps.household.models import HouseholdCategory, HouseholdMember, Purchase
from apps.trash.models import DeletedItem
from apps.trash.services import restore
from apps.wallets import services as wallets
from apps.wallets.models import Wallet

from .. import paid_by_card as pbc
from .. import services as sv
from ..models import Card, CardEntry, EntryKind

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        start = self.today - timedelta(days=400)
        self.card = Card.objects.create(user=self.me, name="UCB Visa", statement_day=5, due_day=25, limit=D("50000"), opening_date=start)
        self.city = Card.objects.create(user=self.me, name="City Amex", statement_day=10, due_day=28, limit=D("20000"), opening_date=start)
        self.cash = Wallet.objects.create(user=self.me, name="Cash", opening_date=start, opening_balance=D("10000"), is_default=True)
        self.fish = HouseholdCategory.objects.create(user=self.me, name="Fish")
        self.food = ExpenseCategory.objects.create(user=self.me, name="Food")
        self.month = reverse("household_month_detail", args=[self.today.year, self.today.month])

    def bazar(self, **kw):
        data = {"amount": "2500", "date": self.today.isoformat(), "category": self.fish.pk, "paid_with": "card", "card": self.card.pk,
                "wallet": self.cash.pk, "description": "Shwapno"}
        data.update(kw)
        return self.client.post(self.month, {k: v for k, v in data.items() if v is not None}, follow=True)

    def owed(self, card):
        return sv.card_state(card, self.today).owed


class BazarOnCardTests(Base):
    def test_a_bazar_paid_by_card_goes_on_the_card_and_not_out_of_a_wallet(self):
        r = self.bazar()
        p = Purchase.objects.get()
        e = p.card_entry
        self.assertEqual((e.card, e.kind, e.amount, e.date, e.note), (self.card, EntryKind.SPEND, D("2500"), self.today, "Fish · Shwapno"))
        self.assertIsNone(p.wallet)                                     # the card paid: the cash wallet didn't move
        self.assertEqual(wallets.balances(self.me)[self.cash.pk], D("10000"))
        self.assertEqual(self.owed(self.card), D("2500"))
        self.assertContains(r, "It&#x27;s on UCB Visa too.")
        self.assertContains(r, "on UCB Visa")                           # the chip on the bazar row

    def test_it_is_spent_once(self):
        from apps.overview.report import Ledger

        self.bazar()
        start = self.today.replace(day=1)
        self.assertEqual(Ledger(self.me).both((start, self.today))[0][1], D("2500"))      # as bazar — not as card spending too
        CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D("700"), date=self.today, note="Daraz")
        self.assertEqual(Ledger(self.me).both((start, self.today))[0][1], D("3200"))      # a purchase only on the card: still counted
        home = self.client.get(reverse("networth"))
        self.assertEqual(home.context["total_expense"], D("3200"))

    def test_changes_follow_it_onto_the_card(self):
        self.bazar()
        p = Purchase.objects.get()
        edit = reverse("household_purchase_edit", args=[p.pk])
        self.client.post(edit, {"amount": "3000", "date": (self.today - timedelta(days=1)).isoformat(), "category": "", "paid_with": "card",
                                "card": self.city.pk, "description": "Meena Bazar"})
        e = CardEntry.objects.get()
        self.assertEqual((e.card, e.amount, e.date, e.note), (self.city, D("3000"), self.today - timedelta(days=1), "Meena Bazar"))
        self.assertEqual(self.owed(self.card), 0)
        self.assertEqual(self.owed(self.city), D("3000"))
        r = self.client.post(edit, {"amount": "3000", "date": self.today.isoformat(), "paid_with": "me", "card": self.city.pk,
                                    "wallet": self.cash.pk}, follow=True)
        self.assertFalse(CardEntry.objects.exists())                    # paid in cash after all: off the card
        self.assertEqual(Purchase.objects.get().wallet, self.cash)
        self.assertContains(r, "It&#x27;s off the card now.")

    def test_never_over_the_limit(self):
        CardEntry.objects.create(card=self.city, kind=EntryKind.SPEND, amount=D("18000"), date=self.today)
        r = self.bazar(amount="2500", card=self.city.pk)
        self.assertFalse(Purchase.objects.exists())
        self.assertContains(r, "Only ৳2,000 is free on City Amex")
        self.bazar(amount="2000", card=self.city.pk)                      # exactly what's free: fits
        p = Purchase.objects.get()
        r = self.client.post(reverse("household_purchase_edit", args=[p.pk]),        # editing: its own old amount isn't counted twice
                             {"amount": "2000", "date": self.today.isoformat(), "paid_with": "card", "card": self.city.pk})
        self.assertEqual(r.status_code, 302)

    def test_a_card_purchase_cannot_be_in_the_future(self):
        r = self.bazar(date=(self.today + timedelta(days=3)).isoformat())
        self.assertFalse(Purchase.objects.exists())
        self.assertContains(r, "can&#x27;t be in the future")

    def test_pick_a_card(self):
        r = self.bazar(card="")
        self.assertFalse(Purchase.objects.exists())
        self.assertContains(r, "Pick the card you paid with.")

    def test_a_family_member_who_paid(self):
        mum = HouseholdMember.objects.create(user=self.me, name="Mum")
        r = self.bazar(paid_with="member", buyer="")
        self.assertContains(r, "Pick who paid.")
        self.bazar(paid_with="member", buyer=mum.pk)
        p = Purchase.objects.get()
        self.assertEqual((p.buyer, p.wallet), (mum, None))
        self.assertFalse(CardEntry.objects.exists())
        self.bazar(paid_with="me", buyer=mum.pk)                         # "I paid": a member left picked doesn't count
        self.assertIsNone(Purchase.objects.latest("id").buyer)

    def test_a_card_with_who_paid_counts_in_the_members_total(self):
        mum = HouseholdMember.objects.create(user=self.me, name="Mum")
        r = self.client.get(self.month)
        self.assertContains(r, "paid === &#x27;member&#x27; || paid === &#x27;card&#x27;")      # "Who paid?" shows with a card too
        self.bazar(buyer=mum.pk)                                         # her card, or she pays its bill
        p = Purchase.objects.get()
        self.assertEqual((p.buyer, p.wallet, p.card_entry.card), (mum, None, self.card))
        self.assertEqual(self.owed(self.card), D("2500"))
        mum = HouseholdMember.objects.with_totals().get(pk=mum.pk) if hasattr(HouseholdMember.objects, "with_totals") else mum
        self.assertEqual(mum.total_spent, D("2500"))
        self.bazar(buyer="")                                             # left empty: you paid the card — no one's total
        self.assertIsNone(Purchase.objects.latest("id").buyer)

    def test_the_dashboard_row_has_no_link_inside_its_link(self):
        self.bazar()
        r = self.client.get(reverse("household_dashboard"))
        self.assertContains(r, '<span class="pbc-chip"')                # the row is a link: the chip isn't one too
        self.assertNotContains(r, 'class="pbc-chip" title="Paid with a credit card — open')
        r = self.client.get(self.month)
        self.assertContains(r, '<a href="%s" class="pbc-chip"' % reverse("card_entry_detail", args=[Purchase.objects.get().card_entry.pk]))

    def test_an_older_page_without_paid_with_still_works(self):
        mum = HouseholdMember.objects.create(user=self.me, name="Mum")
        self.client.post(self.month, {"amount": "100", "date": self.today.isoformat(), "buyer": mum.pk})
        self.client.post(self.month, {"amount": "200", "date": self.today.isoformat(), "wallet": self.cash.pk})
        a, b = Purchase.objects.order_by("id")
        self.assertEqual((a.buyer, a.wallet, b.buyer, b.wallet), (mum, None, None, self.cash))
        self.assertFalse(CardEntry.objects.exists())

    def test_deleted_with_it_and_back_with_undo(self):
        self.bazar()
        p = Purchase.objects.get()
        self.client.post(reverse("household_purchase_delete", args=[p.pk]))
        self.assertFalse(CardEntry.objects.exists())
        self.assertEqual(self.owed(self.card), 0)
        restore(DeletedItem.objects.get())
        self.assertEqual(Purchase.objects.get().card_entry.amount, D("2500"))
        self.assertEqual(self.owed(self.card), D("2500"))

    def test_on_the_card_side_it_is_changed_and_deleted_as_the_bazar(self):
        self.bazar()
        p = Purchase.objects.get()
        e = p.card_entry
        r = self.client.get(reverse("card_entry_edit", args=[e.pk]))
        self.assertRedirects(r, reverse("household_purchase_edit", args=[p.pk]) + "?next=" + reverse("card_entry_detail", args=[e.pk]).replace("/", "%2F"),
                             fetch_redirect_response=False)
        page = self.client.get(reverse("card_entry_detail", args=[e.pk]))
        self.assertContains(page, "Written down in your bazar log")
        self.assertEqual(page.context["copy_url"], "")
        self.assertEqual(page.context["repeat_url"], "")
        rows = self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=records")
        self.assertContains(rows, "It goes from your bazar log and from the card")
        self.client.post(reverse("card_entry_delete", args=[e.pk]))
        self.assertFalse(Purchase.objects.exists())                     # one purchase: both go
        self.assertFalse(CardEntry.objects.exists())
        restore(DeletedItem.objects.get())
        self.assertTrue(Purchase.objects.get().card_entry)

    def test_the_form(self):
        page = self.client.get(self.month)
        form = page.context["form"]
        self.assertEqual([c for c, _ in form.fields["paid_with"].choices], ["me", "card", "member"])
        names = list(form.fields)
        self.assertEqual(names[names.index("paid_with"):names.index("paid_with") + 4], ["paid_with", "card", "wallet", "buyer"])
        self.assertContains(page, "UCB Visa · ৳50,000 free")
        self.assertContains(page, 'x-data="{&quot;paid&quot;: &quot;me&quot;}"')
        self.assertContains(page, 'x-show="paid === &#x27;card&#x27;"')

    def test_the_last_card_used_is_ready(self):
        self.bazar(card=self.city.pk)
        form = self.client.get(self.month).context["form"]
        self.assertEqual(form.initial["card"], self.city.pk)
        self.assertEqual(form["paid_with"].value(), "me")                # but you still pick "Credit card" yourself

    def test_without_cards_only_you_or_a_family_member(self):
        Card.objects.all().delete()
        form = self.client.get(self.month).context["form"]
        self.assertEqual([c for c, _ in form.fields["paid_with"].choices], ["me", "member"])
        self.assertNotIn("card", form.fields)

    def test_home_says_which_card(self):
        self.bazar()
        rows = self.client.get(reverse("networth")).context["recent"]
        self.assertEqual(rows[0]["kind"], "Bazar, on UCB Visa")


class ExpenseOnCardTests(Base):
    def post(self, url=None, **kw):
        data = {"amount": "1200", "date": self.today.isoformat(), "category": self.food.pk, "paid_with": "card", "card": self.card.pk,
                "note": "Lunch with team"}
        data.update(kw)
        return self.client.post(url or reverse("expense_create"), {k: v for k, v in data.items() if v is not None}, follow=True)

    def test_an_expense_paid_by_card(self):
        self.post()
        x = Expense.objects.get()
        e = x.card_entry
        self.assertEqual((e.card, e.amount, e.category, e.note), (self.card, D("1200"), self.food, "Lunch with team"))
        self.assertIsNone(x.wallet)
        other = ExpenseCategory.objects.create(user=self.me, name="Office")
        self.post(reverse("expense_edit", args=[x.pk]), category=other.pk, amount="900")
        e.refresh_from_db()
        self.assertEqual((e.category, e.amount), (other, D("900")))        # the card's "What for?" follows: card caps count it

    def test_spent_once(self):
        from apps.overview.report import Ledger

        self.post()
        self.assertEqual(Ledger(self.me).both((self.today.replace(day=1), self.today))[0][1], D("1200"))

    def test_a_copy_goes_on_the_same_card(self):
        self.post(card=self.city.pk)
        x = Expense.objects.get()
        form = self.client.get(reverse("expense_copy", args=[x.pk])).context["form"]
        self.assertEqual((form["paid_with"].value(), form["card"].value()), ("card", self.city.pk))

    def test_no_cards_no_question(self):
        Card.objects.all().delete()
        form = self.client.get(reverse("expense_create")).context["form"]
        self.assertNotIn("paid_with", form.fields)
        self.client.post(reverse("expense_create"), {"amount": "50", "date": self.today.isoformat(), "wallet": self.cash.pk})
        self.assertEqual(Expense.objects.get().wallet, self.cash)


class WrittenTwiceTests(Base):
    def test_linking_an_old_double_entry(self):
        """Bought by card and written down twice before this existed: once on the card, once as bazar (from cash)."""
        old = CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D("2500"), date=self.today - timedelta(days=1),
                                       note="Shwapno", on_statement=True)
        p = Purchase.objects.create(user=self.me, amount=D("2500"), date=self.today, wallet=self.cash, category=self.fish)
        page = self.client.get(reverse("card_entry_detail", args=[old.pk]))
        self.assertContains(page, "Written down twice?")
        self.assertEqual([(t["kind"], t["r"]) for t in page.context["twins"]], [("bazar", p)])
        r = self.client.post(reverse("card_entry_link", args=[old.pk]), {"record": f"bazar:{p.pk}"}, follow=True)
        self.assertContains(r, "It no longer comes out of Cash: the card paid it.")
        old.refresh_from_db()
        p.refresh_from_db()
        self.assertEqual((old.bazar, p.wallet, old.on_statement), (p, None, True))
        self.assertEqual(wallets.balances(self.me)[self.cash.pk], D("10000"))
        self.assertEqual(self.owed(self.card), D("2500"))                # on the card once
        from apps.overview.report import Ledger
        self.assertEqual(Ledger(self.me).both((self.today - timedelta(days=5), self.today))[0][1], D("2500"))    # spent once

    def test_just_written_and_already_on_the_card(self):
        old = CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D("2500"), date=self.today, note="Shwapno")
        r = self.bazar()
        self.assertContains(r, "already has a purchase of ৳2,500")
        self.assertContains(r, reverse("card_entry_detail", args=[old.pk]))           # "Show me"
        p = Purchase.objects.get()
        self.assertEqual(self.owed(self.card), D("5000"))                  # twice, until they're linked
        self.client.post(reverse("card_entry_link", args=[old.pk]), {"record": f"bazar:{p.pk}"})
        self.assertEqual(list(CardEntry.objects.values_list("pk", flat=True)), [old.pk])       # the one it made itself goes
        self.assertEqual(self.owed(self.card), D("2500"))
        self.assertEqual(Purchase.objects.get().card_entry, old)

    def test_only_real_twins_link(self):
        old = CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D("2500"), date=self.today)
        far = Purchase.objects.create(user=self.me, amount=D("2500"), date=self.today - timedelta(days=20))
        other = Purchase.objects.create(user=self.me, amount=D("999"), date=self.today)
        mum = HouseholdMember.objects.create(user=self.me, name="Mum")
        fronted = Purchase.objects.create(user=self.me, amount=D("2500"), date=self.today, buyer=mum)
        self.assertEqual(pbc.twins(old), [])
        for p in (far, other, fronted):
            self.client.post(reverse("card_entry_link", args=[old.pk]), {"record": f"bazar:{p.pk}"})
        old.refresh_from_db()
        self.assertFalse(old.linked)
        stranger = User.objects.create_user("x", "x@example.com", PW)
        theirs = Purchase.objects.create(user=stranger, amount=D("2500"), date=self.today)
        r = self.client.post(reverse("card_entry_link", args=[old.pk]), {"record": f"bazar:{theirs.pk}"})
        self.assertEqual(r.status_code, 404)


class CategoryMergeTests(Base):
    """Expense categories are the cards' "What for?": merging one moves the card side too (it used to lose it)."""

    def test_card_records_splits_repeats_and_caps_move(self):
        from ..models import AddonCap, AddonCard, CardCap, CardRepeat, CardSplit

        groc = ExpenseCategory.objects.create(user=self.me, name="Groceries")
        e = CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D("3000"), date=self.today, category=groc)
        CardSplit.objects.create(entry=e, category=groc, amount=D("2000"))
        CardSplit.objects.create(entry=e, category=self.food, amount=D("1000"))
        rep = CardRepeat.objects.create(card=self.card, name="Chaldal", amount=D("500"), day=3, category=groc)
        CardCap.objects.create(user=self.me, category=groc, month_cap=D("8000"))
        wife = AddonCard.objects.create(card=self.card, name="Wife")
        AddonCap.objects.create(addon=wife, category=groc, month_cap=D("5000"))
        AddonCap.objects.create(addon=wife, category=self.food, month_cap=D("2000"))
        self.client.post(reverse("category_merge", args=[groc.pk]), {"into": self.food.pk})
        e.refresh_from_db()
        rep.refresh_from_db()
        self.assertEqual((e.category, rep.category), (self.food, self.food))
        self.assertEqual(list(e.splits.values_list("category", "amount")), [(self.food.pk, D("3000"))])   # one part now
        self.assertEqual(CardCap.objects.get().category, self.food)                  # yours moved: Food had none
        self.assertEqual(list(AddonCap.objects.values_list("category", "month_cap")), [(self.food.pk, D("2000"))])  # hers kept
