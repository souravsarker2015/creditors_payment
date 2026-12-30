"""Each member's account of a month, ready to send (household/month_end.py)."""
from datetime import date
from decimal import Decimal as D
from unittest import mock
from urllib.parse import unquote

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.household import month_end as me
from apps.household.models import HouseholdCategory, HouseholdMember, MemberContact, Purchase, Settlement
from apps.notifications import services as bell
from apps.notifications.models import Notification

NOV, DEC, JAN = date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("home", password="pw-home-1", email="home@example.com")
        self.client.force_login(self.user)
        self.rima = HouseholdMember.objects.create(user=self.user, name="Rima", phone="01711000000")
        self.ali = HouseholdMember.objects.create(user=self.user, name="Ali")
        self.fish, self.rice = (HouseholdCategory.objects.create(user=self.user, name=n) for n in ("Fish", "Rice"))
        self.buy(self.rima, 500, date(2026, 11, 20))
        self.buy(self.rima, 900, date(2026, 12, 5), self.fish, "Ilish from\nKarwan Bazar")
        self.buy(self.rima, 2300, date(2026, 12, 31), self.rice)
        self.give(self.rima, 2000, date(2026, 12, 25))
        self.give(self.rima, 1000, date(2027, 1, 2))
        self.url = reverse("household_messages")
        self.at(date(2027, 1, 3))

    def at(self, day):
        """Today is `day`."""
        if getattr(self, "clock", None):
            self.clock.stop()
        self.clock = mock.patch("django.utils.timezone.localdate", return_value=day)
        self.clock.start()
        self.addCleanup(mock.patch.stopall)

    def buy(self, who, amount, day, cat=None, note=""):
        return Purchase.objects.create(user=self.user, buyer=who, amount=D(amount), date=day, category=cat, description=note)

    def give(self, who, amount, day):
        return Settlement.objects.create(member=who, amount=D(amount), date=day)

    def one(self, month=DEC, today=date(2027, 1, 3), **more):
        return next(a for a in me.accounts(self.user, month, today, "en", **more) if a.member == self.rima)

    def told(self, member, month=DEC, **data):
        return self.client.post(reverse("household_message_sent", args=[month.year, month.month, member.pk]), data)


class FigureTests(Base):
    def test_the_month_adds_up(self):
        a = self.one()
        self.assertEqual((a.before, a.spent, a.given, a.left, a.since, a.now), (500, 3200, 2000, 1700, 1000, 700))
        self.assertEqual(a.cats, [("Rice", 2300), ("Fish", 900)])
        self.assertEqual(a.now, HouseholdMember.objects.get(pk=self.rima.pk).balance_due)

    def test_the_months_follow_each_other(self):
        self.assertEqual(self.one(NOV).left, self.one(DEC).before)
        self.assertEqual(self.one(DEC).left, self.one(JAN).before)

    def test_the_message(self):
        self.assertEqual(self.one().message.text, "\n".join([
            "Hello Rima, your bazar account for December 2026:", "", "From before: ৳500", "You bought: ৳3,200 (2 times)", "• Rice: ৳2,300", "• Fish: ৳900",
            "I gave back: ৳2,000", "", "Still to give you: ৳1,700", "After that I gave ৳1,000 more.", "", "Tell me if something isn't right. Thank you!"]))

    def test_every_purchase_by_itself(self):
        text = self.one(every=True).message.text
        self.assertIn("• 5 Dec · Fish · Ilish from Karwan Bazar: ৳900\n• 31 Dec · Rice: ৳2,300", text)

    def test_too_many_to_list(self):
        for _i in range(me.MOST):
            self.buy(self.rima, 10, date(2026, 12, 9), self.fish)
        self.assertIn("• Rice: ৳2,300", self.one(every=True).message.text)

    def test_settled_and_too_much(self):
        self.give(self.rima, 1700, date(2026, 12, 31))
        self.assertIn("All settled, nothing is left.", self.one().message.text)
        self.give(self.rima, 300, date(2026, 12, 31))
        a = self.one()
        self.assertEqual((a.left, a.over), (-300, 300))
        self.assertIn("You have ৳300 extra.", a.message.text)
        self.assertIn("You already had ৳300 extra", self.one(JAN).message.text)

    def test_who_is_there(self):
        self.assertEqual([a.member.name for a in me.accounts(self.user, DEC, JAN)], ["Rima"])            # Ali had nothing
        self.buy(self.ali, 50, date(2026, 11, 2))
        self.assertEqual({a.member.name for a in me.accounts(self.user, DEC, JAN)}, {"Rima", "Ali"})      # something open from before
        HouseholdMember.objects.filter(pk=self.ali.pk).update(is_active=False)
        self.assertEqual([a.member.name for a in me.accounts(self.user, DEC, JAN)], ["Rima"])
        self.assertEqual(len(me.accounts(User.objects.create_user("z"), DEC, JAN)), 0)

    def test_usual_month(self):
        self.assertEqual([me.usual_month(d) for d in (date(2027, 1, 1), date(2027, 1, 7), date(2027, 1, 8))], [DEC, DEC, JAN])


