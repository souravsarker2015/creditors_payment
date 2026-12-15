"""Repeating purchases, more: a family plan split by percentage, each subscription's price over the past year, where
to cancel one, a year of subscriptions person by person, and the repeating purchases in the phone's calendar file."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.core.tests.test_my_backup import MyBackupBase
from apps.core import personal_backup as pb

from .. import repeats as rp
from .. import watch as wt
from ..models import AddonCard, Card, CardEntry, CardRepeat, CardShare, EntryKind, RepeatPart
from .test_family_statement import TODAY            # 14 Dec 2026
from .test_split_repeat_summary import _Today


class PercentSplitTests(_Today):
    def setUp(self):
        super().setUp()
        self.abba = AddonCard.objects.create(card=self.c, name="Abba", last4="1111")
        self.r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=5, category=self.food, start=date(2026, 12, 1))
        self.r.share_with.set([self.rina, self.abba])

    def form(self, **extra):
        data = {"name": "Netflix", "card": self.c.pk, "amount": "1200", "day": "5", "every": "1", "start": "2026-12-01",
                "category": self.food.pk, "share_with": [self.rina.pk, self.abba.pk], "share_me": "on"}
        data.update(extra)
        return self.client.post(reverse("card_repeat_edit", args=[self.r.pk]), data, follow=True)

    def test_each_pays_their_percentage_and_you_the_rest(self):
        RepeatPart.objects.create(repeat=self.r, addon=self.abba, percent=D("50"))
        RepeatPart.objects.create(repeat=self.r, addon=self.rina, percent=D("25"))
        rp.make_due(self.me, TODAY)
        self.assertEqual(dict(CardShare.objects.values_list("addon__name", "amount")), {"Abba": D("600.00"), "Rina": D("300.00")})
        st = wt.statement(self.rina, date(2026, 12, 1), TODAY)
        self.assertEqual(st.spent, D("300.00"))
        e = CardEntry.objects.get(repeat=self.r)
        self.assertEqual(self.client.get(reverse("card_entry_detail", args=[e.pk])).context["share_mine"], D("300.00"))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Family plan:")
        self.assertContains(page, '<span class="rp-part">Abba <b>৳600</b> <small>50%</small></span>', html=True)
        self.assertContains(page, '<span class="rp-part">you <b>৳300</b> <small>25%</small></span>', html=True)

    def test_the_form_saves_percentages_and_checks_them(self):
        r = self.form(share_how="pct", **{f"pct_{self.abba.pk}": "60", f"pct_{self.rina.pk}": "40"})
        self.assertContains(r, "Netflix is changed.")
        self.assertEqual(dict(self.r.parts.values_list("addon__name", "percent")), {"Abba": D("60"), "Rina": D("40")})
        self.r.refresh_from_db()
        self.assertFalse(self.r.share_me)                         # 100% is theirs: nothing left for you
        r = self.form(share_how="pct", **{f"pct_{self.abba.pk}": "70", f"pct_{self.rina.pk}": "40"})
        self.assertContains(r, "Their parts come to 110% — more than all of it.")
        r = self.form(share_how="pct", **{f"pct_{self.abba.pk}": "70", f"pct_{self.rina.pk}": ""})
        self.assertContains(r, "Put Rina&#x27;s part, from 1 to 100%.")
        self.assertEqual(self.r.parts.count(), 2)                  # unchanged
        self.form(share_how="equal")                               # back to equal parts
        self.assertEqual(self.r.parts.count(), 0)
        self.r.refresh_from_db()
        self.assertEqual([p.pct.quantize(D("0.01")) for p in rp.share_plan(self.r)], [D("33.33")] * 3)

    def test_the_form_shows_them_again(self):
        RepeatPart.objects.create(repeat=self.r, addon=self.abba, percent=D("50"))
        RepeatPart.objects.create(repeat=self.r, addon=self.rina, percent=D("25"))
        page = self.client.get(reverse("card_repeat_edit", args=[self.r.pk]))
        self.assertEqual(page.context["form"].share_mode(), "pct")
        self.assertContains(page, f'name="pct_{self.abba.pk}" value="50"')
        self.assertContains(page, "You pay the rest")

    def test_one_a_family_member_uses_isn_t_shared(self):
        self.r.holder = self.abba
        self.r.save()
        self.assertEqual(rp.share_plan(self.r), [])
        rp.make_due(self.me, TODAY)
        self.assertFalse(CardShare.objects.exists())

    def test_the_parts_add_up_exactly(self):
        self.r.amount = D("1000")
        self.r.save()
        parts = rp.share_amounts(self.r, D("1000"))
        self.assertEqual([a for _p, a in parts], [D("333.33"), D("333.33"), D("333.34")])


class PriceHistoryTests(_Today):
    def entry(self, r, on, amount=None, usd=None):
        return CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=amount or usd * 120, usd=usd, usd_rate=D("120") if usd else None,
                                        date=on, note=r.name, repeat=r)

    def test_a_rise_shows_on_the_row_and_in_the_summary(self):
        r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=5, start=date(2025, 6, 1), last_made=date(2026, 12, 5))
        for on, a in ((date(2025, 12, 5), "1000"), (date(2026, 1, 5), "1000"), (date(2026, 3, 5), "1100"), (date(2026, 6, 5), "1200"),
                      (date(2026, 12, 5), "1200")):
            self.entry(r, on, D(a))
        h = rp.price_histories([r], TODAY)[r.pk]
        self.assertEqual([(s.price, s.on) for s in h.steps], [(D("1000"), date(2025, 12, 5)), (D("1100"), date(2026, 3, 5)), (D("1200"), date(2026, 6, 5))])
        self.assertEqual((h.up, h.pct, h.year_more), (True, 20, D("2400")))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Price this year:")
        self.assertContains(page, "from Jun")
        self.assertContains(page, "<b>+20%</b>", html=True)
        self.assertContains(page, "Went up this year: ৳2,400 more a year than before.")

    def test_dollars_compared_in_dollars_and_a_steady_price_says_nothing(self):
        self.c.usd_rate = D("125")
        self.c.save()
        r = CardRepeat.objects.create(card=self.c, name="Claude Pro", usd=D("20"), day=8, start=date(2026, 1, 1))
        for m in (3, 6, 9):
            self.entry(r, date(2026, m, 8), usd=D("20"))            # the taka moves with the rate — the price didn't
        CardEntry.objects.filter(repeat=r, date__month=9).update(amount=D("2600"))
        self.assertEqual(rp.price_histories([r], TODAY), {})
        self.entry(r, date(2026, 11, 8), usd=D("25"))
        h = rp.price_histories([r], TODAY)[r.pk]
        self.assertEqual((h.first, h.last, h.pct), (D("20"), D("25"), 25))

    def test_a_switch_to_yearly_starts_afresh(self):
        r = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("12000"), day=5, every=12, start=date(2026, 10, 5))
        self.entry(r, date(2026, 8, 5), D("1200"))                 # paid monthly before
        self.entry(r, date(2026, 10, 5), D("12000"))
        self.assertEqual(rp.price_histories([r], TODAY), {})


class CancelLinkTests(_Today):
    def test_known_services_and_your_own_link(self):
        self.assertEqual(rp.known_link("Netflix"), "https://www.netflix.com/cancelplan")
        self.assertIn("openai.com", rp.known_link("ChatGPT Plus"))
        self.assertIn("claude.ai", rp.known_link("Claude Max"))
        self.assertIn("gemini", rp.known_link("Gemini (Google AI Pro)"))
        self.assertEqual(rp.known_link("Gym"), "")
        gym = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=28, start=date(2026, 12, 1), manage_url="https://gym.example/account")
        self.assertEqual(rp.cancel_link(gym), "https://gym.example/account")

    def test_by_not_any_more_and_the_stop_reminder(self):
        r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=20, start=date(2026, 1, 1), until=date(2026, 11, 20),
                                      checked_on=date(2026, 6, 1))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Still using these?")
        self.assertContains(page, 'href="https://www.netflix.com/cancelplan"', count=2)
        self.assertContains(page, "How to cancel")
        self.assertContains(page, "https://play.google.com/store/account/subscriptions")
        r.manage_url = "https://example.com/x"
        r.save()
        self.assertContains(self.client.get(reverse("card_repeats")), 'href="https://example.com/x"', count=2)

    def test_the_form_saves_the_link(self):
        r = self.client.post(reverse("card_repeats"), {"name": "Gym", "card": self.c.pk, "amount": "2500", "day": "28", "every": "1",
                                                       "start": "2026-12-14", "manage_url": "https://gym.example/me"}, follow=True)
        self.assertContains(r, "Gym will be entered")
        self.assertEqual(CardRepeat.objects.get(name="Gym").manage_url, "https://gym.example/me")


class PerPersonTests(_Today):
    def test_each_one_s_year_with_their_parts(self):
        abba = AddonCard.objects.create(card=self.c, name="Abba", last4="1111")
        n = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=5, start=date(2026, 12, 1))
        n.share_with.set([self.rina, abba])
        RepeatPart.objects.create(repeat=n, addon=abba, percent=D("50"))
        RepeatPart.objects.create(repeat=n, addon=self.rina, percent=D("25"))
        CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2000"), day=9, start=date(2026, 12, 1), holder=self.rina)
        CardRepeat.objects.create(card=self.c, name="Spotify", amount=D("300"), day=9, start=date(2026, 12, 1))
        CardRepeat.objects.create(card=self.c, name="Old", amount=D("999"), day=9, start=date(2026, 12, 1), is_active=False)
        people = rp.per_person(CardRepeat.objects.filter(card__user=self.me))
        self.assertEqual([(p.addon.name if p.addon else "you", p.year) for p in people],
                         [("you", D("7200")), ("Rina", D("27600")), ("Abba", D("7200"))])
        self.assertEqual(people[1].bar, 100)
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Subscriptions, person by person")
        self.assertContains(page, "25% of it")
        page = self.client.get(reverse("card_family"))
        self.assertContains(page, "Subscriptions, person by person")
        self.assertContains(page, "৳27,600")

    def test_not_shown_with_no_family_in_it(self):
        CardRepeat.objects.create(card=self.c, name="Spotify", amount=D("300"), day=9, start=date(2026, 12, 1))
        self.assertNotContains(self.client.get(reverse("card_repeats")), "Subscriptions, person by person")


class CalendarFileTests(_Today):
    def test_charges_and_reminders_in_the_file(self):
        CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=20, start=date(2026, 1, 1), last_made=date(2026, 11, 20))
        CardRepeat.objects.create(card=self.c, name="ChatGPT Plus", amount=D("2500"), day=18, start=date(2026, 12, 18), trial_until=date(2026, 12, 18))
        CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=28, start=date(2026, 1, 1), until=date(2026, 12, 28),
                                  manage_url="https://gym.example/me")
        CardRepeat.objects.create(card=self.c, name="Paused", amount=D("100"), day=16, start=date(2026, 1, 1), is_active=False)
        body = self.client.get(reverse("card_calendar")).content.decode().replace("\r\n ", "")
        nf = [l for l in body.splitlines() if l.startswith("UID:rep-") and "-trial-" not in l and "-stop-" not in l]
        self.assertEqual(sum(1 for l in nf if f"rep-{CardRepeat.objects.get(name='Netflix').pk}-" in l), 12)
        self.assertIn("SUMMARY:Netflix: ৳1\\,200 on EBL Visa", body)
        self.assertIn("pay by", body)
        self.assertIn("SUMMARY:Free ChatGPT Plus ends tomorrow", body)
        self.assertIn("DTSTART;VALUE=DATE:20261217", body)
        self.assertIn("help.openai.com", body)
        self.assertIn("SUMMARY:Cancel Gym with the provider", body)
        self.assertIn("gym.example/me", body)
        self.assertNotIn("Paused", body)
        self.assertNotIn("Gym: ৳2\\,500", body.split("20270128")[0][-400:])     # nothing after it stops
        only = self.client.get(reverse("card_calendar") + "?only=bills").content.decode()
        self.assertNotIn("UID:rep-", only)
        self.assertIn("Pay the EBL Visa bill", only)


class PartsBackupTests(MyBackupBase):
    def test_percentages_and_the_cancel_link_come_back(self):
        c = Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, limit=D("100000"), opening_date=date(2026, 1, 1))
        rina = AddonCard.objects.create(card=c, name="Rina", last4="4321")
        r = CardRepeat.objects.create(card=c, name="Netflix", amount=D("1200"), day=5, start=date(2026, 11, 1), manage_url="https://example.com/n")
        r.share_with.set([rina])
        RepeatPart.objects.create(repeat=r, addon=rina, percent=D("40"))
        new = get_user_model().objects.create_user("rahim4", password="pw")
        pb.restore(new, pb.read(self.write(self.my_zip())), keep_copy=False)
        x = CardRepeat.objects.get(card__user=new)
        self.assertEqual(x.manage_url, "https://example.com/n")
        p = RepeatPart.objects.get(repeat=x)
        self.assertEqual((p.addon.name, p.addon.card.user, p.percent), ("Rina", new, D("40")))
