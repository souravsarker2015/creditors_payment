"""Moving a balance to another bank (balance_move.py), the CIB report (cib.py), card papers (papers.py), a new card's first month
(first_month.py), the figures for a tax return (tax_year.py), and asking for a fee back as a favour (letter.fee_back)."""
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import ServerSettings

from .. import alerts as al
from .. import balance_move as bm
from .. import cib as cb
from .. import first_month as fm
from .. import papers as pp
from .. import services as sv
from .. import tax_year as ty
from ..models import BillCheck, Card, CardBank, CardEntry, CardPaper, ChargeType, EmiPlan, EntryKind, Merchant
from .test_fees_limit_addons import TODAY, Base


class Cards(Base):
    """Base, with the clock of every part on the same day."""

    def setUp(self):
        super().setUp()
        p = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        p.start()
        self.addCleanup(p.stop)


class MoveABalance(Cards):
    def setUp(self):
        super().setUp()
        self.a = self.card("BRAC", interest_rate=25)
        self.b = self.card("City", limit=100000)
        self.add(self.a, EntryKind.SPEND, "60000", TODAY - timedelta(days=40))
        self.url = reverse("card_move_balance")

    def ask(self, **q):
        return self.client.get(self.url, {"card": self.a.pk, "amount": 60000, "months": 6, **q})

    def test_every_way_for_the_same_amount_and_months(self):
        Merchant.objects.create(user=self.me, name="Karim", fee_rate=D("1.5"))
        m = self.ask(fee="2.3", rate="0").context["m"]
        cost = {w.key: w.cost for w in m.ways}
        self.assertEqual(cost["move"], D(1380))                                        # the fee alone
        self.assertEqual(cost["merchant"], D(3150))                                    # 1.5% of 60, 50, 40, 30, 20 and 10 thousand
        each = sv.emi_amount(D(60000), 6, D(25))
        self.assertEqual(cost["stay"], (each * 6 - 60000).quantize(D(1)))
        self.assertEqual([w.cost for w in m.ways], sorted(w.cost for w in m.ways))
        self.assertEqual(m.verdict, "yes")
        self.assertEqual(m.saves, min(v for k, v in cost.items() if k != "move") - 1380)

    def test_flat_interest_and_the_least_fee(self):
        m = self.ask(fee="2", least="1500", rate="10", flat="1").context["m"]
        self.assertEqual(m.move.fee, D(1500))                                          # 2% would be 1,200
        self.assertEqual(m.move.interest, D(3000))                                     # 10% of it all, for half a year
        self.assertTrue(m.flat)

    def test_the_most_the_fee_may_be(self):
        m = self.ask(fee="2.3", rate="9").context["m"]
        self.assertIsNotNone(m.most_fee)
        under, over = self.ask(fee=m.most_fee, rate="9").context["m"], self.ask(fee=m.most_fee + D("0.3"), rate="9").context["m"]
        self.assertGreaterEqual(under.saves, -1)
        self.assertLess(over.saves, 0)
        self.assertIsNone(self.ask(fee="1", rate="60", flat="1").context["m"].most_fee)

    def test_nothing_is_asked_until_the_offer_is_typed_and_wrong_numbers_are_said(self):
        self.assertEqual(self.ask().context["m"].ways, [])
        for bad in ({"fee": "abc"}, {"fee": "50"}, {"rate": "-1"}, {"amount": "0", "fee": "1"}, {"amount": "nan", "fee": "1"}):
            r = self.ask(**bad)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.context["m"].ways, [])
            self.assertContains(r, "One of the numbers can't be right")

    def test_writing_it_down(self):
        r = self.client.post(self.url, {"card": self.a.pk, "to": self.b.pk, "amount": "60000", "fee": "2", "rate": "9", "months": "6"})
        plan = EmiPlan.objects.get()
        self.assertRedirects(r, reverse("card_emi_detail", args=[plan.pk]))
        self.assertEqual((plan.card, plan.amount, plan.months, plan.rate, plan.fee), (self.b, D(60000), 6, D(9), D(0)))
        pay = CardEntry.objects.get(kind=EntryKind.PAY)
        self.assertEqual((pay.card, pay.from_card, pay.amount, pay.fee), (self.a, self.b, D(60000), D(1200)))
        self.assertEqual(sv.card_state(Card.objects.get(pk=self.a.pk), TODAY).owed, D(0))
        st = sv.card_state(Card.objects.get(pk=self.b.pk), TODAY)
        self.assertEqual(st.billable, D(1200))                                         # only the fee is on the next bill: the rest comes in parts
        self.assertGreaterEqual(st.owed, D(61200))
        self.client.post(self.url, {"card": self.a.pk, "to": self.b.pk, "amount": "60000", "fee": "2", "rate": "9", "months": "6"})      # tapped twice
        self.assertEqual(EmiPlan.objects.count(), 1)

    def test_more_than_is_owed_isnt_written_down(self):
        data = {"card": self.a.pk, "to": self.b.pk, "amount": "60001", "fee": "2", "rate": "9", "months": "6"}
        self.assertContains(self.client.get(self.url, data), "can be moved from BRAC")
        self.client.post(self.url, data)
        self.assertFalse(EmiPlan.objects.exists())

    def test_never_over_the_limit_and_then_nothing_is_written(self):
        self.b.limit = 61000
        self.b.save()
        data = {"card": self.a.pk, "to": self.b.pk, "amount": "60000", "fee": "2", "rate": "9", "months": "6"}
        self.assertContains(self.client.get(self.url, data), "Move a smaller part")
        self.client.post(self.url, data)
        self.assertFalse(EmiPlan.objects.exists() or CardEntry.objects.filter(kind=EntryKind.PAY).exists())
        self.b.limit = 61250                                       # the fee fits, its interest doesn't
        self.b.save()
        self.client.post(self.url, data)
        n = EmiPlan.objects.count(), CardEntry.objects.filter(kind=EntryKind.PAY).count()
        self.assertIn(n, ((0, 0), (1, 1)))                         # both or neither
        st = sv.card_state(Card.objects.get(pk=self.b.pk), TODAY)
        self.assertLessEqual(st.used, 61250)

    def test_a_card_that_cant_be_used_or_isnt_yours_is_never_the_target(self):
        self.b.lost_on = TODAY
        self.b.save()
        other = Card.objects.create(user=self.other, name="Theirs", statement_day=5, due_day=20, limit=10 ** 6) if hasattr(self, "other") else None
        for pk in filter(None, (self.b.pk, self.a.pk, other and other.pk)):
            self.assertIsNone(self.ask(to=pk, fee="1").context["m"].to)

    def test_nothing_owed_and_no_card(self):
        CardEntry.objects.all().delete()
        self.assertContains(self.client.get(self.url), "nothing to move")
        Card.objects.all().delete()
        self.assertContains(self.client.get(self.url), "No card yet")


