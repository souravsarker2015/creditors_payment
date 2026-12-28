""""My cards": every card on one page (stopped ones too), the most urgent first, found from the bar at the
top. Also: the cash / transfer limit shown while sending money, and a warning when the dollar part fills up."""
import json
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.wallets.models import Wallet

from .. import alerts as al
from .. import services as sv
from ..models import Card, CardEntry

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.start = self.today - timedelta(days=90)
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="City Visa", statement_day=5, due_day=25, limit=D("100000"),
                                        opening_date=self.start)

    def make(self, name, **kw):
        kw.setdefault("statement_day", 10)
        kw.setdefault("due_day", 28)
        return Card.objects.create(user=self.me, name=name, opening_date=self.start, **kw)


class ListPageTests(Base):
    def test_every_card_is_listed_stopped_and_paid_off_ones_too(self):
        self.make("Old DBBL", is_active=False)
        r = self.client.get(reverse("card_list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "City Visa")
        self.assertContains(r, "Old DBBL")
        self.assertContains(r, "Use again")             # the stopped one can be brought back from here
        self.assertEqual((r.context["n_active"], r.context["n_stopped"]), (1, 1))
        # the dashboard leaves a stopped, paid-off card out — this page is the way back to it
        self.assertNotIn("Old DBBL", [s.card.name for s in self.client.get(reverse("card_dashboard"), {"part": "all"}).context["states"]])

    def test_a_card_with_a_bill_comes_before_one_with_nothing_to_pay(self):
        quiet = self.make("A quiet card", limit=D("50000"))
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("5000"), date=self.today - timedelta(days=40))
        rows = self.client.get(reverse("card_list")).context["rows"]
        names = [r["c"].name for r in rows]
        self.assertTrue(sv.card_state(self.card, self.today).bills)
        self.assertLess(names.index("City Visa"), names.index(quiet.name))
        data = [x["name"] for x in self.client.get(reverse("card_list")).context["js"]]
        self.assertEqual(data, [n.lower() for n in names])     # the page's sort starts from this order

    def test_the_figures_add_up(self):
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("2500"), date=self.today)
        self.make("UCB", limit=D("50000"))
        r = self.client.get(reverse("card_list"))
        self.assertEqual(r.context["owed"], D("2500"))
        self.assertEqual(r.context["limit"], D("150000"))
        self.assertEqual(r.context["available"], D("147500"))

    def test_only_your_own_cards(self):
        other = User.objects.create_user("other", "o@example.com", PW)
        Card.objects.create(user=other, name="Not mine", statement_day=1, due_day=20, opening_date=self.start)
        self.assertNotContains(self.client.get(reverse("card_list")), "Not mine")

    def test_no_card_yet(self):
        self.card.delete()
        r = self.client.get(reverse("card_list"))
        self.assertContains(r, "No card yet")

    def test_use_again_comes_back_to_the_list(self):
        old = self.make("Old DBBL", is_active=False)
        r = self.client.post(reverse("card_toggle", args=[old.pk]), {"next": reverse("card_list")})
        self.assertRedirects(r, reverse("card_list"))
        old.refresh_from_db()
        self.assertTrue(old.is_active)
        # without a next it still opens the card
        r = self.client.post(reverse("card_toggle", args=[old.pk]))
        self.assertRedirects(r, reverse("card_detail", args=[old.pk]))

    def test_the_dollar_part_cash_limit_and_expiry_show(self):
        self.card.usd_limit, self.card.usd_rate, self.card.cash_limit = D("500"), D("120"), D("20000")
        m = (self.today.month % 12) + 1
        self.card.expiry = f"{m:02d}/{(self.today.year + (1 if m == 1 else 0)) % 100:02d}"
        self.card.save()
        r = self.client.get(reverse("card_list"))
        self.assertContains(r, "$0 of $500 used")
        self.assertContains(r, "Cash / transfer left")
        self.assertContains(r, "check the bank has sent the new card")

    def test_bangla(self):
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("card_list"), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "আমার কার্ড")
        self.assertContains(r, "কার্ড খুলুন")


