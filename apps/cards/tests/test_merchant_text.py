"""Reminding a merchant by SMS or WhatsApp (core/texting.py, cards/merchant_text.py): off until an admin turns it on. Nothing here goes out:
texting._http is replaced in every test, and a test that forgets it fails."""
import json
import urllib.parse
from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.core import mailer, texting

from .. import email as em
from .. import merchant_text as mt
from ..models import Merchant
from .test_merchant_mail import PW, Base

OK = (200, '{"error":0,"msg":"Request successfully submitted","data":{"request_id":1}}')
WA_OK = (200, '{"messages":[{"id":"wamid.x"}]}')
D1 = date(2027, 1, 19)              # a day before the money is needed


def site(**kw):
    ServerSettings.objects.update_or_create(pk=1, defaults=kw)
    return ServerSettings.current()


def sms_on(**kw):
    return site(**{"sms_on": True, "sms_key": mailer.lock("k3y-secret"), **kw})


def wa_on(**kw):
    return site(**{"wa_on": True, "wa_token": mailer.lock("t0ken-secret"), "wa_phone_id": "1234567890", "wa_template": "money_needed", **kw})


class NumberTests(SimpleTestCase):
    def test_numbers(self):
        for given, want in (("01712345678", "8801712345678"), ("+880 1712-345678", "8801712345678"), ("০১৭১২৩৪৫৬৭৮", "8801712345678"),
                            ("0212345678", ""), ("", ""), ("12", "")):
            self.assertEqual(texting.number(given), want, given)

    def test_how_many_sms_a_text_is(self):
        self.assertEqual([texting.parts(x) for x in ("a" * 160, "a" * 161, "ক" * 70, "ক" * 71, "ক" * 135)], [1, 2, 1, 2, 3])

    def test_the_lines_of_another_company(self):
        self.assertEqual(texting.read_fields("api_key={key}\n\n number = {to} "), [("api_key", "{key}"), ("number", "{to}")])
        for bad in ("nothing", "a={wrong}", "={to}"):
            with self.assertRaises(ValueError):
                texting.read_fields(bad)


@mock.patch.object(texting, "_http", side_effect=AssertionError("nothing should be sent"))
class SendTests(TestCase):
    def test_off_at_first(self, http):
        s = ServerSettings.current()
        self.assertEqual((s.sms_on, s.wa_on, texting.ways()), (False, False, []))
        self.assertFalse(texting.send("sms", "01712345678", "hello").ok)
        http.assert_not_called()

    def test_alpha(self, http):
        sms_on(sms_sender="SHOP")
        http.side_effect = None
        http.return_value = OK
        self.assertTrue(texting.send("sms", "01712345678", "টাকা দরকার").ok)
        method, url, data = http.call_args[0][:3]
        self.assertEqual((method, url), ("POST", "https://api.sms.net.bd/sendsms"))
        self.assertEqual(urllib.parse.parse_qs(data.decode()), {"api_key": ["k3y-secret"], "msg": ["টাকা দরকার"], "to": ["8801712345678"], "sender_id": ["SHOP"]})
        s = ServerSettings.current()
        self.assertEqual((s.text_count, s.text_log[0]["to"], s.text_log[0]["ok"]), (1, "…678", True))
        self.assertNotIn("k3y", json.dumps(s.text_log))

    def test_what_the_company_refused(self, http):
        sms_on()
        http.side_effect = None
        http.return_value = (200, '{"error":417,"msg":"Insufficient balance"}')
        r = texting.send("sms", "01712345678", "x")
        self.assertFalse(r.ok)
        self.assertIn("No balance", r.error)
        http.return_value = (500, "<b>bad key k3y-secret</b>")
        self.assertNotIn("k3y", texting.send("sms", "01712345678", "x").error)

    def test_another_company_three_ways(self, http):
        base = {"sms_gateway": "custom", "sms_url": "https://sms.example.com/send", "sms_fields": "token={key}\nmobile={local}\ntext={text}", "sms_good": "success"}
        http.side_effect = None
        http.return_value = (200, "SUCCESS 1")
        for way in ("post", "json", "get"):
            sms_on(sms_way=way, **base)
            self.assertTrue(texting.send("sms", "01712345678", "a&b").ok, way)
            args = http.call_args[0]
            sent = json.loads(args[2]) if way == "json" else dict(urllib.parse.parse_qsl(args[2].decode() if way == "post" else args[1].split("?")[1]))
            self.assertEqual(sent, {"token": "k3y-secret", "mobile": "01712345678", "text": "a&b"}, way)
        http.return_value = (200, "invalid number")
        self.assertFalse(texting.send("sms", "01712345678", "x").ok)

    def test_whatsapp_fills_the_template(self, http):
        wa_on()
        http.side_effect = None
        http.return_value = WA_OK
        self.assertTrue(texting.send("whatsapp", "01712345678", values=("Rahim", "Sourov", "99,000", "20 January")).ok)
        method, url, data, headers = http.call_args[0]
        self.assertEqual(url, "https://graph.facebook.com/v26.0/1234567890/messages")
        self.assertEqual(headers["Authorization"], "Bearer t0ken-secret")
        body = json.loads(data)
        self.assertEqual((body["to"], body["template"]["name"], body["template"]["language"]), ("8801712345678", "money_needed", {"code": "bn"}))
        self.assertEqual([p["text"] for p in body["template"]["components"][0]["parameters"]], ["Rahim", "Sourov", "99,000", "20 January"])

    def test_no_answer_counts_as_sent(self, http):
        sms_on()
        http.side_effect = texting.Unsure("no answer")
        r = texting.send("sms", "01712345678", "x")
        self.assertEqual((r.ok, r.unsure), (True, True))

    def test_the_months_most(self, http):
        sms_on(text_month_max=1)
        http.side_effect = None
        http.return_value = OK
        self.assertTrue(texting.send("sms", "01712345678", "x").ok)
        r = texting.send("sms", "01712345678", "x")
        self.assertFalse(r.ok)
        self.assertEqual((http.call_count, texting.left_this_month()), (1, 0))
        site(text_month="2020-01")                                   # a new month begins again
        self.assertEqual(texting.left_this_month(), 1)
        self.assertTrue(texting.send("sms", "01712345678", "x").ok)


