"""The reminder round (overview/remind.py): everyone who owes you on one page, a message ready for each, and who was reminded today."""
from datetime import date, timedelta
from decimal import Decimal as D
from urllib.parse import unquote

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cards.models import AddonCard, Card, CardEntry, Merchant
from apps.debtors.models import Debtor, Transaction
from apps.plans.models import InstallmentPlan


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", "Str0ng-pass-123")
        self.client.force_login(self.me)
        self.today = timezone.localdate()

    def debtor(self, name, amount, due=None, user=None, back=0, **more):
        d = Debtor.objects.create(user=user or self.me, name=name, due_date=self.today + timedelta(days=due) if due is not None else None, **more)
        Transaction.objects.create(debtor=d, transaction_type="LEND", amount=D(amount), date=self.today - timedelta(days=60))
        if back:
            Transaction.objects.create(debtor=d, transaction_type="RECEIVE", amount=D(back), date=self.today)
        return d

    def merchant(self, name="Rahim Store", amount=20000, ago=70, **more):
        card = Card.objects.filter(user=self.me).first() or Card.objects.create(user=self.me, name="EBL", limit=D(300000), statement_day=5, due_day=20)
        m = Merchant.objects.create(user=self.me, name=name, **more)
        CardEntry.objects.create(card=card, kind="merchant", amount=D(amount), date=self.today - timedelta(days=ago), merchant=m)
        return m

    def page(self, **q):
        return self.client.get(reverse("people_remind"), q)

    def names(self, **q):
        return [r.person.name for r in self.page(**q).context["rows"]]


class PageTests(Base):
    def test_who_is_on_it(self):
        self.debtor("Late Karim", 5000, -10, phone="01711111111")
        self.debtor("Later Selina", 3000, 3)
        self.debtor("No day", 800)
        self.debtor("Paid Nila", 1000, -5, back=1000)
        self.debtor("Set aside", 900, -5, is_active=False)
        self.debtor("Somebody else's", 700, -5, user=User.objects.create_user("other"))
        self.merchant()
        self.assertEqual(self.names(show="late"), ["Rahim Store", "Late Karim"])            # the latest first
        self.assertEqual(self.names(show="soon"), ["Later Selina"])
        self.assertEqual(self.names(show="all"), ["Rahim Store", "Late Karim", "Later Selina", "No day"])
        self.assertEqual(self.page(show="all").context["total"], D(28800))
        self.assertEqual(self.page().context["show"], "late")

    def test_it_opens_on_the_first_tab_with_someone(self):
        self.debtor("Later Selina", 3000, 3)
        self.assertEqual(self.page().context["show"], "soon")
        self.assertEqual(self.names(show="late"), [])
        self.assertContains(self.page(show="late"), "Nobody here right now")

    def test_nobody(self):
        self.assertContains(self.page(), "Nobody owes you anything")

    def test_family_who_pay_back_by_the_month(self):
        card = Card.objects.create(user=self.me, name="EBL", limit=D(300000), statement_day=5, due_day=20)
        a = AddonCard.objects.create(card=card, name="Rina", phone="01722222222")
        before = self.today.replace(day=1) - timedelta(days=3)
        CardEntry.objects.create(card=card, kind="spend", amount=D(2300), date=before, holder=a)
        AddonCard.objects.create(card=card, name="Free", pays_back=False)
        r = self.page().context["rows"]
        self.assertEqual([(x.kind, x.person.name, x.amount, x.late) for x in r], [("family", "Rina", D(2300), True)])
        self.assertEqual(self.client.get(r[0].open_url).status_code, 200)
        self.assertEqual(self.client.get(r[0].back_url).status_code, 200)

    def test_a_plan_asks_for_the_installment(self):
        d = self.debtor("Karim", 12000)
        InstallmentPlan.objects.create(user=self.me, debtor=d, amount=D(1000), start_date=self.today - timedelta(days=5))
        r = self.page(show="all").context["rows"][0]
        self.assertEqual((r.amount, r.whole, r.part), (D(1000), D(12000), True))
        self.assertIn("1,000", r.message.text)

    def test_the_links_and_the_messages(self):
        self.debtor("Karim", 5000, -10, phone="01711111111", name_bn="করিম")
        self.debtor("Tareq", 800, -2)
        a, b = self.page().context["rows"]
        self.assertTrue(a.message.whatsapp.startswith("https://wa.me/8801711111111?text="))
        self.assertTrue(a.message.sms.startswith("sms:01711111111?&body="))
        self.assertIn("5,000", unquote(a.message.whatsapp))
        self.assertTrue(b.message.whatsapp.startswith("https://wa.me/?text="))                  # WhatsApp asks who
        self.assertContains(self.page(), f'{b.phone_url}?next=')
        # in Bangla, with the Bangla name — the page itself stays as it was, and it's remembered
        self.assertIn("করিম", self.page(say="bn").context["rows"][0].message.text)
        r = self.page()
        self.assertIn("করিম", r.context["rows"][0].message.text)
        self.assertContains(r, "Remind them")
        self.assertNotIn("করিম", self.page(say="en").context["rows"][0].message.text)
        self.assertEqual(self.page(say="<x>").context["lang"], "en")

    def test_a_late_merchant_is_not_asked_for_a_day_gone_by(self):
        m = self.merchant(phone="01733333333")
        r = self.page().context["rows"][0]
        self.assertIn("I needed it by", r.message.text)
        self.assertNotIn("Please send it by", r.message.text)
        Merchant.objects.filter(pk=m.pk).update(mail_sent={"x:late": self.today.isoformat()})
        self.assertContains(self.page(), "The app sent them a reminder on")

    def test_only_the_farms_people_get_its_link(self):
        from apps.business.core.testing import make_farm

        self.assertNotContains(self.page(), reverse("business:dues_remind"))
        _b, owner, staff = make_farm()
        self.client.force_login(owner)
        self.assertEqual(self.page().context["farm"], True)