class CibReport(Cards):
    def setUp(self):
        super().setUp()
        self.url = reverse("card_cib")
        self.c = self.card("BRAC", bank=CardBank.objects.create(user=self.me, name="BRAC Bank", email="care@example.com"), last4="1234")

    def line(self, card):
        return next(x for x in cb.lines(self.me, TODAY) if x.card.pk == card.pk)

    def test_what_it_should_say(self):
        self.assertEqual(self.line(self.c).tone, "good")
        self.add(self.c, EntryKind.SPEND, "5000", TODAY - timedelta(days=100))
        x = self.line(self.c)
        self.assertEqual(x.tone, "critical")
        self.assertIsNotNone(x.late_since)
        stopped = self.card("Old", is_active=False)
        self.assertIn("Still open", self.line(stopped).says)
        gone = self.card("Gone", is_active=False, closed_on=TODAY - timedelta(days=90))
        x = self.line(gone)
        self.assertEqual((x.says, x.proof), ("Closed, and nothing owed", False))
        CardPaper.objects.create(card=gone, kind="closed", place="blue file")
        self.assertTrue(self.line(gone).proof)
        self.assertEqual(cb.lines(self.me, TODAY)[0].card, self.c)                     # the late one first

    def test_it_says_who_can_look_it_up(self):
        r = self.client.get(self.url)
        self.assertContains(r, "Bangladesh Bank doesn't give it to people", html=False)
        self.assertContains(r, "Please show me my CIB report")
        self.assertContains(r, "care@example.com")
        self.assertContains(self.client.get(self.url, {"lang": "bn"}), "CIB")

    def test_the_letter_for_each_wrong_line(self):
        for why, says in (("open", "still shows it as open"), ("late", "I have paid my bills"), ("amount", "wrong amount"), ("notmine", "never took it")):
            r = self.client.get(self.url, {"card": self.c.pk, "why": why})
            self.assertIn(says, r.context["text"])
            self.assertIn("BRAC Bank", r.context["text"])
            self.assertIn("1234", r.context["text"]) if why != "notmine" else self.assertNotIn("1234", r.context["text"])
        gone = self.card("Gone", is_active=False, closed_on=TODAY)
        ask = lambda: self.client.get(self.url, {"card": gone.pk, "why": "open"}).context["text"]  # noqa: E731
        self.assertNotIn("closing letter is attached", ask())          # no letter kept: none is promised
        CardPaper.objects.create(card=gone, kind="closed", place="x")
        self.assertIn("Your closing letter is attached.", ask())
        self.assertIn("2,500", self.client.get(self.url, {"card": self.c.pk, "why": "amount", "right": "2500"}).context["text"])
        r = self.client.get(self.url, {"card": self.c.pk, "why": "amount", "right": "2500", "lang": "bn"})
        self.assertContains(r, f"?card={self.c.pk}&amp;why=amount&amp;right=2500&amp;lang=en#lt-text")     # the language is switched, the rest kept

    def test_a_bank_that_isnt_here(self):
        r = self.client.get(self.url, {"why": "notmine", "bank": "Sonali  Bank"})
        self.assertIn("Sonali Bank", r.context["text"])
        self.assertEqual(r.context["mail_to"], "")
        self.assertEqual(self.client.get(self.url, {"card": "999999"}).status_code, 200)
        Card.objects.all().delete()
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_pdf(self):
        r = self.client.post(self.url, {"action": "pdf", "text": "প্রিয় ব্যাংক\nplease", "subject": "x", "lang": "bn"})
        self.assertEqual(r["Content-Type"], "application/pdf")


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\x00\x00\x00\x03\x00\x01"
       b"\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82")


