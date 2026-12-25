"""The AI helper: the facts it reads are the plan's own numbers, its tools run the app's sums, the same question about the
same plan never costs a second call, the admin's limits hold, any service works (Groq and the like through OpenAI's chat
API, Claude through Anthropic's SDK) — and no real call is ever made here."""
import copy
import json
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from apps.accounts.models import ServerSettings
from apps.core import ai as core_ai
from apps.core import mailer
from apps.core.templatetags.ui import ai_text

from .. import ai
from ..models import CardAsk
from .test_plan_three_cards import ThreeCardsBase as Base

KEY = "gsk_test0000"


def text(t, tin=500, tout=120, model="openai/gpt-oss-120b"):
    return {"model": model, "choices": [{"message": {"role": "assistant", "content": t}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": tin, "completion_tokens": tout}}


def tool(name, data, tin=480, tout=60):
    return {"model": "openai/gpt-oss-120b", "usage": {"prompt_tokens": tin, "completion_tokens": tout},
            "choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": name, "arguments": json.dumps(data)}}]}}]}


class FakeHttp:
    """Stands in for core.ai._http: answers in turn (an exception is raised), and remembers each call."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, method, url, api_key, body=None):
        self.calls.append((method, url, api_key, copy.deepcopy(body)))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@override_settings(AI_ENV_KEYS={})
class AiBase(Base):
    def setUp(self):
        super().setUp()
        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        s = ServerSettings.load()
        s.ai_on, s.ai_key, s.ai_key_for = True, mailer.lock(KEY), "groq"
        s.save()

    def fake(self, *replies):
        http = FakeHttp(replies)
        p = mock.patch("apps.core.ai._http", side_effect=http)
        p.start()
        self.addCleanup(p.stop)
        return http


class FactsAndToolsTests(AiBase):
    def test_the_sheet_is_the_plans_own_numbers(self):
        c = ai.context(self.me, self.now)
        sheet = ai.facts(c)
        for line in ("- EBL: ৳2,00,000 · ৳40,000 · ৳1,60,000", "- UCB: ৳3,00,000 · ৳60,000 · ৳2,40,000", "- DBBL: ৳2,00,000 · ৳40,000 · ৳1,60,000",
                     "all cards clear by 25 May 2027", "merchants' cuts on the way ৳3,274",
                     "- [Dec 2026] PAY ৳30,000 of own money into the DBBL bill (৳30,000), by 25 Dec 2026.",
                     "- [Dec 2026] PAY the DBBL bill (৳10,000) through Rahim, between 20 Dec 2026 and 23 Dec 2026: scan Rahim's QR with "
                     "the UCB card for ৳10,153 — a CHARGE on UCB, not a payment to it. Rahim pays ৳10,000 into the DBBL bill (৳10,000) and keeps ৳153.",
                     "January 2027 (own money ৳0, changed for this month):", "changed: January 2027: ৳0; February 2027: ৳20,000; March 2027: ৳50,000"):
            self.assertIn(line, sheet)
        self.assertNotIn("39400", sheet)              # never the records themselves
        self.assertLess(len(sheet), 4000)             # a few hundred tokens

    def test_the_sheet_stays_english_in_bangla(self):
        with translation.override("bn"):
            sheet = ai.facts(ai.context(self.me, self.now))
        self.assertIn("all cards clear by 25 May 2027", sheet)

    def test_try_purchase_is_plan_what_if(self):
        c = ai.context(self.me, self.now)
        out = ai.try_purchase(c, "ucb", 50000)
        self.assertIn("- Fits: yes. Free on UCB: ৳2,40,000 now, ৳1,90,000 after it.", out)
        self.assertIn("It goes on UCB's bill of 20 Dec 2026, to pay by 10 Jan 2027.", out)
        self.assertIn("all clear by 10 Jul 2027 instead of 25 May 2027", out)
        self.assertIn("merchants' cuts ৳6,136 instead of ৳3,274 (৳2,862 more)", out)
        self.assertIn("- Verdict: Possible, but it costs ৳2,862 more", out)
        self.assertIn("Fits: NO", ai.try_purchase(c, "EBL", 170000))
        with self.assertRaisesMessage(ValueError, "The cards are: DBBL, EBL, UCB."):
            ai.try_purchase(c, "City", 100)
        with self.assertRaises(ValueError):
            ai.try_purchase(c, "EBL", -5)

    def test_try_own_money_and_later_months(self):
        c = ai.context(self.me, self.now)
        more = ai.try_own_money(c, 60000, "")
        self.assertIn("৳60,000 of own money every month from now", more)
        self.assertIn("Now (as saved): Clear by: 25 May 2027.", more)
        one = ai.try_own_money(c, 40000, "2027-01")
        self.assertIn("in 2027-01 only", one)
        self.assertIn("January 2027 (own money ৳40,000, changed for this month):", one)
        self.assertIn("April 2027", ai.month_steps(c, "2027-04"))
        self.assertIn("No bills in that month", ai.month_steps(c, "2028-06"))
        with self.assertRaises(ValueError):
            ai.month_steps(c, "2026-01")

    def test_amounts_in_a_question(self):
        self.assertEqual(ai.amounts("a 50,000 taka phone"), [50000])
        self.assertEqual(ai.amounts("৫০ হাজার টাকার ফোন"), [50000])
        self.assertEqual(ai.amounts("1.5 lakh fridge or 50k tv"), [150000, 50000])
        self.assertEqual(ai.amounts("৳2,00,000 in January 2027"), [200000])
        self.assertEqual(ai.amounts("what should I pay?"), [])

    def test_a_purchase_is_checked_before_asking(self):
        c = ai.context(self.me, self.now)
        named = ai.checked(c, "Can I buy a 50k phone on UCB?")
        self.assertIn("PURCHASE CHECK: ৳50,000 on UCB, bought today.", named)
        self.assertNotIn("on EBL", named)
        every = ai.checked(c, "৫০ হাজার টাকার ফোন কিনব, কোন কার্ডে?")
        self.assertEqual(every.count("PURCHASE CHECK"), 3)
        self.assertEqual(ai.checked(c, "When will I be clear?"), "")


class AskTests(AiBase):
    def test_a_question_with_a_tool_call(self):
        http = self.fake(tool("try_own_money", {"amount": 40000, "month": ""}), text("**Yes** — put in ৳40,000.\n1. Pay DBBL"))
        a = ai.ask(self.me, "What if I put in more each month?", self.now)
        self.assertFalse(a.saved)
        self.assertEqual((a.ask.tokens_in, a.ask.tokens_out, a.ask.model), (980, 180, "openai/gpt-oss-120b"))
        (m1, url, key, first), (_m2, _u, _k, second) = http.calls
        self.assertEqual((m1, url, key), ("POST", "https://api.groq.com/openai/v1/chat/completions", KEY))
        self.assertEqual((first["model"], first["reasoning_effort"], first["max_completion_tokens"]), ("openai/gpt-oss-120b", "low", 1500))
        self.assertEqual([t["function"]["name"] for t in first["tools"]], ["try_purchase", "try_own_money", "month_steps"])
        self.assertEqual(first["messages"][0]["role"], "system")
        self.assertIn("FACTS (worked out by the app — exact):", first["messages"][1]["content"])
        self.assertIn("Answer in English.", first["messages"][1]["content"])
        self.assertNotIn("CHECKED FOR THIS QUESTION", first["messages"][1]["content"])
        answer = second["messages"][-1]
        self.assertEqual((answer["role"], answer["tool_call_id"]), ("tool", "call_1"))
        self.assertIn("৳40,000 of own money every month from now", answer["content"])
        self.assertEqual(core_ai.month_used(), 1160)

    def test_a_figure_the_app_didnt_work_out_is_flagged(self):
        """The AI is told to copy numbers, never to make one: an amount that's in nothing it was given gets a warning."""
        good = "Pay ৳30,000 of your own; charge UCB ৳10,153 at Rahim's QR, he pays ৳10,000 into DBBL."
        self.fake(text(good), text("Pay ৳30,000, and ৳10,150 through UCB."), text("৳৩০,০০০ দিন, আর ১০,১৫৩ টাকা UCB থেকে।"))
        self.assertEqual(ai.ask(self.me, "What this month?", self.now).ask.answer, good)
        bad = ai.ask(self.me, "And how much through UCB?", self.now).ask.answer
        self.assertTrue(bad.endswith("Careful: the app didn't work out ৳10,150. Go by the pay plan's own figures."), bad)
        self.assertNotIn("Careful", ai.ask(self.me, "এই মাসে কত?", self.now).ask.answer)
        self.assertEqual(ai.not_ours("৳2.1 lakh, 60k taka, ৫০ হাজার টাকা", "৳2,10,000 and ৳60,000"), [50000])

    def test_a_purchase_question_comes_checked(self):
        http = self.fake(text("Yes."))
        ai.ask(self.me, "Can I buy a 50,000 taka phone on UCB?", self.now)
        prompt = http.calls[0][3]["messages"][1]["content"]
        self.assertIn("CHECKED FOR THIS QUESTION (the app's own what-if, exact):\nPURCHASE CHECK: ৳50,000 on UCB", prompt)

    def test_the_same_question_about_the_same_plan_is_free(self):
        http = self.fake(text("Pay DBBL first."))
        ai.ask(self.me, "What should I pay this month?", self.now)
        again = ai.ask(self.me, "  what should I pay   THIS month? ", self.now)
        self.assertTrue(again.saved)
        self.assertEqual(len(http.calls), 1)
        self.assertEqual(CardAsk.objects.count(), 1)

    def test_a_changed_plan_asks_again(self):
        http = self.fake(text("one"), text("two"))
        ai.ask(self.me, "What should I pay this month?", self.now)
        self.add("spend", self.ucb, amount="5000")
        ai.ask(self.me, "What should I pay this month?", self.now)
        self.assertEqual(len(http.calls), 2)

    def test_bangla_is_asked_for(self):
        http = self.fake(text("ডিবিবিএল আগে।"))
        with translation.override("bn"):
            ai.ask(self.me, "এ মাসে কী দেব?", self.now)
        self.assertIn("Answer in Bangla", http.calls[0][3]["messages"][1]["content"])

    def test_a_wrong_tool_input_goes_back_to_the_ai(self):
        http = self.fake(tool("try_purchase", {"card": "Amex", "amount": 100}), text("Which card?"))
        ai.ask(self.me, "Can I buy on Amex?", self.now)
        back = http.calls[1][3]["messages"][-1]["content"]
        self.assertTrue(back.startswith("ERROR: No card by that name"))

    def test_thinking_out_loud_is_dropped(self):
        self.fake(text("<think>let me see</think>Pay DBBL."))
        self.assertEqual(ai.ask(self.me, "What now?", self.now).ask.answer, "Pay DBBL.")

    def test_a_setting_the_model_doesnt_take_is_dropped(self):
        http = self.fake(core_ai._Fail(400, "`reasoning_effort` is not supported with this model"),
                         core_ai._Fail(400, "Unsupported parameter: 'max_completion_tokens'"), text("ok"))
        ai.ask(self.me, "What now?", self.now)
        last = http.calls[-1][3]
        self.assertNotIn("reasoning_effort", last)
        self.assertEqual(last["max_tokens"], 1500)

    def test_busy_tries_the_backup_model(self):
        http = self.fake(core_ai._Fail(429, "Rate limit reached", "rate_limit_exceeded"), text("ok", model="openai/gpt-oss-20b"))
        a = ai.ask(self.me, "What now?", self.now)
        self.assertEqual([c[3]["model"] for c in http.calls], ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])
        self.assertEqual(a.ask.model, "openai/gpt-oss-20b")

    def test_errors_are_plain(self):
        self.fake(core_ai._Fail(401, "Invalid API Key", "invalid_api_key"))
        with self.assertRaisesMessage(core_ai.AiError, "The API key didn't work"):
            ai.ask(self.me, "Anything?", self.now)
        self.fake(core_ai._Fail(429, "Rate limit"), core_ai._Fail(429, "Rate limit"))
        with self.assertRaisesMessage(core_ai.AiError, "busy or at its free limit"):
            ai.ask(self.me, "Anything?", self.now)
        self.assertEqual(CardAsk.objects.count(), 0)

    def test_limits(self):
        s = ServerSettings.load()
        s.ai_month_tokens = 1000
        s.save()
        self.fake(text("ok", tin=900, tout=200))
        ai.ask(self.me, "First question", self.now)
        with self.assertRaisesMessage(core_ai.AiError, "this month's tokens"):
            ai.ask(self.me, "Second question", self.now)
        s.ai_month_tokens, s.ai_day_asks = 0, 1
        s.save()
        with self.assertRaisesMessage(core_ai.AiError, "today's 1 questions"):
            ai.ask(self.me, "Third question", self.now)
        ai.ask(self.me, "First question", self.now)            # answered before: still fine

    def test_off_or_no_key(self):
        s = ServerSettings.load()
        s.ai_key_for = "anthropic"                             # a key for another service doesn't count
        s.save()
        with self.assertRaisesMessage(core_ai.AiError, "no API key"):
            ai.ask(self.me, "Anything?", self.now)
        s.ai_on = False
        s.save()
        with self.assertRaisesMessage(core_ai.AiError, "is off"):
            ai.ask(self.me, "Anything?", self.now)


