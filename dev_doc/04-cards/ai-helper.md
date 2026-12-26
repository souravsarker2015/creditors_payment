# AI সহকারী — কার্ড নিয়ে নিজের ভাষায় প্রশ্ন

Pay plan পাতায় (`#ai`) "Ask the AI helper" কার্ড। মানুষ বাংলায় বা ইংরেজিতে জিজ্ঞেস করেন ("এ মাসে কোন কার্ডে কত দেব?", "UCB দিয়ে ৫০ হাজারের ফোন কিনলে কী হবে?"), AI সহজ ভাষায় ছোট উত্তর দেয়।

**মূল নিয়ম: AI কোনো হিসাব করে না।** সব হিসাব অ্যাপের নিজের ([plan.py](../../apps/cards/plan.py)), AI শুধু সেগুলো বুঝিয়ে বলে। তাই সংখ্যায় ভুল হওয়ার সুযোগ নেই, আর টোকেনও কম লাগে।

কোড:

- [apps/core/ai.py](../../apps/core/ai.py) — যেকোনো AI সেবার সাথে সংযোগ, সীমা, টোকেন গোনা।
- [apps/cards/ai.py](../../apps/cards/ai.py) — তথ্যের তালিকা, tools, প্রশ্ন করা।

## কোন সেবা (admin ঠিক করেন)

Account → Email & background jobs → **AI helper** (`server_settings#ai`, `ServerSettings`-এর `ai_*` field):

| field | কী |
|---|---|
| `ai_on` | চালু/বন্ধ (শুরুতে বন্ধ) |
| `ai_provider` | `groq` (ডিফল্ট), `anthropic` (Claude), `openai`, `openrouter`, `custom` (OpenAI-র মতো API-র অন্য যেকোনো সেবা — Ollama, Together…) |
| `ai_base_url` | শুধু `custom`-এর জন্য: API-র ঠিকানা, শেষে `/v1` |
| `ai_key` | এনক্রিপ্ট করা key (`core.mailer.lock`, SMTP password-এর মতো); `ai_key_for` = কোন সেবার key। অন্য সেবা বাছলে পুরোনো key আর গোনা হয় না |
| `ai_model` / `ai_fallback_model` | মূল মডেল / বিকল্প মডেল (মূলটি ব্যস্ত বা ফ্রি সীমায় পৌঁছালে একবার) — লিখে দেওয়া যায়, তালিকা থেকেও বাছা যায় |
| `ai_models` | শেষ "Test the key"-এ সেবা যে মডেলগুলোর নাম দিয়েছে (বাছার তালিকার জন্য; whisper, tts, guard ইত্যাদি বাদ — `core.ai.suggestions`) |
| `ai_effort` | low / medium / high — Claude-এ `output_config.effort`, বাকিগুলোতে `reasoning_effort` |
| `ai_max_tokens` | একটি উত্তরে সর্বোচ্চ টোকেন (200–16,000; ডিফল্ট 1,500) |
| `ai_month_tokens` | সবার মিলিয়ে মাসে টোকেন (0 = সীমা নেই; ডিফল্ট 3,00,000) |
| `ai_day_asks` | প্রতিজনের দিনে প্রশ্ন (0 = সীমা নেই; ডিফল্ট 20) — আগের উত্তর থেকে দেওয়া প্রশ্ন গোনা হয় না |