class Papers(Cards):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        o = override_settings(MEDIA_ROOT=self.media)
        o.enable()
        self.addCleanup(o.disable)
        self.c = self.card("BRAC")

    def test_kept_seen_and_deleted(self):
        add = reverse("card_paper_add")
        r = self.client.post(add, {"card": self.c.pk, "kind": "agree", "file": SimpleUploadedFile("a.png", PNG, "image/png")})
        self.assertRedirects(r, reverse("card_papers"))
        p = CardPaper.objects.get()
        self.assertIn(f"receipts/{self.me.pk}/", p.file.name)
        self.assertEqual(self.client.get(reverse("receipt_view", args=["card-paper", p.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse("card_papers")), "card-paper")
        self.client.logout()
        self.client.force_login(type(self.me).objects.create_user("stranger", password="x"))
        for name in ("card_paper_edit", "card_paper_delete"):
            self.assertEqual(self.client.post(reverse(name, args=[p.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("receipt_view", args=["card-paper", p.pk])).status_code, 404)
        self.client.force_login(self.me)
        self.client.post(reverse("card_paper_delete", args=[p.pk]))
        self.assertFalse(CardPaper.objects.exists())
        from apps.trash.models import DeletedItem

        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.latest("pk").pk]))
        self.assertEqual(self.client.get(reverse("receipt_view", args=["card-paper", CardPaper.objects.get().pk])).status_code, 200)

    def test_only_where_it_is(self):
        add = reverse("card_paper_add")
        self.assertContains(self.client.post(add, {"card": self.c.pk, "kind": "fees"}), "say where the paper is")
        self.assertContains(self.client.post(add, {"card": self.c.pk, "kind": "other", "place": "x"}), "Say what it is")
        self.client.post(add, {"card": self.c.pk, "kind": "fees", "place": "blue file", "title": "left from before"})
        p = CardPaper.objects.get()
        self.assertEqual((p.place, p.title), ("blue file", ""))
        other = Card.objects.create(user=type(self.me).objects.create_user("x2", password="x"), name="Theirs", statement_day=5, due_day=20)
        self.assertEqual(self.client.post(add, {"card": other.pk, "kind": "fees", "place": "x"}).status_code, 200)
        self.assertEqual(CardPaper.objects.count(), 1)

    def test_each_card_has_its_places(self):
        gone = self.card("Gone", is_active=False, closed_on=TODAY - timedelta(days=5))
        self.card("Stopped", is_active=False)
        CardPaper.objects.create(card=gone, kind="agree", place="x")
        f = pp.folders(self.me)
        self.assertEqual([x.card.name for x in f], ["Gone", "BRAC"])                   # without its closing letter: first
        self.assertEqual([s.kind for s in f[0].slots], ["closed"])
        self.assertEqual(len(f[0].more), 1)
        self.assertEqual([s.kind for s in f[1].missing], ["agree", "fees"])

    def test_the_bell_asks_for_the_closing_letter(self):
        every = ServerSettings.load().card_dispute_days
        gone = self.card("Gone", is_active=False, closed_on=TODAY - timedelta(days=pp.ASK_AFTER))
        keys = lambda day: [a.key for a in al.care_steps(self.me, day) if a.key.startswith("closepaper")]  # noqa: E731
        self.assertEqual(keys(TODAY - timedelta(days=1)), [])
        self.assertEqual(keys(TODAY), [f"closepaper:{gone.pk}:0"])
        self.assertEqual(keys(TODAY + timedelta(days=every)), [f"closepaper:{gone.pk}:1"])
        self.assertEqual(keys(TODAY + timedelta(days=200)), [])
        CardPaper.objects.create(card=gone, kind="closed", place="blue file")
        self.assertEqual(keys(TODAY), [])

    def test_the_closed_card_asks_for_its_letter(self):
        gone = self.card("Gone", is_active=False, closed_on=TODAY - timedelta(days=5), close_ref="SR-9", last4="4321")
        url = reverse("card_close", args=[gone.pk])
        r = self.client.get(url)
        self.assertIn("SR-9", r.context["text"])
        self.assertIn("nothing is owed", r.context["text"])
        self.assertContains(r, "Gone is closed")
        self.assertNotContains(r, "Settle these first")
        self.assertEqual(self.client.post(url, {"action": "pdf", "text": "a", "lang": "en"})["Content-Type"], "application/pdf")
        CardPaper.objects.create(card=gone, kind="closed", place="blue file")
        self.assertContains(self.client.get(url), "closing letter is kept")

    def test_closing_it_goes_on_to_the_letter(self):
        url = reverse("card_close", args=[self.c.pk])
        self.assertRedirects(self.client.post(url, {"action": "done"}), url)


class FirstMonth(Cards):
    def setUp(self):
        super().setUp()
        self.c = self.card("New", opened_on=TODAY - timedelta(days=4), opening_date=TODAY - timedelta(days=4), statement_day=8, due_day=25, annual_fee=5000, annual_fee_month=3, waive_count=3)
        self.url = reverse("card_first", args=[self.c.pk])

    def steps(self, day=TODAY):
        return {s.key: s for s in fm.look(Card.objects.get(pk=self.c.pk), day).steps}

    def test_each_step_has_its_day(self):
        s = self.steps()
        first = sv.bill_for(self.c, self.c.opened_on)
        self.assertEqual(s["activate"].by, self.c.opened_on + timedelta(days=3))
        self.assertEqual(s["pay"].by, sv.due_for(self.c, first))
        self.assertEqual(s["check"].by, first + timedelta(days=3))
        self.assertIn("3 more purchases", s["waive"].text)
        r = self.client.get(self.url)
        self.assertContains(r, "Next: Activate it")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.c.pk])), "New card. Next: Activate it")

    def test_ticking_and_taking_it_back(self):
        self.client.post(self.url, {"tick": "activate"})
        self.client.post(self.url, {"tick": "activate"})
        self.client.post(self.url, {"tick": "hack"})
        self.c.refresh_from_db()
        self.assertEqual(self.c.start_done, ["activate"])
        self.assertTrue(self.steps()["activate"].done)
        self.client.post(self.url, {"untick": "activate"})
        self.c.refresh_from_db()
        self.assertEqual(self.c.start_done, [])

    def test_what_the_app_sees_by_itself(self):
        s = self.steps()
        self.assertFalse(s["details"].done or s["papers"].done or s["pay"].done or s["check"].done)
        self.assertIn("the bank", s["details"].text)
        self.c.bank = CardBank.objects.create(user=self.me, name="EBL", hotline="16230")
        self.c.limit, self.c.interest_rate = 50000, 25
        self.c.save()
        for k in ("agree", "fees"):
            CardPaper.objects.create(card=self.c, kind=k, place="x")
        s = self.steps()
        self.assertTrue(s["details"].done and s["papers"].done)
        first = sv.bill_for(self.c, self.c.opened_on)
        self.add(self.c, EntryKind.SPEND, "900", self.c.opened_on)
        later = first + timedelta(days=2)
        s = self.steps(later)
        self.assertFalse(s["pay"].done or s["check"].done or s["pay"].wait)
        self.assertIn("amount=900", s["pay"].url)
        BillCheck.objects.create(card=self.c, bill_date=first, total=900)
        self.add(self.c, EntryKind.PAY, "900", first + timedelta(days=1))
        s = self.steps(later)
        self.assertTrue(s["pay"].done and s["check"].done)

    def test_the_bell_in_the_first_month(self):
        keys = lambda day: [a.key for a in al.care_steps(self.me, day) if a.key.startswith("first:")]  # noqa: E731
        got = self.c.opened_on
        self.assertEqual(keys(got + timedelta(days=2)), [])
        self.assertEqual(keys(got + timedelta(days=3)), [f"first:{self.c.pk}:0"])
        self.assertEqual(keys(got + timedelta(days=10)), [f"first:{self.c.pk}:1"])
        self.assertEqual(keys(got + timedelta(days=31)), [])
        Card.objects.filter(pk=self.c.pk).update(start_done=["activate", "pin"])
        a = next(a for a in al.care_steps(self.me, TODAY) if a.key.startswith("first:"))
        self.assertIn("one small thing", a.title)
        Card.objects.filter(pk=self.c.pk).update(start_done=["activate", "pin", "sms"])
        self.assertEqual(keys(TODAY), [])

    def test_put_away_and_without_a_day(self):
        self.client.post(self.url, {"away": "1"})
        self.assertNotContains(self.client.get(reverse("card_detail", args=[self.c.pk])), "New card. Next")
        self.assertEqual([a for a in al.care_steps(self.me, TODAY) if a.key.startswith("first:")], [])
        self.client.post(self.url, {"again": "1"})
        self.assertContains(self.client.get(reverse("card_detail", args=[self.c.pk])), "New card. Next")
        old = self.card("Old")
        here = reverse("card_first", args=[old.pk])
        self.assertContains(self.client.get(here), "When did you get Old?")
        for bad in ("", "x", "2999-01-01", "2026-02-31"):
            self.assertEqual(self.client.post(here, {"opened": bad}).status_code, 302)
        old.refresh_from_db()
        self.assertIsNone(old.opened_on)
        self.client.post(here, {"opened": "2020-05-05"})
        old.refresh_from_db()
        self.assertEqual(old.opened_on, date(2020, 5, 5))
        r = self.client.get(here)
        self.assertNotContains(r, 'class="fst-by"')                                    # those days are long past

    def test_which_card(self):
        self.assertRedirects(self.client.get(reverse("card_first_any")), self.url)
        self.card("New2", opened_on=TODAY)
        self.assertContains(self.client.get(reverse("card_first_any")), "New2")