class ClaudeTests(AiBase):
    def test_claude_through_the_sdk(self):
        def block(**kw):
            return NS(**kw)

        def reply(content, stop, tin, tout):
            return NS(content=content, stop_reason=stop, model="claude-haiku-5-5",
                      usage=NS(input_tokens=tin, output_tokens=tout, cache_creation_input_tokens=0, cache_read_input_tokens=0))

        replies = [reply([block(type="tool_use", id="tu_1", name="month_steps", input={"month": "2027-04"})], "tool_use", 400, 50),
                   reply([block(type="text", text="April: UCB.")], "end_turn", 600, 80)]
        calls = []
        client = NS(beta=NS(messages=NS(create=lambda **kw: (calls.append(copy.deepcopy(kw)), replies.pop(0))[1])))
        s = ServerSettings.load()
        s.ai_provider, s.ai_model, s.ai_key, s.ai_key_for = "anthropic", "claude-haiku-5-5", mailer.lock("sk-ant-x"), "anthropic"
        s.save()
        with mock.patch("apps.core.ai._claude", return_value=client):
            a = ai.ask(self.me, "What about April?", self.now)
        self.assertEqual((a.ask.answer, a.ask.tokens_in, a.ask.tokens_out), ("April: UCB.", 1000, 130))
        self.assertEqual(calls[0]["output_config"], {"effort": "low"})
        self.assertNotIn("fallbacks", calls[0])                 # Haiku: no server-side fallback
        result = calls[1]["messages"][-1]["content"][0]
        self.assertEqual(result["type"], "tool_result")
        self.assertIn("April 2027", result["content"])


