# ইমেইল ও ব্যাকগ্রাউন্ডের কাজ (SMTP, Celery beat + worker)

Admin-এর পাতা: **Account & security → Email & background jobs** (`accounts/account/email-and-jobs/`, নাম `server_settings`)। শুধু superuser খুলতে পারেন। এখানে দুটো জিনিস ঠিক হয়: কোন SMTP সার্ভার দিয়ে ইমেইল যাবে, আর সময় ধরা ইমেইল কে পাঠাবে (পাতা নাকি Celery)।

## ডেটা: `ServerSettings` ([accounts/models.py](../../apps/accounts/models.py))

পুরো সাইটের জন্য **একটাই সারি** (pk 1), `SecuritySettings`-এর মতো।

- `load()`: সারি না থাকলে বানায়। শুধু admin পাতা আর worker-এর tick এটা ডাকে।
- `current()`: শুধু পড়ার জন্য, **কখনো লেখে না**। সারি না থাকলে ডিফল্ট মান দেয়। live সাইট SQLite-এ চলে, তাই পড়ার জায়গায় এটাই ব্যবহার হয়।

| field | কী |
|---|---|
| `smtp_host`, `smtp_port`, `smtp_security` (`tls`/`ssl`/`none`), `smtp_user`, `from_email` | admin-এর দেওয়া SMTP। `smtp_host` ফাঁকা থাকলে `.env` ব্যবহার হয়। |
| `smtp_password` | **এনক্রিপ্ট করা** (`mailer.lock`)। চাবি তৈরি হয় `SECRET_KEY` থেকে (Fernet, `cryptography` package)। |
| `use_celery` | ব্যাকগ্রাউন্ডের কাজ চালু কিনা। ডিফল্ট **False** (আগের মতো চলা)। |
| `card_alert_hour` (৮), `remind_hour` (৭), `summary_hour` (২০) | কয়টায় পাঠানো হবে। ০–২৩। |
| `worker_seen_at` | worker-এর শেষ tick-এর সময় (heartbeat)। |

- Backup coverage test-এ এই টেবিল `SITE_WIDE` হিসেবে চিহ্নিত: এটা কারও ব্যক্তিগত ডেটা নয়, তাই "My data"-তে যায় না।
- পুরো সিস্টেমের backup-এ টেবিলটা যায়, এনক্রিপ্ট করা পাসওয়ার্ডসহ। অন্য `SECRET_KEY`-ওয়ালা সার্ভারে restore করলে পাসওয়ার্ড পড়া যায় না (`unlock` → `None`)। তখন পাতায় "Type the password again" দেখায়, আর ততক্ষণ `.env` ব্যবহার হয়।
- migration: `accounts/0012_server_settings` (RunPython নেই, তাই backup upgrader লাগে না)।

## কোন SMTP ([core/mailer.py](../../apps/core/mailer.py))

`EMAIL_BACKEND = "apps.core.mailer.Backend"`, তাই অ্যাপের **সব** ইমেইল এখান দিয়ে যায়। `smtp_config()` এই ক্রমে বেছে নেয়:

1. admin-এর দেওয়া (`source="admin"`), যদি `smtp_host` থাকে আর পাসওয়ার্ড পড়া যায়;
2. নইলে `.env` (`EMAIL_HOST_USER` + `EMAIL_HOST_PASSWORD`, `source="env"`);
3. নইলে কিছুই না: console backend, অর্থাৎ ইমেইল শুধু লগে লেখা হয় (development)।

আরও দুটো নিয়ম:
- admin-এর সার্ভার থাকলে, যে ইমেইলের from ডিফল্ট রাখা (`DEFAULT_FROM_EMAIL`), সেটা `from_email` দিয়ে যায়। `from_email` ফাঁকা থাকলে যায় `FinTrack <smtp_user>` নামে।
- port ফাঁকা থাকলে নিরাপত্তা অনুযায়ী ধরা হয়: `tls`→587, `ssl`→465, `none`→25।

## কে পাঠায় ([core/jobs.py](../../apps/core/jobs.py))

**Off (ডিফল্ট, আর যে সার্ভারে Celery নেই):** আগের মতোই পাতা খুললে ইমেইল যায়।
- `CardAlertMiddleware`: দিনের প্রথম পাতায় কার্ডের সতর্কতা।
- `usdfix.EmailMiddleware`: যেকোনো পাতায় ডলারের মনে করানো।
- Home-এর `catch_up`: সকালের টাকার মনে করানো।
- খামারের পাতার `send_due`: সন্ধ্যার সারাংশ।
- আগের command-গুলোও আগের মতো চলে।