class ToldTests(Base):
    def told(self, kind, pk, **data):
        return self.client.post(reverse("people_reminded", args=[kind, pk]), data)

    def test_reminded_today_goes_last_and_can_be_taken_back(self):
        a, m = self.debtor("Karim", 5000, -90), self.merchant()
        self.assertEqual(self.names(), ["Karim", "Rahim Store"])
        self.assertEqual(self.told("debtor", a.pk).status_code, 204)
        a.refresh_from_db()
        self.assertEqual(a.reminded_on, self.today)
        self.assertEqual(self.names(), ["Rahim Store", "Karim"])
        self.assertEqual(self.page().context["done"], 1)
        self.told("merchant", m.pk)
        self.assertEqual(self.page().context["done"], 2)
        self.told("debtor", a.pk, off="1")
        a.refresh_from_db()
        self.assertIsNone(a.reminded_on)
        Debtor.objects.filter(pk=a.pk).update(reminded_on=self.today - timedelta(days=3))
        self.assertContains(self.page(), "reminded 3 days ago")

    def test_only_yours_and_only_by_post(self):
        other = User.objects.create_user("other")
        d = self.debtor("Theirs", 700, -5, user=other)
        m = Merchant.objects.create(user=other, name="Theirs")
        for kind, pk in (("debtor", d.pk), ("merchant", m.pk), ("family", 1), ("card", 1)):
            self.assertEqual(self.told(kind, pk).status_code, 404)
        d.refresh_from_db()
        self.assertIsNone(d.reminded_on)
        self.assertEqual(self.client.get(reverse("people_reminded", args=["debtor", d.pk])).status_code, 405)
        self.client.logout()
        self.assertEqual(self.told("debtor", d.pk).status_code, 302)
        self.assertEqual(self.page().status_code, 302)

    def test_a_reminder_does_not_make_another_pay_plan(self):
        from apps.cards import plan as pl
        from apps.cards import ready

        m = self.merchant()
        mark = lambda: ready.mark(pl.prepare(self.me, self.today))[0]
        before = mark()
        self.told("merchant", m.pk)
        self.assertEqual(mark(), before)
        Merchant.objects.filter(pk=m.pk).update(name="Another name")
        self.assertNotEqual(mark(), before)

    def test_the_other_ways_in(self):
        d, m = self.debtor("Karim", 5000, -10, phone="01711111111"), self.merchant()
        told, page = reverse("people_reminded", args=["debtor", d.pk]), reverse("people_remind")
        for url in (reverse("debtor_list"), reverse("debtor_list") + "?view=table", reverse("debtor_detail", args=[d.pk])):
            self.assertContains(self.client.get(url), told)
        self.assertContains(self.client.get(reverse("card_merchants")), reverse("people_reminded", args=["merchant", m.pk]))
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[m.pk])), reverse("people_reminded", args=["merchant", m.pk]))
        for url in ("home", "debtor_dashboard", "debtor_list"):
            self.assertContains(self.client.get(reverse(url)), f'href="{page}')
        Debtor.objects.filter(pk=d.pk).update(due_date=None)
        self.assertNotContains(self.client.get(reverse("home")), f'href="{page}')
        # a phone number added from the round brings you back to it
        r = self.client.post(reverse("debtor_edit", args=[d.pk]), {"name": "Karim", "phone": "01799999999", "category": d.category_id, "next": page})
        self.assertRedirects(r, page)
