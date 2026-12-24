# Time tracker, Focus, Report, Invoice

কোড: [services.py](../../apps/productivity/services.py), [reports.py](../../apps/productivity/reports.py), [invoices.py](../../apps/productivity/invoices.py), [ambient.py](../../apps/productivity/ambient.py)

## Timer

`TimeEntry` (ধরন: timer / focus / হাতে)।

- **প্রতি ব্যবহারকারীর একটিই চলমান timer** (DB constraint); নতুন শুরু করলে আগেরটি সেখানে থামে।
- task দিয়ে শুরু করলে project আসে এবং backlog/todo → doing।
- `timer_follows_status` চালু থাকলে status বদলে timer শুরু/বন্ধ।
- `long_timer_hours`, `idle_minutes` — ভুলে চালু থাকা timer-এর জন্য।
- শুরু/থামানো transaction-এ row lock সহ। (SQLite-এ: [live-site](../01-architecture/settings-and-deployment.md) নোট দেখুন।)

## Focus (pomodoro) — `focus/`

focus / short break / long break মিনিট, প্রতি কতটিতে long break, স্বয়ংক্রিয় শুরু, দৈনিক লক্ষ্য (`focus_goal`)। শব্দ, ring, tick, background mix (ব্রাউজারে তৈরি, offline চলে) — সব `WorkSettings`-এ।

Streak: টানা কর্মদিন যেদিন দৈনিক লক্ষ্য পূর্ণ; ছুটির দিন streak ভাঙে না; আজ শেষ না হলে গতকাল থেকে গোনা।

## Report — `reports/`

| পাতা | কী |
|---|---|
| Summary | সব ভাগে মোট, আগের সময়ের সাথে তুলনা, highlight |
| Day | একদিনের timeline, বিরতি (≥৫ মিনিট ফাঁক) |
| Week | project অনুযায়ী task × দিন timesheet |
| Detailed | প্রতিটি entry (সর্বোচ্চ ১০০০), ঠিক করা যায় |

ফিল্টার: project (বা নেই), tag, billable।

বিশ্লেষণ: **focus pattern** (≥৪৫ মিনিটের deep block, দিনে কতবার কাজ বদল, সেরা ঘণ্টা; ≤৫ মিনিট বিরতি একই block), **delivery** (শেষ task, cycle time, lead time), **estimate accuracy** (৮০–১২৫% = লক্ষ্যে)।

**"Your progress" ইমেইল** ([emails.py](../../apps/productivity/emails.py)): `WorkSettings.progress_email` চালু থাকলে ৩ দিনে একবার। worker চললে সে-ই পাঠায় (`run_progress`, সকালে, অ্যাপ না খুললেও); নইলে Dashboard খুললে। ওই ৩ দিনে কিছুই করা না হলে worker পাঠায় না (`_was_busy`)।

## Invoice — `invoice/`

একটি project বা client-এর দুই তারিখের billable সময় × project-এর হার। invoice-এ নেওয়া সময় "billed" চিহ্নিত, যাতে দুবার বিল না হয়।