- **Key কোথা থেকে:** অ্যাপে সংরক্ষিত (এই সেবার) → না থাকলে সার্ভারের `.env`: `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `AI_API_KEY` (custom) — `settings.AI_ENV_KEYS`।
- **Key যাচাই:** key-এর শুরু মেলে কি না (Groq `gsk_`, Claude `sk-ant-`, OpenAI `sk-`, OpenRouter `sk-or-`)। চালু করতে key লাগে।
- **"Test the key"** বিনা খরচে: সেবাকে জিজ্ঞেস করে key কোন মডেলগুলো ব্যবহার করতে পারে (OpenAI ধরনের `GET /models`, Claude `models.list`)। বেছে নেওয়া মডেল তালিকায় না থাকলে জানায়। নতুন key বা নতুন সেবা সংরক্ষণ করলে নিজেই চলে।
- পাতার ওপরে টাইল আর সেকশনে: key কোথা থেকে, এ মাসে কত টোকেন গেছে সীমার বিপরীতে।

**কোন মডেল ভালো:**

- Groq (ফ্রি): `openai/gpt-oss-120b` সবচেয়ে ভালো (tool ঠিকমতো ডাকে, বাংলা ভালো); বিকল্প `openai/gpt-oss-20b`। `qwen/qwen3.8-27b`-ও tool ডাকতে পারে।
- Claude: `claude-opus-5-5` সবচেয়ে ভালো, `claude-haiku-5-5` সবচেয়ে সস্তা।
- মডেলকে tool ব্যবহার করতে পারতে হবে ("function calling")।

## সংযোগ (`core.ai.run`)

- **OpenAI ধরন** (Groq, OpenAI, OpenRouter, custom): `POST {base}/chat/completions`, Python-এর standard library দিয়ে (ছোট সার্ভারে আলাদা প্যাকেজ লাগে না)। `User-Agent: FinTrack/1.0`, কারণ কিছু সেবা Python-এর নিজের নাম আটকে দেয়।
  - মডেল কোনো setting না নিলে (`reasoning_effort`, বা `max_completion_tokens`-এর বদলে `max_tokens`) সেটি বাদ দিয়ে আবার চেষ্টা করে।
  - tool call খারাপভাবে লেখা হলে (`tool_use_failed`) একবার আবার চেষ্টা করে।
- **Claude:** Anthropic-এর SDK (`anthropic`, requirements/base.txt), import হয় শুধু Claude বাছলে।
  - Opus/Sonnet 5.5-এ server-side `fallbacks: "default"`; সেবা এটি না নিলে বাদ দিয়ে আবার চেষ্টা করে।
- **Tool loop:** সর্বোচ্চ `MAX_ROUNDS = 3` বার tool, তারপর যা আছে তা দিয়েই উত্তর। tool-এ ভুল (কার্ডের নাম নেই, টাকার অঙ্ক নয়) হলে AI-কে জানানো হয় (`is_error` / `ERROR:`)।
- `<think>…</think>` থাকলে উত্তর থেকে মুছে ফেলা হয়। উত্তর দৈর্ঘ্যের সীমায় থামলে তা বলে দেয়।
- **ভুল হলে** মানুষের পড়ার মতো বার্তা দেয় (`AiError`)। পুরো ভুলটা সার্ভারের log-এ যায়।
  - key কাজ করেনি; মডেল নেই; ব্যস্ত বা ফ্রি সীমায় পৌঁছেছে (429/413); ক্রেডিট নেই; সেবায় পৌঁছানো যায়নি।
  - ব্যস্ত ধরনের ভুলে (`busy`) বিকল্প মডেল একবার চেষ্টা করা হয়।

## AI কী পায় (`cards/ai.py`)

- **`SYSTEM`** — ছোট, স্থির নিয়ম:
  - প্রতিটি সংখ্যা FACTS বা tool থেকে হুবহু নিতে হবে, নিজে যোগ-বিয়োগ বা আন্দাজ নয়।
  - কেনা = কার্ডে CHARGE, payment নয়। merchant-এর QR = কার্ডে CHARGE, merchant অন্য কার্ডের বিলে PAY করেন।
  - নিজে থেকে কোনো ধাপ বানানো নয়। limit পার করা, বিল বাদ দেওয়া বা minimum-এর কম দেওয়ার কথা নয়।
  - ~150 শব্দ। বাংলায় চাইলে বাংলায়, নাম আর সংখ্যা FACTS-এর মতো।
- **`facts()`** — ইংরেজিতে একটি ছোট তালিকা (~2,000 টোকেন; উত্তর আসে মানুষের ভাষায়):
  - আজ, মাসে নিজের টাকা (মাস অনুযায়ী বদল, payday)।
  - রোজকার কেনাকাটা প্ল্যানে ধরা থাকলে মাসে কত, আর তখন "clear" মানে কী ([everyday-shopping.md](everyday-shopping.md))।
  - প্রতিটি কার্ড: limit · দেনা · ফ্রি · দেওয়ার বিল · পরের বিল · লিমিটের কত % ব্যবহার (সুস্থ সীমার বাইরে হলে বিলের দিনের আগে কত দিতে হবে — [healthy-use.md](healthy-use.md))।
  - merchant সাধারণত কত দিনে ফেরত দেন, আর কোন দিন দেবেন বলেছেন।
  - merchant-এর পাওনা; plan যে merchant ব্যবহার করে; কবে সব শোধ; মোট cut; যা দেওয়া যাচ্ছে না।
  - ৩/৬/১২ মাসে চক্র শেষ করতে মাসে কত।
  - এ মাস ও পরের দুই মাসের ধাপ (`FACT_MONTHS = 3`):
    - প্রতিটি ধাপের শুরুতে মাস লেখা `[Dec 2026]`, যাতে মডেল মাস গুলিয়ে না ফেলে।
    - কোন কার্ডে CHARGE আর কোন বিলে PAY, স্পষ্ট করে লেখা।
  - রেকর্ড নিজে কখনো যায় না।
- **Tools** (অ্যাপের হিসাব; `strict`):
  - `try_purchase(card, amount, installments, rate)` = `plan.what_if`, আর `installments` ২ বা বেশি হলে `emi_compare.buy` (একবারে কেনার সাথে তুলনাসহ): limit-এ ধরে কি না, কোন বিলে যায়, কবে শোধ হবে আগে ও পরে, বাড়তি cut, রায়।
  - `try_own_money(amount, month)` = অন্য অঙ্ক দিয়ে `plan.simulate` (প্রতি মাসে, বা এক মাসে)।
  - `month_steps(month)` = পরের কোনো মাসের ধাপ।
- **আগেই যাচাই (`checked`)** — প্রশ্নে টাকার অঙ্ক থাকলে, আর কেনার কথা বা কার্ডের নাম থাকলে, অ্যাপ নিজেই `try_purchase` চালিয়ে তালিকায় জুড়ে দেয় ("CHECKED FOR THIS QUESTION")।
  - কোনো কার্ডের নাম থাকলে সেই কার্ডে, নাহলে সব চালু কার্ডে।
  - তাই উত্তর মডেলের tool ডাকার ওপর নির্ভর করে না, আর একটি call কম লাগে।
  - অঙ্ক পড়া হয় `amounts()` দিয়ে: "50,000", "50k", "৫০ হাজার", "1.5 lakh"। বছর (1900–2100, কমা ছাড়া) বাদ।

## টোকেন বাঁচানো

- একই মানুষের **একই প্রশ্ন একই plan নিয়ে** আবার এলে AI-কে জিজ্ঞেস না করে আগের উত্তর দেখানো হয়। এর জন্য রাখা হয় `CardAsk.key` = sha256(মডেল, ভাষা, প্রশ্ন ছোট হাতের অক্ষরে ও ফাঁকা ঠিক করে, facts)।
  - plan বদলালে (নতুন খরচ, পেমেন্ট, বা নতুন দিন) নতুন উত্তর আসে।
- কেউ "Ask" না চাপা পর্যন্ত কিছু পাঠানো হয় না।

## AI-এর অঙ্ক যাচাই (`ai.not_ours`) — ২৫ ডিসেম্বর ২০২৬

AI-কে বলা আছে অঙ্ক কপি করতে, নিজে হিসাব না করতে। তবু উত্তর এলে তার সব টাকার অঙ্ক (`৳1,85,988`, `৳৩০,০০০`, `30000 taka`, `৳2.1 lakh`) অ্যাপের দেওয়া FACTS, tool-এর ফল আর প্রশ্নের সাথে মেলানো হয়। কোনোটা না মিললে উত্তরের শেষে লেখা থাকে: "Careful: the app didn't work out ৳10,150. Go by the pay plan's own figures."

## মডেল: `CardAsk` (cards, migration 0021)

`user`, `question` (≤500), `answer`, `key`, `model` (যে মডেল উত্তর দিয়েছে), `tokens_in`, `tokens_out`, `created_at`।

- মাসের টোকেন (`core.ai.month_used`) = সবার `CardAsk`-এর যোগফল।
- দিনের প্রশ্ন (`asked_today`) = `tokens_out > 0`।
- `user` থাকায় My data backup-এ নিজে থেকেই যায়।

## পাতা

- **Pay plan** ([_plan_ai.html](../../apps/cards/templates/cards/_plan_ai.html), `views._ai_box`): "What to do, this month and next"-এর পরে (বিল না থাকলে "Nothing to pay"-এর নিচে)।
  - চারটি প্রশ্ন, চাপলেই জিজ্ঞেস হয় (`ai.presets`)।
  - প্রশ্নের বাক্স; জিজ্ঞেস করার সময় "Thinking… a few seconds" (Alpine)।
  - উত্তর `ai_text` filter দিয়ে দেখানো: সব escape করা, শুধু অনুচ্ছেদ, `-`/`1.` তালিকা আর `**bold**`।
  - "Answered before about this same plan — no new tokens" দেখায়; "Asked before" — শেষ ৫টি।
  - সীমায় পৌঁছালে কারণ দেখায় আর বোতাম বন্ধ থাকে।
  - বন্ধ থাকলে শুধু admin দেখেন "Turn it on (admins)" → `server_settings#ai`।
