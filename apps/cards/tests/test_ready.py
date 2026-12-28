"""The pay plan kept ready (ready.py): what's kept is just what working it out again gives, an old answer can never come back,
and without the cache or the worker everything is as before."""
import dataclasses
import random
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation

from apps.accounts.models import UserProfile
from apps.core import jobs

from .. import check as ck
from .. import plan as pl
from .. import ready
from ..models import Card, CardEntry, Merchant, MerchantReturn
from .test_plan_cycle import CycleBase
from .test_plan_fuzz import _setup


class RandomTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_kept_is_the_same_as_worked_out(self):
        for seed in range(60):
            rnd = random.Random(seed)
            s = _setup(rnd, date(2026, rnd.randint(1, 12), rnd.randint(1, 28)))
            s.keep, m = True, D(rnd.choice([0, 10000, 40000]))
            with self.subTest(seed=seed):
                fresh = pl.simulate(s, m)
                first = pl.simulate_kept(s, m)
                with mock.patch.object(pl, "_settled", side_effect=AssertionError("worked out again")):
                    kept = pl.simulate_kept(s, m)
                self.assertEqual(first, fresh)
                self.assertEqual(kept, fresh)
                self.assertIs(kept.setup, s)
                self.assertTrue(all(b.card is s.cards[b.card.pk] for b in kept.bills))      # today's records, not copies
                self.assertEqual((kept.cost, kept.free_by, kept.short), (fresh.cost, fresh.free_by, fresh.short))

    def test_another_amount_language_or_question_is_another_answer(self):
        s = _setup(random.Random(3), date(2026, 5, 3))
        s.keep = True
        made = []
        ask = lambda name="a", *args: ready.keep(s, name, args, lambda: made.append(1) or len(made))
        self.assertEqual([ask(), ask(), ask("b"), ask("a", D(1)), ask("a", D(2)), ask("a", D(1))], [1, 1, 2, 3, 4, 3])
        with translation.override("bn"):
            self.assertEqual(ask(), 5)
        with mock.patch.object(ready, "code", return_value="a new version"):
            self.assertEqual(ask(), 6)
        s.keep = False                                                                       # not read from the database: never kept
        self.assertEqual([ask(), ask()], [7, 8])

    def test_every_field_counts(self):
        s = _setup(random.Random(5), date(2026, 5, 3))
        s.keep = True
        was = ready.mark(s)[0]
        self.assertEqual(ready.mark(dataclasses.replace(s))[0], was)
        checked = 0
        for f in dataclasses.fields(s):
            if ("Setup", f.name) in ready.LEAVE or not f.init:
                continue
            with self.subTest(field=f.name):
                other = dataclasses.replace(s, **{f.name: {"x": D("987654.32")}})
                self.assertNotEqual(ready.mark(other)[0], was)
                checked += 1
        self.assertGreater(checked, 15)

    def test_what_has_no_fingerprint_is_not_kept(self):
        s = _setup(random.Random(5), date(2026, 5, 3))
        s.keep = True
        with self.assertLogs("apps.cards.ready", "WARNING"):
            self.assertIsNone(ready.mark(dataclasses.replace(s, pays=object()) if "pays" in {f.name for f in dataclasses.fields(s)} else dataclasses.replace(s, picks={"k": object()})))
        n = []
        for _k in range(2):
            ready.keep(s, "x", (object(),), lambda: n.append(1))
        self.assertEqual(len(n), 2)

    def test_the_cache_down_or_broken(self):
        s = _setup(random.Random(5), date(2026, 5, 3))
        s.keep = True
        fresh = pl.simulate(s, D(20000))
        with mock.patch.object(ready.cache, "get", side_effect=OSError("down")), mock.patch.object(ready.cache, "set", side_effect=OSError("down")), \
                self.assertLogs("apps.cards.ready", "ERROR"):
            self.assertEqual(pl.simulate_kept(s, D(20000)), fresh)
        with mock.patch.object(ready.cache, "get", return_value=b"rubbish"), self.assertLogs("apps.cards.ready", "ERROR"):
            self.assertEqual(pl.simulate_kept(s, D(20000)), fresh)

    def test_an_error_is_an_error_and_not_kept(self):
        s = _setup(random.Random(5), date(2026, 5, 3))
        s.keep = True

        def bad():
            raise ValueError("no")
        for _k in range(2):
            with self.assertRaises(ValueError):
                ready.keep(s, "bad", (), bad)
        self.assertEqual(ready.keep(s, "bad", (), lambda: 5), 5)
        self.assertEqual(ready.keep(s, "bad", (), bad), 5)                                   # …and one inside another works after it


