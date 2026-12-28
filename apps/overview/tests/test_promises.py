"""The day a debtor says they'll pay: saved with a tap, it counts instead of the due date everywhere; and the reminders kept on their page."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core import contact
from apps.core.contact import What
from apps.core.promises import open_for
from apps.debtors.models import Debtor, DebtorContact, Transaction
from apps.notifications import services as bell
from apps.notifications.models import Notification
from apps.overview.upcoming import forecast


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("lender", password="pw-lender-1", email="lender@example.com")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.rahim = Debtor.objects.create(user=self.user, name="Rahim", phone="01711000000", due_date=self.day(-10))
        self.lend(self.rahim, 5000)
        self.url = reverse("people_promise", args=["debtor", self.rahim.pk])

    def day(self, n):
        return self.today + timedelta(days=n)

    def lend(self, who, amount):
        return Transaction.objects.create(debtor=who, transaction_type=Transaction.LEND, amount=D(amount), date=self.day(-30))

    def paid(self, amount, n=0):
        return Transaction.objects.create(debtor=self.rahim, transaction_type=Transaction.RECEIVE, amount=D(amount), date=self.day(n))

    def promise(self, n, amount="", **more):
        return self.client.post(self.url, {"day": self.day(n).isoformat(), "amount": amount, **more}, follow=True)

    def said(self):
        return open_for(self.user, "debtor", self.today).get(self.rahim.pk)

    def move(self, n):
        """As if they'd said it for `n` days from now, some days ago."""
        DebtorContact.objects.filter(what=What.PROMISED).update(day=self.day(n), date=self.day(n - 5), created_at=timezone.now() - timedelta(days=5 - n))


