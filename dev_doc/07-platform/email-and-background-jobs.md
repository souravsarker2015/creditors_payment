# ইমেইল ও ব্যাকগ্রাউন্ডের কাজ (SMTP, Celery beat + worker)

Admin-এর পাতা: **Account & security → Email & background jobs** (`accounts/account/email-and-jobs/`, নাম `server_settings`)। শুধু superuser খুলতে পারেন। এখানে যা ঠিক হয়:

- কোন SMTP সার্ভার দিয়ে ইমেইল যাবে;
- সময় ধরা ইমেইল কে পাঠাবে (পাতা নাকি Celery), কয়টায়;
- রাতে চুপ থাকা (quiet hours);
- সাপ্তাহিক backup ইমেইলে, আর কয়েক ঘণ্টা পরপর backup নির্দিষ্ট ঠিকানায়;
- বাইরের health check;
- notification (ঘণ্টা) — দেখুন [Notification](notifications.md);
- সার্ভারের অবস্থা ও status API — দেখুন [সার্ভারের অবস্থা](server-status-api.md)।

সব মান admin বদলাতে পারেন। কোডে বাঁধা কোনো সংখ্যা নেই।

## ডেটা: `ServerSettings` ([accounts/models.py](../../apps/accounts/models.py))

পুরো সাইটের জন্য **একটাই সারি** (pk 1), `SecuritySettings`-এর মতো।

- `load()`: সারি না থাকলে বানায়। শুধু admin পাতা আর worker-এর tick এটা ডাকে।
- `current()`: শুধু পড়ার জন্য, **কখনো লেখে না**। সারি না থাকলে ডিফল্ট মান দেয়। SQLite-এ (development) পড়তে গিয়ে লেখা "database is locked" ঘটায়, তাই পড়ার জায়গায় এটাই ব্যবহার হয়। (live সাইট এখন PostgreSQL-এ।)

