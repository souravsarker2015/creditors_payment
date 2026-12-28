"""One purchase split across categories (CardSplit), repeating purchases entered for you (CardRepeat, repeats.py),
and the month in short — its page and its email (summary.py, email.send_summary)."""
import json
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.core import mail
from django.urls import reverse

from apps.expense.models import ExpenseCategory

from .. import alerts
from .. import email as em
from .. import repeats as rp
from .. import summary as sm
from .. import watch as wt
from ..models import AddonSettle, CardCap, CardEntry, CardRepeat, CardSplit, EntryKind
from .test_family_statement import TODAY, Base


class _Today(Base):
    """The form's own "not in the future" check uses the real date: pinned to the tests' today."""

    def setUp(self):
        super().setUp()
        p = mock.patch("django.utils.timezone.localdate", return_value=self.today)
        p.start()
        self.addCleanup(p.stop)
        self.home = ExpenseCategory.objects.create(user=self.me, name="Household", icon="🧹")


class SplitTests(_Today):
    def post(self, amount="3000", category=None, splits=(), holder="", url=None, **extra):
        data = {"card": self.c.pk, "holder": holder, "amount": amount, "category": category.pk if category else "",
                "date": "2026-12-10", "note": "Shwapno", "splits": json.dumps(list(splits)), **extra}
        return self.client.post(url or reverse("card_entry_add", args=[self.c.pk, "spend"]), data, follow=True)

    def test_split_saves_each_part_and_everything_counts_them(self):
        CardCap.objects.create(user=self.me, category=self.home, month_cap=D("900"))
        r = self.post(category=self.food, splits=[{"category": self.home.pk, "amount": "1000"}])
        self.assertEqual(r.status_code, 200)
        e = CardEntry.objects.get(note="Shwapno")
        self.assertEqual((e.amount, e.category), (D("3000"), self.food))              # the bank sees one purchase
        self.assertEqual(sorted((s.category.name, s.amount) for s in e.splits.all()),
                         [("Groceries", D("2000")), ("Household", D("1000"))])
        self.assertEqual(wt.cat_sums(CardEntry.objects.all()), {self.food.pk: D("2000"), self.home.pk: D("1000")})
        self.assertContains(r, "Your cap · Household: ৳1,000 this month — ৳100 over the ৳900 cap.")   # the part's own cap
        cap = wt.card_cap_rows(self.me, TODAY)[0]
        self.assertEqual(cap.spent, D("1000"))
        t = wt.cat_trends(self.me, TODAY)
        self.assertEqual({(x.category.name if x.category else None): x.now for x in t.rows}, {"Groceries": D("2000"), "Household": D("1000")})
        rec = self.client.get(reverse("card_records") + f"?category={self.home.pk}")
        self.assertContains(rec, "Shwapno")
        self.assertContains(rec, 'class="ao-split"')
        detail = self.client.get(reverse("card_entry_detail", args=[e.pk]))
        self.assertContains(detail, "Split")
        self.assertContains(detail, "৳2,000")

    def test_family_statement_counts_each_part(self):
        self.post(category=self.food, splits=[{"category": self.med.pk, "amount": "500"}], holder=self.rina.pk)
        st = wt.statement(self.rina, date(2026, 12, 1), TODAY)
        self.assertEqual([(c.name, a) for c, a in st.by_cat], [("Groceries", D("2500")), ("Medicine", D("500"))])
        self.assertEqual(st.net, D("3000"))

    def test_wrong_splits_are_refused(self):
        cases = [
            ([{"category": self.home.pk, "amount": "3000"}], self.food, "leave some for Groceries"),
            ([{"category": self.food.pk, "amount": "100"}], self.food, "is in the split twice"),
            ([{"category": self.home.pk, "amount": "100"}], None, "Pick what the rest is for"),
            ([{"category": "", "amount": "100"}], self.food, "Pick a category for each part"),
            ([{"category": self.home.pk, "amount": "0"}], self.food, "an amount above zero"),
            ([{"category": self.home.pk, "amount": "abc"}], self.food, "an amount above zero"),
        ]
        other = ExpenseCategory.objects.create(user=self.make_other(), name="Theirs")
        cases.append(([{"category": other.pk, "amount": "100"}], self.food, "Pick a category for each part"))
        for splits, main, text in cases:
            with self.subTest(text=text, splits=splits):
                r = self.post(category=main, splits=splits)
                self.assertContains(r, text)
        self.assertFalse(CardEntry.objects.exists())
        r = self.post(category=self.food, splits="garbage")
        self.assertFalse(CardEntry.objects.exists())

    def make_other(self):
        from django.contrib.auth.models import User

        return User.objects.create_user("other", "o@example.com", "x-Pass-12345")

    def test_edit_keeps_or_removes_the_split(self):
        self.post(category=self.food, splits=[{"category": self.home.pk, "amount": "1000"}])
        e = CardEntry.objects.get()
        page = self.client.get(reverse("card_entry_edit", args=[e.pk]))
        self.assertContains(page, "&quot;amount&quot;: &quot;1000&quot;")          # the other part comes back in the form
        self.post(amount="4000", category=self.food, splits=[{"category": self.home.pk, "amount": "1500"}],
                  url=reverse("card_entry_edit", args=[e.pk]))
        self.assertEqual(sorted(s.amount for s in e.splits.all()), [D("1500"), D("2500")])
        self.post(amount="4000", category=self.food, splits=[], url=reverse("card_entry_edit", args=[e.pk]))
        self.assertFalse(e.splits.exists())
        self.assertEqual(wt.cat_sums(CardEntry.objects.all()), {self.food.pk: D("4000")})

    def test_record_again_splits_the_same_way(self):
        self.post(category=self.food, splits=[{"category": self.home.pk, "amount": "1000"}])
        e = CardEntry.objects.get()
        page = self.client.get(reverse("card_entry_new", args=["spend"]) + f"?copy={e.pk}")
        self.assertContains(page, "&quot;category&quot;: %d" % self.home.pk)

    def test_only_purchases_and_refunds_split(self):
        # A refund can be split like its purchase; a payment never is.
        for kind in ("spend", "refund"):
            self.assertContains(self.client.get(reverse("card_entry_add", args=[self.c.pk, kind])), 'name="splits"')
        page = self.client.get(reverse("card_entry_add", args=[self.c.pk, "pay"]))
        self.assertNotContains(page, 'name="splits"')