class TaxYear(Cards):
    def setUp(self):
        super().setUp()
        self.c = self.card("BRAC", opening_date=date(2025, 1, 1), opening_balance=1000)
        self.url = reverse("card_tax_year")

    def test_what_was_owed_on_30_june(self):
        self.add(self.c, EntryKind.SPEND, "4000", date(2025, 6, 30))          # the year before
        self.add(self.c, EntryKind.SPEND, "3000", date(2025, 7, 1))
        self.add(self.c, EntryKind.REFUND, "500", date(2026, 6, 30))
        self.add(self.c, EntryKind.CHARGE, "575", date(2026, 6, 1), charge_type=ChargeType.LATE)
        self.add(self.c, EntryKind.SPEND, "9000", date(2026, 7, 1))           # the next one
        x = ty.look(self.me, 2026)
        self.assertEqual((x.owed, x.bought, x.bank), (D("8075"), D("2500"), D("575")))
        r = ty.look(self.me, 2025)
        self.assertEqual((r.owed, r.bought), (D(5000), D(4000)))

    def test_years_and_the_page(self):
        self.assertEqual(ty.years(self.me, date(2026, 6, 30)), [2025])
        self.assertEqual(ty.years(self.me, date(2026, 7, 1)), [2026, 2025])
        r = self.client.get(self.url, {"year": "1900"})
        self.assertEqual(r.status_code, 200)
        for kind in ("pdf", "xlsx"):
            self.assertEqual(self.client.get(self.url, {"export": kind}).status_code, 200)
        Card.objects.update(opening_date=TODAY)
        self.assertContains(self.client.get(self.url), "No finished income year")

    def test_a_card_added_later_is_said(self):
        self.card("Later", opening_date=date(2026, 7, 2))
        new = self.card("Brand new", opening_date=date(2026, 7, 2), opened_on=date(2026, 7, 2))
        x = ty.look(self.me, 2026)
        self.assertEqual([r.card.name for r in x.unknown], ["Later"])
        self.assertNotIn(new.pk, [r.card.pk for r in x.rows])