class SavingTests(Base):
    def test_one_tap(self):
        r = self.promise(5)
        self.assertContains(r, "Noted: Rahim pays ৳5,000 on")
        p = self.said()
        self.assertEqual((p.day, p.left, p.days, p.over), (self.day(5), D(5000), 5, False))
        self.assertContains(r, "They said they'll pay ৳5,000 on")

    def test_another_day_and_only_part(self):
        self.promise(0, "2,000", pick="1", other=self.day(12).isoformat())
        p = self.said()
        self.assertEqual((p.day, p.left), (self.day(12), D(2000)))

    def test_a_tapped_day_wins_over_a_date_left_in_the_box(self):
        self.promise(1, other=self.day(12).isoformat())
        self.assertEqual(self.said().day, self.day(1))

    def test_never_more_than_they_owe(self):
        self.promise(3, "90000")
        self.assertEqual(self.said().left, D(5000))

    def test_what_cant_be(self):
        for data in ({"day": ""}, {"day": "x"}, {"day": self.day(-1).isoformat()}, {"day": self.day(2000).isoformat()}, {"day": self.day(2).isoformat(), "amount": "0"},
                     {"day": self.day(2).isoformat(), "amount": "NaN"}, {"day": self.day(2).isoformat(), "amount": "abc"}):
            self.assertEqual(self.client.post(self.url, data).status_code, 302, data)
            self.assertIsNone(self.said(), data)

    def test_a_new_day_takes_the_place_of_the_old(self):
        self.promise(2)
        self.promise(9)
        self.assertEqual(self.said().day, self.day(9))
        self.assertEqual(self.rahim.contacts.count(), 2)

    def test_taking_it_off(self):
        self.promise(2)
        r = self.client.post(self.url, {"off": "1"}, follow=True)
        self.assertContains(r, "Rahim has no day given now")
        self.assertIsNone(self.said())

    def test_no_day_now_means_none_not_the_one_before(self):
        self.promise(2)
        DebtorContact.objects.update(date=self.day(-3), created_at=timezone.now() - timedelta(days=3))
        self.promise(9)
        self.client.post(self.url, {"off": "1"})
        self.assertIsNone(self.said())
        h = self.client.get(reverse("debtor_detail", args=[self.rahim.pk])).context["history"]
        self.assertEqual([x.meta for x in h.lines], ["doesn't count any more"])           # today's slip is gone, the older one is kept
        self.assertEqual(h.promised, 0)
        self.promise(4)
        self.assertEqual(self.said().day, self.day(4))

    def test_only_yours(self):
        other = Debtor.objects.create(user=User.objects.create_user("x"), name="Karim")
        self.lend(other, 10)
        self.assertEqual(self.client.post(reverse("people_promise", args=["debtor", other.pk]), {"day": self.day(1).isoformat()}).status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_nothing_owed(self):
        self.paid(5000)
        self.assertContains(self.promise(2), "Rahim doesn&#x27;t owe you anything now.")
        self.assertIsNone(self.said())

    def test_back_to_the_page_it_was_tapped_on(self):
        r = self.client.post(self.url, {"day": self.day(1).isoformat(), "next": "/people/remind/?show=all"})
        self.assertRedirects(r, "/people/remind/?show=all", fetch_redirect_response=False)
        r = self.client.post(self.url, {"day": self.day(1).isoformat(), "next": "https://evil.example/"})
        self.assertRedirects(r, reverse("debtor_detail", args=[self.rahim.pk]), fetch_redirect_response=False)


class CountsTests(Base):
    """Where the promise counts instead of the due date."""

    def test_the_money_that_comes_is_taken_off(self):
        self.promise(5)
        self.paid(2000)
        self.assertEqual(self.said().left, D(3000))
        self.paid(3000)
        self.assertIsNone(self.said())

    def test_the_reminder_round(self):
        url = reverse("people_remind")
        self.assertEqual(self.client.get(url).context["show"], "late")
        self.promise(5)
        r = self.client.get(url)
        self.assertEqual(r.context["show"], "said")
        self.assertContains(r, "They gave a day")
        self.assertContains(r, "just to note: you said you&#x27;ll pay ৳5,000 on")
        self.assertFalse(r.context["rows"][0].late)
        self.move(0)
        r = self.client.get(url)
        self.assertEqual(r.context["show"], "soon")
        self.assertContains(r, "you said you&#x27;d pay ৳5,000 today")
        self.move(-1)
        r = self.client.get(url)
        self.assertEqual(r.context["show"], "late")
        self.assertContains(r, "but it hasn&#x27;t reached me yet")
        self.assertEqual(r.context["rows"][0].days_late, 1)

    def items(self, days=60):
        return [(i.date, i.amount, i.kind) for i in forecast(self.user, self.today, days).items]

    def test_the_forecast_expects_it_then(self):
        self.assertEqual(self.items(), [(self.day(-10), D(5000), "due")])
        self.promise(5, "2000")
        self.assertEqual(self.items(), [(self.day(5), D(2000), "said")])          # the rest has no day now
        Debtor.objects.filter(pk=self.rahim.pk).update(due_date=self.day(20))
        self.assertEqual(self.items(), [(self.day(5), D(2000), "said"), (self.day(20), D(3000), "due")])

    def test_with_an_installment_plan(self):
        from apps.plans.models import InstallmentPlan

        InstallmentPlan.objects.create(user=self.user, debtor=self.rahim, amount=D(1000), start_date=self.day(3))
        self.promise(8)                                   # the installment is what's asked for
        self.assertEqual(self.said().left, D(1000))
        got = self.items(400)
        self.assertEqual(got[0], (self.day(8), D(1000), "said"))
        self.assertEqual([k for _d, _a, k in got[1:]], ["plan"] * 4)
        self.assertEqual(sum(a for _d, a, _k in got), D(5000))

    def bell(self):
        bell.scan(self.user, self.today)
        return [(n.title, n.body) for n in Notification.objects.filter(user=self.user, read_at__isnull=True)]

    def test_youre_told_that_day(self):
        self.assertIn("Late since", self.bell()[0][1])
        self.promise(20)
        self.assertEqual(self.bell(), [])                 # quiet until then: the late one is put right by itself
        self.move(0)
        (title, body), = self.bell()
        self.assertEqual(title, "They said they'd pay: Rahim — ৳5,000")
        self.assertIn("That's today", body)
        self.move(-2)
        (title, body), = self.bell()
        self.assertIn("it hasn't come", body)

    def test_quiet_until_the_day_even_when_its_near(self):
        self.promise(1)
        self.assertEqual(self.bell(), [])

    def test_home(self):
        from apps.overview.views import _attention

        self.assertTrue(_attention(self.user, self.today)[0]["overdue"])
        self.promise(3)
        row, = _attention(self.user, self.today)
        self.assertEqual((row["overdue"], row["due_date"], row["said"]), (False, self.day(3), True))
        self.promise(60)
        self.assertEqual(_attention(self.user, self.today), [])
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_a_promise_without_a_due_date_shows_on_home(self):
        from apps.overview.views import _attention

        Debtor.objects.update(due_date=None)
        self.assertEqual(_attention(self.user, self.today), [])
        self.promise(1)
        self.assertEqual(len(_attention(self.user, self.today)), 1)

    def test_the_list(self):
        url = reverse("debtor_list")
        self.assertEqual(self.client.get(url + "?due=late").context["totals"].count, 1)
        self.promise(5)
        self.assertEqual(self.client.get(url + "?due=late").context["totals"].count, 0)
        self.assertEqual(self.client.get(url + "?due=soon").context["totals"].count, 1)
        for view in ("cards", "table"):
            r = self.client.get(f"{url}?view={view}")
            self.assertContains(r, "Says they&#x27;ll pay")
            self.assertContains(r, 'id="pb"', 1)
        self.assertEqual(self.client.get(url + "?export=xlsx").status_code, 200)
        self.move(-3)
        self.assertContains(self.client.get(url + "?due=late"), "it hasn&#x27;t come")
        self.assertContains(self.client.get(reverse("debtor_dashboard")), "it hasn&#x27;t come")

    def test_nobody_gave_a_day_yet(self):
        self.assertContains(self.client.get(reverse("people_remind") + "?show=said"), "next to their name")

    def test_the_box_speaks_of_them(self):
        self.assertContains(self.client.get(reverse("debtor_list")), "Which day did they say?")


class HistoryTests(Base):
    def remind(self, how="", off=False):
        return self.client.post(reverse("people_reminded", args=["debtor", self.rahim.pk]), {"off": "1"} if off else {"how": how})

    def page(self):
        return self.client.get(reverse("debtor_detail", args=[self.rahim.pk]))

    def test_kept_with_how_it_was_sent(self):
        for how in ("whatsapp", "whatsapp", "sms", "<b>"):
            self.assertEqual(self.remind(how).status_code, 204)
        self.assertEqual(sorted(self.rahim.contacts.values_list("how", flat=True)), ["", "sms", "whatsapp"])
        r = self.page()
        self.assertContains(r, "You reminded them", 1 + 1)            # the line, and its button's name
        self.assertContains(r, "WhatsApp · SMS")
        self.rahim.refresh_from_db()
        self.assertEqual(self.rahim.reminded_on, self.today)

    def test_not_sent_after_all_goes_back_to_the_time_before(self):
        contact.remind(self.rahim, "sms", self.day(-4))
        self.remind("whatsapp")
        self.remind(off=True)
        self.rahim.refresh_from_db()
        self.assertEqual(self.rahim.reminded_on, self.day(-4))
        self.assertEqual(self.rahim.contacts.count(), 1)

    def test_facts(self):
        for ask, pay in ((-60, -57), (-40, -35), (-20, -16)):
            contact.remind(self.rahim, "whatsapp", self.day(ask))
            tx = self.paid(100, pay)
            Transaction.objects.filter(pk=tx.pk).update(created_at=timezone.now() + timedelta(days=pay))
        contact.remind(self.rahim, "whatsapp", self.day(-3))
        contact.remind(self.rahim, "sms", self.day(-1))
        h = self.page().context["history"]
        self.assertEqual((h.since, h.usual, h.last_paid), (2, 4, self.day(-16)))
        self.assertIn("Usually pays 4 days after a reminder", h.facts)
        self.assertIn("Reminded on 2 days since they last paid", h.facts)
        self.assertEqual(h.lines[0].day, self.day(-1))
        self.assertEqual((len(h.first), len(h.rest)), (5, 3))

    def test_promises_kept_and_not(self):
        now = timezone.now()

        def said(made, day, amount=1000):
            return DebtorContact.objects.create(person=self.rahim, what=What.PROMISED, date=self.day(made), day=self.day(day), amount=D(amount), created_at=now + timedelta(days=made))

        def came(n, amount=1000):
            tx = self.paid(amount, n)
            Transaction.objects.filter(pk=tx.pk).update(created_at=now + timedelta(days=n, minutes=1))

        said(-50, -45), came(-46)                   # kept
        said(-40, -35), came(-30)                   # came late
        said(-25, -20), said(-22, -15)              # another day, then nothing
        h = contact.history(self.rahim, [(t.date, t.created_at, t.amount, "") for t in Transaction.objects.filter(transaction_type="RECEIVE")], self.today)
        states = [x.meta for x in h.lines if x.icon == "calendar"]
        self.assertEqual(states, ["it didn't come", "then gave another day", "came late", "kept"])
        self.assertEqual((h.kept, h.promised), (1, 3))
        self.assertIn("Kept their word 1 of 3 times", h.facts)

    def test_a_line_can_be_taken_out(self):
        contact.remind(self.rahim, "sms", self.day(-4))
        self.remind("whatsapp"), self.remind("sms")
        row = self.rahim.contacts.filter(date=self.today).first()
        r = self.client.post(reverse("people_contact_delete", args=["debtor", row.pk]), {"next": f"/debtors/debtors/{self.rahim.pk}/#contacts"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rahim.contacts.count(), 1)
        self.rahim.refresh_from_db()
        self.assertEqual(self.rahim.reminded_on, self.day(-4))
        self.assertEqual(Transaction.objects.count(), 1)

    def test_nobody_elses(self):
        other = Debtor.objects.create(user=User.objects.create_user("y"), name="Karim")
        contact.remind(other, "sms")
        self.assertEqual(self.client.post(reverse("people_contact_delete", args=["debtor", other.contacts.get().pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("people_contact_delete", args=["nobody", 1])).status_code, 404)

    def test_deleted_and_brought_back_with_their_history(self):
        from apps.trash.models import DeletedItem

        self.promise(5)
        self.remind("sms")
        self.client.post(reverse("debtor_delete", args=[self.rahim.pk]))
        self.assertFalse(DebtorContact.objects.exists())
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(self.said().day, self.day(5))
        self.assertEqual(DebtorContact.objects.count(), 2)

    def test_nothing_yet_no_card(self):
        self.assertNotContains(self.page(), 'id="contacts"')

    def test_a_reminder_from_before_these_were_kept(self):
        Debtor.objects.update(reminded_on=self.day(-9))
        self.assertContains(self.page(), "You reminded them")

    def test_day_choices(self):
        days = contact.day_choices(self.today)
        self.assertEqual(len(days), 8)
        self.assertEqual([d for d, _n in days], sorted({d for d, _n in days}))
        self.assertEqual(days[0][0], self.today)
