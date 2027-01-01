from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.core.models import MessageText
from apps.goals import samity_run
from apps.goals.models import Samity, SamityPaid
from apps.goals.samity import state
from apps.notifications.models import Notification
from apps.notifications.services import scan
from apps.trash.models import DeletedItem

TODAY = date(2026, 8, 5)


class RunSamityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", password="p")
        self.client.force_login(self.user)
        p = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        p.start()
        self.addCleanup(p.stop)
        self.s = Samity.objects.create(user=self.user, name="Office", amount=2000, start_date=date(2026, 5, 3), members=5, shares=1, runs=True, run_from=2)      # 4 times by now
        self.a, self.b, self.c = (self.s.people.create(name=n, phone=ph, shares=sh) for n, ph, sh in (("Rahim", "01711000000", 1), ("Karim", "", 2), ("Salma", "", 1)))
        self.url = reverse("samity_members", args=[self.s.pk])

    def tick(self, m, number, on=True, **kw):
        return self.client.post(self.url, {"time": number, "only": m.pk, **({"member": m.pk} if on else {})}, **kw)

    def test_a_tick_counts_and_comes_off(self):
        b = samity_run.board(state(self.s))
        self.assertEqual((b.number, b.day, b.paid_n, b.people_n, b.whole), (4, date(2026, 8, 3), 0, 4, Decimal(10000)))
        self.assertEqual([r.missing for r in b.rows], [[2, 3, 4]] * 3)                 # nothing is asked of the first one
        r = self.tick(self.b, 4, HTTP_HX_REQUEST="true")
        self.assertTemplateUsed(r, "goals/_samity_board.html")
        self.assertTemplateNotUsed(r, "base.html")
        self.assertEqual((r.context["b"].got, r.context["b"].pct), (Decimal(4000), 40))
        self.assertRedirects(self.tick(self.b, 4), self.url + "?time=4")               # without script; twice is once
        self.assertEqual(SamityPaid.objects.count(), 1)
        self.tick(self.b, 4, on=False)
        self.assertEqual(SamityPaid.objects.count(), 0)

    def test_everyone_at_once_and_your_own_part(self):
        self.tick(self.a, 4)
        self.client.post(self.url, {"time": 4, "all": 1})
        b = samity_run.board(state(self.s), 4)
        self.assertEqual((len(b.paid), b.mine_paid, b.left, b.done), (3, False, Decimal(2000), False))
        self.s.entries.create(transaction_type="PAY", amount=8000, date=TODAY)
        b = samity_run.board(state(self.s), 4)
        self.assertTrue(b.mine_paid and b.done)
        self.assertContains(self.client.get(self.url), "Everyone has paid")

    def test_what_others_give_is_in_no_total(self):
        before = self.client.get(reverse("dashboard")).context
        before = (before["receivables"], before["payables"]) if "receivables" in before else None
        for n in (2, 3, 4):
            self.client.post(self.url, {"time": n, "all": 1})
        st = state(self.s)
        self.assertEqual((st.held, st.paid), (Decimal(0), Decimal(0)))
        after = self.client.get(reverse("dashboard")).context
        self.assertEqual(before, (after["receivables"], after["payables"]) if "receivables" in after else None)

    def test_the_message_says_how_much_is_missing(self):
        for n in (2, 3):
            self.tick(self.a, n)
        rows = {r.m.name: r for r in self.client.get(self.url).context["b"].rows}
        self.assertEqual(rows["Rahim"].message.text, "Hello Rahim, your ৳2,000 for “Office” (3 August) hasn't reached me yet. Please send it when you can. Thank you!")
        self.assertIn("8801711000000", rows["Rahim"].message.whatsapp)
        self.assertIn("3 payments for “Office” haven't reached me yet, since 3 June: ৳12,000", rows["Karim"].message.text)
        self.client.post(self.url, {"time": 4, "all": 1})
        self.tick(self.b, 2), self.tick(self.b, 3), self.tick(self.c, 2), self.tick(self.c, 3)
        ahead = self.client.get(self.url + "?time=5").context["b"]
        self.assertIn("is due on 3 September", ahead.rows[0].message.text)
        MessageText.objects.create(user=self.user, key="samity", lang="en", text="{name}: {amount}, {title}, {date}")
        self.tick(self.a, 4, on=False)
        self.assertEqual(self.client.get(self.url).context["b"].rows[0].message.text, "Rahim: ৳2,000, Office, 3 August")

    def test_the_group_text(self):
        self.s.turns.create(number=4, name="Salma")
        self.tick(self.a, 4)
        text = samity_run.group_text(samity_run.board(state(self.s), 4), "en")
        self.assertEqual(text, "“Office”, 3 August 2026\n1 of 4 have paid (৳2,000).\nStill to come: me, Karim, Salma.\nThis time it goes to Salma.")
        self.assertIn("4 জনের মধ্যে 1 জন", samity_run.group_text(samity_run.board(state(self.s), 4), "bn"))

    def test_writing_the_members(self):
        s = Samity.objects.create(user=self.user, name="New", amount=500, start_date=date(2026, 7, 1), members=4)
        for n, name, mine in ((1, "Rahim", False), (2, "", True), (3, "rahim", False), (4, "Karim", False)):
            s.turns.create(number=n, name=name, mine=mine)
        url = reverse("samity_members_edit", args=[s.pk])
        self.assertRedirects(self.client.get(reverse("samity_members", args=[s.pk])), url)
        r = self.client.get(url)                                                       # the names of the turns, one with two
        self.assertEqual([(p["name"], p["unit"]) for p in r.context["people"]], [("Rahim", 2), ("Karim", 1)])
        self.assertEqual(r.context["start"], 2)
        self.assertContains(self.client.post(url, {"id": ["", ""], "name": ["A", "a "], "phone": ["", ""], "unit": ["1", "1"]}), "on the list twice")
        self.assertContains(self.client.post(url, {"id": [""], "name": [" "], "phone": [""], "unit": ["1"]}), "at least one name")
        self.client.post(url, {"id": ["", ""], "name": ["Rahim", "Karim"], "phone": ["017", ""], "unit": ["2", "x"], "run_from": "99"})
        s.refresh_from_db()
        self.assertEqual((s.runs, s.run_from, [(m.name, m.shares) for m in s.people.all()]), (True, 3, [("Rahim", 2), ("Karim", 1)]))

    def test_a_member_taken_off_can_come_back_with_their_ticks(self):
        self.tick(self.a, 4)
        self.client.post(reverse("samity_members_edit", args=[self.s.pk]), {"id": [self.b.pk, self.c.pk], "name": ["Karim B", "Salma"], "phone": ["", ""], "unit": ["2", "1"], "run_from": "2"})
        self.assertEqual([m.name for m in self.s.people.all()], ["Karim B", "Salma"])
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(SamityPaid.objects.get().member.name, "Rahim")

    def test_the_bell_a_day_after(self):
        scan(self.user, TODAY)
        n = Notification.objects.get(key=f"samity-run:{self.s.pk}:4")
        self.assertEqual(n.title, "Office: 3 members haven't paid yet")
        self.client.post(self.url, {"time": 4, "all": 1})
        scan(self.user, TODAY)
        n.refresh_from_db()
        self.assertIsNotNone(n.read_at)
        self.tick(self.a, 4, on=False)
        st = ServerSettings.load()
        for days, found in ((0, False), (3, False), (2, True)):
            st.samity_run_days = days
            self.assertEqual(bool(samity_run.bell(self.user, TODAY, st)), found, days)

    def test_this_week_and_the_samity_pages_say_so(self):
        self.assertContains(self.client.get(reverse("week")), "Office: 3 members haven")
        for url in (reverse("samity_detail", args=[self.s.pk]), reverse("samity_list")):
            self.assertContains(self.client.get(url), "3 members haven")
        self.client.post(reverse("samity_run_stop", args=[self.s.pk]))
        self.assertNotContains(self.client.get(reverse("week")), "members haven")
        self.assertContains(self.client.get(reverse("samity_detail", args=[self.s.pk])), "Do you run this samity?")

    def test_nobody_elses(self):
        self.client.force_login(User.objects.create_user("x", password="p"))
        for name in ("samity_members", "samity_members_edit"):
            self.assertEqual(self.client.get(reverse(name, args=[self.s.pk])).status_code, 404)
        self.assertEqual(self.tick(self.a, 4).status_code, 404)
        self.assertEqual(SamityPaid.objects.count(), 0)

    def test_a_member_of_another_samity_cannot_be_ticked_here(self):
        other = Samity.objects.create(user=self.user, name="B", amount=1, start_date=TODAY, members=2, runs=True)
        m = other.people.create(name="Z")
        self.tick(m, 4)
        self.assertEqual(SamityPaid.objects.count(), 0)

    def test_a_new_samity_you_run_goes_on_to_the_members(self):
        r = self.client.post(reverse("samity_create"), {"name": "N", "kind": "turns", "amount": 100, "frequency": "MONTHLY", "start_date": "2026-08-01", "members": 3, "shares": 1, "runs": "on"})
        self.assertRedirects(r, reverse("samity_members_edit", args=[Samity.objects.get(name="N").pk]))