**On:** শর্ত হলো `jobs.configured()` (Celery install করা আর `CELERY_BROKER_URL` দেওয়া) এবং admin-এর সুইচ চালু।
- Celery beat প্রতি মিনিটে `fintrack.tick` পাঠায় ([config/celery.py](../../config/celery.py), `crontab()`, `expires=50`)। worker `jobs.tick()` চালায়:
  1. `worker_seen_at`-এ সময় লেখে (heartbeat)। সুইচ বন্ধ থাকলে শুধু এটুকুই করে, যাতে admin পাতায় চালু করার আগেই worker দেখা যায়।
  2. `mailer.direct()`-এর ভেতরে প্রতিটি কাজ আলাদা `try`-তে চালায়, যাতে একটা ভাঙলে বাকিগুলো থামে না।
- tick-এর কাজগুলো (`_due_jobs`):

| কাজ | কখন | ফাংশন |
|---|---|---|
| ডলারের মনে করানো | প্রতি মিনিট | `usdfix.run_all(now, skip_waiting=…)`। cache সবার মধ্যে ভাগ করা হলে (Redis বা ফাইল) পরের ধাপের সময়ের আগে কাউকে দেখা হয় না। |
| কার্ডের সতর্কতা, নিয়মিত কেনাকাটা, মাসিক সারাংশ | `card_alert_hour`-এর পর, প্রতি ৫ মিনিটে একবার (`CARDS_EVERY`) | `cards.email.run_daily(today)` |
| সকালের টাকার মনে করানো | `remind_hour`-এর পর | `overview.reminders.run_due(now)` (এক ঘণ্টায় একবার চেষ্টা: `once_an_hour`) |
| খামারের সন্ধ্যার সারাংশ | `summary_hour`-এর পর (তার আগে গতকালেরটা) | `business.core.summary.run_due(now)` |
| কাজের ইমেইল (Your day, reminder) | প্রতি মিনিট | `productivity.emails.run(now)` |
| রেকর্ড লেখা: নিয়মিত কার্ড কেনাকাটা আর goal-এর auto-save | ঘণ্টায় একবার, সবার জন্য | `jobs.keep_records(today)`। এটা `make_due` আর `run_due_autosaves` চালায়, যাতে অ্যাপ না খুললেও প্ল্যান আর ইমেইল ঠিক থাকে। পাতা খুললেও আগের মতো চলে; একই দিন দুবার লেখা হয় না। |

- On থাকলে পাতা খুলে পাঠানোর ব্যবস্থা **সরে দাঁড়ায়**: `email.wanted`, `usdfix.wanted`, `reminders.catch_up` আর `summary.send_due` তখন `jobs.background()` দেখে কিছু করে না।
- বাকি সব ইমেইল (পাসওয়ার্ডের লিংক, নিরাপত্তার নোটিশ, "Send one now", progress ইমেইল) `Backend` থেকে worker-এর কাছে যায়: `mailer.pack` (JSON) → `tasks.send_email`। worker আবার `mailer.send_now` দিয়ে পাঠায়। মেইল সার্ভার বন্ধ থাকলে ১, ২, তারপর ৩ মিনিট পরে আবার চেষ্টা করে (`max_retries=3`)।
- worker-এর কাছে দেওয়া না গেলে (Redis বন্ধ ইত্যাদি) ইমেইল **তখনই সরাসরি** যায়। broker-এর জন্য বেশি অপেক্ষা হয় না (`CELERY_BROKER_TRANSPORT_OPTIONS`: ১ বার retry, ২ সেকেন্ডে connect)।

### নিরাপত্তার জাল

- `jobs.background()` সত্যি হয় শুধু তখন, যখন worker `STALE` (৫ মিনিট)-এর মধ্যে tick করেছে।
- worker থেমে গেলে অ্যাপ নিজে থেকে আবার পাতা খুলে পাঠানোয় ফিরে যায়, তাই কোনো ইমেইল হারায় না।
- Admin-রা প্রতিটি পাতার উপরে হলুদ সতর্কতা দেখেন (`site_health.site_warnings` → `worker_warning`, localhost-এও), সঙ্গে "Check background jobs" লিংক। কারণ তিন রকম হতে পারে: broker দেওয়া নেই, worker কখনো শুরু হয়নি, বা `<সময়>` থেকে সাড়া নেই।

## কী গেল, কী গেল না

