"""Repeating purchases for more than one account (Claude, ChatGPT, Gemini for work and for home): which account each is,
"Add another account", the same thing twice, the services together, the AI presets, and dollars against the card's
dollar limit and the yearly quota."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.expense.models import ExpenseCategory

from .. import repeats as rp
from ..models import CardEntry, CardRepeat, UsdQuota
from .test_family_statement import TODAY
from .test_split_repeat_summary import _Today


class AccountTests(_Today):
    def setUp(self):
        super().setUp()
        self.c.usd_rate, self.c.usd_limit = D("120"), D("500")
        self.c.save()

    def add(self, **extra):
        data = {"name": "Claude Pro", "card": self.c.pk, "usd": "20", "day": "8", "start": "2026-12-01", **extra}
        return self.client.post(reverse("card_repeats"), data, follow=True)

    def test_each_account_its_own_repeat_and_note(self):
        r = self.add(account="Office")
        self.assertContains(r, "Claude Pro — Office will be entered for you on day 8 of each month.")
        x = CardRepeat.objects.get(account="Office")
        self.assertEqual(x.label, "Claude Pro — Office")
        e = CardEntry.objects.get(repeat=x)                     # 8 Dec: entered already (today is the 15th)
        self.assertEqual((e.note, e.usd), ("Claude Pro — Office", D("20")))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, 'class="rp-acct"')
        self.assertContains(page, "Add another account")
        self.assertContains(page, "Pause Claude Pro — Office?")

    def test_the_same_thing_twice_asks_which_account(self):
        self.add()
        r = self.add()
        self.assertContains(r, "Claude Pro is already on EBL Visa. If this is another account, say which one under “Which account?”.")
        self.assertEqual(CardRepeat.objects.count(), 1)
        self.add(account="Home")
        r = self.add(account="home")                           # the same account, any case
        self.assertContains(r, "Claude Pro for Home is already on EBL Visa.")
        self.assertEqual(CardRepeat.objects.count(), 2)
        x = CardRepeat.objects.get(account="Home")             # changing one isn't a copy of itself
        r = self.client.post(reverse("card_repeat_edit", args=[x.pk]), {"name": "Claude Pro", "account": "Home", "card": self.c.pk, "usd": "25",
                                                                       "day": "8", "start": "2026-12-01"}, follow=True)
        self.assertContains(r, "Claude Pro — Home is changed.")

    def test_add_another_account_fills_in_the_rest(self):
        self.add(account="Office", category=self.home.pk)
        x = CardRepeat.objects.get()
        page = self.client.get(reverse("card_repeats") + f"?copy={x.pk}")
        self.assertContains(page, "Another account of Claude Pro")
        form = page.context["form"]
        self.assertEqual((form.initial["name"], form.initial["usd"], form.initial["day"], form.initial["category"]),
                         ("Claude Pro", D("20"), 8, self.home.pk))
        self.assertNotIn("account", form.initial)
        self.assertIn("autofocus", form.fields["account"].widget.attrs)
        self.assertContains(page, '<option value="Office">')          # accounts used before, to pick from

    def test_services_together(self):
        for a in ("Office", "Home", ""):
            CardRepeat.objects.create(card=self.c, name="Claude Pro", account=a, usd=D("20"), day=8, start=date(2027, 1, 1))
        CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1100"), day=5, start=date(2027, 1, 1))
        g = rp.groups(list(CardRepeat.objects.select_related("card")))
        self.assertEqual([(x.name, x.n, x.usd, x.taka, [a for a, _on in x.chips if a], x.unnamed) for x in g],
                         [("Claude Pro", 3, D("60"), D("7200.00"), ["Office", "Home"], 1)])
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "More than one account")
        self.assertContains(page, "Claude Pro · 3 accounts")
        self.assertContains(page, "৳86,400 a year")
        self.assertContains(page, "That's ৳99,600 a year.")


class PresetTests(_Today):
    def test_ai_presets_in_dollars_on_a_dollar_card(self):
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "AI tools")
        self.assertNotContains(page, "<b>$20</b>")              # no dollar part: no dollar price to fill in
        self.c.usd_rate = D("120")
        self.c.save()
        subs = ExpenseCategory.objects.create(user=self.me, name="Subscriptions")
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "ChatGPT Plus <b>$20</b>")
        self.assertContains(page, "Gemini (Google AI Pro) <b>$19.99</b>")
        names = [n for n, _d, _u in page.context["ai"]]
        self.assertEqual(names, ["Claude Pro", "Claude Max", "ChatGPT Plus", "ChatGPT Pro", "Gemini (Google AI Pro)"])
        url = dict((n, u) for n, _d, u in page.context["ai"])["ChatGPT Plus"]
        form = self.client.get(reverse("card_repeats") + url.split("#")[0]).context["form"]
        self.assertEqual((form.initial["name"], form.initial["usd"], str(form.initial["card"]), str(form.initial["category"])),
                         ("ChatGPT Plus", D("20"), str(self.c.pk), str(subs.pk)))


class LikelyAccountsTests(_Today):
    def test_three_a_month_in_dollars(self):
        self.c.usd_rate, self.c.usd_limit = D("120"), D("500")
        self.c.save()
        for m in (10, 11, 12):
            for _i in range(3):
                CardEntry.objects.create(card=self.c, kind="spend", amount=D("2400"), usd=D("20"), usd_rate=D("120"),
                                         date=date(2026, m, 4), note="ChatGPT")
        x = rp.likely(self.me, TODAY)[0]
        self.assertEqual((x.name, x.per_month, x.usd), ("ChatGPT", 3, D("20")))
        self.assertIn("usd=20", x.add_url(TODAY))
        self.assertNotIn("amount=", x.add_url(TODAY))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "3 each month — one for each account?")


class DollarCheckTests(_Today):
    def setUp(self):
        super().setUp()
        self.c.usd_rate, self.c.usd_limit = D("120"), D("150")
        self.c.save()
        for a in ("A", "B"):
            CardRepeat.objects.create(card=self.c, name="ChatGPT Pro", account=a, usd=D("100"), day=20, start=date(2026, 12, 1))

    def test_more_than_the_cards_dollar_limit(self):
        d = rp.dollar_check(self.me, list(CardRepeat.objects.select_related("card")), TODAY)
        self.assertEqual((d.month, [(o.card, o.usd) for o in d.over]), (D("200"), [(self.c, D("200"))]))
        self.assertIsNone(d.quota)
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "More dollars a month than EBL Visa allows")
        self.assertContains(page, "$200 a month of it is in dollars — $2,400 a year.")

    def test_the_yearly_quota(self):
        UsdQuota.objects.create(user=self.me, usd=D("1000"))
        CardEntry.objects.create(card=self.c, kind="spend", amount=D("100000"), usd=D("850"), usd_rate=D("120"), date=date(2026, 6, 1))
        reps = list(CardRepeat.objects.select_related("card"))
        self.assertEqual(rp.times_left(reps[0], TODAY), 1)        # 20 Dec still to come
        d = rp.dollar_check(self.me, reps, TODAY)
        self.assertEqual((d.left, d.rest, d.after, d.short, d.short_by), (D("150"), D("200"), D("-50"), True, D("50")))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Your dollar quota won't last until the end of 2026")
        self.assertContains(page, "that's $50 more than you have. Pause one, or move it to taka.")

    def test_a_year_of_them_more_than_the_quota(self):
        UsdQuota.objects.create(user=self.me, usd=D("2000"))            # $2,400 a year of them
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "A year of them is more than your dollar quota")
        self.assertContains(page, "A whole year of them is $2,400 — more than the $2,000 quota, so next year they won't all fit.")
