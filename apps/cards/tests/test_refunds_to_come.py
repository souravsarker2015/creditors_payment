"""Refunds to come (refunds.py): a shop's refund or a cashback waited for, late, here at last, or given up on."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.cards import alerts, refunds
from apps.cards.models import Card, CardEntry, CardOffer, EntryKind, RefundWait
from apps.trash.models import DeletedItem


class RefundsToComeTests(TestCase):
    def setUp(self):
        self.u = get_user_model().objects.create_user("rw", password="x")
        self.other = get_user_model().objects.create_user("rw2", password="x")
        self.t = timezone.localdate()
        self.c = Card.objects.create(user=self.u, name="City", last4="1444", limit=100000, statement_day=20, due_day=5, opening_date=self.t - timedelta(days=90))
        self.theirs = Card.objects.create(user=self.other, name="Theirs", limit=100000, statement_day=20, due_day=5)
        self.buy = CardEntry.objects.create(card=self.c, kind="spend", amount=3640, date=self.t - timedelta(days=20), note="Aarong")
        self.client.force_login(self.u)

    def wait(self, **kw):
        kw = {"card": self.c, "who": "Aarong", "amount": D(3640), "asked_on": self.t - timedelta(days=15), "by": self.t - timedelta(days=5), **kw}
        return RefundWait.objects.create(**kw)

    def owed(self):
        from apps.cards import services as sv

        return sv.card_state(Card.objects.get(pk=self.c.pk), self.t).owed

    def test_from_a_purchase(self):
        page = self.client.get(reverse("card_entry_detail", args=[self.buy.pk]))
        self.assertContains(page, f"{reverse('card_refund_add')}?entry={self.buy.pk}")
        url = reverse("card_refund_add") + f"?entry={self.buy.pk}"
        form = self.client.get(url).context["form"]
        self.assertEqual((form["card"].value(), form["who"].value(), form["amount"].value()), (self.c.pk, "Aarong", D(3640)))
        self.assertEqual(form["by"].value(), self.t + timedelta(days=ServerSettings.load().refund_days))
        r = self.client.post(url, {"card": self.c.pk, "why": "shop", "who": " Aarong ", "amount": "3640", "asked_on": self.t, "by": self.t + timedelta(days=7)})
        w = RefundWait.objects.get()
        self.assertRedirects(r, reverse("card_refunds") + f"#rw-{w.pk}", fetch_redirect_response=False)
        self.assertEqual((w.of, w.who), (self.buy, "Aarong"))
        self.assertEqual(self.owed(), D(3640))                       # waiting changes nothing on the card
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[self.buy.pk])), f"#rw-{w.pk}")

    def test_the_dates_must_make_sense(self):
        def errors(**kw):
            data = {"card": self.c.pk, "why": "shop", "who": "X", "amount": "10", "asked_on": self.t, "by": self.t, **kw}
            return self.client.post(reverse("card_refund_add"), data).context["form"].errors

        self.assertIn("by", errors(by=self.t - timedelta(days=1)))
        self.assertIn("asked_on", errors(asked_on=self.t + timedelta(days=1), by=self.t + timedelta(days=2)))
        self.assertIn("amount", errors(amount="0"))
        self.assertIn("card", errors(card=self.theirs.pk))

    def test_an_offers_cashback(self):
        o = CardOffer.objects.create(user=self.u, card=self.c, shop="Daraz", kind="back", fixed=300)
        self.assertContains(self.client.get(reverse("card_offers")), f"{reverse('card_refund_add')}?offer={o.pk}")
        form = self.client.get(reverse("card_refund_add") + f"?offer={o.pk}").context["form"]
        self.assertEqual((form["why"].value(), form["who"].value(), form["amount"].value()), ("back", "Daraz", D(300)))

    def test_it_came(self):
        w = self.wait(of=self.buy)
        url = refunds.waiting(self.u, self.t)[0].came_url
        form = self.client.get(url).context["form"]
        self.assertEqual((form["amount"].value(), form["card"].value()), (D(3640), self.c.pk))
        r = self.client.post(url, {"card": self.c.pk, "amount": "3000", "date": self.t, "note": "Aarong"}, follow=True)
        w.refresh_from_db()
        self.assertEqual((w.got.kind, w.got.amount), (EntryKind.REFUND, D(3000)))
        self.assertContains(r, "৳640 less than Aarong said")
        self.assertEqual(self.owed(), D(640))
        self.assertEqual(refunds.waiting(self.u, self.t), [])
        self.assertEqual(refunds.over(self.u), [w])
        w.got.delete()                                                # the record was a mistake: waited for again
        self.assertEqual([x.obj for x in refunds.waiting(self.u, self.t)], [w])

    def test_written_down_already(self):
        w = self.wait()
        e = CardEntry.objects.create(card=self.c, kind="refund", amount=3640, date=self.t - timedelta(days=1))
        CardEntry.objects.create(card=self.c, kind="refund", amount=3640, date=self.t - timedelta(days=40))      # before they said so
        self.assertEqual(refunds.waiting(self.u, self.t)[0].found, e)
        self.assertContains(self.client.get(reverse("card_refunds")), "Is this it?")
        self.client.post(reverse("card_refund_found", args=[w.pk]), {"entry": e.pk})
        w.refresh_from_db()
        self.assertEqual(w.got, e)

    def test_one_refund_answers_one_wait(self):
        self.wait(), self.wait()
        CardEntry.objects.create(card=self.c, kind="refund", amount=3640, date=self.t)
        self.assertEqual([bool(w.found) for w in refunds.waiting(self.u, self.t)].count(True), 1)

    def test_stop_and_again_and_delete(self):
        w = self.wait()
        self.client.post(reverse("card_refund_stop", args=[w.pk]))
        w.refresh_from_db()
        self.assertEqual(w.stopped_on, self.t)
        self.client.post(reverse("card_refund_stop", args=[w.pk]))
        w.refresh_from_db()
        self.assertIsNone(w.stopped_on)
        self.client.post(reverse("card_refund_delete", args=[w.pk]))
        self.assertFalse(RefundWait.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.latest("pk").pk]))
        self.assertEqual(RefundWait.objects.get().amount, D(3640))

    def test_late_is_said_and_said_again(self):
        ServerSettings.load()
        ServerSettings.objects.update(card_dispute_days=7)
        w = self.wait(by=self.t - timedelta(days=1))
        keys = lambda day: [a.key for a in alerts.refunds_late(self.u, day, 7)]      # noqa: E731
        self.assertEqual(keys(self.t), [f"refund:{w.pk}:0"])
        self.assertEqual(keys(self.t + timedelta(days=6)), [f"refund:{w.pk}:0"])
        self.assertEqual(keys(self.t + timedelta(days=7)), [f"refund:{w.pk}:1"])
        self.assertEqual(keys(self.t - timedelta(days=1)), [])              # the day itself isn't late
        self.assertContains(self.client.get(reverse("card_dashboard")), "hasn&#x27;t come back to City yet")

    def test_no_day_given_is_never_late(self):
        self.wait(by=None)
        x = refunds.waiting(self.u, self.t)[0]
        self.assertEqual((x.late, x.left, x.waited), (0, None, 15))
        self.assertContains(self.client.get(reverse("card_refunds")), "Waiting 15 days")

    def test_the_message(self):
        w = self.wait(ref="RF-22")
        text = refunds.waiting(self.u, self.t)[0].message
        for part in ("৳3,640", "1444", "RF-22"):
            self.assertIn(part, text)
        w.why = "back"
        self.assertIn("cashback", refunds.Wait(w, self.t).message)

    def test_shown_where_it_matters(self):
        self.wait()
        for url in (reverse("card_dashboard"), reverse("card_detail", args=[self.c.pk]), reverse("card_refunds")):
            self.assertContains(self.client.get(url), "Refunds to come", msg_prefix=url)
        self.assertEqual(self.client.get(reverse("card_dashboard")).context["refund_total"], D(3640))

    def test_someone_elses(self):
        w = self.wait(card=self.theirs)
        self.assertEqual(refunds.waiting(self.u, self.t), [])
        self.assertNotContains(self.client.get(reverse("card_refunds")), "Aarong")
        self.assertEqual(self.client.get(reverse("card_refund_edit", args=[w.pk])).status_code, 404)
        for name in ("found", "stop", "delete"):
            self.assertEqual(self.client.post(reverse(f"card_refund_{name}", args=[w.pk])).status_code, 404)
        r = self.client.get(reverse("card_entry_add", args=[self.c.pk, "refund"]) + f"?refund_wait={w.pk}")
        self.assertNotEqual(r.context["form"]["amount"].value(), D(3640))

    def test_odd_addresses(self):
        for q in ("?entry=x", "?offer=999999", "?card=abc", "?entry=" + "9" * 30):
            self.assertLess(self.client.get(reverse("card_refund_add") + q).status_code, 400, q)
        Card.objects.filter(user=self.u).delete()
        self.assertRedirects(self.client.get(reverse("card_refund_add")), reverse("card_create"))
        self.assertContains(self.client.get(reverse("card_refunds")), "Nothing on its way")