class PageTests(AiBase):
    def test_ask_and_see_the_answer(self):
        self.fake(text("1. Pay **DBBL** ৳30,000 by 25 Dec\n2. <script>x</script>"))
        r = self.client.post(reverse("card_plan_ai"), {"question": "What now?"})
        a = CardAsk.objects.get()
        self.assertRedirects(r, reverse("card_plan") + f"?ai={a.pk}#ai", fetch_redirect_response=False)
        page = self.client.get(reverse("card_plan"), {"ai": a.pk}).content.decode()
        self.assertIn("Ask the AI helper", page)
        self.assertIn("<li>Pay <strong>DBBL</strong> ৳30,000 by 25 Dec</li>", page)
        self.assertNotIn("<script>x</script>", page)
        self.assertIn("What should I pay this month and next month, from which card?", page)

    def test_an_error_keeps_the_question(self):
        s = ServerSettings.load()
        s.ai_day_asks = 1
        s.save()
        CardAsk.objects.create(user=self.me, question="q", answer="a", key="k", model="m", tokens_out=5)
        r = self.client.post(reverse("card_plan_ai"), {"question": "Which card?"}, follow=True)
        self.assertContains(r, "Ask again tomorrow")
        self.assertContains(r, "Which card?")

    def test_someone_elses_answer_isnt_shown(self):
        from django.contrib.auth.models import User

        other = User.objects.create_user("other", "o@example.com", "x")
        a = CardAsk.objects.create(user=other, question="secret question", answer="secret answer", key="k", model="m")
        page = self.client.get(reverse("card_plan"), {"ai": a.pk}).content.decode()
        self.assertNotIn("secret answer", page)

    def test_off_shows_admins_where_to_turn_it_on(self):
        s = ServerSettings.load()
        s.ai_on = False
        s.save()
        self.assertContains(self.client.get(reverse("card_plan")), "Turn it on (admins)")
        self.me.is_superuser = False
        self.me.save()
        page = self.client.get(reverse("card_plan")).content.decode()
        self.assertNotIn("Turn it on (admins)", page)
        self.assertNotIn("Ask the AI helper", page)

    def test_only_post(self):
        self.assertEqual(self.client.get(reverse("card_plan_ai")).status_code, 405)