@mock.patch.object(texting, "_http", side_effect=AssertionError("nothing should be sent"))
class RunTests(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        Merchant.objects.filter(pk=self.rahim.pk).update(phone="01712345678", text_via="sms", email="")

    def test_nothing_while_it_is_off(self, http):
        self.assertEqual((mt.run(self.me, D1), em.run_texts(D1)), (0, 0))

    def test_once_on_its_day(self, http):
        sms_on(text_lang="en")
        http.side_effect = None
        http.return_value = OK
        self.assertEqual(mt.run(self.me, date(2027, 1, 10)), 0)      # not its day
        self.assertEqual(em.run_texts(D1), 1)
        self.assertEqual(em.run_texts(D1), 0)
        text = urllib.parse.parse_qs(http.call_args[0][2].decode())["msg"][0]
        self.assertIn("Rahim Store", text)
        self.assertIn("99,000", text)
        self.assertEqual(texting.parts(text), 1)
        self.assertEqual(mt.last_sent(Merchant.objects.get(pk=self.rahim.pk)), "2027-01-19")

    def test_one_that_failed_waits_an_hour(self, http):
        sms_on()
        http.side_effect = texting.TextError("down")
        self.assertEqual((mt.run(self.me, D1), mt.run(self.me, D1), http.call_count), (0, 0, 1))
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).text_sent, {})

    def test_their_page_and_the_button(self, http):
        self.client.login(username="me", password=PW)
        url = reverse("card_merchant_detail", args=[self.rahim.pk])
        send = reverse("card_merchant_text", args=[self.rahim.pk])
        self.assertNotContains(self.client.get(url), send)          # off: not a word about it
        self.client.post(send)
        http.assert_not_called()
        sms_on()
        self.assertContains(self.client.get(url), send)
        http.side_effect = None
        http.return_value = OK
        r = self.client.post(send, follow=True)
        self.assertEqual(http.call_count, 1)
        self.assertContains(r, "sent to Rahim Store")

    def test_the_form(self, http):
        self.client.login(username="me", password=PW)
        url = reverse("card_merchant_edit", args=[self.rahim.pk])
        Merchant.objects.filter(pk=self.rahim.pk).update(text_via="")
        self.assertNotContains(self.client.get(url), "text_via")
        sms_on()
        r = self.client.get(url)
        self.assertContains(r, 'name="text_via"')
        self.assertNotContains(r, 'value="whatsapp"')
        r = self.client.post(url, {"name": "Rahim Store", "fee_rate": "1", "phone": "", "text_via": "sms"})
        self.assertContains(r, "A mobile number is needed")

    def test_another_persons_merchant(self, http):
        User.objects.create_user("other", "o@example.com", PW)
        self.client.login(username="other", password=PW)
        self.assertEqual(self.client.post(reverse("card_merchant_text", args=[self.rahim.pk])).status_code, 404)


