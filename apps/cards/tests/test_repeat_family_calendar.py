"""Repeating purchases, more: a family plan split across family members (on their statements, to settle up), paying
yearly to save, "Still using these?" once a quarter, the bank's fee on dollar subscriptions, and the month day by day."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .. import alerts as al
from .. import repeats as rp
from .. import watch as wt
from ..models import AddonCard, Card, CardEntry, CardRepeat, CardShare
from .test_family_statement import TODAY            # 14 Dec 2026
from .test_split_repeat_summary import _Today


class FamilyPlanTests(_Today):
    def setUp(self):
        super().setUp()
        self.abba = AddonCard.objects.create(card=self.c, name="Abba", last4="1111")
        self.r = CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=5, category=self.food, start=date(2026, 11, 1))
        self.r.share_with.set([self.rina, self.abba])

    def test_each_pays_a_part_on_their_statement(self):
        rp.make_due(self.me, TODAY)                     # 5 Nov, 5 Dec
        self.assertEqual(CardShare.objects.count(), 4)
        self.assertEqual(set(CardShare.objects.values_list("amount", flat=True)), {D("400.00")})
        st = wt.statement(self.rina, date(2026, 12, 1), TODAY)
        self.assertEqual((st.spent, st.net, len(st.shares)), (D("400.00"), D("400.00"), 1))
        self.assertEqual(st.by_cat, [(self.food, D("400.00"))])
        self.assertIn("Netflix — your part · ৳400", st.text())
        self.assertEqual(wt.owed_by(self.rina, TODAY), D("800.00"))
        self.assertEqual(wt.unsettled(self.rina, TODAY), [(date(2026, 11, 1), D("400.00"))])
        fy = wt.family_year(self.me, 2026, TODAY)
        self.assertEqual({r.addon.name: r.net for r in fy.rows}, {"Rina": D("800.00"), "Abba": D("800.00")})
        page = self.client.get(reverse("card_addon_statement", args=[self.rina.pk]) + "?month=2026-12")
        self.assertContains(page, "Rina's part of family plans")
        self.assertContains(page, "their part of ৳1,200")
        e = CardEntry.objects.get(repeat=self.r, date=date(2026, 12, 5))
        page = self.client.get(reverse("card_entry_detail", args=[e.pk]))
        self.assertContains(page, "Family plan")
        self.assertEqual(page.context["share_mine"], D("400.00"))

    def test_a_new_amount_is_shared_again(self):
        rp.make_due(self.me, TODAY)
        e = CardEntry.objects.get(repeat=self.r, date=date(2026, 12, 5))
        self.client.post(reverse("card_entry_edit", args=[e.pk]), {"card": self.c.pk, "holder": "", "amount": "1500", "category": self.food.pk,
                                                                   "date": "2026-12-05", "note": "Netflix", "splits": ""})
        self.assertEqual(set(e.shares.values_list("amount", flat=True)), {D("500.00")})

    def test_you_needn_t_pay_a_part(self):
        self.r.share_me = False
        self.r.save()
        rp.make_due(self.me, TODAY)
        self.assertEqual(set(CardShare.objects.values_list("amount", flat=True)), {D("600.00")})

    def test_the_form_and_the_list(self):
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "A family plan?")
        self.assertContains(page, "Family plan with Abba, Rina · ৳400 each")
        r = self.client.post(reverse("card_repeats"), {"name": "YouTube Premium", "card": self.c.pk, "amount": "600", "day": "9", "every": "1",
                                                       "start": "2026-12-14", "share_with": [self.rina.pk, self.abba.pk], "share_me": "on",
                                                       "holder": self.abba.pk}, follow=True)
        self.assertContains(r, "Abba pays all of it — it&#x27;s on their statement.")      # else it would be charged twice
        self.assertFalse(CardRepeat.objects.filter(name="YouTube Premium").exists())
        r = self.client.post(reverse("card_repeats"), {"name": "YouTube Premium", "card": self.c.pk, "amount": "600", "day": "9", "every": "1",
                                                       "start": "2026-12-14", "share_with": [self.abba.pk], "share_me": "on",
                                                       "holder": self.abba.pk}, follow=True)
        x = CardRepeat.objects.get(name="YouTube Premium")
        self.assertEqual(list(x.share_with.all()), [])                    # ticking only the one who uses it: nothing to share


class YearlyTests(_Today):
    def setUp(self):
        super().setUp()
        self.c.usd_rate = D("120")
        self.c.save()
        self.r = CardRepeat.objects.create(card=self.c, name="Claude Pro", account="Office", usd=D("20"), day=8, start=date(2026, 12, 1),
                                           yearly_price=D("200"), last_made=date(2026, 12, 8))

    def test_saving_shown_and_switched(self):
        x = rp.savings(list(CardRepeat.objects.select_related("card")))[0]
        self.assertEqual((x.now, x.offer, x.save, x.save_taka, x.pct), (D("240"), D("200"), D("40"), D("4800.00"), 16))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Pay yearly and save")
        self.assertContains(page, "$240 a year now · $200 paid yearly")
        r = self.client.post(reverse("card_repeat_yearly", args=[self.r.pk]), follow=True)
        self.assertContains(r, "Claude Pro — Office is yearly now: $200 on 8 Jan 2027, then once a year.")
        self.r.refresh_from_db()
        self.assertEqual((self.r.every, self.r.usd, self.r.start, self.r.yearly_price), (12, D("200"), date(2027, 1, 8), None))
        self.assertEqual(rp.next_day(self.r, date(2027, 1, 9)), date(2028, 1, 8))
        self.assertEqual(rp.savings(list(CardRepeat.objects.select_related("card"))), [])

    def test_another_account_s_yearly_price(self):
        self.r.yearly_price = None
        self.r.save()
        CardRepeat.objects.create(card=self.c, name="Claude Pro", account="Home", usd=D("204"), day=3, every=12, start=date(2026, 3, 1))
        x = rp.savings(list(CardRepeat.objects.select_related("card")))[0]
        self.assertEqual((x.rep, x.offer, x.from_other), (self.r, D("204"), True))


class StillUsingTests(_Today):
    def setUp(self):
        super().setUp()
        self.r = CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=20, start=date(2026, 6, 1))
        CardRepeat.objects.filter(pk=self.r.pk).update(created_at=timezone.now() - timedelta(days=200))
        self.fresh = CardRepeat.objects.create(card=self.c, name="Spotify", amount=D("299"), day=3, start=date(2026, 12, 1))

    def test_asked_once_a_quarter(self):
        reps = list(CardRepeat.objects.select_related("card"))
        self.assertEqual(rp.to_check(reps, TODAY), [CardRepeat.objects.get(pk=self.r.pk)])
        a = next(a for a in al.build(self.me, TODAY) if a.key.startswith("check:"))
        self.assertEqual(a.key, "check:2026-q4")
        self.assertIn("Gym hasn't been looked at for three months", a.text)
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Still using these?")
        r = self.client.post(reverse("card_repeat_check"), {"rep": [self.r.pk], "action": "yes"}, follow=True)
        self.assertContains(r, "Good — Gym stays.")
        self.assertEqual(rp.to_check(list(CardRepeat.objects.select_related("card")), TODAY), [])
        self.assertEqual(rp.to_check(list(CardRepeat.objects.select_related("card")), TODAY + timedelta(days=95))[0].pk, self.r.pk)

    def test_not_any_more_pauses_it(self):
        self.client.post(reverse("card_repeat_check"), {"rep": [self.r.pk], "action": "pause"})
        self.r.refresh_from_db()
        self.assertFalse(self.r.is_active)


class DollarFeeTests(_Today):
    def test_fee_a_year_and_a_cheaper_card(self):
        self.c.usd_rate, self.c.usd_fee_rate = D("120"), D("2")
        self.c.save()
        Card.objects.create(user=self.me, name="City Amex", statement_day=10, due_day=28, limit=D("50000"), opening_date=date(2026, 1, 1),
                            usd_rate=D("121"), usd_fee_rate=D("1"))
        CardRepeat.objects.create(card=self.c, name="ChatGPT Plus", usd=D("20"), day=18, start=date(2026, 12, 1))
        d = rp.dollar_check(self.me, list(CardRepeat.objects.select_related("card")), TODAY)
        self.assertEqual((d.fee_year, d.fee_card.name, d.fee_save), (D("576"), "City Amex", D("288")))
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "The bank's fee on the dollar ones adds ৳576 a year.")
        self.assertContains(page, "City Amex takes a lower fee on dollars (1%).")


class CalendarTests(_Today):
    def test_the_month_day_by_day_and_the_bill_tip(self):
        CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=2, start=date(2026, 11, 1))
        CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1100"), day=20, start=date(2026, 11, 1))
        plan = rp.month_plan(self.me, date(2026, 12, 1), TODAY)
        self.assertEqual([(c.rep.name, c.on, c.pay_by, c.days) for c in plan.charges],
                         [("Gym", date(2026, 12, 2), date(2026, 12, 25), 23), ("Netflix", date(2026, 12, 20), date(2027, 1, 25), 36)])
        self.assertEqual(plan.total, D("3600"))
        t = plan.tips[0]                                # the bill counts up to the 4th: the gym lands just before
        self.assertEqual((t.card, [c.rep.name for c in t.charges], t.closes, t.days_now, t.days_after), (self.c, ["Gym"], date(2026, 12, 4), 23, 51))
        page = self.client.get(reverse("card_repeats_calendar") + "?month=2026-12")
        self.assertContains(page, "December 2026")
        self.assertContains(page, "1 charged just before EBL Visa's bill closes")
        self.assertContains(page, "pay by 25 Dec — 23 days")
        self.assertContains(page, "EBL Visa's bill is made today")
        self.assertEqual(self.client.get(reverse("card_repeats_calendar") + "?month=2031-01").context["plan"].month, date(2026, 12, 1))
        self.assertIsNotNone(self.client.get(reverse("card_repeats_calendar") + "?month=2027-12").context["plan"].prev)


from apps.core import personal_backup as pb                     # noqa: E402
from apps.core.tests.test_my_backup import MyBackupBase           # noqa: E402


class FamilyPlanBackupTests(MyBackupBase):
    def test_shared_with_and_the_parts_come_back(self):
        from apps.cards.models import EntryKind

        c = Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, limit=D("100000"), opening_date=date(2026, 1, 1))
        rina = AddonCard.objects.create(card=c, name="Rina", last4="4321")
        r = CardRepeat.objects.create(card=c, name="Netflix", amount=D("1200"), day=5, start=date(2026, 11, 1), yearly_price=D("12000"),
                                      every=1, until=date(2027, 6, 30), checked_on=date(2026, 12, 1), share_me=False)
        r.share_with.set([rina])
        e = CardEntry.objects.create(card=c, kind=EntryKind.SPEND, amount=D("1200"), date=date(2026, 12, 5), note="Netflix", repeat=r)
        CardShare.objects.create(entry=e, addon=rina, amount=D("1200"))
        new = get_user_model().objects.create_user("rahim3", password="pw")
        pb.restore(new, pb.read(self.write(self.my_zip())), keep_copy=False)
        x = CardRepeat.objects.get(card__user=new)
        self.assertEqual([a.name for a in x.share_with.all()], ["Rina"])
        self.assertEqual(x.share_with.get().card.user, new)
        self.assertEqual((x.yearly_price, x.until, x.checked_on, x.share_me), (D("12000"), date(2027, 6, 30), date(2026, 12, 1), False))
        s = CardShare.objects.get(entry__card__user=new)
        self.assertEqual((s.addon.name, s.amount, s.entry.repeat), ("Rina", D("1200"), x))


class CatchUpWordTests(_Today):
    def test_many_months_at_once_say_so_once(self):
        CardRepeat.objects.create(card=self.c, name="Gym", amount=D("2500"), day=28, start=date(2026, 7, 1))
        r = self.client.get(reverse("card_repeats"))
        msgs = [str(m) for m in r.context["messages"]]
        self.assertIn("Entered for you: Gym, 5 times from 28 Jul to 28 Nov — ৳12,500 in all on EBL Visa.", msgs)
        self.assertFalse(any(m.startswith("Entered for you: Gym, ৳2,500") for m in msgs))
