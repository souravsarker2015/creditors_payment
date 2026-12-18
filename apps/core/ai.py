"""The AI helper's link to an AI service, set by an admin: Account → Email & background jobs → AI helper.

    * Any service: Groq, Claude (Anthropic), OpenAI, OpenRouter, or another that speaks OpenAI's chat API (Ollama,
      Together, DeepSeek…) at an address the admin types. Claude goes through Anthropic's SDK; the rest through one
      OpenAI-style call (the standard library: no extra package on a small server).
    * Off until an admin turns it on. The key is saved encrypted (core.mailer.lock) for the service it was pasted for,
      or comes from the server's .env (GROQ_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY, OPENROUTER_API_KEY, AI_API_KEY).
    * Few tokens: the app sends a short sheet of facts it has worked out itself, never the records; the answer's length
      is capped (`ai_max_tokens`), the effort is low unless the admin says otherwise, and a month's tokens for everyone
      (`ai_month_tokens`) and a person's questions a day (`ai_day_asks`) have limits — 0 is none.
    * Busy (rate limit, the free tier's size limit, the service down): the backup model is tried once.
    * The AI never works a number out: what it needs, it asks the app for (tools), and the app does the sums.

`run()` is the one call: the question, the tools, and a function that answers a tool call. It gives back the text and
the tokens used, or raises AiError with a message for the person asking.
"""
import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

log = logging.getLogger(__name__)

# Tables that keep an answer and its tokens: their tokens make the month's total.
USAGE = ("cards.CardAsk",)
MAX_ROUNDS = 3                 # tool calls in one answer, at most: then it must answer with what it has
TIMEOUT = 60
CLAUDE_FALLBACK = ("claude-opus-5-5", "claude-sonnet-5-5")    # Claude models the API can hand a declined answer on from


@dataclass(frozen=True)
class Provider:
    label: object
    kind: str                  # "openai" (OpenAI's chat API) · "anthropic"
    url: str                   # the API's address (empty: the admin types it)
    env: str                   # the .env name its key can come from
    prefix: str                # how its keys start (empty: anything)
    models: tuple              # suggested, best first
    keys_at: str               # where to make a key