class DashboardButtonTests(Base):
    def test_my_cards_is_in_the_bar_at_the_top(self):
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        html = r.content.decode()
        self.assertIn(f'<a href="{reverse("card_list")}" class="cnav-item"', html)
        self.assertLess(html.find('class="cnav"'), html.find("page-title"))
        self.assertContains(r, "See all 1 card")

    def test_every_card_can_be_changed_from_the_list_and_deleting_comes_back_to_it(self):
        old = self.make("Old DBBL", is_active=False)
        url = reverse("card_list")
        r = self.client.get(url)
        for c in (self.card, old):
            for name in ("card_edit", "card_toggle", "card_delete"):
                self.assertContains(r, reverse(name, args=[c.pk]))
        self.assertContains(r, "Delete this card with everything recorded on it?")
        self.assertRedirects(self.client.post(reverse("card_delete", args=[old.pk]), {"next": url}), url)
        self.assertFalse(Card.objects.filter(pk=old.pk).exists())
        self.assertRedirects(self.client.post(reverse("card_delete", args=[self.card.pk]), {"next": "https://evil.example/"}),
                             reverse("card_dashboard"))

    def test_all_stopped_points_to_the_old_cards(self):
        self.card.is_active = False
        self.card.save()
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertEqual(r.context["states"], [])        # paid off and stopped: the dashboard has nothing to show for it
        self.assertContains(r, reverse("card_list"))     # but "My cards" still leads to it

    def test_with_no_card_yet_the_bar_is_still_there(self):
        self.card.delete()
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, 'class="cnav"')
        self.assertContains(r, reverse("card_create"))
        self.assertNotContains(r, "See all ")


class CashLimitTests(Base):
    def setUp(self):
        super().setUp()
        self.card.cash_limit = D("10000")
        self.card.save()
        self.bkash = Wallet.objects.create(user=self.me, name="bKash", kind="mobile", opening_date=self.start)

    def cash(self, amount, fee="0"):
        return CardEntry.objects.create(card=self.card, kind="cash", amount=D(amount), fee=D(fee), wallet=self.bkash, date=self.today)

    def test_what_is_left_of_the_cash_limit(self):
        e = self.cash("7000", "100")
        self.assertEqual(sv.cash_used(self.card, self.today), (D("7100"), D("2900")))
        self.assertEqual(sv.cash_used(self.card, self.today, exclude=e.pk), (D("0"), D("10000")))   # editing it

    def test_no_cash_limit_nothing_to_count(self):
        self.card.cash_limit = None
        self.assertEqual(sv.cash_used(self.card, self.today), (None, None))

    def test_the_form_knows_what_is_left(self):
        self.cash("4000")
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"]))
        g = json.loads(json.dumps(r.context["guide"]))
        self.assertEqual(g["cash"][str(self.card.pk)], {"limit": 10000.0, "left": 6000.0})
        self.assertContains(r, "left of the cash / transfer limit until the next bill")

    def test_going_over_still_warns_after_saving(self):
        self.cash("9000")
        r = self.client.post(reverse("card_entry_add", args=[self.card.pk, "cash"]), {
            "card": self.card.pk, "wallet": self.bkash.pk, "amount": "2000", "date": self.today.isoformat()}, follow=True)
        self.assertContains(r, "More than the card")


class DollarPartAlertTests(Base):
    def setUp(self):
        super().setUp()
        self.card.usd_limit, self.card.usd_rate = D("500"), D("120")
        self.card.save()

    def spend(self, usd):
        CardEntry.objects.create(card=self.card, kind="spend", usd=D(usd), usd_rate=D("120"), amount=D(usd) * 120, date=self.today)

    def alerts(self):
        return [a for a in al.build(self.me, self.today) if a.key.startswith("usd:")]

    def test_quiet_below_80_percent(self):
        self.spend("300")
        self.assertEqual(self.alerts(), [])

    def test_nearly_full_shows_on_the_dashboard_only(self):
        self.spend("450")
        [a] = self.alerts()
        self.assertEqual(a.level, "info")
        self.assertIn("90%", a.title)
        self.assertFalse(a.email)
        self.assertIn("currency=usd", a.action_url)

    def test_full_is_emailed_too(self):
        self.spend("500")
        [a] = self.alerts()
        self.assertEqual(a.level, "warn")
        self.assertIn("full", a.title)
        self.assertTrue(a.email)
