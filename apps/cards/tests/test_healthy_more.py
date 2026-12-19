"""Healthy card use, round 2: repeating purchases still to come before the bill day are counted in what to pay
(services.CardState.coming), the pay plan keeps cards under their level on their bill days when asked to
(plan.Setup.healthy), the year review shows the year's trend (review.CardYear.use), and each bank keeps its customer
care number for one-tap calls (CardBank.hotline)."""
import dataclasses
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.wallets.models import Wallet

from .. import alerts as al
from .. import plan as pl
from .. import review as rv
from .. import services as sv
from ..models import Card, CardBank, CardEntry, CardRepeat, Merchant

PW = "Str0ng-pass-123"
DAY = date(2026, 2, 12)


class Base(TestCase):
    """UCB: ৳1,00,000 limit, bill on the 5th, pay by the 25th; healthy up to 30% (৳30,000)."""

    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("100000"), statement_day=5, due_day=25,
                                       opening_date=date(2026, 1, 1))
        self.cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=date(2026, 1, 1),
                                          opening_balance=D("500000"))

    def spend(self, amount, day=date(2026, 2, 10), card=None):
        return CardEntry.objects.create(card=card or self.ucb, kind="spend", amount=D(amount), date=day)

    def pay(self, amount, day, card=None):
        return CardEntry.objects.create(card=card or self.ucb, kind="pay", route="direct", wallet=self.cash, amount=D(amount), date=day)

    def repeat(self, name, amount, day, card=None, **kw):
        return CardRepeat.objects.create(card=card or self.ucb, name=name, amount=D(amount), day=day, start=date(2026, 1, 1), **kw)

    def st(self, day=DAY):
        return sv.card_state(Card.objects.get(pk=self.ucb.pk), day)


# ── Repeating purchases before the bill day ──────────────────────────────────

class ComingTests(Base):
    def test_the_ones_before_the_bill_day_count(self):
        self.spend("29500")
        self.repeat("Netflix", "1200", 20)                 # 20 Feb: before the bill of 5 Mar
        self.repeat("Mobile pack", "500", 10)              # 10 Mar: after it — the next bill's
        s = self.st()
        self.assertEqual([(x.name, x.day, x.amount) for x in s.coming], [("Netflix", date(2026, 2, 20), D("1200"))])
        self.assertEqual((s.use_pct, s.bill_day_pct, s.bill_day_used), (29, 31, D("30700")))
        self.assertTrue(s.coming_pushes)                    # healthy now, over on the bill day
        self.assertEqual((s.to_healthy, s.healthy_after, s.use_room), (D("700"), 30, D("0")))
        self.assertEqual(s.use_level, "healthy")            # the level is about now
        self.assertTrue(s.use_nudge)

    def test_not_counted_when_entered_missed_paused_or_stopped(self):
        self.spend("29500")
        r = self.repeat("Netflix", "1200", 20)
        for change in ({"last_made": date(2026, 2, 20)}, {"missed_on": date(2026, 1, 20)}, {"is_active": False},
                       {"until": date(2026, 2, 1)}):
            CardRepeat.objects.filter(pk=r.pk).update(last_made=None, missed_on=None, is_active=True, until=None)
            CardRepeat.objects.filter(pk=r.pk).update(**change)
            s = self.st()
            self.assertEqual((change, s.coming, s.to_healthy), (change, [], D("0")))

    def test_in_dollars_at_the_cards_rate(self):
        Card.objects.filter(pk=self.ucb.pk).update(usd_rate=D("120"))
        CardRepeat.objects.create(card=self.ucb, name="ChatGPT", usd=D("20"), day=15, start=date(2026, 1, 1))
        self.assertEqual([x.amount for x in self.st().coming], [D("2400.00")])

    def test_all_cards_read_together_the_same(self):
        self.spend("29500")
        self.repeat("Netflix", "1200", 20)
        st = next(s for s in sv.states(self.me, DAY) if s.card == self.ucb)
        self.assertEqual((st.coming_sum, st.to_healthy), (D("1200"), D("700")))

    def test_never_more_than_is_owed(self):
        self.repeat("Gym", "31000", 20)                     # more than the level, nothing owed yet
        s = self.st()
        self.assertEqual((s.bill_day_pct, s.to_healthy), (31, D("0")))

    def test_the_reminder_says_why(self):
        self.spend("29500")
        self.repeat("Netflix", "1200", 20)
        a = next(a for a in al.build(self.me, DAY) if a.key.startswith("use:"))
        self.assertEqual(a.title, "UCB's next bill will be over your 30%")
        self.assertIn("Netflix ৳1,200 on 20 Feb", a.text)
        self.assertIn("about 31%", a.text)

    def test_the_card_page_lists_them(self):
        self.client.force_login(self.me)
        today = date.today()
        self.spend("29500", today)
        st = self.st(today)
        nxt = min(st.next_bill - timedelta(days=1), today + timedelta(days=1))
        if nxt <= today:
            self.skipTest("the bill closes today")
        self.repeat("Netflix", "1200", nxt.day)
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, "Repeating purchases still to come before the bill of")
        self.assertContains(r, "Netflix")
        self.assertContains(r, 'class="use-soon"')
        r = self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "spend"]))
        self.assertContains(r, '"coming": 1200.0')