PROVIDERS = {
    "groq": Provider("Groq", "openai", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "gsk_",
                     ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"), "https://console.groq.com/keys"),
    "anthropic": Provider("Claude (Anthropic)", "anthropic", "https://api.anthropic.com", "ANTHROPIC_API_KEY", "sk-ant-",
                          ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"), "https://console.anthropic.com"),
    "openai": Provider("OpenAI", "openai", "https://api.openai.com/v1", "OPENAI_API_KEY", "sk-", (),
                       "https://platform.openai.com/api-keys"),
    "openrouter": Provider("OpenRouter", "openai", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "sk-or-", (),
                           "https://openrouter.ai/keys"),
    "custom": Provider(gettext_lazy("Another OpenAI-compatible service"), "openai", "", "AI_API_KEY", "", (), ""),
}


class AiError(Exception):
    """Something the person asking should read (already translated). `busy`: worth trying the backup model."""

    def __init__(self, message, busy=False):
        super().__init__(message)
        self.busy = busy


@dataclass
class Reply:
    text: str
    tokens_in: int
    tokens_out: int
    model: str


def server():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def provider(s=None):
    s = s or server()
    return PROVIDERS.get(s.ai_provider) or PROVIDERS["groq"]


def base_url(s=None):
    s = s or server()
    return (s.ai_base_url or provider(s).url).rstrip("/")


def _env_key(s):
    return (getattr(settings, "AI_ENV_KEYS", {}) or {}).get(provider(s).env, "") or ""


def _saved_key(s):
    from . import mailer

    if not s.ai_key or s.ai_key_for != s.ai_provider:
        return ""
    return mailer.unlock(s.ai_key) or ""


def key(s=None):
    """The API key for the chosen service: the one saved in the app for it, else the .env's. Empty: none."""
    s = s or server()
    return _saved_key(s) or _env_key(s)


def key_source(s=None):
    """"app", "env" or "" — where the key in use comes from (for the admin page)."""
    s = s or server()
    if _saved_key(s):
        return "app"
    return "env" if _env_key(s) else ""


def ready(s=None):
    s = s or server()
    return bool(s.ai_on and key(s) and base_url(s) and s.ai_model)


def month_used(now=None):
    """Tokens used this month, by everyone."""
    from django.apps import apps

    start = timezone.localtime(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = 0
    for label in USAGE:
        t = apps.get_model(label).objects.filter(created_at__gte=start).aggregate(i=Sum("tokens_in"), o=Sum("tokens_out"))
        total += (t["i"] or 0) + (t["o"] or 0)
    return total


def asked_today(user, now=None):
    """Questions this person had answered by the AI today (an answer kept from before doesn't count)."""
    from django.apps import apps

    start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return sum(apps.get_model(label).objects.filter(user=user, created_at__gte=start, tokens_out__gt=0).count() for label in USAGE)


def room(user, s=None):
    """None if a question can be asked now, else why not (for the person)."""
    s = s or server()
    if not s.ai_on:
        return _("The AI helper is off. An admin can turn it on.")
    if not key(s) or not base_url(s):
        return _("The AI helper has no API key yet. An admin can add one.")
    if s.ai_month_tokens and month_used() >= s.ai_month_tokens:
        return _("The AI helper has used this month's tokens. It's back on the 1st — or an admin can raise the limit.")
    if s.ai_day_asks and asked_today(user) >= s.ai_day_asks:
        return _("That's today's %(n)s questions. Ask again tomorrow.") % {"n": s.ai_day_asks}
    return None


def run(system, question, tools=(), call_tool=None, s=None):
    """Ask the AI. `call_tool(name, input) → text` answers its tool calls (the app's own sums). Raises AiError.
    Busy with the main model: the backup model once."""
    s = s or server()
    api_key = key(s)
    if not (s.ai_on and api_key and base_url(s)):
        raise AiError(_("The AI helper is off. An admin can turn it on."))
    ask = _run_claude if provider(s).kind == "anthropic" else _run_openai
    try:
        return ask(s, api_key, s.ai_model, system, question, tools, call_tool)
    except AiError as e:
        backup = (s.ai_fallback_model or "").strip()
        if not e.busy or not backup or backup == s.ai_model:
            raise
        log.info("AI helper: %s busy, trying %s", s.ai_model, backup)
        return ask(s, api_key, backup, system, question, tools, call_tool)


def _run_tool(call_tool, name, data):
    try:
        return call_tool(name, data), False
    except Exception as e:                      # a wrong card name, an amount that isn't one: tell the AI
        return str(e) or "That didn't work.", True


def _clean(text):
    """The answer without a model's thinking out loud (<think>…</think>)."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def _finish(text, cut):
    text = _clean(text)
    if not text:
        raise AiError(_("The AI ran out of room before answering. An admin can raise “Longest answer” under AI helper."))
    if cut:
        text += "\n\n" + _("(Cut short: the answer reached its length limit.)")
    return text


# ── OpenAI's chat API: Groq, OpenAI, OpenRouter and the like ──────────────────────

def _http(method, url, api_key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "FinTrack/1.0"})               # some services turn away Python's own name
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read()[:4000].decode(errors="replace")
        try:
            err = json.loads(raw).get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            code = err.get("code", "") if isinstance(err, dict) else ""
        except Exception:
            msg, code = raw, ""
        raise _Fail(e.code, msg or raw, code or "")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        log.warning("AI helper: can't reach %s: %s", url, e)
        raise AiError(_("Couldn't reach the AI service. Check the server's internet, then try again."), busy=True)


class _Fail(Exception):
    def __init__(self, status, message, code=""):
        super().__init__(message)
        self.status, self.message, self.code = status, str(message or ""), str(code or "")


def _plain(f):
    """A service's error as an AiError for the person."""
    m = f.message.lower()
    log.warning("AI helper: %s %s %s", f.status, f.code, f.message[:500])
    if f.status == 401:
        return AiError(_("The API key didn't work. An admin can check it under AI helper."))
    if f.status == 403:
        return AiError(_("This API key can't use that model. An admin can pick another under AI helper."))
    if f.status == 404 or "does not exist" in m or "decommissioned" in m or "model_not_found" in f.code:
        return AiError(_("That model isn't available. An admin can pick another under AI helper."), busy=True)
    if f.status == 413 or "too large" in m or "rate_limit" in f.code or f.status == 429:
        return AiError(_("The AI service is busy or at its free limit right now. Try again in a minute."), busy=True)
    if f.status == 402 or "credit" in m or "billing" in m or "balance" in m or "quota" in m:
        return AiError(_("The AI service's account is out of credit. An admin can add some, or switch to another service."), busy=True)
    if f.status >= 500:
        return AiError(_("The AI service had a problem on its side. Try again in a minute."), busy=True)
    return AiError(_("The AI couldn't take that question. Try asking it another way."))


def _chat(url, api_key, body):
    """One chat call. A setting this model doesn't take (the thinking effort, the new name for the length cap) is
    dropped and the call made again; a tool call the model wrote badly is asked once more."""
    tries = 0
    while True:
        try:
            return _http("POST", url, api_key, body)
        except _Fail as f:
            m, tries = f.message.lower(), tries + 1
            if tries > 3 or f.status != 400:
                raise _plain(f)
            if "reasoning_effort" in body and "reasoning" in m:
                body.pop("reasoning_effort")
            elif "max_completion_tokens" in body and "max_completion_tokens" in m:
                body["max_tokens"] = body.pop("max_completion_tokens")
            elif "tool_use_failed" in f.code or "tool call validation" in m or "failed to call a function" in m:
                if tries > 1:
                    raise _plain(f)
            else:
                raise _plain(f)


def _run_openai(s, api_key, model, system, question, tools, call_tool):
    url = base_url(s) + "/chat/completions"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    body = {"model": model, "messages": messages, "max_completion_tokens": s.ai_max_tokens or 1500,
            "reasoning_effort": s.ai_effort or "low"}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                           "parameters": t["input_schema"]}} for t in tools]
    used_in = used_out = 0
    for round_no in range(MAX_ROUNDS + 1):
        r = _chat(url, api_key, body)
        u = r.get("usage") or {}
        used_in += int(u.get("prompt_tokens") or 0)
        used_out += int(u.get("completion_tokens") or 0)
        choice = (r.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = msg.get("tool_calls") or []
        if calls and call_tool and round_no < MAX_ROUNDS:
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                fn = c.get("function") or {}
                try:
                    data = json.loads(fn.get("arguments") or "{}")
                    out, bad = _run_tool(call_tool, fn.get("name"), data if isinstance(data, dict) else {})
                except ValueError:
                    out, bad = "The arguments weren't valid JSON.", True
                messages.append({"role": "tool", "tool_call_id": c.get("id"), "content": ("ERROR: " if bad else "") + out})
            continue
        text = msg.get("content") or ""
        if not _clean(text) and calls:
            break                                   # still looking things up after MAX_ROUNDS goes
        return Reply(_finish(text, choice.get("finish_reason") == "length"), used_in, used_out, r.get("model") or model)
    raise AiError(_("The AI took too many steps. Try a simpler question."))


# ── Claude: Anthropic's SDK ─────────────────────────────────────────────────

def _claude(api_key):
    try:
        import anthropic
    except ImportError:                                  # only Claude needs it: requirements/base.txt
        raise AiError(_("Claude's package isn't installed on the server. Run the update, or pick another service."))

    return anthropic.Anthropic(api_key=api_key, timeout=float(TIMEOUT), max_retries=1)


def _run_claude(s, api_key, model, system, question, tools, call_tool):
    client = _claude(api_key)
    import anthropic

    messages = [{"role": "user", "content": question}]
    params = {"model": model, "max_tokens": s.ai_max_tokens or 1500, "system": system,
              "output_config": {"effort": s.ai_effort or "low"}}
    if tools:
        params["tools"] = list(tools)
    if model in CLAUDE_FALLBACK:
        params["betas"] = ["server-side-fallback-2026-07-01"]
        params["fallbacks"] = "default"
    used_in = used_out = 0
    for round_no in range(MAX_ROUNDS + 1):
        try:
            r = client.beta.messages.create(messages=messages, **params)
        except anthropic.AuthenticationError:
            raise AiError(_("The API key didn't work. An admin can check it under AI helper."))
        except anthropic.PermissionDeniedError:
            raise AiError(_("This API key can't use that model. An admin can pick another under AI helper."))
        except anthropic.NotFoundError:
            raise AiError(_("That model isn't available. An admin can pick another under AI helper."), busy=True)
        except anthropic.RateLimitError:
            raise AiError(_("The AI service is busy or at its free limit right now. Try again in a minute."), busy=True)
        except anthropic.BadRequestError as e:
            msg = str(getattr(e, "message", "") or e)
            log.warning("AI helper: Claude said %s", msg[:500])
            if "fallback" in msg.lower() and "fallbacks" in params:
                params.pop("fallbacks")
                params.pop("betas", None)
                continue
            low = msg.lower()
            if "credit" in low or "billing" in low or "balance" in low:
                raise AiError(_("The AI service's account is out of credit. An admin can add some, or switch to another service."), busy=True)
            raise AiError(_("The AI couldn't take that question. Try asking it another way."))
        except anthropic.APIConnectionError:
            raise AiError(_("Couldn't reach the AI service. Check the server's internet, then try again."), busy=True)
        except anthropic.APIStatusError:
            raise AiError(_("The AI service had a problem on its side. Try again in a minute."), busy=True)
        u = r.usage
        used_in += (u.input_tokens or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0)
        used_out += u.output_tokens or 0
        if r.stop_reason == "refusal":
            raise AiError(_("The AI didn't answer that one. Try asking it another way."))
        calls = [b for b in r.content if b.type == "tool_use"]
        if r.stop_reason == "tool_use" and calls and call_tool and round_no < MAX_ROUNDS:
            messages.append({"role": "assistant", "content": r.content})
            results = []
            for b in calls:
                out, bad = _run_tool(call_tool, b.name, dict(b.input or {}))
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": bad})
            messages.append({"role": "user", "content": results})
            continue
        if r.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": r.content})
            continue
        text = "\n".join(b.text for b in r.content if b.type == "text")
        if not _clean(text) and calls:
            break
        return Reply(_finish(text, r.stop_reason == "max_tokens"), used_in, used_out, getattr(r, "model", model) or model)
    raise AiError(_("The AI took too many steps. Try a simpler question."))


# ── For the admin: does it work? ──────────────────────────────────────────────

def test(s=None):
    """Free — it only asks the service which models the key can use. (problem or None, [model ids])."""
    s = s or server()
    api_key = key(s)
    if not api_key:
        return _("There's no API key to test. Add one first."), []
    if not base_url(s):
        return _("Type the service's address first."), []
    try:
        ids = _claude_models(api_key) if provider(s).kind == "anthropic" else [
            m.get("id") for m in (_http("GET", base_url(s) + "/models", api_key).get("data") or [])
            if isinstance(m, dict) and m.get("id") and m.get("active", True) is not False]
    except _Fail as f:
        return str(_plain(f)), []
    except AiError as e:
        return str(e), []
    ids = sorted(set(ids))
    missing = [m for m in (s.ai_model, s.ai_fallback_model) if m and ids and m not in ids]
    if missing:
        return _("The key works, but this service has no model called %(m)s. Pick one from the list.") % {
            "m": ", ".join(missing)}, ids
    return None, ids


def _claude_models(api_key):
    import anthropic

    try:
        return [m.id for m in _claude(api_key).models.list()]
    except anthropic.AuthenticationError:
        raise AiError(_("The API key didn't work. Check it, and paste it again."))
    except anthropic.APIConnectionError:
        raise AiError(_("Couldn't reach the AI service. Check the server's internet."))
    except anthropic.APIStatusError:
        raise AiError(_("The AI service had a problem on its side. Try again in a minute."))


def suggestions(s=None):
    """Models to offer in the admin's boxes: the service's own list from the last test, else the suggested ones."""
    s = s or server()
    chat = [m for m in (s.ai_models or []) if not NOT_CHAT.search(m)]
    first = [m for m in provider(s).models if not chat or m in chat]
    return first + [m for m in chat if m not in first]


NOT_CHAT = re.compile(r"whisper|orpheus|tts|guard|embed|moderation|dall-e|image|audio|transcribe|speech", re.I)
