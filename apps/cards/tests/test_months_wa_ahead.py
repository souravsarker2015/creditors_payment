"""Subscriptions and dollars month by month, family who have paid ahead, a break made longer from its reminder, and a merchant
without an email getting their statement by WhatsApp."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.urls import reverse

from .. import alerts as al, merchant_mail as mm, repeats as rp, watch as wt
from ..models import AddonCard, AddonSettle, Card, CardEntry, CardRepeat, Merchant
from .test_usd_fix import Base

T = date(2026, 12, 16)


class MonthTests(Base):
    def rep(self, name="Netflix", **kw):
        return CardRepeat.objects.create(**{"card": self.card, "name": name, "amount": D("1200"), "day": 10, "start": date(2026, 10, 10), **kw})

    def bought(self, rep, amount, day, **kw):
        return CardEntry.objects.create(card=self.card, kind="spend", amount=D(amount), date=day, repeat=rep, **kw)

    def test_by_month(self):
        n, s = self.rep(), self.rep("Spotify")
        self.bought(n, "1200", date(2026, 11, 10))
        self.bought(n, "1200", date(2026, 12, 10))
        self.bought(s, "400", date(2026, 12, 12))
        self.bought(n, "1200", date(2025, 12, 31))                      # over a year ago
        self.usd("10", date(2026, 12, 2))
        got = rp.by_month(self.me, T)
        subs = got["subs"]
        self.assertEqual((len(subs), subs[0]["start"], subs[-1]["start"]), (12, date(2026, 1, 1), date(2026, 12, 1)))
        self.assertEqual([m["total"] for m in subs[-3:]], [0, D("1200"), D("1600")])
        self.assertEqual((subs[-1]["pct"], subs[-1]["lines"]), (100, [("Netflix", D("1200")), ("Spotify", D("400"))]))
        self.assertEqual(got["usd"][-1]["lines"], [("City Amex", D("10"))])
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Month by month")
        self.assertContains(page, "$10")

    def test_a_dollar_refund_comes_off_and_many_are_folded(self):
        self.usd("10", date(2026, 12, 2))
        CardEntry.objects.create(card=self.card, kind="refund", usd=D("4"), usd_rate=D("120"), amount=D("480"), date=date(2026, 12, 3))
        self.assertEqual(rp.by_month(self.me, T)["usd"][-1]["total"], D("6"))
        for i in range(9):
            self.bought(self.rep(f"S{i}"), "100", date(2026, 12, 5))
        last = rp.by_month(self.me, T)["subs"][-1]
        self.assertEqual((len(last["lines"]), last["lines"][-1]), (rp.CHART_LINES, ("Others", D("400"))))

    def test_nothing_yet_no_chart(self):
        self.assertEqual(rp.by_month(self.me, T), {})
        self.assertNotContains(self.client.get(reverse("card_repeats")), 'id="months"')

    def test_a_break_made_longer_from_the_reminder(self):
        rep = self.rep()
        rp.hold(rep, T, 1)
        rep.refresh_from_db()
        day = rep.hold_until
        near = day - timedelta(days=2)
        self.at(near, 10)
        self.client.force_login(self.me)
        [a] = [a for a in al.build(self.me, near) if a.key.startswith("back:")]
        self.assertTrue(a.posts)
        label, url, data = a.posts[0]
        self.assertIn("more month", label)
        page = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(page, label)
        self.client.post(url, {**data, "next": reverse("card_dashboard")})
        rep.refresh_from_db()
        self.assertGreater(rep.hold_until, day)


class AheadTests(Base):
    def test_who_has_paid_ahead(self):
        rina = AddonCard.objects.create(card=self.card, name="Rina")
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("500"), date=date(2026, 12, 3), holder=rina)
        AddonSettle.objects.create(addon=rina, month=date(2026, 12, 1), amount=D("500"), date=T)
        self.assertEqual(wt.paid_until(self.me, T), {})
        self.assertNotContains(self.client.get(reverse("card_family")), "Paid ahead")
        AddonSettle.objects.create(addon=rina, month=date(2027, 2, 1), amount=D("500"), date=T)
        self.assertContains(self.client.get(reverse("card_family")), "Paid ahead until the end of February 2027")
        self.assertEqual(wt.family_years(self.me, T), [2026])            # next year isn't a year to look at yet


class WhatsAppStatementTests(Base):
    def setUp(self):
        super().setUp()
        self.m = Merchant.objects.create(user=self.me, name="Rahim Store", fee_rate=D("1"), phone="01711000000", statement_day=16)
        CardEntry.objects.create(card=self.card, kind="merchant", merchant=self.m, amount=D("20000"), fee=D("200"), date=date(2026, 12, 7))

    def got(self, day=T):
        return [a for a in al.build(self.me, day) if a.key.startswith("wastmt:")]

    def test_ready_to_send_and_ticked_off(self):
        [a] = self.got()
        self.assertTrue(a.action_url.startswith("https://wa.me/8801711000000?text="))
        [row] = mm.by_hand(self.me, T)
        text = mm.statement_text(self.me, row, T)
        self.assertRegex(text, "[\u0980-\u09ff]")
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "ve sent it")
        r = self.client.post(a.posts[0][1], {"next": reverse("card_dashboard")}, follow=True)
        self.assertContains(r, "has this month&#x27;s statement")
        self.assertEqual(self.got(), [])

    def test_not_with_an_email_a_missing_phone_or_nothing_held(self):
        for kw in ({"email": "r@example.com"}, {"phone": ""}, {"is_active": False}, {"statement_day": 0}):
            before = {k: getattr(self.m, k) for k in kw}
            Merchant.objects.filter(pk=self.m.pk).update(**kw)
            self.assertEqual(self.got(), [], kw)
            Merchant.objects.filter(pk=self.m.pk).update(**before)
        self.assertEqual(self.got(date(2026, 12, 14)), [])
        CardEntry.objects.filter(merchant=self.m).delete()
        self.assertEqual(self.got(), [])

    def test_only_your_own(self):
        from django.contrib.auth.models import User

        self.client.force_login(User.objects.create_user("other", password="x-long-pass-1"))
        self.assertEqual(self.client.post(reverse("card_merchant_statement_sent", args=[self.m.pk])).status_code, 404)
