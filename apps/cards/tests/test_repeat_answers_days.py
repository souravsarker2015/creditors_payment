"""Repeating purchases, more: family members say from a link whether they still use a family plan, a better charge day
for more time to pay, a word before a yearly plan renews, a word when a price changes, and the month's price rises and
family-plan parts in the monthly summary."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse

from apps.core import personal_backup as pb
from apps.core.tests.test_my_backup import MyBackupBase

from .. import alerts as al
from .. import email as em
from .. import repeats as rp
from .. import summary as sm
from ..models import AddonCard, Card, CardEntry, CardRepeat, EntryKind, PlanAnswer, RepeatPart
from .test_family_statement import TODAY            # 14 Dec 2026
from .test_split_repeat_summary import _Today


class FamilyAnswerTests(_Today):
    def setUp(self):
        super().setUp()
        self.abba = AddonCard.objects.create(card=self.c, name="Abba", last4="1111", phone="01711000000")
        self.r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=20, start=date(2026, 1, 1),
                                           last_made=date(2026, 11, 20))
        self.r.share_with.set([self.rina, self.abba])
        self.url = reverse("card_plan_ask", args=[rp.ask_token(self.rina)])

    def test_the_link_asks_and_keeps_the_answer(self):
        self.client.logout()                                    # no sign-in
        page = self.client.get(self.url)
        self.assertContains(page, "Hi Rina!")
        self.assertContains(page, "Netflix")
        self.assertContains(page, "<b>৳400</b>", html=True)           # their part a month
        self.assertEqual(page["X-Robots-Tag"], "noindex, nofollow")
        self.assertEqual(page["Referrer-Policy"], "same-origin")       # not no-referrer: browsers would post a null Origin, failing CSRF
        r = self.client.post(self.url, {"rep": self.r.pk, "uses": "no"}, follow=True)
        self.assertContains(r, "noted that you don't use it any more")
        a = PlanAnswer.objects.get()
        self.assertEqual((a.addon, a.uses, a.on), (self.rina, False, TODAY))
        self.client.post(self.url, {"rep": self.r.pk, "uses": "yes"})
        self.assertEqual(list(PlanAnswer.objects.values_list("uses", flat=True)), [True])     # the latest only

    def test_only_their_own_plans_and_a_good_link(self):
        other = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=9, start=date(2026, 1, 1))
        self.client.logout()
        self.client.post(self.url, {"rep": other.pk, "uses": "no"})
        self.assertFalse(PlanAnswer.objects.exists())
        self.assertEqual(self.client.get(self.url[:-3] + "xx/").status_code, 404)
        self.assertContains(self.client.get(reverse("card_plan_ask", args=["nonsense"])), "This link doesn", status_code=404)
        later = __import__("time").time() + 200 * 86400               # links last ASK_LINK_DAYS
        with mock.patch("django.core.signing.time.time", return_value=later):
            self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_the_owner_sees_it_and_takes_them_off(self):
        RepeatPart.objects.create(repeat=self.r, addon=self.rina, percent=D("30"))
        RepeatPart.objects.create(repeat=self.r, addon=self.abba, percent=D("30"))
        rp.answer(self.r, self.rina, False, TODAY)
        rp.answer(self.r, self.abba, True, date(2026, 12, 1))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Family plans — still used?")
        self.assertContains(page, "Abba uses it · 1 Dec")
        self.assertContains(page, "Rina said on 14 Dec that they don't use it any more.")
        self.assertContains(page, "https://wa.me/8801711000000?text=")           # "Ask Abba", with his link
        alerts = [x for x in al.build(self.me, TODAY) if x.key.startswith("planno:")]
        self.assertEqual([x.title for x in alerts], ["Rina doesn't use Netflix any more"])
        r = self.client.post(reverse("card_repeat_member", args=[self.r.pk]), {"addon": self.rina.pk, "action": "off"}, follow=True)
        self.assertContains(r, "Rina is off Netflix.")
        self.assertEqual(list(self.r.share_with.all()), [self.abba])
        self.assertEqual(list(self.r.parts.values_list("addon__name", flat=True)), ["Abba"])
        self.assertFalse(PlanAnswer.objects.filter(addon=self.rina).exists())
        self.assertFalse([x for x in al.build(self.me, TODAY) if x.key.startswith("planno:")])

    def test_keep_them_on_and_not_confirmed_lately(self):
        rp.answer(self.r, self.rina, False, TODAY)
        self.client.post(reverse("card_repeat_member", args=[self.r.pk]), {"addon": self.rina.pk, "action": "keep"})
        self.assertEqual(list(self.r.share_with.all().order_by("name")), [self.abba, self.rina])
        self.assertFalse(PlanAnswer.objects.exists())
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Not confirmed lately")
        self.assertContains(page, "Rina: not asked lately")

    def test_the_statement_message_asks_too(self):
        page = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]))
        self.assertIn("Do you still use Netflix?", page.context["share"])
        token = page.context["share"].rsplit("/cards/plans/", 1)[1].strip("/")
        self.assertEqual(rp.addon_from(token), self.rina)

    def test_one_a_family_member_uses_has_no_question(self):
        CardRepeat.objects.filter(pk=self.r.pk).update(holder=self.rina)
        self.assertEqual(rp.plans_of(self.rina), [])
        self.assertEqual(rp.plans_of(self.abba), [])                       # all on Rina's statement: no family plan


class BetterDayTests(_Today):
    # EBL Visa: the bill is made on the 5th and counts up to the 4th; pay by the 25th.
    def test_suggested_and_moved(self):
        r = CardRepeat.objects.create(card=self.c, name="Spotify", amount=D("300"), day=3, start=date(2026, 1, 1), last_made=date(2026, 12, 3))
        tips = rp.better_days([r], TODAY)
        self.assertEqual([(t.day, t.days_now, t.days_then) for t in tips], [(5, 22, 51)])
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "More time to pay, same price")
        self.assertContains(page, "Moved it to day 5")
        r2 = self.client.post(reverse("card_repeat_day", args=[r.pk]), {"day": "5"}, follow=True)
        self.assertContains(r2, "Spotify is entered on day 5 from now on. Next: 5 Jan.")
        r.refresh_from_db()
        self.assertEqual((r.day, r.last_made), (5, TODAY))
        self.assertEqual(rp.due_days(r, date(2027, 1, 4)), [])                # not entered twice in December
        self.assertEqual(rp.better_days([r], TODAY), [])

    def test_moving_earlier_waits_for_the_next_one(self):
        r = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=20, start=date(2026, 1, 1), last_made=date(2026, 11, 20))
        rp.move_day(r, 5, TODAY)
        self.assertEqual(rp.due_days(r, TODAY), [])                           # 5 Dec is gone by: next is 5 Jan
        self.assertEqual(rp.next_day(r, TODAY), date(2027, 1, 5))

    def test_can_t_change_it(self):
        r = CardRepeat.objects.create(card=self.c, name="Spotify", amount=D("300"), day=3, start=date(2026, 1, 1))
        self.client.post(reverse("card_repeat_day", args=[r.pk]), {"action": "fixed"})
        r.refresh_from_db()
        self.assertTrue(r.day_fixed)
        self.assertEqual(rp.better_days([r], TODAY), [])

    def test_a_good_day_already_isn_t_suggested(self):
        r = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=8, start=date(2026, 1, 1))
        self.assertEqual(rp.better_days([r], TODAY), [])


class RenewTests(_Today):
    def test_a_word_two_weeks_before(self):
        r = CardRepeat.objects.create(card=self.c, name="Claude Pro", amount=D("24000"), day=22, every=12, start=date(2025, 12, 22),
                                      last_made=date(2025, 12, 22))
        far = CardRepeat.objects.create(card=self.c, name="Domain", amount=D("1500"), day=22, every=12, start=date(2026, 3, 22))
        self.assertEqual(rp.renewals([r, far], TODAY), [(r, date(2026, 12, 22))])
        a = [x for x in al.build(self.me, TODAY) if x.key.startswith("renew:")]
        self.assertEqual([x.title for x in a], ["Claude Pro renews in 8 days (Tue, 22 Dec): ৳24,000"])
        self.assertTrue(a[0].external)                                       # its cancel page
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Claude Pro renews on Tue, 22 Dec")
        self.assertContains(page, "Renews 22 Dec")
        body = self.client.get(reverse("card_calendar")).content.decode()
        self.assertIn("TRIGGER:-P14D", body)

    def test_not_when_stopping_before(self):
        r = CardRepeat.objects.create(card=self.c, name="Domain", amount=D("1500"), day=22, every=12, start=date(2025, 12, 22),
                                      until=date(2026, 12, 1))
        self.assertEqual(rp.renewals([r], TODAY), [])


class PriceAlertTests(_Today):
    def test_a_new_price_gets_a_word(self):
        r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1100"), day=5, start=date(2026, 1, 1), last_made=date(2026, 12, 5))
        CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D("1200"), date=date(2026, 12, 5), note="Netflix", repeat=r)
        a = [x for x in al.build(self.me, TODAY) if x.key.startswith("price:")]
        self.assertEqual([x.title for x in a], ["Netflix costs more now: ৳1,200"])
        self.assertIn("It's set at ৳1,100", a[0].text)
        self.client.post(reverse("card_repeat_price", args=[r.pk]))
        self.assertFalse([x for x in al.build(self.me, TODAY) if x.key.startswith("price:")])

    def test_an_old_one_isn_t_news(self):
        r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1100"), day=5, start=date(2026, 1, 1), last_made=date(2026, 12, 5))
        CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D("1200"), date=date(2026, 9, 5), note="Netflix", repeat=r)
        self.assertFalse([x for x in al.build(self.me, TODAY) if x.key.startswith("price:")])


class SummaryTests(_Today):
    def test_price_rises_and_family_parts_in_the_month(self):
        self.me.email = "me@example.com"
        self.me.save()
        n = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=5, start=date(2026, 1, 1), last_made=date(2026, 11, 5))
        n.share_with.set([self.rina])
        for m, a in ((9, "1100"), (10, "1100"), (11, "1200")):
            e = CardEntry.objects.create(card=self.c, kind=EntryKind.SPEND, amount=D(a), date=date(2026, m, 5), note="Netflix", repeat=n)
            rp.share_entry(e)
        s = sm.month_summary(self.me, date(2026, 11, 1), TODAY)
        self.assertEqual([(h.rep, h.before, h.last, h.month_pct) for h in s.price_ups], [(n, D("1100"), D("1200"), 9)])
        self.assertEqual(s.price_up_year, D("1200"))
        self.assertEqual([(st.addon, st.share_total) for st in s.family], [(self.rina, D("600.00"))])     # only a family-plan part
        page = self.client.get(reverse("card_summary") + "?month=2026-11")
        self.assertContains(page, "A price went up in November — ৳1,200 more a year:")
        self.assertContains(page, "৳600 family plans")
        self.assertEqual(em.send_summary(self.me, TODAY, force=True, month=date(2026, 11, 1)), "sent")
        body = mail.outbox[-1].body
        self.assertIn("Netflix: ৳1,100 → ৳1,200 (+9%)", body)
        self.assertIn("Rina (EBL Visa): ৳600 (৳600 family plans)", body)


class AnswersBackupTests(MyBackupBase):
    def test_answers_and_the_fixed_day_come_back(self):
        c = Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, limit=D("100000"), opening_date=date(2026, 1, 1))
        rina = AddonCard.objects.create(card=c, name="Rina", last4="4321")
        r = CardRepeat.objects.create(card=c, name="Netflix", amount=D("1200"), day=5, start=date(2026, 11, 1), day_fixed=True)
        r.share_with.set([rina])
        PlanAnswer.objects.create(repeat=r, addon=rina, uses=False, on=date(2026, 12, 1))
        new = get_user_model().objects.create_user("rahim5", password="pw")
        pb.restore(new, pb.read(self.write(self.my_zip())), keep_copy=False)
        x = CardRepeat.objects.get(card__user=new)
        self.assertTrue(x.day_fixed)
        a = PlanAnswer.objects.get(repeat=x)
        self.assertEqual((a.addon.name, a.addon.card.user, a.uses, a.on), ("Rina", new, False, date(2026, 12, 1)))
