from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.core.models import MessageText
from apps.creditors.models import Creditor
from apps.debtors.models import Debtor, LentThing
from apps.debtors.things import bell


class ThingsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", password="p")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.rahim = Debtor.objects.create(user=self.user, name="Rahim", name_bn="রহিম", phone="01711000000", language="bn")
        self.url = reverse("thing_list")

    def thing(self, **kw):
        return LentThing.objects.create(**{"user": self.user, "thing": "Drill", "name": "rahim", "since": self.today - timedelta(days=10), **kw})

    def test_write_it_down_and_get_it_back(self):
        self.assertContains(self.client.get(self.url), "Who has your umbrella?")
        r = self.client.post(reverse("thing_new"), {"way": "LENT", "thing": "Drill", "name": " Rahim ", "since": self.today.isoformat()})
        self.assertRedirects(r, self.url)
        t = LentThing.objects.get()
        self.assertContains(self.client.get(self.url), "I got it back")
        self.client.post(reverse("thing_back", args=[t.pk]))
        t.refresh_from_db()
        self.assertEqual(t.back_on, self.today)
        self.assertContains(self.client.get(self.url), "Everything is back where it belongs.")
        self.client.post(reverse("thing_back", args=[t.pk]))
        t.refresh_from_db()
        self.assertIsNone(t.back_on)

    def test_a_day_before_it_went_is_refused(self):
        r = self.client.post(reverse("thing_new"), {"way": "LENT", "thing": "Drill", "name": "Rahim", "since": self.today.isoformat(), "due": (self.today - timedelta(days=1)).isoformat()})
        self.assertContains(r, "before it went")

    def test_the_message_uses_what_you_know_of_them(self):
        self.thing()
        self.thing(name="Karim", thing="Book", since=date(2026, 3, 5))
        self.thing(name="Karim", thing="Umbrella", way="BORROWED")
        groups = {g[0]: g[2] for g in self.client.get(self.url).context["groups"]}
        said = {t.thing: t.message for t in groups["LENT"]}
        self.assertIn("রহিম", said["Drill"].text)                       # his own language and name, his phone
        self.assertIn("8801711000000", said["Drill"].whatsapp)
        self.assertEqual(said["Book"].text, "Hello Karim, do you still have my “Book”? You took it on 5 March. I'd like it back when it's easy for you. Thank you!")
        self.assertIn("I still have your “Umbrella”", groups["BORROWED"][0].message.text)
        MessageText.objects.create(user=self.user, key="thing", lang="en", text="{name}, 100% mine: {title} ({date})")
        groups = {g[0]: g[2] for g in self.client.get(self.url).context["groups"]}
        self.assertIn("Karim, 100% mine: Book (5 March)", [t.message.text for t in groups["LENT"]])

    def test_the_bell(self):
        s = ServerSettings.load()
        t = self.thing(due=self.today + timedelta(days=1))
        self.assertEqual(bell(self.user, self.today, s), [])
        self.assertIn("should come back from rahim today", bell(self.user, self.today + timedelta(days=1), s)[0][2])
        self.assertIn(":late", bell(self.user, self.today + timedelta(days=2), s)[0][5])
        t.way = "BORROWED"
        t.save()
        self.assertEqual(bell(self.user, self.today, s)[0][2], "Give Drill back to rahim")        # yours to give: a day before
        t.delete()
        t = self.thing(since=self.today - timedelta(days=29))
        self.assertEqual(bell(self.user, self.today, s), [])
        self.assertEqual(bell(self.user, self.today + timedelta(days=1), s)[0][5], f"thing:{t.pk}:since:1")
        self.assertEqual(bell(self.user, self.today + timedelta(days=31), s)[0][5], f"thing:{t.pk}:since:2")
        s.lent_days = 0
        self.assertEqual(bell(self.user, self.today + timedelta(days=99), s), [])
        t.back_on = self.today
        t.save()
        s.lent_days = 30
        self.assertEqual(bell(self.user, self.today + timedelta(days=99), s), [])

    def test_on_their_page_and_in_this_week(self):
        self.thing(due=self.today)
        self.assertContains(self.client.get(reverse("debtor_detail", args=[self.rahim.pk])), "They have your Drill")
        self.assertContains(self.client.get(reverse("week")), "rahim should give it back")
        c = Creditor.objects.create(user=self.user, name="Karim")
        self.thing(name="Karim", way="BORROWED")
        self.assertContains(self.client.get(reverse("creditor_detail", args=[c.pk])), "You have their Drill")

    def test_nobody_elses(self):
        t = self.thing()
        self.client.force_login(User.objects.create_user("x", password="p"))
        self.assertEqual(self.client.get(reverse("thing_edit", args=[t.pk])).status_code, 404)
        for name in ("thing_back", "thing_delete"):
            self.assertEqual(self.client.post(reverse(name, args=[t.pk])).status_code, 404)
        self.assertNotContains(self.client.get(self.url), "Drill")
