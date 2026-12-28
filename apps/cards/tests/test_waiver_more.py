"""Skipping the annual fee, round two: either target or both, the smallest purchase that counts, regular charges that
count by themselves, the pace, the reminders (dashboard, email, bell) and the admin's days for them."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile, day_list, validate_days
from apps.notifications.models import Notification
from apps.notifications import services as ns

from .. import alerts as al
from .. import services as sv
from ..forms import CardForm
from ..models import Card, CardEntry, CardRepeat, Merchant

PW = "Str0ng-pass-123"
TODAY = date(2026, 12, 11)


class Base(TestCase):
    """UCB: bill on the 5th, a ৳3,450 fee on the April bill. Its year: 6 Apr 2026 – 5 Apr 2027 (250 of 365 days gone)."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("500000"), statement_day=5, due_day=25, bill_covers="day",
                                       opening_date=date(2026, 1, 1), annual_fee=D("3450"), annual_fee_month=4, waive_count=12)
        rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("1000"), date=date(2026, 4, 6))
        CardEntry.objects.create(card=self.ucb, kind="merchant", amount=D("20000"), date=date(2026, 11, 10), merchant=rahim, fee=D("200"))

    def set(self, **kw):
        Card.objects.filter(pk=self.ucb.pk).update(**kw)
        self.ucb.refresh_from_db()

    def w(self, day=TODAY):
        return sv.waiver(Card.objects.get(pk=self.ucb.pk), day)

    def netflix(self, amount="1200"):
        return CardRepeat.objects.create(card=self.ucb, name="Netflix", amount=D(amount), day=15, start=date(2026, 1, 1),
                                         last_made=date(2026, 11, 15))


class RuleTests(Base):
    def test_either_one_or_both(self):
        self.set(waive_spend=D("20000"))                   # 2 of 12 purchases, ৳21,000 of ৳20,000
        w = self.w()
        self.assertEqual((w.either, w.done, w.pct), (False, False, 16))     # stored default: both are needed (as before)
        self.set(waive_rule="any")
        w = self.w()
        self.assertEqual((w.either, w.done, w.pct, w.tone), (True, True, 100, "good"))
        self.set(waive_spend=D("50000"))
        w = self.w()
        self.assertEqual(w.left_text, "10 more purchases or ৳29,000 more spending")
        self.assertIn("10 more purchases or ৳29,000 more spending on it by 5 Apr", w.text)
        self.assertEqual(al._have(w), "2 of 12 purchases or ৳21,000 of ৳50,000 spent")

    def test_the_smallest_purchase_that_counts(self):
        self.set(waive_min=D("5000"))
        w = self.w()
        self.assertEqual((w.count, w.spent), (1, D("20000")))     # the ৳1,000 one is under it

    def test_a_new_card_starts_on_either_one(self):
        self.assertEqual(CardForm(user=self.me).fields["waive_rule"].initial, "any")
        self.assertNotEqual(CardForm(user=self.me, instance=self.ucb).fields["waive_rule"].initial, "any")
        data = {"name": "EBL", "statement_day": 20, "due_day": 10, "opening_date": "2026-01-01", "color": "blue",
                "annual_fee": "2300", "annual_fee_month": 2, "waive_count": 18, "waive_spend": "300000", "waive_min": "500"}
        f = CardForm(data, user=self.me)                   # an old page that doesn't send the rule: the stored default
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual((f.cleaned_data["waive_rule"], f.cleaned_data["waive_min"]), ("all", D("500")))
        f = CardForm({**data, "waive_rule": "any"}, user=self.me)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save(commit=False).waive_rule, "any")


class ComingAndPaceTests(Base):
    def test_regular_charges_count_towards_it(self):
        self.netflix()                                      # 15 Dec, Jan, Feb, Mar: 4 before 5 Apr
        w = self.w()
        self.assertEqual((w.count, w.coming_count, w.self_left, w.per_month), (2, 4, 6, 2))
        self.assertEqual(w.text, "10 more purchases on it by 5 Apr and the bank skips the ৳3,450 fee. Your regular charges "
                                 "(Netflix) add 4 of them by then. That's about 2 a month.")
        self.assertEqual(w.dots, ["done"] * 2 + ["soon"] * 4 + [""] * 6)
        self.set(waive_count=6)
        w = self.w()
        self.assertEqual((w.will_do, w.pace, w.tone), (True, "will", "good"))
        self.assertIn("Your regular charges (Netflix) get it there by themselves.", w.text)
        self.assertIsNone(al.waive_alert(w, TODAY, ([60, 30], True), "/c/"))   # nothing to remind of

    def test_a_regular_charge_under_the_smallest_does_not_count(self):
        self.netflix("300")
        self.set(waive_min=D("500"))
        self.assertEqual(self.w().coming, [])

    def test_the_pace(self):
        w = self.w()
        self.assertEqual((w.time_pct, w.pct, w.pace), (68, 16, "behind"))
        self.set(waive_count=3)
        self.assertEqual(self.w().pace, "on")               # 66% with 68% of the year gone
        self.set(waive_count=None, waive_spend=D("25000"))
        self.assertEqual(self.w().pace, "ahead")            # 84%
        self.set(waive_count=40, waive_spend=None)
        self.assertEqual(self.w().dots, [])                  # past 36 purchases: the bar