- `POST cards/plan/ask/` (`card_plan_ai`, শুধু POST; offline তালিকায় বাদ): উত্তর পেলে `card_plan?ai=<id>#ai`, ভুল হলে বার্তা আর প্রশ্ন ফেরত (`?q=`)। অন্যের `CardAsk` কখনো দেখায় না।
- **Card step today:** AI চালু থাকলে "Ask the AI helper" বোতাম → `card_plan#ai`।

## টেস্ট

- [test_ai_helper.py](../../apps/cards/tests/test_ai_helper.py) — কোনো আসল call নয়: `_http` / `_claude` নকল।
  - তালিকার সংখ্যা plan-এর সাথে মেলে; tools; অঙ্ক পড়া; আগেই যাচাই।
  - আগের উত্তর বিনা খরচে; সীমা; setting বাদ দিয়ে আবার চেষ্টা; বিকল্প মডেল; ভুলের বার্তা।
  - Claude-এর পথ; admin পাতা (এনক্রিপ্ট, সেবা বদল, `.env`, custom ঠিকানা)।
- [test_plan_three_cards.py](../../apps/cards/tests/test_plan_three_cards.py) — মালিকের নিজের উদাহরণ, হাতে মেলানো:
  - কার্ড: EBL ২ লাখ, UCB ৩ লাখ, DBBL ২ লাখ; খরচ ৪০/৬০/৪০ হাজার।
  - নিজের টাকা মাসে ৩০ হাজার; জানুয়ারি ০, ফেব্রুয়ারি ২০ হাজার, মার্চ ৫০ হাজার।
  - ফল: সব শোধ ২৫ মে ২০২৭; নিজের টাকা = দেনা + cut।