class RepeatTests(_Today):
    def rep(self, **kw):
        data = {"card": self.c, "name": "Netflix", "amount": D("1200"), "day": 5, "category": self.home, "start": date(2026, 12, 1)}
        data.update(kw)
        return CardRepeat.objects.create(**data)

    def test_its_day_in_each_month(self):
        r = self.rep(day=31, start=date(2026, 1, 1))
        self.assertEqual(rp.due_days(r, date(2026, 3, 31)), [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)])
        r.last_made = date(2026, 2, 28)
        self.assertEqual(rp.due_days(r, date(2026, 3, 30)), [])
        self.assertEqual(rp.next_day(r, date(2026, 3, 30)), date(2026, 3, 31))

    def test_entered_once_for_each_month_gone_by(self):
        r = self.rep(start=date(2026, 10, 1))
        page = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(page, "Entered for you: Netflix, 3 times from 5 Oct to 5 Dec — ৳3,600 in all on EBL Visa.")   # one word for all
        made = list(CardEntry.objects.filter(repeat=r).order_by("date"))
        self.assertEqual([e.date for e in made], [date(2026, 10, 5), date(2026, 11, 5), date(2026, 12, 5)])
        self.assertTrue(all(e.kind == EntryKind.SPEND and e.note == "Netflix" and e.category == self.home and e.amount == D("1200") for e in made))
        r.refresh_from_db()
        self.assertEqual(r.last_made, date(2026, 12, 5))
        self.assertEqual(rp.make_due(self.me, TODAY).made, [])                  # never twice
        self.assertEqual(CardEntry.objects.filter(repeat=r).count(), 3)
        self.assertContains(self.client.get(reverse("card_records")), "every month")

    def test_no_room_on_the_card_it_waits_for_you(self):
        self.buy("99500", date(2026, 12, 1))
        r = self.rep()
        done = rp.make_due(self.me, TODAY)
        self.assertEqual(done.made, [])
        r.refresh_from_db()
        self.assertEqual((r.missed_on, r.last_made), (date(2026, 12, 5), None))
        self.assertFalse(CardEntry.objects.filter(repeat=r).exists())
        a = next(a for a in alerts.build(self.me, TODAY) if a.key.startswith("repeat:"))
        self.assertEqual(a.key, f"repeat:{r.pk}:2026-12-05")
        self.assertEqual(a.action_url, reverse("card_entry_new", args=["spend"]) + f"?repeat={r.pk}")
        self.assertEqual(rp.coming(self.me, TODAY), [])                       # waiting on you, not "coming"
        page = self.client.get(reverse("card_repeats"))
        self.assertContains(page, "Netflix couldn't be entered on EBL Visa")
        # paid down, then recorded by hand from the alert
        CardEntry.objects.create(card=self.c, kind=EntryKind.PAY, amount=D("50000"), date=date(2026, 12, 12), route="direct")
        form = self.client.get(a.action_url)
        self.assertContains(form, 'value="1200')
        self.assertContains(form, 'value="2026-12-14"')                    # today: on the 5th there was no room
        self.assertContains(form, 'value="Netflix (due 5 Dec)"')
        r2 = self.client.post(a.action_url, {"card": self.c.pk, "holder": "", "amount": "1200", "category": self.home.pk, "date": "2026-12-14",
                                             "note": "Netflix (due 5 Dec)", "splits": ""}, follow=True)
        self.assertContains(r2, "Netflix is recorded")
        r.refresh_from_db()
        self.assertEqual((r.missed_on, r.last_made), (None, date(2026, 12, 5)))
        self.assertEqual(CardEntry.objects.get(repeat=r).date, date(2026, 12, 14))
        self.assertEqual(rp.make_due(self.me, TODAY).made, [])

    def test_room_again_it_goes_in_by_itself_dated_today(self):
        self.buy("99500", date(2026, 12, 1))
        r = self.rep()
        rp.make_due(self.me, TODAY)
        CardEntry.objects.create(card=self.c, kind=EntryKind.PAY, amount=D("50000"), date=date(2026, 12, 12), route="direct")
        done = rp.make_due(self.me, TODAY)
        self.assertEqual([(e.date, e.note) for e in done.made], [(date(2026, 12, 14), "Netflix (due 5 Dec)")])
        r.refresh_from_db()
        self.assertEqual((r.missed_on, r.last_made), (None, date(2026, 12, 5)))

    def test_skip_a_missed_month(self):
        self.buy("99500", date(2026, 12, 1))
        r = self.rep()
        rp.make_due(self.me, TODAY)
        self.client.post(reverse("card_repeat_skip", args=[r.pk]))
        r.refresh_from_db()
        self.assertEqual((r.missed_on, r.last_made), (None, date(2026, 12, 5)))
        self.assertFalse(CardEntry.objects.filter(repeat=r).exists())

    def test_stop_and_start_again_skips_the_months_off(self):
        r = self.rep(start=date(2026, 10, 1), last_made=date(2026, 10, 5), is_active=False)
        self.client.post(reverse("card_repeat_pause", args=[r.pk]))
        r.refresh_from_db()
        self.assertTrue(r.is_active)
        self.assertEqual(r.last_made, date(2026, 12, 13))
        self.assertFalse(CardEntry.objects.filter(repeat=r).exists())       # November and December's 5th aren't back-filled
        self.client.post(reverse("card_repeat_pause", args=[r.pk]))
        r.refresh_from_db()
        self.assertFalse(r.is_active)

    def test_coming_counts_against_your_caps(self):
        CardCap.objects.create(user=self.me, category=self.home, month_cap=D("2000"))
        self.buy("1000", date(2026, 12, 2), category=self.home)
        r = self.rep(day=20, amount=D("1500"))
        self.assertEqual(rp.coming(self.me, TODAY), [(r, date(2026, 12, 20))])
        cap = wt.card_cap_rows(self.me, TODAY)[0]
        self.assertEqual((cap.spent, cap.coming, cap.tone), (D("1000"), D("1500"), "warn"))
        self.assertIn("৳1,500 more is coming from repeating purchases — that takes it ৳500 over.", wt.cat_cap_text(cap))
        a = next(a for a in alerts.build(self.me, TODAY) if a.key.startswith("cap:"))
        self.assertEqual(a.key, f"cap:{cap.cap.pk}:2026-12:coming")
        dash = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(dash, "Repeating purchases still to come in December")
        self.assertContains(dash, "Sun, 20 Dec")

    def test_add_change_and_delete_on_the_page(self):
        r = self.client.post(reverse("card_repeats"), {"name": "GP pack", "card": self.c.pk, "amount": "599", "day": "28",
                                                       "category": self.home.pk, "holder": "", "start": "2026-12-01"}, follow=True)
        self.assertContains(r, "GP pack will be entered for you on day 28 of each month.")
        x = CardRepeat.objects.get(name="GP pack")
        self.assertContains(r, "Next: Mon, 28 Dec")
        r = self.client.post(reverse("card_repeat_edit", args=[x.pk]), {"name": "GP pack", "card": self.c.pk, "amount": "699", "day": "28",
                                                                        "category": "", "holder": "", "start": "2026-12-01"}, follow=True)
        self.assertContains(r, "GP pack is changed.")
        bad = self.client.post(reverse("card_repeats"), {"name": "X", "card": self.c.pk, "amount": "", "day": "5", "start": "2026-12-01"})
        self.assertContains(bad, "How much is it each month?")
        bad = self.client.post(reverse("card_repeats"), {"name": "X", "card": self.c.pk, "amount": "100", "day": "5", "start": "2026-12-01",
                                                         "holder": self.make_other_addon().pk})
        self.assertContains(bad, "pick that card")
        self.client.post(reverse("card_repeat_delete", args=[x.pk]))
        self.assertFalse(CardRepeat.objects.filter(pk=x.pk).exists())

    def make_other_addon(self):
        from ..models import AddonCard, Card

        other = Card.objects.create(user=self.me, name="City Amex", statement_day=10, due_day=28, limit=D("50000"), opening_date=date(2026, 1, 1))
        return AddonCard.objects.create(card=other, name="Abba")

    def test_in_dollars_at_the_cards_rate(self):
        self.c.usd_rate, self.c.usd_limit, self.c.usd_fee_rate = D("120"), D("500"), D("2")
        self.c.save()
        r = self.rep(amount=None, usd=D("10"))
        self.assertEqual(rp.taka(r), D("1224.00"))
        rp.make_due(self.me, TODAY)
        e = CardEntry.objects.get(repeat=r)
        self.assertEqual((e.usd, e.amount), (D("10"), D("1200")))
        self.assertTrue(CardEntry.objects.filter(kind=EntryKind.CHARGE, usd=D("0.2")).exists())        # the bank's fee with it


