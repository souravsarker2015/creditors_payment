"""The best card for each day (best_day.py), the banks' offers (offers.py), and a card being closed isn't suggested."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.urls import reverse

from .. import alerts as al
from .. import best_day as bd
from .. import check as ck
from .. import offers as of
from .. import plan as pl
from .. import services as sv
from ..models import Card, CardOffer
from .test_charges import Base as Cards
from .test_dates import TODAY, Base
from .test_plan_wallets import PlanBase, admin


class EachDay(Base):
    """UCB: bill on the 5th, pay by the 25th. EBL: 20th, by the 10th. City: 12th, by the 2nd. (The bill day itself counts.)"""

    def rows(self, month=date(2026, 3, 1), need=None, today=TODAY):
        return {r.day: r for r in bd.days(sv.states(self.me, today), month, today, need)}

    def test_against_the_dates_worked_out_by_hand(self):
        rows = self.rows()
        self.assertEqual((min(rows), max(rows)), (TODAY, date(2026, 3, 31)))
        for day, card, due in ((6, "UCB", date(2026, 4, 25)), (12, "UCB", date(2026, 4, 25)), (13, "City", date(2026, 5, 2)), (20, "City", date(2026, 5, 2)),
                               (21, "EBL", date(2026, 5, 10)), (31, "EBL", date(2026, 5, 10))):
            u = rows[date(2026, 3, day)].best
            self.assertEqual((u.state.card.name, u.due, u.days), (card, due, (due - date(2026, 3, day)).days), day)

    def test_every_day_really_is_the_longest(self):
        for month in (date(2026, 3, 1), date(2026, 4, 1), date(2026, 8, 1)):
            for day, r in self.rows(month).items():
                longest = max((sv.due_for(c, sv.bill_for(c, day)) - day).days for c in (self.ucb, self.ebl, self.city))
                self.assertEqual(r.best.days, longest, day)

    def test_the_month_in_short(self):
        got = [(x.card.name, x.start.day, x.end.day, x.most, x.least) for x in bd.stretches(self.rows().values())]
        self.assertEqual(got, [("UCB", 6, 12, 50, 44), ("City", 13, 20, 50, 43), ("EBL", 21, 31, 50, 40)])

    def test_only_cards_with_room_that_still_work(self):
        self.assertEqual({u.state.card.name for u in self.rows(need=D("250000"))[TODAY].picks}, {"EBL"})
        self.assertEqual(self.rows(need=D("400000"))[TODAY].picks, [])
        Card.objects.filter(pk=self.ebl.pk).update(expiry="03/26")
        april = self.rows(date(2026, 4, 1))
        self.assertNotIn("EBL", {u.state.card.name for r in april.values() for u in r.picks})
        self.assertIn("EBL", {u.state.card.name for u in self.rows()[date(2026, 3, 31)].picks})

    def test_the_page(self):
        self.client.force_login(self.me)
        with mock.patch("django.utils.timezone.localdate", return_value=TODAY):
            r = self.client.get(reverse("card_best_day"))
            self.assertContains(r, "UCB, 50 days to pay back")
            self.assertEqual(len(r.context["js"]), 26)
            self.assertIsNone(r.context["prev"])
            self.assertContains(self.client.get(reverse("card_best_day"), {"month": "2026-04", "amount": "250,000"}), "April 2026")
            for bad in ({"month": "2020-01"}, {"month": "x"}, {"month": "2029-01"}, {"amount": "abc"}, {"amount": "NaN"}):
                self.assertEqual(self.client.get(reverse("card_best_day"), bad).context["month"], date(2026, 3, 1))
            Card.objects.all().update(is_active=False)
            self.assertContains(self.client.get(reverse("card_best_day")), "No card to use")


class BeingClosed(PlanBase):
    def test_nothing_new_is_suggested_on_it(self):
        self.assertIn(self.card2.pk, {x.card.pk for b in self.plan().bills for x in b.parts if x.card})
        Card.objects.filter(pk=self.card2.pk).update(close_asked=self.today)
        states = sv.states(self.me, self.today)
        self.assertNotIn(self.card2.pk, {x.card.pk for b in self.plan().bills for x in b.parts if x.card})
        self.assertNotIn(self.card2.pk, {u.state.card.pk for u in sv.use_today(states, self.today)})
        self.assertNotIn(self.card2.pk, {i.card.pk for i in ck.card_infos(states, self.today)})
        self.assertTrue(pl)


class Offers(Cards):
    def setUp(self):
        super().setUp()
        self.add = reverse("card_offer_add")

    def save(self, **kw):
        data = {"who": f"c-{self.card.pk}", "shop": "  Shwapno  Dhanmondi ", "kind": "back", "rate": "10", "most": "500", "least": "2000", "until": "", "note": "Fridays"}
        return self.client.post(self.add, {**data, **kw}, follow=True)

    def test_saved_shown_and_worked_out(self):
        r = self.save()
        self.assertContains(r, "10% cashback, up to ৳500")
        o = CardOffer.objects.get()
        self.assertEqual((o.user, o.card, o.bank, o.shop), (self.me, self.card, None, "Shwapno Dhanmondi"))
        x = of.live(self.me, self.today)[0]
        self.assertEqual([x.gain(D(a)) for a in ("1999", "2000", "4999.99", "9000")], [D(0), D("200.00"), D("500.00"), D("500")])
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Shwapno Dhanmondi")
        g = self.client.get(reverse("card_entry_add", args=[self.card2.pk, "spend"])).context["guide"]
        self.assertEqual((g["offers"][0]["cards"], g["offers"][0]["shop"]), ([str(self.card.pk)], "Shwapno Dhanmondi"))

    def test_every_card_of_a_bank(self):
        extra = Card.objects.create(user=self.me, name="EBL Gold", bank=self.ebl, limit=D("1000"), statement_day=1, due_day=20)
        self.save(who=f"b-{self.ebl.pk}", kind="bogo")
        x = of.live(self.me, self.today)[0]
        self.assertEqual(({c.pk for c in x.cards}, x.what, x.offer.rate, x.offer.most), ({self.card.pk, extra.pk}, "Buy one, get one", None, None))
        Card.objects.filter(bank=self.ebl).update(close_asked=self.today)
        self.assertEqual(of.live(self.me, self.today), [])                 # nothing to use it with
        self.assertContains(self.client.get(reverse("card_offers")), "1 you can't use now")

    def test_what_isnt_right_is_said(self):
        theirs = Card.objects.create(user=self.other, name="Theirs", limit=D("1000"), statement_day=1, due_day=20)
        for bad, say in (({"rate": ""}, "Put in the %"), ({"rate": "101"}, "100"), ({"until": (self.today - timedelta(days=1)).isoformat()}, "That day is over."),
                         ({"who": f"c-{theirs.pk}"}, "Select a valid choice"), ({"shop": " "}, "required")):
            self.assertContains(self.save(**bad), say)
        self.assertFalse(CardOffer.objects.exists())

    def test_a_word_before_it_ends_then_it_is_old(self):
        admin(offer_end_days=2)
        self.save(until=(self.today + timedelta(days=5)).isoformat())
        say = lambda n: [a.title for a in al.charge_steps(self.me, self.today + timedelta(days=n)) if a.key.startswith("cardoffer")]
        self.assertEqual([len(say(n)) for n in (2, 3, 4, 5, 6)], [0, 1, 1, 1, 0])
        self.assertTrue(say(4)[0].startswith("Ends tomorrow: 10% cashback"), say(4))
        self.assertEqual(of.live(self.me, self.today + timedelta(days=6)), [])

    def test_changed_deleted_and_only_yours(self):
        self.save()
        o = CardOffer.objects.get()
        edit, gone = reverse("card_offer_edit", args=[o.pk]), reverse("card_offer_delete", args=[o.pk])
        self.assertContains(self.client.get(edit), "Shwapno Dhanmondi")
        self.client.force_login(self.other)
        self.assertEqual((self.client.get(edit).status_code, self.client.post(gone).status_code), (404, 404))
        self.client.force_login(self.me)
        self.assertContains(self.client.post(gone, follow=True), "Deleted: the offer at Shwapno Dhanmondi.")
        self.assertFalse(CardOffer.objects.exists())