@mock.patch.object(texting, "_http", side_effect=AssertionError("nothing should be sent"))
class AdminTests(TestCase):
    def setUp(self):
        User.objects.create_superuser("boss", "b@example.com", PW)
        self.client.login(username="boss", password=PW)
        self.url = reverse("server_settings")

    def post(self, action, **kw):
        return self.client.post(self.url, {"action": action, **kw}, follow=True)

    def test_sms(self, http):
        r = self.post("sms", **{"sms-sms_gateway": "alpha", "sms-sms_on": "on"})
        self.assertContains(r, "Before turning it on, fill in the API key")
        self.assertFalse(ServerSettings.current().sms_on)
        r = self.post("sms", **{"sms-sms_gateway": "alpha", "sms-secret": "k3y-secret"})
        s = ServerSettings.current()
        self.assertEqual((s.sms_on, mailer.unlock(s.sms_key)), (False, "k3y-secret"))
        self.assertNotContains(r, "k3y-secret")
        http.side_effect = None
        http.return_value = OK
        self.assertContains(self.post("text_test", via="sms", phone="01712345678"), "The company took the message")     # tried while it's off
        self.post("sms", **{"sms-sms_gateway": "alpha", "sms-sms_on": "on"})         # no key typed: the saved one stays
        s = ServerSettings.current()
        self.assertEqual((s.sms_on, mailer.unlock(s.sms_key)), (True, "k3y-secret"))
        http.return_value = (200, '{"error":0,"data":{"balance":"125.50"}}')
        self.assertContains(self.post("text_balance"), "125.50")
        self.post("sms_clear")
        s = ServerSettings.current()
        self.assertEqual((s.sms_on, s.sms_key), (False, ""))

    def test_another_company_needs_its_address(self, http):
        r = self.post("sms", **{"sms-sms_gateway": "custom", "sms-secret": "k", "sms-sms_on": "on", "sms-sms_fields": "a={to}"})
        self.assertContains(r, "address")
        self.assertContains(self.post("sms", **{"sms-sms_gateway": "custom", "sms-sms_fields": "a={wrong}"}), "This line can")

    def test_whatsapp(self, http):
        good = {"wa-wa_phone_id": "123456", "wa-secret": "t0ken-secret", "wa-wa_template": "money_needed", "wa-wa_lang": "bn", "wa-wa_version": "v26.0", "wa-wa_on": "on"}
        for bad in ({"wa-wa_phone_id": "+88017"}, {"wa-wa_template": "Money Needed"}, {"wa-wa_lang": "bangla"}, {"wa-wa_version": "26/../x"}):
            self.post("whatsapp", **{**good, **bad})
            self.assertFalse(ServerSettings.current().wa_on, bad)
        self.assertNotContains(self.post("whatsapp", **good), "t0ken-secret")
        self.assertEqual(texting.ways(), ["whatsapp"])

    def test_limit_and_language(self, http):
        self.post("texts", **{"texts-text_month_max": "0", "texts-text_lang": "en"})
        s = ServerSettings.current()
        self.assertEqual((s.text_month_max, s.text_lang, texting.left_this_month()), (0, "en", None))

    def test_bank_holidays(self, http):
        s = ServerSettings.current()
        data = {f"carduse-{n}": getattr(s, n) for n in ("card_use_target", "card_use_days", "card_rate_cap", "card_cash_cap", "card_credit_cap", "card_answer_days",
                                                        "card_dormant_months")}
        r = self.post("carduse", **data, **{"carduse-bank_holidays": "not a date"})
        self.assertContains(r, "Line 1 couldn")
        self.post("carduse", **data, **{"carduse-bank_holidays": "2028-02-26 to 2028-02-28 Eid"})
        self.assertEqual(ServerSettings.current().bank_holidays, "2028-02-26 to 2028-02-28 Eid")
        self.post("carduse", **data)                                 # a page from before the field: it stays
        self.assertEqual(ServerSettings.current().bank_holidays, "2028-02-26 to 2028-02-28 Eid")

    def test_only_an_admin(self, http):
        User.objects.create_user("plain", "p@example.com", PW)
        self.client.login(username="plain", password=PW)
        self.post("text_test", via="sms", phone="01712345678")
        http.assert_not_called()