class SummaryTests(_Today):
    def setUp(self):
        super().setUp()
        self.buy("5000", date(2026, 10, 10), category=self.food)
        self.buy("4000", date(2026, 11, 3), category=self.food)
        e = self.buy("3000", date(2026, 11, 8), category=self.food)
        CardSplit.objects.bulk_create([CardSplit(entry=e, category=self.food, amount=D("2000")), CardSplit(entry=e, category=self.home, amount=D("1000"))])
        self.buy("2000", date(2026, 11, 20), holder=self.rina, category=self.med)
        CardEntry.objects.create(card=self.c, kind=EntryKind.PAY, amount=D("5000"), date=date(2026, 11, 25), route="direct")
        CardCap.objects.create(user=self.me, category=self.food, month_cap=D("5000"))
        CardRepeat.objects.create(card=self.c, name="Netflix", amount=D("1200"), day=25, start=date(2026, 12, 1))

    def test_the_month_in_numbers(self):
        s = sm.month_summary(self.me, date(2026, 11, 1), TODAY)
        self.assertFalse(s.so_far)
        self.assertEqual(s.total, D("9000"))
        self.assertEqual(s.before, D("5000"))
        self.assertEqual(s.change, 80)
        self.assertEqual([(c.name if c else None, a) for c, a in s.by_cat], [("Groceries", D("6000")), ("Medicine", D("2000")), ("Household", D("1000"))])
        self.assertEqual([(c.card.name, c.total, c.paid) for c in s.cards], [("EBL Visa", D("9000"), D("5000"))])
        self.assertEqual([(k.cap.category.name, k.spent, k.coming) for k in s.caps], [("Groceries", D("6000"), D("0"))])
        self.assertEqual(s.caps_kept, 0)
        self.assertEqual([(st.addon.name, st.net) for st in s.family], [("Rina", D("2000"))])
        self.assertEqual([(o.addon.name, o.total) for o in s.owing], [("Rina", D("2000"))])
        self.assertEqual(s.repeats_total, D("1200"))
        self.assertEqual(s.headline, "৳9,000 on your cards in November — 80% more than October. Most on Groceries (৳6,000).")

    def test_the_page(self):
        r = self.client.get(reverse("card_summary") + "?month=2026-11")
        self.assertContains(r, "৳9,000 on your cards in November")
        self.assertContains(r, "How your caps did")
        self.assertContains(r, "1 cap was passed.")
        self.assertContains(r, "Who still owes you")
        self.assertContains(r, "Netflix")
        self.assertContains(r, "?month=2026-10")                              # back a month
        now = self.client.get(reverse("card_summary"))                      # the 14th: this month so far
        self.assertContains(now, "December so far, to 14 Dec")
        empty = self.client.get(reverse("card_summary") + "?month=2026-09")
        self.assertEqual(empty.status_code, 200)

    def test_emailed_once_early_next_month(self):
        AddonSettle.objects.create(addon=self.rina, month=date(2026, 11, 1), amount=D("500"), date=date(2026, 12, 2))
        self.assertEqual(em.send_summary(self.me, date(2026, 12, 14)), "nothing")      # too late in the month
        self.assertEqual(em.send_summary(self.me, date(2026, 12, 3)), "sent")
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.subject, "Your cards in November: ৳9,000 spent")
        self.assertIn("Groceries: ৳6,000", m.body)
        self.assertIn("Rina still owes you: ৳1,500", m.body)
        self.assertIn("Netflix: ৳1,200 (day 25)", m.body)
        html = m.alternatives[0][0]
        self.assertIn("How your caps did", html)
        self.assertEqual(em.send_summary(self.me, date(2026, 12, 4)), "nothing")        # once a month
        self.assertEqual(len(mail.outbox), 1)
        self.me.profile.refresh_from_db()
        self.assertIn("summary:2026-11", self.me.profile.card_alerts_sent)