class PageTests(Base):
    def test_early_in_the_month_its_last_month(self):
        r = self.client.get(self.url)
        self.assertEqual(r.context["month"], DEC)
        self.assertContains(r, "December 2026")
        a, = r.context["rows"]
        self.assertIn("https://wa.me/8801711000000?text=", a.message.whatsapp)
        self.assertIn("Still to give you: ৳1,700", unquote(a.message.whatsapp))
        self.at(date(2027, 1, 20))
        self.assertEqual(self.client.get(self.url).context["month"], JAN)

    def test_months_and_what_isnt_one(self):
        self.assertEqual(self.client.get(self.url + "?month=2026-11").context["month"], NOV)
        for bad in ("x", "2026-13", "", "0000-01"):
            self.assertEqual(self.client.get(self.url, {"month": bad}).context["month"], DEC, bad)
        r = self.client.get(self.url + "?month=2030-01")
        self.assertEqual((r.context["month"], r.context["after"]), (JAN, None))
        self.assertContains(r, "so far")

    def test_in_bangla(self):
        r = self.client.get(self.url + "?say=bn")
        self.assertIn("৳1,700", r.context["rows"][0].message.text)
        self.assertNotIn("Still to give", r.context["rows"][0].message.text)

    def test_sent_and_not_sent(self):
        self.assertEqual(self.told(self.rima, how="whatsapp").status_code, 204)
        self.told(self.rima, how="sms")
        c = MemberContact.objects.get()
        self.assertEqual((c.day, c.how, c.what), (DEC, "sms", "account"))
        r = self.client.get(self.url)
        self.assertEqual(r.context["done"], 1)
        self.assertContains(r, 'data-reminded="today"')
        self.assertIsNone(self.one(NOV).sent)
        r = self.client.get(reverse("household_member_detail", args=[self.rima.pk]))
        self.assertContains(r, "You sent the account of December 2026")
        self.told(self.rima, off="1")
        self.assertFalse(MemberContact.objects.exists())

    def test_only_your_own(self):
        other = HouseholdMember.objects.create(user=User.objects.create_user("other"), name="Z")
        self.assertEqual(self.told(other).status_code, 404)
        self.assertEqual(self.client.post(f"/household/messages/2026/13/{self.rima.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/household/messages/2026/12/{self.rima.pk}/").status_code, 405)

    def test_empty(self):
        self.assertContains(self.client.get(self.url + "?month=2020-01"), "Nobody bought anything this month")
        self.client.force_login(User.objects.create_user("fresh"))
        self.assertContains(self.client.get(self.url), "Add Your First Member")

    def test_found_from_the_household_pages(self):
        for name in ("household_member_list", "household_dashboard"):
            self.assertContains(self.client.get(reverse(name)), self.url)
        self.assertContains(self.client.get(reverse("household_member_detail", args=[self.rima.pk])), self.url)


class BellTests(Base):
    def waiting(self, day):
        bell.scan(self.user, day)
        return list(Notification.objects.filter(user=self.user, read_at__isnull=True, key__startswith="household:"))

    def test_said_until_its_sent(self):
        n, = self.waiting(date(2027, 1, 2))
        self.assertEqual((n.title, n.url), ("December's bazar accounts are ready to send", self.url + "?month=2026-12"))
        self.assertIn("Rima", n.body)
        self.told(self.rima)
        self.assertEqual(self.waiting(date(2027, 1, 3)), [])

    def test_only_the_first_days_as_the_admin_set(self):
        self.assertEqual(self.waiting(date(2027, 1, 8)), [])
        s = ServerSettings.current()
        s.household_send_days = 0
        s.save()
        self.assertEqual(self.waiting(date(2027, 1, 2)), [])

    def test_nothing_bought_nothing_said(self):
        self.assertEqual(self.waiting(date(2027, 2, 2)), [])


class OwnWordsTests(Base):
    """The month's account in your own words (core/mywords.py, "account")."""

    def words(self, text):
        from apps.core.models import MessageText

        MessageText.objects.update_or_create(user=self.user, key="account", lang="en", defaults={"text": text})

    def test_your_words_around_the_account(self):
        self.words("Dear {name}, {month}:\n{account}\n{bought} / {given} / {left}\n{me}")
        text = self.one().message.text
        self.assertTrue(text.startswith("Dear Rima, December 2026:\nFrom before: ৳500\nYou bought: ৳3,200 (2 times)"))
        self.assertTrue(text.endswith("After that I gave ৳1,000 more.\n৳3,200 / ৳2,000 / ৳1,700\nhome"))
        self.assertIn("Ilish", self.one(every=True).message.text)
        self.assertContains(self.client.get(self.url + "?month=2026-12&say=en"), "Dear Rima")
        self.assertIn("Dear Ali", next(a for a in self.bought_by_ali() if a.member == self.ali).message.text)

    def bought_by_ali(self):
        self.buy(self.ali, 100, date(2026, 12, 9))
        return me.accounts(self.user, DEC, date(2027, 1, 3), "en")

    def test_money_extra_with_no_word_for_it(self):
        self.give(self.rima, 5000, date(2026, 12, 30))
        self.words("{name}: {left}")
        self.assertIn("extra", self.one().message.text)                # nothing for {left}: the app's words say it
        self.words("{name}: {account}")
        self.assertIn("You have ৳3,300 extra", self.one().message.text)