class AlertTests(Base):
    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("700"), date=date(2026, 12, 20))

    def alert(self, day, prefix="waive"):
        return next((a for a in al.build(self.me, day) if a.key.startswith(prefix + ":")), None)

    def test_a_reminder_on_each_of_the_admins_days(self):
        a = self.alert(date(2027, 2, 10))                    # 54 days left: the 60-day one
        self.assertEqual((a.key, a.level, a.email), (f"waive:{self.ucb.pk}:2027-04-05:60", "info", True))
        self.assertEqual(a.title, "UCB: 9 more purchases by 5 Apr skips the ৳3,450 fee")
        self.assertEqual(a.action_url, reverse("card_entry_add", args=[self.ucb.pk, "spend"]))
        self.assertTrue(a.url.endswith("#waiver"))
        a = self.alert(date(2027, 3, 25))                    # 11 days: the 14-day one, a warning now
        self.assertEqual((a.key, a.level), (f"waive:{self.ucb.pk}:2027-04-05:14", "warn"))
        s = ServerSettings.load()
        s.card_waive_days, s.card_waive_pace = "", False
        s.save()
        self.assertIsNone(self.alert(date(2027, 3, 25)))

    def test_behind_once_a_month_before_those_days(self):
        a = self.alert(TODAY, "waivepace")
        self.assertEqual((a.key, a.dashboard, a.email), (f"waivepace:{self.ucb.pk}:2026-12", False, True))
        self.assertEqual(a.title, "UCB: a little behind on skipping the ৳3,450 fee")
        self.assertIn("So far: 2 of 12 purchases, with 4 months to go.", a.text)
        self.assertIsNone(self.alert(date(2026, 5, 20), "waivepace"))   # too early in the year to say
        s = ServerSettings.load()
        s.card_waive_pace = False
        s.save()
        self.assertIsNone(self.alert(TODAY, "waivepace"))

    def test_the_good_news_once(self):
        self.set(waive_count=3)
        a = self.alert(date(2027, 1, 5), "waived")
        self.assertEqual((a.key, a.level), (f"waived:{self.ucb.pk}:2027-04-05", "good"))
        self.assertIn("3 of 3 purchases since 6 Apr.", a.text)
        self.assertIsNone(self.alert(date(2027, 1, 5)))      # no more "x more by" reminders

    def test_no_target_keeps_the_old_word(self):
        self.set(waive_count=None)
        a = self.alert(date(2027, 3, 10), "annual")
        self.assertIn("put its target on the card", a.text)

    def test_the_bell_says_the_same(self):
        ns.scan(self.me, date(2027, 2, 10))
        n = Notification.objects.get(user=self.me, key__startswith="card-waive:")
        self.assertEqual(n.title, "UCB: 9 more purchases by 5 Apr skips the ৳3,450 fee")
        ns.scan(self.me, date(2027, 3, 25))                  # the next day's reminder: the old one is read
        self.assertEqual(Notification.objects.filter(user=self.me, key__startswith="card-waive:", read_at__isnull=True).count(), 1)
        self.set(waive_count=3)
        ns.scan(self.me, date(2027, 3, 26))
        n = Notification.objects.get(user=self.me, key__startswith="card-waive:waived:")
        self.assertEqual(n.level, "good")


class AdminTests(Base):
    def test_the_days(self):
        self.assertEqual(day_list("3,60, 14 ;14"), [60, 14, 3])
        self.assertEqual(day_list(""), [])
        for bad in ("60, abc", "400", "0", ",".join(str(i) for i in range(1, 13))):
            with self.assertRaises(Exception, msg=bad):
                validate_days(bad)

    def test_the_admin_sets_them(self):
        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        self.client.force_login(self.me)
        r = self.client.get(reverse("server_settings"))
        self.assertContains(r, "Skipping the annual fee")
        r = self.client.post(reverse("server_settings"), {"action": "carduse", "carduse-card_waive_days": "3,60, 14"})
        self.assertRedirects(r, reverse("server_settings") + "#carduse", fetch_redirect_response=False)
        s = ServerSettings.current()
        self.assertEqual((s.card_waive_days, s.card_waive_pace, s.card_use_days), ("60, 14, 3", False, 5))
        r = self.client.post(reverse("server_settings"), {"action": "carduse", "carduse-card_waive_days": "60, abc"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ServerSettings.current().card_waive_days, "60, 14, 3")


class PageTests(TestCase):
    """On the real today: a fee bill a few months off."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = date.today()
        month = (self.today.month + 3 - 1) % 12 + 1
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("500000"), statement_day=5, due_day=25,
                                       opening_date=self.today - timedelta(days=400), annual_fee=D("3450"),
                                       annual_fee_month=month, waive_count=12, waive_min=D("500"))
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("900"), date=self.today)

    def test_the_card_and_the_dashboard(self):
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, 'id="waiver"')
        self.assertContains(r, 'class="wv-dots"')
        self.assertContains(r, "Record a purchase")
        self.assertContains(r, "Each of at least ৳500.")
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "৳3,450 still to win")

    def test_a_purchase_under_the_smallest_says_so(self):
        r = self.client.post(reverse("card_entry_add", args=[self.ucb.pk, "spend"]),
                             {"card": self.ucb.pk, "amount": "300", "date": self.today.isoformat(), "note": ""}, follow=True)
        self.assertIn("This one doesn't count towards skipping the annual fee: the bank counts purchases of ৳500 or more.",
                      [str(m) for m in r.context["messages"]])

    def test_pages_open_in_bangla(self):
        from django.utils import translation

        self.addCleanup(translation.activate, "en")
        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn"})
        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        self.client.cookies["django_language"] = "bn"
        for url in (reverse("card_detail", args=[self.ucb.pk]), reverse("card_dashboard"), reverse("card_edit", args=[self.ucb.pk]),
                    reverse("server_settings"), reverse("card_review")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, "ফি · ")