- **সাম্প্রতিক ইমেইল** (`mailer.note` / `mailer.recent`): প্রতিটি ইমেইলের সময়, প্রাপক, বিষয় আর অবস্থা থাকে।
  - অবস্থা চার রকম: `sent` (worker বা অ্যাপ পাঠিয়েছে), `queued` (worker-কে দেওয়া), `failed` (কারণসহ, যেমন `SMTPAuthenticationError`), `logged` (সার্ভার নেই, শুধু লগে লেখা)।
  - শেষ ৩০টা, ১৪ দিন। থাকে **cache-এ** (`mail:recent`), ডেটাবেসে নয়, তাই কোনো নতুন টেবিল বা backup-এর বিষয় নেই। সার্ভারে Redis বা ফাইল cache থাকলে worker-এরটাও পাতায় দেখা যায়; restart-এর পর তালিকা নতুন করে শুরু হয়।
  - worker-এ retry হলে আগে `failed`, পরে `sent` দেখায়।
- **শেষ দেখা** (`jobs.last_run()`, cache `jobs:last`): প্রতিটি tick কী করেছে, যেমন "Last look at 22:03: records entered: 1 · dollar reminders: 1"। কোনো কাজ ভাঙলে লাল করে "failed (see the server log)" দেখায়। `_count` প্রতিটি কাজের ফল একটা সংখ্যায় আনে।
- **Check now** (`action=check_now`, `jobs.check_now()`): worker চালু থাকলে এখনই একটা tick পাঠায়। না থাকলে বলে যে worker চলছে না।

## Admin পাতা ([accounts/server.html](../../apps/accounts/templates/accounts/server.html))

- **উপরের দুটো tile:** ইমেইল সার্ভার (এখানে দেওয়া / .env থেকে / নেই), আর সময় ধরা ইমেইল (পাতা খুললে / ব্যাকগ্রাউন্ড worker / worker বন্ধ)।
- **SMTP ফর্ম** (`MailSettingsForm`, `action=mail`):
  - Gmail / Outlook / Zoho চাপলে server, port আর নিরাপত্তা ভরে যায়।
  - পাসওয়ার্ড **আর কখনো দেখানো হয় না**। ফাঁকা রাখলে আগেরটাই থাকে।
  - username থাকলে কিন্তু পাসওয়ার্ড না থাকলে ভুল দেখায়। server ফাঁকা রেখে অন্য কিছু দিলেও ভুল দেখায়।
  - port ১–৬৫৫৩৫, "Send as" একটা ইমেইল ঠিকানা হতে হবে।
  - "Use the .env instead" (`action=mail_clear`, `data-confirm`) সব SMTP field মুছে দেয়।
- **"Save and send a test"** (`then=test`): সেভ করেই সঙ্গে সঙ্গে পরীক্ষার ইমেইল পাঠায়, দুবার চাপতে হয় না। Gmail-এর জন্য একটা ছোট নির্দেশনা আর App Password বানানোর লিংক থাকে।
- **"Send me a test email"** (`action=test`): admin-এর নিজের ঠিকানায় পাঠায়। চালু থাকলে worker দিয়ে যায় ("Handed to the background worker"), নইলে সরাসরি। ভুল হলে কারণ দেখায়; username বা পাসওয়ার্ড না মানলে App Password ব্যবহারের পরামর্শ দেয়।
- **ব্যাকগ্রাউন্ডের কাজ** (`JobsSettingsForm`, `action=jobs`):
  - দুটো radio: "The app, when a page opens" / "Celery beat and worker"।
  - Celery install না থাকলে বা broker না থাকলে চালু করা যায় না, ভুল বার্তা দেখায়।
  - একটা তালিকায় তিনটে চেক দেখায়: Celery install, broker, worker শেষ কখন সাড়া দিয়েছে।
  - তিনটে সময় বাছা যায়।
  - সময় বাছার জায়গায় লেখা থাকে "(Bangladesh time)", আর অপ্রয়োজনীয় `*` চিহ্ন থাকে না।
  - নিচে "How to start the worker on the server": প্রতিটি command-এর পাশে **Copy** বোতাম (`accounts/_copy_cmd.html`)।
- সেভ করার সময় শুধু ফর্মের field লেখা হয় (`update_fields`), যাতে worker-এর `worker_seen_at` মুছে না যায়।
- Account পাতায় যাওয়ার পথ: "On this page" chip আর Security settings-এর নিচের বোতাম।

## সময় বদলানো যায় ("Send at")