class AskNicely(Cards):
    def test_a_late_or_yearly_fee_asked_back(self):
        c = self.card("BRAC", last4="1234")
        fee = self.add(c, EntryKind.CHARGE, "575", TODAY - timedelta(days=3), charge_type=ChargeType.LATE)
        url = reverse("card_letter", args=[fee.pk])
        r = self.client.get(url, {"why": "kind"})
        self.assertIn("this once, as a favour", r.context["text"])
        self.assertIn("575", r.context["text"])
        self.assertContains(r, "Ask on the phone first")
        self.assertNotContains(self.client.get(reverse("card_entry_detail", args=[fee.pk])), "?why=kind")      # the app says it's wrong: no favour needed
        CardEntry.objects.filter(pk=fee.pk).update(fee_checked=True)
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[fee.pk])), "?why=kind")
        self.assertNotIn("favour", self.client.get(url).context["text"])               # only when it's picked
        CardEntry.objects.filter(pk=fee.pk).update(disputed_on=TODAY)
        self.assertNotIn("favour", self.client.get(url, {"why": "kind", "to": "bb"}).context["text"])
        tax = self.add(c, EntryKind.CHARGE, "50", TODAY, charge_type=ChargeType.VAT)
        self.assertNotIn("kind", dict(self.client.get(reverse("card_letter", args=[tax.pk])).context["reasons"]))