| field | কী |
|---|---|
| `smtp_host`, `smtp_port`, `smtp_security` (`tls`/`ssl`/`none`), `smtp_user`, `from_email` | admin-এর দেওয়া SMTP। `smtp_host` ফাঁকা থাকলে `.env` ব্যবহার হয়। |
| `smtp_password` | **এনক্রিপ্ট করা** (`mailer.lock`)। চাবি তৈরি হয় `SECRET_KEY` থেকে (Fernet, `cryptography` package)। |
| `use_celery` | ব্যাকগ্রাউন্ডের কাজ চালু কিনা। ডিফল্ট **False** (আগের মতো চলা)। |
| `card_alert_hour` (৮), `remind_hour` (৭), `summary_hour` (২০) | কয়টায় পাঠানো হবে। ০–২৩। |
| `stale_minutes` (৫) | worker কত মিনিট সাড়া না দিলে "থেমে গেছে" ধরা হবে (৩/৫/১০/১৫/৩০)। |
| `quiet_hours` (চালু), `quiet_from` (২৩), `quiet_to` (৭) | রাতে চুপ থাকার সময়। শুরু = শেষ হলে কখনো চুপ নয়। |
| `quiet_urgent` (চালু), `quiet_tasks` (চালু) | চুপ থাকার সময়েও যা যাবে: শেষ ঘণ্টার ডলারের মনে করানো; task-এর নিজের সময়ের reminder। |
| `quiet_promise` (চালু) | চুপ থাকার সময়েও merchant-এর বলা ফেরতের সময় পেরোলে প্রথম খবরটা যাবে। |
| `backup_day` (ফাঁকা = বন্ধ, ০ = সোমবার … ৬ = রবিবার), `backup_hour` (৯) | সাপ্তাহিক backup ইমেইল কবে, কয়টায়। |
| `backup_to` | admin-দের বাইরে আরও যে ঠিকানায় যাবে (কমা দিয়ে)। |
| `backup_keep` (৪), `backup_max_mb` (১৮) | সার্ভারে কয়টা সাপ্তাহিক কপি থাকবে (১–৫২); সবচেয়ে বড় কত MB ফাইল attach হবে (১–১০০)। |
| `backup_sent_at` | শেষ backup ইমেইল কখন গেছে। |
| `backup_often_hours`, `backup_often_to`, `backup_often_keep`, `backup_often_changes_only`, `backup_often_quiet` (+ `_sent_at`, `_checked_at`, `_hash`, `_error`) | কয়েক ঘণ্টা পরপর backup — নিচে [আলাদা অংশ](#কয়েক-ঘণ্টা-পরপর-backup-ইমেইলে-often-corebackup_mailpy-run_often)। |
| `ping_url`, `ping_every` (১) | health check-এর ঠিকানা (http/https); কত মিনিট পরপর যাওয়া হবে (১/২/৫/১০/১৫/৩০)। |
| `worker_seen_at` | worker-এর শেষ tick-এর সময় (heartbeat)। |
| `notify_on`, `notify_due_days`, `notify_keep_days`, `notify_poll` | notification — দেখুন [Notification](notifications.md)। |
| `merchant_mail_days` ("2, 1"), `merchant_mail_today` (চালু), `merchant_mail_late` (৩) | merchant-কে ইমেইলে মনে করানো: টাকা লাগার কত দিন আগে, সেদিন, দেরি হলে প্রতি কত দিনে — দেখুন [merchant](../04-cards/merchants-and-mobile-banking.md) |
| `merchant_ask_days` (১), `merchant_ask_again` (৩), `usual_days` (৯০) | merchant টাকা দিয়েছেন কি না কত দিন পরে জিজ্ঞেস (০ = কখনো না), "এখনো না"-র কত দিন পরে আবার, রোজকার কেনাকাটা কত দিনের রেকর্ড থেকে — সেকশন `#plan-words`, দেখুন [প্রশ্ন](../04-cards/merchant-money-question.md), [কেনাকাটা](../04-cards/everyday-shopping.md) |
| `promise_hour` (১৮), `promise_wait` (০ মিনিট), `promise_again` (২৪ ঘণ্টা), `promise_most` (৩) | merchant-এর বলা সময়ে টাকা না এলে: শুধু দিন দিলে কয়টা, কত পরে, আবার কত পরে, মোট কতবার (০ = কিছুই যায় না) — সেকশন `#promise`, দেখুন [ফেরতের সময়](../04-cards/merchant-give-back-time.md) |
| `claim_photo` (চালু), `claim_photo_mb` (১০) | merchant "টাকা দিয়েছি"-র সাথে ছবি দিতে পারবেন কি না, সর্বোচ্চ কত MB |
| `late_extra` (০.৫০%) | pay plan: প্রায়ই দেরি করা merchant-কে বাছার সময় এতটা বেশি খরচের ধরা হয় ([merchant-choice.md](../04-cards/merchant-choice.md)) |
| `lower_cut` (০.২৫%) | merchant-এর কাছে কম cut চাইলে কতটুকু কম ([lower-cut.md](../04-cards/lower-cut.md)) |
| `hold_most` (০), `hold_near` (৮০%) | একজন merchant-এর কাছে সাধারণত সর্বোচ্চ কত টাকা (০ = সীমা নেই), আর তার কতটুকু হলে জানাবে ([merchant-limit.md](../04-cards/merchant-limit.md)) |
| `promise_before` (৩ ঘণ্টা), `claim_link` (চালু) | বলা সময়ের এত আগে merchant-কে একবার মনে করানো (০ = না); merchant-দের [নিজের পেজ](../04-cards/merchant-own-page.md) |
| `shop_near` (৮০) | নিজের ঠিক করা মাসের কেনাকাটার কত % শেষ হলে জানানো হবে (০ = শুধু পার হলে) — দেখুন [এ মাসের কেনাকাটা](../04-cards/shopping-this-month.md) |
| `card_waive_days` ("60, 30, 14, 7, 3"), `card_waive_pace` (চালু) | annual fee মওকুফের মনে করানো: ফি-বিলের কত দিন আগে (কমা দিয়ে, ফাঁকা = শুধু সুখবর), আর পিছিয়ে থাকলে মাসে একবার — একই সেকশন `#carduse`, দেখুন [মওকুফ](../04-cards/alerts-dates-waiver.md) |
| `card_use_target` (৩০), `card_use_days` (৫) | কার্ডের সুস্থ ব্যবহার: যে কার্ড নিজের সীমা দেয়নি তার সীমা (% of limit); বিলের দিনের কত দিন আগে মনে করানো — সেকশন `#carduse`, দেখুন [সুস্থ ব্যবহার](../04-cards/healthy-use.md)। |
| `card_dispute_days` (১৫) | ব্যাংকে করা অভিযোগ না মিটলে কত দিন পরপর মনে করানো, দেরি হওয়া রিফান্ডেও (০ = কখনো না) — `#carduse`, দেখুন [কার্ডের দেখাশোনা](../04-cards/looking-after-a-card.md) |
| `refund_days` (১০) | কার্ডে রিফান্ড আসতে সাধারণত কত দিন; ফর্মে আসার দিন হিসেবে ভরা থাকে — দেখুন [যে রিফান্ড আসবে](../04-cards/refunds-to-come.md) |
| `month_email_on` (চালু), `month_files_most` (৮), `zakat_days` ("30, 7, 1") | মাসের হিসাবের ইমেইল; তার সাথে [নিজের বাছা ফাইল](files-every-month.md) সর্বোচ্চ কয়টা; যাকাতের দিনের মনে করানো — `#notify` |
| `card_credit_cap` (১০), `card_answer_days` (৩০), `card_dormant_months` (১২), `bank_holidays` | কার্ডে আগাম টাকার সীমা, অভিযোগের উত্তরের দিন, ঘুমন্ত কার্ডের মাস, ব্যাংকের ছুটি — `#carduse`, দেখুন [নিয়ম ও অধিকার](../04-cards/card-rules.md) |
| `sms_*`, `wa_*`, `text_*` | merchant-কে SMS ও WhatsApp (শুরুতে বন্ধ) — `#texts`, দেখুন [SMS ও WhatsApp](sms-and-whatsapp.md) |
| `card_rate_cap` (২৫), `card_cash_cap` (৫০) | বাংলাদেশ ব্যাংকের সীমা: বছরে সর্বোচ্চ সুদ, limit-এর কত % cash; ০ = যাচাই নয় — `#carduse`, দেখুন [নিয়ম ও অধিকার](../04-cards/card-rules.md) |
| `mfs_day_limit` (৫০,০০০), `mfs_month_limit` (৩,০০,০০০) | বিকাশ/নগদ ওয়ালেটে দিনে ও মাসে সর্বোচ্চ (শুধু সতর্কতা; ০ = সীমা নেই) — [টাকা সরানোর চার্জ](../04-cards/moving-money-charges.md) |
| `mfs_link_limit` (৫০০), `mfs_link_hours` (২৪) | ওয়ালেটে সদ্য যোগ করা কার্ড থেকে শুরুতে সর্বোচ্চ কত, কত ঘণ্টা (০ = কিছু বলা হবে না) |
| `split_days` (৩), `charge_check_day` (৩) | pay plan বড় টাকা সর্বোচ্চ কত দিনে ভাগ করে (১ = ভাগ নয়; প্রত্যেকে নিজের plan-এ বদলাতে পারেন); মাসের কোন দিন থেকে গত মাসের চার্জ মেলাতে বলা হবে (০ = কখনো নয়) — [চার্জ মেলানো](../04-cards/charge-check.md) |
| `emi_tell_days` (৭), `emi_tell_least` (৫০০), `emi_usual_rate` (২২), `emi_usual_fee` (২) | ইএমআইয়ে বিলের খরচ কম হলে শেষ তারিখের কত দিন আগে জানাবে (০ = কখনো না), অন্তত কত বাঁচলে, আর ব্যাংকের শর্ত জানা না থাকলে ধরা হার ও ফি (%) — `#emi-word`, দেখুন [EMI](../04-cards/emi.md) |
| `offer_end_days` (১) | চার্জের অফার শেষ হওয়ার কত দিন আগে জানাবে (০ = শেষ দিনেই) |
| `push_on`, `push_quiet_critical`, `push_key` (এনক্রিপ্ট করা), `push_public` | অ্যাপ বন্ধ থাকলেও notification — `#notify`, দেখুন [Web Push](phone-push.md) |
| `drive_on`, `drive_client_id`, `drive_client_secret`/`drive_token` (এনক্রিপ্ট করা), `drive_keep` (১০), `drive_sent_at`, `drive_size`, `drive_error`, … | Google Drive-এ দ্বিতীয় কপি — `#drive`, দেখুন [Google Drive](google-drive-backup.md) |
| `status_api_on`, `status_token_hash`/`_hint`/`_at`, `status_ips`, `status_health_open`, `status_rate`, `status_disk_warn`, `status_memory_warn` | status API ও সতর্কতার সীমা — দেখুন [সার্ভারের অবস্থা](server-status-api.md)। |
| `ai_on`, `ai_provider`, `ai_base_url`, `ai_key` (এনক্রিপ্ট করা), `ai_key_for`, `ai_model`, `ai_fallback_model`, `ai_models`, `ai_effort`, `ai_max_tokens`, `ai_month_tokens`, `ai_day_asks` | AI সহকারী — বিস্তারিত [AI সহকারী](../04-cards/ai-helper.md)-তে। |

- Backup coverage test-এ এই টেবিল `SITE_WIDE` হিসেবে চিহ্নিত: এটা কারও ব্যক্তিগত ডেটা নয়, তাই "My data"-তে যায় না।
- পুরো সিস্টেমের backup-এ টেবিলটা যায়, এনক্রিপ্ট করা পাসওয়ার্ডসহ। অন্য `SECRET_KEY`-ওয়ালা সার্ভারে restore করলে পাসওয়ার্ড পড়া যায় না (`unlock` → `None`)। তখন পাতায় "Type the password again" দেখায়, আর ততক্ষণ `.env` ব্যবহার হয়।
- migration: `accounts/0012_server_settings`, `0013_quiet_hours_backup_ping`, `0014_ai_helper` আর `0015_notifications_status_and_backups` (notification, status API, কয়েক ঘণ্টা পরপর backup; সঙ্গে `UserProfile.notify_off`) আর `0016_healthy_use` (কার্ডের সুস্থ ব্যবহার)। কোনোটাতেই RunPython নেই, তাই backup upgrader লাগে না। পুরোনো backup restore করলে নতুন field-গুলো ডিফল্ট মান পায়।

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
- `PromiseMiddleware`: যেকোনো পাতায়, মিনিটে একবার, merchant-এর বলা ফেরতের সময় পেরিয়েছে কি না।
- Home-এর `catch_up`: সকালের টাকার মনে করানো।
- খামারের পাতার `send_due`: সন্ধ্যার সারাংশ।
- আগের command-গুলোও আগের মতো চলে।

**On:** শর্ত হলো `jobs.configured()` (Celery install করা আর `CELERY_BROKER_URL` দেওয়া) এবং admin-এর সুইচ চালু।
- Celery beat প্রতি মিনিটে `fintrack.tick` পাঠায় ([config/celery.py](../../config/celery.py), `crontab()`, `expires=50`)। worker `jobs.tick()` চালায়:
  1. `worker_seen_at`-এ সময় লেখে (heartbeat)। সুইচ বন্ধ থাকলে কাজগুলো চালায় না, যাতে admin পাতায় চালু করার আগেই worker দেখা যায়।
  2. `mailer.direct()`-এর ভেতরে প্রতিটি কাজ আলাদা `try`-তে চালায়, যাতে একটা ভাঙলে বাকিগুলো থামে না।
  3. `ping_url` থাকলে, আর মিনিটটা `ping_every` দিয়ে ভাগ গেলে, health check-এর ঠিকানায় যায় (সুইচ বন্ধ থাকলেও; এটা worker বেঁচে থাকার খবর)।
- tick-এর কাজগুলো (`_due_jobs`):

| কাজ | কখন | ফাংশন |
|---|---|---|
| ডলারের মনে করানো | প্রতি মিনিট | `usdfix.run_all(now, skip_waiting=…)`। cache সবার মধ্যে ভাগ করা হলে (Redis বা ফাইল) পরের ধাপের সময়ের আগে কাউকে দেখা হয় না। |
| merchant-এর বলা ফেরতের সময় ("merchant promises") | প্রতি মিনিট (`promise_most` আর `promise_before` দুটোই ০ না হলে); চুপ থাকার সময়ে শুধু প্রথম খবর | `cards.promise.run_all(now)` — দেখুন [ফেরতের সময়](../04-cards/merchant-give-back-time.md) |
| pay plan তৈরি রাখা ("pay plans") | দিনে একবার, আর নতুন version-এ একবার; রেকর্ড বদলালে আলাদা task `fintrack.plan_ready` | `cards.ready.warm_all` ([plan-kept-ready.md](../04-cards/plan-kept-ready.md)) |
| কার্ডের সতর্কতা, নিয়মিত কেনাকাটা, মাসিক সারাংশ | `card_alert_hour`-এর পর, প্রতি ৫ মিনিটে একবার (`CARDS_EVERY`) | `cards.email.run_daily(today)` |
| সকালের টাকার মনে করানো | `remind_hour`-এর পর | `overview.reminders.run_due(now)` (এক ঘণ্টায় একবার চেষ্টা: `once_an_hour`) |
| খামারের সন্ধ্যার সারাংশ | `summary_hour`-এর পর (তার আগে গতকালেরটা) | `business.core.summary.run_due(now)` |
| কাজের ইমেইল (Your day, reminder) | প্রতি মিনিট | `productivity.emails.run(now)` |
| "Your progress" ইমেইল | `remind_hour`-এর পর, ঘণ্টায় একবার দেখা; প্রত্যেককে ৩ দিনে একবার | `productivity.emails.run_progress(now)` — শুধু যাঁর ওই ৩ দিনে কিছু করা হয়েছে। আগে শুধু Dashboard খুললে যেত |
| মাস কেমন গেল | মাসের ১–৭ তারিখ, `remind_hour`-এর পর, ঘণ্টায় একবার দেখা; প্রত্যেককে মাসে একবার (`month_email_on` থাকলে) | `overview.month_mail.run_due(now)` — দেখুন [মাস কেমন গেল](../03-personal-finance/upcoming-report-reminders.md#মাস-কেমন-গেল-ইমেইল) |
| [নিরাপত্তার সারসংক্ষেপ](../02-accounts/monthly-security-summary.md) ("security summaries") | মাসের ২–৮ তারিখ, `remind_hour`-এর পর; প্রত্যেককে মাসে একবার (`safety_email_on` থাকলে) | `accounts.safety_mail.run_due(now)` |
| কয়েক ঘণ্টা পরপর backup ("regular backup") | প্রতিটি সময়-ভাগে একবার; চুপ থাকার সময় শুধু admin অনুমতি দিলে; ব্যর্থ হলে পরের ঘণ্টায় | `backup_mail.run_often(now)` — নিচে আলাদা অংশ |
| [backup-এর পরীক্ষা](backup-trial.md) ("backup trial") | `trial_day`-এ `trial_hour`-এর পর, ঘণ্টায় একবার দেখা; চুপ থাকার সময়েও (ইমেইল নেই) | `backup_trial.weekly` → আলাদা task `fintrack.backup_trial` |
| সাপ্তাহিক backup ইমেইল | `backup_day`-এ, `backup_hour`-এর পর, দিনে একবার; ব্যর্থ হলে এক ঘণ্টা পরে আবার | `backup_mail.run_due(now)` |
| রেকর্ড লেখা: নিয়মিত আয়, নিয়মিত খরচ, নিয়মিত কার্ড কেনাকাটা, কার্ডের অটো-ডেবিট (`care.record_auto_pay`) আর goal-এর auto-save | ঘণ্টায় একবার, সবার জন্য (রাতেও — এতে ইমেইল যায় না) | `jobs.keep_records(today)`। যাদের কিছু বকেয়া শুধু তাদের জন্য `generate_due_transactions`, `make_due` আর `run_due_autosaves` চালায়, যাতে অ্যাপ না খুললেও মোট, প্ল্যান আর ইমেইল ঠিক থাকে। প্রত্যেকে প্রতি ধরনে একটা `entered` notification পান। worker চললে পাতাগুলো এটা **আর করে না** (`jobs.pages_do_it()`), দেখুন [Recurring](../03-personal-finance/recurring-schedules.md)। |
| notification-এর check | ঘণ্টায় একবার, সবার জন্য (`notify_on` থাকলে) | `notifications.services.scan_all(today)` — দেখুন [Notification](notifications.md)। worker না থাকলে প্রতি মানুষের ঘণ্টার প্রথম পাতার পরে। |
| ফোনের notification | প্রতি মিনিট (`notify_on` আর `push_on` থাকলে); চুপ থাকার সময়ে নয়, `push_quiet_critical` ছাড়া | `notifications.push.run_due(now, quiet)` — দেখুন [Web Push](phone-push.md) |
| সকালের সারাংশ ইমেইল | `digest_hour`-এর পর, ১০ মিনিটে একবার দেখা; প্রত্যেককে দিনে বড়জোর একবার (`notify_on` আর `digest_on` থাকলে) | `notifications.digest.run_due(now)` — দেখুন [Notification](notifications.md#সকালের-ইমেইল-digestpy)। চুপ থাকার সময়ে নয়। |
| [ভরসার মানুষ](../02-accounts/trusted-person.md) ("trusted people") | প্রতি মিনিট; চুপ থাকার সময়ে নয় | `accounts.trusted.run_due(now)`: মালিককে মনে করানো, দিন শেষে পাতা খোলা |
| গোছানো (upkeep) | দিনে একবার | `jobs.upkeep(now)`: [নিরাপত্তার ইতিহাসের](../02-accounts/security-history.md) পুরোনো লাইন (`history_days`), `notify_keep_days`-এর চেয়ে পুরোনো notification, ৩০ দিনের বেশি পুরোনো Recently deleted (`trash.purge_old`), note-এর পুরোনো কপি (`note_history.sweep`, যাদের note আছে), মেয়াদ শেষ sign-in session, পুরোনো offline রসিদ, আর যেসব ঠিকানার ৩০ দিনের আটকানো শেষ (`ratelimit.drop_ended`)। worker না থাকলে যে পাতাগুলো এগুলো দেখায় সেগুলোই আগের মতো গোছায়। |

- On থাকলে পাতা খুলে পাঠানোর ব্যবস্থা **সরে দাঁড়ায়**: `email.wanted`, `usdfix.wanted`, `reminders.catch_up` আর `summary.send_due` তখন `jobs.background()` দেখে কিছু করে না।
- একইভাবে পাতা খোলায় যে ভারী কাজ হতো — recurring আয়/খরচ, কার্ডের নিয়মিত কেনাকাটা, auto-save লেখা, notification-এর check — সেগুলোও `jobs.pages_do_it()` দেখে সরে দাঁড়ায়। ফলে worker চালু থাকলে পাতা দ্রুত খোলে। ব্যবহারকারীর নিজের কাজ (সময়সূচি সেভ/resume) সবসময় সঙ্গে সঙ্গে লেখে।
- বাকি সব ইমেইল (পাসওয়ার্ডের লিংক, নিরাপত্তার নোটিশ, "Send one now", progress ইমেইল) `Backend` থেকে worker-এর কাছে যায়: `mailer.pack` (JSON) → `tasks.send_email`। worker আবার `mailer.send_now` দিয়ে পাঠায়। মেইল সার্ভার বন্ধ থাকলে ১, ২, তারপর ৩ মিনিট পরে আবার চেষ্টা করে (`max_retries=3`)।
- **সময়ের সীমা** ([config/settings/base.py](../../config/settings/base.py)): কোনো task ২৪০ সেকেন্ড চললে `SoftTimeLimitExceeded` (`CELERY_TASK_SOFT_TIME_LIMIT`), ৩০০ সেকেন্ডে worker সেটাকে থামিয়ে দেয় (`CELERY_TASK_TIME_LIMIT`)। tick-এর প্রতিটি কাজ আলাদা `try`-তে, তাই আটকে যাওয়া একটা কাজ থামলেও বাকিগুলো চলে, আর `--pool solo` worker চিরকাল আটকে থাকে না।
- worker-এর কাছে দেওয়া না গেলে (Redis বন্ধ ইত্যাদি) ইমেইল **তখনই সরাসরি** যায়। broker-এর জন্য বেশি অপেক্ষা হয় না (`CELERY_BROKER_TRANSPORT_OPTIONS`: ১ বার retry, ২ সেকেন্ডে connect)।

### নিরাপত্তার জাল

- `jobs.background()` সত্যি হয় শুধু তখন, যখন worker `stale_minutes`-এর (admin-এর বাছাই, শুরুতে ৫) মধ্যে tick করেছে (`jobs.stale(s)`)।
- worker থেমে গেলে অ্যাপ নিজে থেকে আবার পাতা খুলে পাঠানোয় ফিরে যায়, তাই কোনো ইমেইল হারায় না।
- Admin-রা প্রতিটি পাতার উপরে হলুদ সতর্কতা দেখেন (`site_health.site_warnings` → `worker_warning`, localhost-এও), সঙ্গে "Check background jobs" লিংক। কারণ তিন রকম হতে পারে: broker দেওয়া নেই, worker কখনো শুরু হয়নি, বা `<সময়>` থেকে সাড়া নেই।

## রাতে চুপ থাকা (quiet hours)

worker চালু থাকলে আগে ৭/৩/১ দিনের ডলারের মনে করানো আর "late" ইমেইল **রাত ১২টায়** যেত। কারণ এই ধাপগুলোর সময় দিনের শুরু থেকে গোনা হয়। quiet hours এটা থামায়।

- `ServerSettings.is_quiet(now)` / `in_quiet(hour)` / `quiet_end(now)`। ২৩ → ৭ মানে মাঝরাত পার হয়ে যায়।
- `jobs._due_jobs(s, now, quiet)` চুপ থাকার সময়ে চালায় শুধু:
  - রেকর্ড লেখা (ইমেইল নেই);
  - `quiet_urgent` চালু থাকলে ডলারের মনে করানো, `usdfix.run_all(..., quiet_until=s.quiet_end(now))` দিয়ে। তখন শুধু `LAST_HOUR` ধাপ (`h1`, `m30`, `m15`) যায়। বাকিগুলো আটকে থাকে, আর cache-এর "পরের বার দেখো" সময় (`NEXT_KEY`) হয় `quiet_until`। ফলে ৭টা বাজলেই সেগুলো যায়।
  - `quiet_tasks` চালু থাকলে `productivity.emails.run(now, briefs=False)`: task-এর reminder যায়, "Your day" অপেক্ষা করে।
  - `quiet_promise` চালু থাকলে merchant-এর বলা সময়ের প্রথম খবর; পরের মনে করানোগুলো সকালে।
- কার্ডের সতর্কতা, সকালের মনে করানো, খামারের সারাংশ, সাপ্তাহিক backup: সব চুপ থাকার শেষে যায়। এদের "due" নিয়ম সময় পার হলেও পাঠায়।
- এই কারণে ফর্ম মানে না যদি কোনো দৈনিক সময় (বা চালু থাকা backup-এর সময়) চুপ থাকার ভেতরে পড়ে। নইলে মাঝরাতের পরে দিন বদলে গিয়ে সেদিনের ইমেইল হারাত। ভুল বার্তাটা সময়টার নামসহ দেখায়।
- পাসওয়ার্ডের লিংক, নিরাপত্তার নোটিশ, পরীক্ষার ইমেইল, "Send one now": এগুলো কখনো আটকায় না। এরা tick-এর বাইরে যায়।
- worker বন্ধ থাকলে (পাতা পাঠায়) quiet hours লাগে না: ইমেইল তখনই যায় যখন আপনি পাতা খোলেন, মানে জেগে আছেন।
- শেষ দেখা-তে (`jobs:last`-এর `quiet`) আর পাতার তালিকায় "Quiet hours now, until 07:00" দেখায়।

## সাপ্তাহিক backup ইমেইলে ([core/backup_mail.py](../../apps/core/backup_mail.py))

- `send()`:
  1. পুরো সিস্টেমের backup বানায় (`backup.write_backup`, একই `.zip`);
  2. সার্ভারে রাখে `weekly-backup-<সময়>.zip` নামে, নতুন `backup_keep`-টা রেখে বাকি মুছে দেয় (`backup.prune`);
  3. প্রত্যেক প্রাপককে নিজের ভাষায় ইমেইল করে।
- প্রাপক (`recipients()`): সব সক্রিয় admin যাদের ইমেইল আছে, তারপর `backup_to`-এর ঠিকানা। প্রতিটি ঠিকানা একবারই (বড়-ছোট হাতের অক্ষর মেলানো)। কেউ না থাকলে `NoOneToSend`।
- admin পাসওয়ার্ড দিলে attachment তালাবদ্ধ `….zip.locked` (`backup_lock.lock_file`), ইমেইলে লেখা থাকে কীভাবে খুলবেন; সীমা মাপা হয় তালাবদ্ধ ফাইলেরই। বিস্তারিত: [Backup ও restore](backup-restore.md)।
- ফাইল `backup_max_mb`-এর চেয়ে বড় হলে attach হয় না। বিষয়ে লেখা থাকে "(too big to attach)", আর ইমেইলে Backup & restore পাতার লিংক থাকে, যেখান থেকে সার্ভারের কপি নামানো যায়।
- ইমেইল সবসময় `mailer.direct()`-এ যায়, যাতে বড় ফাইল কখনো Redis-এর queue দিয়ে না যায়।
- পাঠানো শেষ হলে `backup_sent_at` লেখা হয়। মেইল ব্যর্থ হলেও সার্ভারের কপি থেকে যায়।
- ইমেইল টেমপ্লেট: `templates/backup/email.txt` / `email.html`। তাতে থাকে কত রেকর্ড, কত ফাইল, কত বড়, "গোপন রাখুন", কীভাবে ফেরত আনবেন, আর দিন বদলানোর লিংক।
- worker ছাড়া সার্ভারে (PythonAnywhere): `python manage.py email_backup --if-due` scheduled task হিসেবে, ঘণ্টায় একবার। `--if-due` ছাড়া চালালে তখনই পাঠায়।
- **দেরির সতর্কতা** (`backup_mail.overdue`): চালু আছে কিন্তু ৮ দিনের বেশি যায়নি। কখনো না গেলে সেটা ধরা হয় শেষ সেভের সময় থেকে। তখন admin-রা প্রতিটি পাতায় হলুদ বার্তা দেখেন (`backup_warning`), সঙ্গে "Check the weekly backup" লিংক।
- Backup & restore পাতার "Automatic backups" কার্ডে এর অবস্থা আর সেটিংয়ের লিংক দেখায়। সার্ভারের কপির তালিকায় এগুলোর পাশে লেখা থাকে "the weekly email's copy"।

### পাঠানোর আগে খুলে দেখা (২৫ ডিসেম্বর ২০২৬)

দুই ধরনের backup-ই বানানোর পর restore-এর মতো করে আবার খোলা হয় (`backup.read_backup`: সব ফাইল, সব টেবিল)। পাসওয়ার্ড দেওয়া কপি পাসওয়ার্ড দিয়ে খুলে আসলটার সাথে মেলানো হয়। না খুললে `Damaged`: ইমেইল যায় না, সার্ভারের আগের ভালো কপি থেকে যায়, আর কাজটা ব্যর্থ হিসেবে লেখা হয়।

## কয়েক ঘণ্টা পরপর backup ইমেইলে (`#often`, [core/backup_mail.py](../../apps/core/backup_mail.py) `run_often`)

সাপ্তাহিকটার **পাশাপাশি** (সেটা বদলায়নি)। লক্ষ্য: সার্ভার হারালেও বড়জোর কয়েক ঘণ্টার কাজ হারায়। admin ঠিক করেন:

| field | ডিফল্ট | কী |
|---|---|---|
| `backup_often_hours` | ফাঁকা (বন্ধ) | কত ঘণ্টা পরপর: পাতায় বোতাম — Don't send / ৩ / ৬ / ১২ ঘণ্টা / দিনে একবার / Other… (Other-এ ১–৭২০ যেকোনো সংখ্যা) |
| `backup_often_to` | — | কোথায় যাবে (এক বা কয়েকটা ঠিকানা, কমা দিয়ে)। **শুধু এখানেই যায়**, admin-দের কাছে নয়। চালু থাকলে লাগবেই। |
| `backup_often_changes_only` | চালু | আগেরটার পর কিছু না বদলালে ইমেইল যায় না |
| `backup_often_quiet` | বন্ধ | চুপ থাকার সময়েও যাবে কিনা; বন্ধ থাকলে রাতেরটা সকালে যায় |
| `backup_often_keep` | ৮ | সার্ভারে কয়টা `auto-backup-….zip` থাকবে (১–১০০), সাপ্তাহিক কপির বাইরে |
| `backup_often_sent_at`, `backup_often_checked_at`, `backup_often_hash`, `backup_often_error` | — | শেষ কবে গেল; শেষ কবে ঠিকঠাক দেখা হলো (পাঠানো বা "কিছু বদলায়নি"); তখন রেকর্ডগুলোর fingerprint; শেষ ব্যর্থতার কারণ |

**কখন (`ServerSettings.often_period/often_next/often_due`):** সময় ভাগ হয় মাঝরাত (১ জানু ২০২৬, স্থানীয় সময়) থেকে, তাই ৬ ঘণ্টা মানে ০০:০০, ০৬:০০, ১২:০০, ১৮:০০; ৫ ঘণ্টার মতো সংখ্যাও কখনো সরে যায় না। প্রতিটি ভাগে একবার দেখা হয় (`backup_often_checked_at` সেই ভাগের শুরুর আগে হলে due)। প্রথমবার চালু করলে কয়েক মিনিটের মধ্যেই প্রথমটা যায়।

**কে পাঠায়:** worker-এর tick (`jobs._due_jobs`, নাম "regular backup") — ঘণ্টায় একবারের বেশি চেষ্টা নয় (`jobs:often:{দিন}:{ঘণ্টা}`), তাই ব্যর্থ হলে পরের ঘণ্টায় আবার। worker ছাড়া: `python manage.py email_backup --if-due` ঘণ্টায় একবার (সাপ্তাহিকটাও একই command-এ)। `--regular` দিলে তখনই একটা।

**"শুধু কিছু বদলালে" (`fingerprint()`):** backup-এর মতোই সব টেবিলের সারি পড়ে একটা SHA-256 বানায়, কিন্তু যা নিজে নিজে বদলায় তা বাদ দিয়ে — `FINGERPRINT_SKIP_MODELS` (ServerSettings — worker প্রতি মিনিটে লেখে; Notification; SignIn; OfflineReceipt) আর `FINGERPRINT_SKIP_FIELDS` (`last_login`, `card_alerts_checked_on`, two-step-এর `last_used_at`/`last_step`, API token-এর `used_at`)। আগের hash-এর সমান হলে ইমেইল যায় না, শুধু `checked_at` লেখা হয়; পাতায় দেখায় "looked again at 15:00: nothing had changed"। কোনো বাদ পড়া volatile field থাকলে ক্ষতি শুধু একটা বাড়তি backup — কখনো আসল বদল বাদ পড়ে না।

**পাঠানো (`send(now, often=True)`, `send_often_now`):** সাপ্তাহিকটার মতোই `.zip`, `mailer.direct()`, `backup_max_mb`-এর বেশি হলে লিংক। পার্থক্য: প্রাপক `often_recipients()` (শুধু `backup_often_to`, ভাষা যে admin শেষ সেভ করেছেন তাঁর); বিষয়ে তারিখের সঙ্গে সময় ("FinTrack backup — 18 Dec 2026, 09:00"); ইমেইলে লেখা থাকে কত ঘণ্টা পরপর আসে আর লিংক যায় `#often`-এ; সার্ভারের কপি `auto-backup-` নামে। সফল হলে `sent_at`, `checked_at` (tick-এর সময়), `hash` লেখা হয়, `error` মোছে; ব্যর্থ হলে কারণ `backup_often_error`-এ।

**দেরি বা ব্যর্থতা (`overdue_often`):** শেষ চেষ্টা ব্যর্থ হলে কারণসহ; নইলে শেষ ঠিকঠাক দেখার পর `২ × ঘণ্টা + ১` ঘণ্টার বেশি পেরোলে (চুপ থাকার সময় অপেক্ষা করলে সেই কয় ঘণ্টাও যোগ হয়)। দেখায়: admin-দের প্রতিটি পাতায় হলুদ বার্তা (`often_warning`, "Check the regular backup"); ঘণ্টায় notification (key `often-late:{দিন}`); admin পাতার tile আর section; status API-র `backups.regular_email.late` ও warnings।

**Admin পাতা:** tile "Backup every few hours"; section-এ অবস্থা (কত ঘণ্টা পরপর, কোথায়, পরের বার কখন — চুপ থাকার সময় পড়লে তার শেষে, এখনই due হলে "within a few minutes"; শেষ কবে গেল), worker না থাকলে Copy-যোগ্য command, ফর্ম, আজকের আকারে কপিগুলো কত ডিস্ক নেবে, **Send one now** (`action=often_now`; worker থাকলে `tasks.email_backup(often=True)`), আর কপির তালিকা Download সহ। ফোনে বোতামগুলো তিন-তিন করে দুই সারিতে।

**নিরাপত্তা:** ফাইলে সবার সব রেকর্ড থাকে। তাই শুধু admin-এর দেওয়া ঠিকানায় যায়, আর পাতায় বলা থাকে এমন inbox দিতে যা শুধু তিনি খোলেন, two-step sign-in চালু। (ফাইল পাসওয়ার্ড দিয়ে বন্ধ করা — [backlog](../backlog.md)।)

## বাইরের health check

- worker প্রতি `ping_every` মিনিটে `ping_url`-এ একটা GET করে (`jobs.ping`, `User-Agent: FinTrack-health-check`, ১০ সেকেন্ড timeout)। এতে কোনো ব্যক্তিগত তথ্য যায় না।
- ফল থাকে cache-এ (`jobs:ping`, ৭ দিন): সময়, সফল কিনা, ভুল হলে তার লেখা। ব্যর্থ হলেও tick থামে না।
- সার্ভিস (healthchecks.io, Uptime Kuma, Better Stack…) একটা নির্দিষ্ট সময় পরপর এই visit আশা করে। না পেলে admin-কে ইমেইল করে। worker বা পুরো সার্ভার বন্ধ থাকলে অ্যাপ নিজে এটা জানাতে পারে না, তাই এই ব্যবস্থা।
- পাতায় "Save and send a test visit" (`then=test`) আর "Send a test visit"-এর জন্য `action=ping_test`। দুটোই পাতার process থেকে তখনই যায় আর ফল দেখায়।
- **কাজ ব্যর্থ হলে সঙ্গে সঙ্গে:** tick-এর কোনো কাজ ব্যর্থ হলে (`done[name] == "failed"`) সেই মিনিটেই `jobs.fail_url(ping_url)`-এ POST যায়, শরীরে কোন কাজগুলো ব্যর্থ ("FinTrack: these jobs failed — weekly backup")। healthchecks.io এতে check লাল করে আর আপনাকে ইমেইল করে — শুধু worker থামলে নয়। এটা শুধু healthchecks.io-র ঠিকানায় (`hc-ping.com`, বা নিজে চালানো সার্ভিসে `/ping/…`); অন্যগুলো `/fail` বোঝে না, তাদের জন্য আগের মতো শুধু visit। পরের সফল visit check আবার সবুজ করে। admin পাতায় শেষ ব্যর্থতার লেখা দেখায় (`LastPing.failed`)।
- **চালু করতে (একবার, admin-এর কাজ):** healthchecks.io-তে ফ্রি অ্যাকাউন্ট → নতুন check (period = "Ping every", grace ১০ মিনিট) → ping ঠিকানা `#health`-এ বসিয়ে "Save and send a test visit"।

## কী গেল, কী গেল না

- **সাম্প্রতিক ইমেইল** (`mailer.note` / `mailer.recent`): প্রতিটি ইমেইলের সময়, প্রাপক, বিষয় আর অবস্থা থাকে।
  - অবস্থা চার রকম: `sent` (worker বা অ্যাপ পাঠিয়েছে), `queued` (worker-কে দেওয়া), `failed` (কারণসহ, যেমন `SMTPAuthenticationError`), `logged` (সার্ভার নেই, শুধু লগে লেখা)।
  - শেষ ৩০টা, ১৪ দিন। থাকে **cache-এ** (`mail:recent`), ডেটাবেসে নয়, তাই কোনো নতুন টেবিল বা backup-এর বিষয় নেই। সার্ভারে Redis বা ফাইল cache থাকলে worker-এরটাও পাতায় দেখা যায়; restart-এর পর তালিকা নতুন করে শুরু হয়।
  - worker-এ retry হলে আগে `failed`, পরে `sent` দেখায়।
  - **ফাইলসহ ইমেইল (backup) বেশি অপেক্ষা করে:** `mailer.timeout_for()` — attachment থাকলে `EMAIL_ATTACHMENT_TIMEOUT` (সাধারণ ১২০ সেকেন্ড, `.env` দিয়ে বদলানো যায়), নাহলে `EMAIL_TIMEOUT` (১৫)। কারণ: Gmail ~২ MB zip পরীক্ষা করে তবে "পেয়েছি" বলে; ১৫ সেকেন্ডে অ্যাপ হাল ছেড়ে `SMTPServerDisconnected: … The read operation timed out` লিখত, অথচ মেইল প্রায়ই পৌঁছে যেত (২১ ডিসেম্বর ২০২৬, ০১:০০-এর backup)।
- **শেষ দেখা** (`jobs.last_run()`, cache `jobs:last`): প্রতিটি tick কী করেছে, যেমন "Last look at 22:03: records entered: 1 · dollar reminders: 1"। কোনো কাজ ভাঙলে লাল করে "failed (see the server log)" দেখায়। `_count` প্রতিটি কাজের ফল একটা সংখ্যায় আনে।
- **Check now** (`action=check_now`, `jobs.check_now()`): worker চালু থাকলে এখনই একটা tick পাঠায়। না থাকলে বলে যে worker চলছে না।

## Admin পাতা ([accounts/server.html](../../apps/accounts/templates/accounts/server.html))

- **উপরের আটটি tile:**
  - ইমেইল সার্ভার (এখানে দেওয়া / .env থেকে / নেই);
  - সময় ধরা ইমেইল (পাতা খুললে / ব্যাকগ্রাউন্ড worker / worker বন্ধ);
  - কয়েক ঘণ্টা পরপর backup ("Every 6 hours", শেষ কবে গেছে, না গেলে "Not going out — look here") — সেকশন `#often`;
  - সাপ্তাহিক backup ("Fridays at 09:00", শেষ কবে গেছে);
  - health check (চালু/বন্ধ, শেষ উত্তর);
  - AI সহকারী (চালু / key নেই / বন্ধ, এ মাসের টোকেন সীমার বিপরীতে) — সেকশন `#ai`, দেখুন [AI সহকারী](../04-cards/ai-helper.md)।
  - Notification (worker ঘণ্টায় দেখে / পাতা খুললে দেখা হয় / বন্ধ) — সেকশন `#notify`;
  - সার্ভারের অবস্থা ("All well" বা কয়টা বিষয় দেখার আছে, মেমরি ও ডিস্ক %) — সেকশন `#status`, দেখুন [সার্ভারের অবস্থা](server-status-api.md)।
- **Credit card use** (`#carduse`, `CardUseSettingsForm`, `action=carduse`): সাধারণ সীমা (১–১০০%) আর মনে করানোর দিন। ফাঁকা পাঠালে আগের মান থাকে। দেখুন [সুস্থ ব্যবহার](../04-cards/healthy-use.md)।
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
  - **Quiet hours** অংশ: চালু/বন্ধ (Alpine দিয়ে বাকিটা দেখায়/লুকায়), "From … until …", আর "Still let through"-এর দুটি টিক।
  - "Count the worker as stopped after" (`stale_minutes`)।
  - নিচে "How to start the worker on the server": প্রতিটি command-এর পাশে **Copy** বোতাম (`accounts/_copy_cmd.html`)।
- **Weekly backup by email** (`BackupSettingsForm`, `action=backup`):
  - দিন (প্রথমটা "Off — don't email backups"), সময়, "Also send to", কপির সংখ্যা, সবচেয়ে বড় attach।
  - উপরে দেখায় কবে, কাকে, শেষ কবে গেছে। কাউকে পাঠানোর না থাকলে, বা দেরি হলে, সতর্কতা দেখায়।
  - worker না চললে Copy-যোগ্য `email_backup --if-due` command দেখায়।
  - **"Email me a backup now"** (`action=backup_now`): worker চললে `tasks.email_backup`-এ দেয় (বড় ফাইলে সময় লাগে)। না চললে বা queue ভাঙলে তখনই পাতা থেকে পাঠায়, আর ফল দেখায় (কাকে, কত বড়, attach হলো কিনা)।
  - নিচে সার্ভারের সাপ্তাহিক কপির তালিকা, Download লিংকসহ।
- **SMS and WhatsApp to merchants** (`#texts`, `SmsForm`, `WhatsAppForm`, `TextLimitForm`): দুই পথের সেটআপ, পরীক্ষার মেসেজ, মাসের সীমা, শেষ মেসেজগুলো — [SMS ও WhatsApp](sms-and-whatsapp.md)।
- **A second copy in Google Drive** (`#drive`, `DriveForm`, `DriveKeepForm`): সংযোগের ধাপ, কোড, "Copy one now" — [Google Drive](google-drive-backup.md)।
- **Is my backup really good?** (`#trial`, `TrialForm`, `action=trial`): কোন দিন, কয়টায়, ভালো হলেও জানাবে কি না — [পরীক্ষা](backup-trial.md)।
- **Outside health check** (`HealthSettingsForm`, `action=health`):
  - ঠিকানা আর কত মিনিট পরপর।
  - শেষ visit-এর ফল দেখায়। worker না চললে বলে যে সার্ভিস "down" দেখাবে।
  - "How to set it up" ধাপগুলো দেখায়। ঠিকানা না থাকলে ধাপগুলো খোলা থাকে।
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
- systemd: [deploy/systemd/fintrack-worker.service](../../deploy/systemd/fintrack-worker.service) (`--pool solo`: একটাই process, child নেই, তাই ~১০০ MB কম; `MemoryMax=300M`) আর [fintrack-beat.service](../../deploy/systemd/fintrack-beat.service) (একটাই beat)।
- চালু করুন: `sudo systemctl enable --now fintrack-worker fintrack-beat`। এক মিনিট পরে admin পাতায় "The worker checked in…" দেখালে সুইচ চালু করুন।
- Celery না থাকলেও (PythonAnywhere) অ্যাপ চলে: `config/__init__.py` import না পেলে `celery_app = None`। `jobs.installed()` False থাকে, তাই সুইচ বন্ধ থাকে।

## সতর্কতা

- সাপ্তাহিক backup-এ সবার সব রেকর্ড থাকে। তাই এটা শুধু admin আর admin-এর দেওয়া ঠিকানায় যায়। ইমেইলেও "forward করবেন না" লেখা থাকে।
- এক সার্ভারে **একটাই beat** চালাবেন, নইলে প্রতি মিনিটে tick দুবার হবে। ক্ষতি নেই, কারণ প্রতিটি ইমেইলের key একবারই পাঠানো হয়, কিন্তু কাজ দ্বিগুণ হয়।
- worker-এর cache আলাদা (LocMem) হলে নতুন পেমেন্টের পর পাতা যে cache key মোছে, worker তা দেখে না। তাই সেক্ষেত্রে `skip_waiting` বন্ধ থাকে, আর প্রতি মিনিটে সবাইকে দেখা হয়। prod-এ Redis বা ফাইল cache দিন।
- test-এ Django নিজের locmem backend বসায়, তাই `Backend`-এর test-এ `override_settings(EMAIL_BACKEND=…)` দিতে হয়।

## Test

[core/tests/test_email_and_jobs.py](../../apps/core/tests/test_email_and_jobs.py):

- কোন SMTP: কিছু না → লগ; `.env`; admin-এরটা অগ্রাধিকার পায়; পাসওয়ার্ড এনক্রিপ্ট হয়; অন্য key-তে `.env`-এ ফিরে যায়; sender।
- সুইচ: broker না থাকলে বন্ধ; tick না থাকলে বা stale হলে বন্ধ; admin-এর সতর্কতা।
- পাতা থেকে worker-এ যাওয়া: pack/unpack (alternative, attachment, header); queue ভাঙলে সরাসরি; worker-এর ভেতরে সরাসরি; retry।
- রেকর্ড লেখা: আয়, খরচ, কার্ড, auto-save; notification; পাতা সরে দাঁড়ায় ([notifications/tests](../../apps/notifications/tests/test_notifications.py) `RecordsTests`, `WhoChecksTests`)।
- tick: বন্ধ থাকলে শুধু heartbeat; সব কাজ চলে; কার্ডের সময় আর ৫ মিনিট; একটা ভাঙলেও বাকিরা চলে; আসল সকালের মনে করানো worker থেকে, দিনে একবার।
- পাতা সরে দাঁড়ানো, worker থামলে ফিরে আসা; admin-এর সময়।
- Admin পাতা: শুধু admin; সেভ ও পাসওয়ার্ড রাখা; ভুল বার্তা; tick মুছে না যাওয়া; Celery/broker লাগে; পরীক্ষার ইমেইল ও তার ভুল।
- দেখে বোঝা: সাম্প্রতিক ইমেইল (পাঠানো, ব্যর্থ, শেষ ৩০টা); শেষ দেখা আর Check now; সেভ করে পরীক্ষা; Copy-যোগ্য ধাপ; ঘণ্টায় রেকর্ড লেখা শুধু যাদের দরকার তাদের।

[core/tests/test_safety_net.py](../../apps/core/tests/test_safety_net.py):

- quiet hours: মাঝরাত পার হওয়া, একই দিনের ভেতরে, বন্ধ, শুরু = শেষ; রাতে শুধু অনুমতি দেওয়া কাজ; admin বন্ধ করলে কিছুই না; সকালে সব।
- ফর্ম: দৈনিক সময় বা backup-এর সময় চুপ থাকার ভেতরে পড়লে মানে না; শুরু = শেষ মানে না।
- backup: attach আর সার্ভারের কপি; বড় হলে লিংক; বাড়তি ঠিকানা একবার; শুধু নতুন কয়টা কপি থাকে; কেউ না থাকলে; দিন আর সময়, দিনে একবার; command; দেরির সতর্কতা; ফর্ম, পাতা, "Email me a backup now"।
- health check: worker যায়; `ping_every`; ঠিকানা না থাকলে যায় না; ব্যর্থ হলে মনে রাখে, tick থামে না; ফর্ম ও পরীক্ষার বোতাম।
- `stale_minutes` admin-এর বাছাই মানা হয়।

[core/tests/test_backup_often.py](../../apps/core/tests/test_backup_often.py): মাঝরাত থেকে ভাগ, যেকোনো সংখ্যা, ভাগে একবার; শুধু নিজের ঠিকানায় (admin নয়), বিষয় ও লেখা; কিছু না বদলালে যায় না (worker-এর heartbeat, notification, sign-in বদল নয়), আসল বদলে যায়; সবসময় পাঠানো; নিজের কপি আর তার সংখ্যা; ব্যর্থতা মনে রাখা — পাতার বার্তা, ঘণ্টা, আবার গেলে ঠিক; worker থামলে দেরি, রাতের অপেক্ষা; worker পাঠায়; রাতে অপেক্ষা বা অনুমতি; ব্যর্থ হলে পরের ঘণ্টায়; command (`--if-due`, `--regular`); ফর্ম (বোতাম, যেকোনো সংখ্যা, ১–৭২০, ঠিকানা লাগবে, ভুল ঠিকানা, বন্ধ); পাতা (সেভ, Send one now, ঠিকানা ছাড়া নয়, শুধু admin)।

[cards/tests/test_usd_fix.py](../../apps/cards/tests/test_usd_fix.py) `QuietHoursTests`: রাত ১২টার ধাপ সকালে যায়; শেষ ঘণ্টারটা রাতেই যায়; "late" সকালে।