- `reminders.remind_hour()` আর `summary.summary_hour()` এখন `ServerSettings` থেকে পড়ে, **দুই অবস্থাতেই** (on/off)। Home ও খামারের সেটিং পাতাতেও এই সময়ই দেখায়।
- `card_alert_hour` শুধু On থাকলে কাজে লাগে। Off থাকলে কার্ডের সতর্কতা দিনের প্রথম পাতায় যায়।
- ডলারের মনে করানোর সময় নিজস্ব (৭/৩/১ দিন; ৬ ঘ … ১৫ মি)। কাজের ইমেইল যায় প্রত্যেকের কাজের দিন অনুযায়ী।

## সার্ভারে চালানো

- `requirements/prod.txt`-এ আছে `celery[redis]`। Redis লাগবে: [deploy/redis-small.conf](../../deploy/redis-small.conf) (৩২ MB, `volatile-lru`, যাতে queue-তে থাকা ইমেইল কখনো বাদ না পড়ে)।
- `.env`-এ দুটো লাইন:
  - `CELERY_BROKER_URL=redis://127.0.0.1:6379/0`
  - `REDIS_CACHE_URL=redis://127.0.0.1:6379/1`। `prod.py` এটা থেকে cache হিসেবে Redis নেয়; না থাকলে `.cache/` ফাইল ব্যবহার হয়।
- systemd: [deploy/systemd/fintrack-worker.service](../../deploy/systemd/fintrack-worker.service) (`--concurrency=1 --max-tasks-per-child=100`, `MemoryMax=300M`) আর [fintrack-beat.service](../../deploy/systemd/fintrack-beat.service) (একটাই beat)।
- চালু করুন: `sudo systemctl enable --now fintrack-worker fintrack-beat`। এক মিনিট পরে admin পাতায় "The worker checked in…" দেখালে সুইচ চালু করুন।
- Celery না থাকলেও (PythonAnywhere) অ্যাপ চলে: `config/__init__.py` import না পেলে `celery_app = None`। `jobs.installed()` False থাকে, তাই সুইচ বন্ধ থাকে।

## সতর্কতা

- এক সার্ভারে **একটাই beat** চালাবেন, নইলে প্রতি মিনিটে tick দুবার হবে। ক্ষতি নেই, কারণ প্রতিটি ইমেইলের key একবারই পাঠানো হয়, কিন্তু কাজ দ্বিগুণ হয়।
- worker-এর cache আলাদা (LocMem) হলে নতুন পেমেন্টের পর পাতা যে cache key মোছে, worker তা দেখে না। তাই সেক্ষেত্রে `skip_waiting` বন্ধ থাকে, আর প্রতি মিনিটে সবাইকে দেখা হয়। prod-এ Redis বা ফাইল cache দিন।
- test-এ Django নিজের locmem backend বসায়, তাই `Backend`-এর test-এ `override_settings(EMAIL_BACKEND=…)` দিতে হয়।

## Test

[core/tests/test_email_and_jobs.py](../../apps/core/tests/test_email_and_jobs.py):

- কোন SMTP: কিছু না → লগ; `.env`; admin-এরটা অগ্রাধিকার পায়; পাসওয়ার্ড এনক্রিপ্ট হয়; অন্য key-তে `.env`-এ ফিরে যায়; sender।
- সুইচ: broker না থাকলে বন্ধ; tick না থাকলে বা stale হলে বন্ধ; admin-এর সতর্কতা।
- পাতা থেকে worker-এ যাওয়া: pack/unpack (alternative, attachment, header); queue ভাঙলে সরাসরি; worker-এর ভেতরে সরাসরি; retry।
- tick: বন্ধ থাকলে শুধু heartbeat; সব কাজ চলে; কার্ডের সময় আর ৫ মিনিট; একটা ভাঙলেও বাকিরা চলে; আসল সকালের মনে করানো worker থেকে, দিনে একবার।
- পাতা সরে দাঁড়ানো, worker থামলে ফিরে আসা; admin-এর সময়।
- Admin পাতা: শুধু admin; সেভ ও পাসওয়ার্ড রাখা; ভুল বার্তা; tick মুছে না যাওয়া; Celery/broker লাগে; পরীক্ষার ইমেইল ও তার ভুল।
- দেখে বোঝা: সাম্প্রতিক ইমেইল (পাঠানো, ব্যর্থ, শেষ ৩০টা); শেষ দেখা আর Check now; সেভ করে পরীক্ষা; Copy-যোগ্য ধাপ; ঘণ্টায় রেকর্ড লেখা শুধু যাদের দরকার তাদের।