# ── The pay plan, on the bill days ───────────────────────────────────────────

class PlanTests(Base):
    """৳42,000 on the coming bill of 5 Mar (due 25 Mar): 42% on its bill day, 12% over the level."""

    def setUp(self):
        super().setUp()
        self.spend("42000")

    def plan(self, monthly, healthy=None, **kw):
        setup = pl.prepare(self.me, DAY)
        if healthy is not None:
            setup = dataclasses.replace(setup, healthy=healthy, **kw)
        return pl.simulate(setup, D(monthly))

    def test_off_until_turned_on_but_the_bill_day_is_shown(self):
        p = self.plan("50000")
        self.assertFalse(p.healthy)
        b = p.bills[0]
        self.assertEqual([(x.kind, x.amount, x.before) for x in b.parts], [("own", D("42000"), None)])
        self.assertEqual((b.shows, b.level, b.healthy, b.over_by, b.tone), (42, 30, False, D("12000"), "warn"))
        self.assertEqual((p.days_ok, len(p.days_over)), (0, 1))

    def test_on_own_money_goes_in_before_the_bill_day(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_plan": {"healthy": True}})
        p = self.plan("50000")
        self.assertTrue(p.healthy)
        b = p.bills[0]
        self.assertEqual([(x.kind, x.amount, x.before) for x in b.parts],
                         [("own", D("12000"), date(2026, 3, 5)), ("own", D("30000"), None)])
        self.assertEqual((b.early, b.early_by, b.shows_before, b.shows, b.healthy, b.over_by), (D("12000"), date(2026, 3, 4), 42, 30, True, D("0")))
        self.assertEqual(b.own, D("42000"))                  # the same money, sooner
        steps = [(g.kind, g.amount, g.on, g.before) for g in p.months[0].glance + p.months[1].glance]
        self.assertIn(("own", D("12000"), date(2026, 3, 4), date(2026, 3, 5)), steps)
        self.assertIn(("own", D("30000"), date(2026, 3, 25), None), steps)

    def test_only_money_there_by_the_bill_day(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_plan": {"healthy": True, "payday": 20}})
        b = self.plan("5000").bills[0]                       # by 4 Mar only February's ৳5,000 has come
        self.assertEqual((b.early, b.shows, b.over_by), (D("5000"), 37, D("7000")))

    def test_other_cards_up_to_their_level_first(self):
        """UCB's waiting bill of ৳60,000 (5 Feb, due 25 Feb), no own money: EBL and DBBL pay it through Rahim (1%)."""
        CardEntry.objects.all().delete()
        self.spend("60000", date(2026, 1, 10))
        Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        for name in ("EBL", "DBBL"):
            Card.objects.create(user=self.me, name=name, limit=D("100000"), statement_day=20, due_day=10, opening_date=date(2026, 1, 1))
        off, on = self.plan("0", healthy=False), self.plan("0", healthy=True)
        rolls = lambda p: [x for x in p.bills[0].parts if x.kind == "roll"]
        self.assertEqual(len(rolls(off)), 1)                 # all of it on one card: 61%
        self.assertEqual(sorted(x.card.name for x in rolls(on)), ["DBBL", "EBL"])     # spread, one step per card
        self.assertEqual(sum(x.amount for x in rolls(on)), D("60000"))
        self.assertTrue(all(x.charge <= D("31000") for x in rolls(on)))
        first = lambda p: sorted((b.card.name, b.shows) for b in p.bill_days if b.date == date(2026, 3, 20))
        self.assertEqual(first(off), [("DBBL", 61)])
        self.assertEqual(first(on), [("DBBL", 31), ("EBL", 30)])        # 31%: the last ৳600 had nowhere healthy to go
        self.assertGreater(on.days_ok, off.days_ok)
        self.assertGreater(on.cost, off.cost)               # more steps through cards: shown before you turn it on
        for p in (off, on):
            for m in p.months:
                for c, free, over in m.rooms:
                    self.assertEqual(over, 0)               # never over a limit

    def test_the_page_and_the_switch(self):
        self.client.force_login(self.me)
        today = date.today()
        CardEntry.objects.all().delete()
        self.spend("42000", today)
        if self.st(today).next_bill <= today + timedelta(days=1):
            self.skipTest("the bill closes today or tomorrow: nothing to pay before it")
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_plan": {"monthly": "50000"}})
        r = self.client.get(reverse("card_plan"))
        self.assertContains(r, "Your bill days ahead")
        self.assertContains(r, 'aria-checked="false"')
        self.assertContains(r, "Turn it on")
        r = self.client.post(reverse("card_plan"), {"action": "healthy", "on": "1", "to": "healthy"})
        self.assertRedirects(r, reverse("card_plan") + "#healthy", fetch_redirect_response=False)
        self.assertTrue(UserProfile.objects.get(user=self.me).card_plan["healthy"])
        r = self.client.get(reverse("card_plan"))
        self.assertContains(r, 'aria-checked="true"')
        self.client.post(reverse("card_plan"), {"action": "healthy", "on": "0", "to": "healthy"})
        self.assertFalse(UserProfile.objects.get(user=self.me).card_plan["healthy"])


# ── The year review ──────────────────────────────────────────────────────────

class ReviewTests(Base):
    def test_the_years_trend(self):
        for m, amount in ((1, "20000"), (2, "50000"), (3, "10000")):       # bills of 5 Feb, 5 Mar, 5 Apr
            self.spend(amount, date(2026, m, 10))
            self.pay(amount, date(2026, m + 1, 20))
        r = rv.review(self.me, 2026, date(2026, 4, 30))
        cy = r.cards[0]
        rows = [(u.date, u.pct, u.ok) for u in cy.use if u.closing > 0]
        self.assertEqual(rows, [(date(2026, 2, 5), 20, True), (date(2026, 3, 5), 50, False), (date(2026, 4, 5), 10, True)])
        self.assertEqual(len(cy.use_months), 12)
        self.assertEqual(dict((m.month, u.pct) for m, u in cy.use_months if u and u.closing)[3], 50)
        self.assertEqual(r.use_bills, len(cy.use))
        self.assertEqual(r.use_cards, [cy])

    def test_a_tip_when_the_average_is_over(self):
        for m in (1, 2, 3):
            self.spend("45000", date(2026, m, 10))
            self.pay("45000", date(2026, m + 1, 20))
        cy = rv.review(self.me, 2026, date(2026, 4, 30)).cards[0]
        self.assertGreater(cy.use_avg, 30)
        self.assertTrue(any("over your 30%" in t for t, _l in cy.tips))

    def test_the_page(self):
        self.client.force_login(self.me)
        y = date.today().year
        self.spend("20000", date(y, 1, 10))
        r = self.client.get(reverse("card_review") + f"?year={y}")
        self.assertEqual(r.status_code, 200)
        if date.today() >= date(y, 2, 5):
            self.assertContains(r, "Healthy card use this year")
            self.assertContains(r, 'class="ru-strip"')


# ── The bank's number ────────────────────────────────────────────────────────

class HotlineTests(Base):
    def setUp(self):
        super().setUp()
        self.bank = CardBank.objects.create(user=self.me, name="UCB Bank")
        Card.objects.filter(pk=self.ucb.pk).update(bank=self.bank)
        self.client.force_login(self.me)

    def test_the_number_to_dial(self):
        for typed, tel in (("16419", "16419"), ("+880 9612-016236", "+8809612016236"), ("১৬২৩৬", "16236"), ("", ""), ("call", "")):
            self.assertEqual(CardBank(name="x", hotline=typed).tel, tel)

    def test_saved_on_the_banks_page(self):
        r = self.client.get(reverse("card_lists"))
        self.assertContains(r, "Add the customer care number")
        r = self.client.post(reverse("card_lists"), {"list": "bank", "action": "rename", "pk": self.bank.pk, "name": "UCB Bank",
                                                     "hotline": " 16419 "})
        self.assertRedirects(r, reverse("card_lists") + f"#bank-{self.bank.pk}", fetch_redirect_response=False)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.hotline, "16419")
        r = self.client.get(reverse("card_lists"))
        self.assertContains(r, 'href="tel:16419"')
        r = self.client.post(reverse("card_lists"), {"list": "bank", "action": "add", "name": "EBL", "hotline": "16230"})
        self.assertEqual(CardBank.objects.get(user=self.me, name="EBL").hotline, "16230")
        r = self.client.post(reverse("card_lists"), {"list": "network", "action": "add", "name": "Visa X", "hotline": "1"})
        self.assertEqual(r.status_code, 302)                 # a card type has no number

    def test_back_to_the_card_after_saving(self):
        url = reverse("card_detail", args=[self.ucb.pk])
        r = self.client.post(reverse("card_lists"), {"list": "bank", "action": "rename", "pk": self.bank.pk, "name": "UCB Bank",
                                                     "hotline": "16419", "next": url})
        self.assertRedirects(r, url, fetch_redirect_response=False)
        r = self.client.post(reverse("card_lists"), {"list": "bank", "action": "rename", "pk": self.bank.pk, "name": "UCB Bank",
                                                     "hotline": "16419", "next": "https://evil.example/"})
        self.assertRedirects(r, reverse("card_lists") + f"#bank-{self.bank.pk}", fetch_redirect_response=False)

    def test_call_now_on_the_card_page(self):
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertNotContains(r, 'href="tel:')
        self.assertContains(r, "customer care number — then call with one tap")
        CardBank.objects.filter(pk=self.bank.pk).update(hotline="16419")
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, 'href="tel:16419"')
        self.assertContains(r, "Call UCB Bank")

    def test_the_call_button_three_ways(self):
        req = RequestFactory().get("/cards/1/")
        req.user = self.me
        card = Card.objects.get(pk=self.ucb.pk)
        html = render_to_string("cards/_call_bank.html", {"c": card, "request": req})
        self.assertIn(f"#bank-{self.bank.pk}", html)
        self.assertIn("next=/cards/1/", html)
        CardBank.objects.filter(pk=self.bank.pk).update(hotline="16419")
        card = Card.objects.get(pk=self.ucb.pk)
        html = render_to_string("cards/_call_bank.html", {"c": card, "request": req, "tone": "primary"})
        self.assertIn('href="tel:16419"', html)
        self.assertIn("btn-primary", html)
        Card.objects.filter(pk=self.ucb.pk).update(bank=None)
        html = render_to_string("cards/_call_bank.html", {"c": Card.objects.get(pk=self.ucb.pk), "request": req})
        self.assertIn(reverse("card_edit", args=[self.ucb.pk]), html)


class BanglaTests(Base):
    """The new parts open in Bangla — a translation with a stray % would break them."""

    def test_pages_open_in_bangla(self):
        from django.utils import translation

        self.addCleanup(translation.activate, "en")
        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn", "card_plan": {"healthy": True}})
        CardBank.objects.create(user=self.me, name="UCB Bank", hotline="16419")
        Card.objects.filter(pk=self.ucb.pk).update(bank=CardBank.objects.get(name="UCB Bank"))
        self.client.force_login(self.me)
        self.client.cookies["django_language"] = "bn"
        today = date.today()
        self.spend("42000", today)
        self.repeat("Netflix", "1200", today.day)
        for url in (reverse("card_detail", args=[self.ucb.pk]), reverse("card_plan"), reverse("card_review"),
                    reverse("card_lists"), reverse("card_dashboard"), reverse("card_entry_add", args=[self.ucb.pk, "pay"])):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        r = self.client.get(reverse("card_plan"))
        self.assertContains(r, "বিল-দিন")