class AdminTests(AiBase):
    def post(self, **data):
        base = {"action": "ai", "ai-ai_provider": "groq", "ai-ai_model": "openai/gpt-oss-120b", "ai-ai_fallback_model": "openai/gpt-oss-20b",
                "ai-ai_effort": "low", "ai-ai_max_tokens": "1500", "ai-ai_month_tokens": "300000", "ai-ai_day_asks": "20"}
        return self.client.post(reverse("server_settings"), {**base, **data})

    def models(self):
        return {"data": [{"id": "openai/gpt-oss-120b"}, {"id": "openai/gpt-oss-20b"}, {"id": "whisper-large-v3"},
                         {"id": "old-model", "active": False}]}

    def test_the_key_is_saved_encrypted_and_tested(self):
        http = self.fake(self.models())
        ServerSettings.objects.update(ai_key="", ai_key_for="", ai_on=False)
        r = self.post(**{"ai-ai_on": "on", "ai-new_key": "gsk_NEWKEY", "ai-ai_max_tokens": "800"})
        self.assertRedirects(r, reverse("server_settings") + "#ai", fetch_redirect_response=False)
        s = ServerSettings.load()
        self.assertNotIn("NEWKEY", s.ai_key)
        self.assertEqual((core_ai.key(s), s.ai_key_for, s.ai_on, s.ai_max_tokens), ("gsk_NEWKEY", "groq", True, 800))
        self.assertEqual(http.calls[0][:2], ("GET", "https://api.groq.com/openai/v1/models"))
        self.assertEqual(s.ai_models, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "whisper-large-v3"])
        self.assertEqual(core_ai.suggestions(s), ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])     # chat models only
        page = self.client.get(reverse("server_settings")).content.decode()
        self.assertIn("The key works with Groq — openai/gpt-oss-120b is ready.", page)
        self.assertNotIn("gsk_NEWKEY", page)

    def test_a_model_the_service_hasnt_got(self):
        self.fake(self.models())
        r = self.post(**{"ai-ai_on": "on", "ai-ai_model": "llama-9", "then": "test"}, )
        self.assertEqual(r.status_code, 302)
        page = self.client.get(reverse("server_settings")).content.decode()
        self.assertIn("this service has no model called llama-9", page)

    def test_empty_keeps_the_key_and_clear_removes_it(self):
        self.post(**{"ai-ai_on": "on"})
        self.assertEqual(core_ai.key(), KEY)
        r = self.post(**{"ai-ai_on": "on", "ai-clear_key": "on"})
        self.assertContains(r, "Paste the Groq API key to turn the helper on.")
        self.post(**{"ai-clear_key": "on"})
        self.assertEqual(ServerSettings.load().ai_key, "")

    def test_another_service_needs_its_own_key(self):
        r = self.post(**{"ai-ai_on": "on", "ai-ai_provider": "anthropic", "ai-ai_model": "claude-opus-5-5"})
        self.assertContains(r, "Paste the Claude (Anthropic) API key to turn the helper on.")
        r = self.post(**{"ai-ai_provider": "anthropic", "ai-new_key": "gsk_wrong"})
        self.assertContains(r, "A Claude (Anthropic) key starts with “sk-ant-”.")
        r = self.post(**{"ai-ai_provider": "custom"})
        self.assertContains(r, "Type the service&#x27;s address.")
        http = self.fake({"data": [{"id": "llama3.2"}]})
        self.post(**{"ai-ai_on": "on", "ai-ai_provider": "custom", "ai-ai_base_url": "http://localhost:11434/v1/",
                     "ai-new_key": "anything", "ai-ai_model": "llama3.2", "ai-ai_fallback_model": ""})
        s = ServerSettings.load()
        self.assertEqual((core_ai.base_url(s), s.ai_key_for, s.ai_models), ("http://localhost:11434/v1", "custom", ["llama3.2"]))
        self.assertEqual(http.calls[0][1], "http://localhost:11434/v1/models")

    @override_settings(AI_ENV_KEYS={"GROQ_API_KEY": "gsk_from_env"})
    def test_the_env_key(self):
        ServerSettings.objects.update(ai_key="", ai_key_for="")
        self.assertEqual(core_ai.key_source(), "env")
        r = self.post(**{"ai-ai_on": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(core_ai.ready())
        self.assertEqual(core_ai.key(), "gsk_from_env")

    def test_bad_values(self):
        r = self.post(**{"ai-new_key": "hello", "ai-ai_max_tokens": "50"})
        self.assertContains(r, "A Groq key starts with “gsk_”.")
        self.assertContains(r, "A number from 200 to 16,000.")

    def test_only_admins(self):
        self.me.is_superuser = self.me.is_staff = False
        self.me.save()
        self.post(**{"ai-ai_max_tokens": "900"})
        self.assertEqual(ServerSettings.load().ai_max_tokens, 1500)

    def test_usage_on_the_page(self):
        CardAsk.objects.create(user=self.me, question="q", answer="a", key="k", model="m", tokens_in=1200, tokens_out=300)
        self.assertContains(self.client.get(reverse("server_settings")), "1,500 of 300,000 tokens used this month (0%)")


class TextTests(SimpleTestCase):
    def test_ai_text(self):
        self.assertEqual(str(ai_text("Hi **you**\n\n- one\n- two\n\n1. a\n2) b\nend")),
                         "<p>Hi <strong>you</strong></p><ul><li>one</li><li>two</li></ul><ol><li>a</li><li>b</li></ol><p>end</p>")
        self.assertEqual(str(ai_text("<b>x</b> & y")), "<p>&lt;b&gt;x&lt;/b&gt; &amp; y</p>")
        self.assertEqual(str(ai_text("## Title\nline")), "<p>Title<br>line</p>")