class DatabaseTests(CycleBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D("1.2"), phone="01711000000")
        self.take_cash()
        self.set_today(date(2026, 12, 16))

    def mark(self):
        return ready.mark(pl.prepare(self.me, self.now))[0]

    def test_anything_recorded_is_another_plan(self):
        was = self.mark()
        self.assertEqual(self.mark(), was)
        changes = [
            lambda: CardEntry.objects.create(card=self.ebl, kind="spend", amount=D(10), date=self.now),
            lambda: CardEntry.objects.filter(kind="spend").update(amount=D(11)),
            lambda: CardEntry.objects.filter(kind="spend").delete(),
            lambda: Card.objects.filter(pk=self.ebl.pk).update(limit=D(190000)),
            lambda: Card.objects.filter(pk=self.ebl.pk).update(due_day=3),
            lambda: Merchant.objects.filter(pk=self.karim.pk).update(fee_rate=D("1.3")),
            lambda: Merchant.objects.filter(pk=self.karim.pk).update(phone="01711000001"),        # the ready message has it
            lambda: Merchant.objects.filter(pk=self.karim.pk).update(is_active=False),
            lambda: CardEntry.objects.create(card=self.ebl, kind="merchant", merchant=self.rahim, amount=D(1000), fee=D(15), date=self.now),
            lambda: MerchantReturn.objects.create(merchant=self.rahim, wallet=self.bank, amount=D(5), date=self.now),
            lambda: UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "no": {"City Amex|2026-12-05": {"Rahim": "no"}}}),
            lambda: UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "30000", "via": {"City Amex|2026-12-05": "Rahim"}}),
            lambda: self.set_today(date(2026, 12, 17)),
        ]
        for k, change in enumerate(changes):
            change()
            with self.subTest(change=k):
                now = self.mark()
                self.assertNotEqual(now, was)
                was = now

    def test_the_pages_say_the_same_from_the_cache(self):
        strip = lambda r: __import__("re").sub(r'"csrfmiddlewaretoken"(?: value=|, )"[^"]+"|nonce="[^"]+"|csrf[^ >]+', "", r.content.decode())
        for name in ("card_plan", "card_check", "card_today", "card_dashboard", "card_merchant_report", "card_summary", "card_practice", "card_year"):
            self.client.get(reverse(name), {"part": "all"})                                                   # (the first opening notes things down)
            cache.clear()
            cold = strip(self.client.get(reverse(name), {"part": "all"}))
            warm = strip(self.client.get(reverse(name), {"part": "all"}))
            with self.subTest(page=name):
                self.assertEqual(cold, warm)

    def test_changed_then_opened_shows_the_new_plan(self):
        before = self.client.get(reverse("card_plan")).content.decode()
        Merchant.objects.filter(user=self.me).update(fee_rate=D(3))
        CardEntry.objects.filter(kind="merchant").update(fee_rate=None)
        setup = pl.prepare(self.me, self.now)
        self.assertEqual({w.rate for w in setup.ways[self.ebl.pk] if w.route == "merchant"}, {D(3)})
        after = self.client.get(reverse("card_plan")).content.decode()
        from apps.core.templatetags.ui import money
        cost = money(pl.simulate(setup, D(30000)).cost)
        self.assertIn(cost, after)
        self.assertNotIn(cost, before)

    def test_warm_then_nothing_is_worked_out(self):
        self.client.get(reverse("card_plan"))
        cache.clear()
        real, made = pl._run, []
        with mock.patch.object(pl, "_run", side_effect=lambda *a, **k: made.append(1) or real(*a, **k)):
            self.assertTrue(ready.warm(self.me, self.now))
            cold = len(made)
            self.assertGreater(cold, 100)
            made.clear()
            self.assertEqual(self.client.get(reverse("card_plan")).status_code, 200)
            self.assertEqual(len(made), 0)
            self.assertEqual(self.client.get(reverse("card_practice")).status_code, 200)       # (each merchant stopping)
            self.assertEqual(len(made), 0)
            self.assertEqual(self.client.get(reverse("card_check")).status_code, 200)
            self.assertLess(len(made), cold / 10)                                             # (only the cards' share of it, put together)

    def test_the_check_is_the_same(self):
        for amount in (0, 20000, 150000):
            cache.clear()
            a = ck.check(self.me, self.now, D(amount), D("1.5"), self.rahim)
            b = ck.check(self.me, self.now, D(amount), D("1.5"), self.rahim)
            self.assertEqual([(r.card, r.tone, r.safe_max, r.next_max) for r in a.results], [(r.card, r.tone, r.safe_max, r.next_max) for r in b.results])

    def test_warm_all_and_the_daily_job(self):
        from django.contrib.auth.models import User

        User.objects.create_user("none", password="x")                                       # nobody's without a card
        self.assertEqual(ready.warm_all(self.now), 1)
        with mock.patch.object(ready, "warm", side_effect=ValueError("one bad")), self.assertLogs("apps.cards.ready", "ERROR"):
            self.assertEqual(ready.warm_all(self.now), 0)
        cache.clear()
        from django.utils import timezone
        from apps.accounts.models import ServerSettings

        names = lambda: [n for n, _f in jobs._due_jobs(ServerSettings.current(), timezone.now())]
        self.assertIn("pay plans", names())
        self.assertNotIn("pay plans", names())                                               # once an hour…
        later = timezone.now() + timedelta(hours=1)
        self.assertIn("pay plans", [n for n, _f in jobs._due_jobs(ServerSettings.current(), later)])
        with mock.patch.object(ready, "code", return_value="new"):
            self.assertIn("pay plans", names())                                              # …and once more for a new version

    def test_only_the_worker_is_asked_and_once(self):
        with mock.patch("apps.core.tasks.plan_ready.apply_async") as go:
            with self.captureOnCommitCallbacks(execute=True):
                self.karim.save()
            go.assert_not_called()                                                            # background jobs are off: nothing to ask
            with mock.patch("apps.core.jobs.background", return_value=True):
                with self.captureOnCommitCallbacks(execute=True):
                    self.karim.save()
                    CardEntry.objects.create(card=self.ebl, kind="spend", amount=D(10), date=self.now)
                    self.bank.save()
                self.assertEqual([c.kwargs["args"] for c in go.call_args_list], [[self.me.pk]])
                go.side_effect = OSError("the queue is down")
                cache.clear()
                with self.assertLogs("apps.cards.ready", "ERROR"), self.captureOnCommitCallbacks(execute=True):
                    self.karim.save()                                                         # saving goes on all the same

    def test_any_page_that_saved_something_asks_for_it(self):
        with mock.patch.object(ready, "later") as later:
            self.client.get(reverse("card_dashboard"), {"part": "all"})
            later.assert_not_called()
            self.client.post(reverse("page_bar", args=["cards"]), {"page": ["card_list"]})        # (settings are often kept with an update(): no signal)
            later.assert_called_once_with(self.me.pk)
            later.reset_mock()
            self.client.post(reverse("people_reminded", args=["merchant", self.karim.pk]))         # nothing the plan is made from
            self.client.logout()
            self.client.post(reverse("login"), {"username": "x", "password": "y"})
            later.assert_not_called()

    def test_the_task(self):
        from apps.core.tasks import plan_ready

        with mock.patch.object(ready, "warm") as w:
            plan_ready(self.me.pk)
            plan_ready(987654)
        w.assert_called_once_with(self.me)
