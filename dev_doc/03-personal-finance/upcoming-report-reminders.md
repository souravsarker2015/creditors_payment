# Upcoming money, Money report, Morning reminder

## কোড

[core/forecast.py](../../apps/core/forecast.py) · [overview/upcoming.py](../../apps/overview/upcoming.py) · [report.py](../../apps/overview/report.py) · [reminders.py](../../apps/overview/reminders.py) · [send_money_reminders](../../apps/overview/management/commands/send_money_reminders.py)

## Forecast ইঞ্জিন (`core/forecast.py`)

ব্যক্তিগত ও খামার দুই দিকই এটি ব্যবহার করে। ইনপুট: এখনকার টাকা + তারিখওয়ালা `Item` তালিকা (+ আসবে, − যাবে)।

- জানালা ৭ / ৩০ / ৯০ দিন (`?days=`, ডিফল্ট ৩০)।
- তারিখ পার হওয়া অথচ বাকি জিনিস **আজ** ধরা হয় এবং `late` চিহ্ন পায়।
- একই দিনে আগে টাকা ঢোকে, পরে বেরোয়।
- `short` = প্রথম দিন যখন ব্যালেন্স ঋণাত্মক। ওয়ালেট না থাকলে (`tracked=False`) এই সতর্কতা দেওয়া হয় না।

## Upcoming (`upcoming/`)

উৎস:

1. recurring আয়/খরচ (আগে বকেয়াগুলো পোস্ট করা হয়)।
2. পাওনাদার, দোকান, দেনাদার: plan থাকলে প্রতি কিস্তি, নাহলে `due_date`-এ পুরো বাকি। দেনাদার কোনো দিন বলে থাকলে সেই দিনে (kind `said`); পাওনাদার বা দোকানকে আপনি দিন দিয়ে থাকলে সেই দিনে (kind `mine`); পরিবারের কেউ দিন বললে সেটাও (`family_items`) — [remind-round.md](remind-round.md)।
3. ক্রেডিট কার্ড বিল (এখন যেটি দিতে হবে + পরের বিল এ পর্যন্ত)।

তারিখ ছাড়া বাকি আলাদা করে "undated" হিসেবে গোনা হয়।

পাতার নিচ থেকে: [আয় না এলে কী হবে](no-income.md)।

## Money report (`report/`)

`?month=YYYY-MM` বা `?year=YYYY`।

**ফাইল (৩০ ডিসেম্বর ২০২৬):** Download মেনু থেকে PDF বা Excel (`?export=`), বাংলায় বা ইংরেজিতে, নিজের সাজে, সইয়ের জায়গাসহ (`report._file`, `look="money_report"`)।

- এক টেবিলেই কয়েক ভাগ, প্রতি ভাগের প্রথম সারিতে তার মোট (`tone="head"`): কোথা থেকে এসেছে, কোথায় গেছে, বছরের হলে কোন মাসে কত থাকল, ঋণ, লক্ষ্যে জমানো।
- "Before" আর "More or less" শুধু খরচে, আর আগের সময়ে কিছু থাকলেই; চলতি মাসে সমান দিনের হিসাব, নিচের লাইনে তা বলা থাকে। আগে ছিল এখন নেই এমন খাতও ৳0 দিয়ে আসে।
- মেলানো হয় খাতের চাবি ধরে, নাম ধরে নয়: এক নামের দুটো খাত আলাদাই থাকে।
- পুরোনো `?format=xlsx` ঠিকানা এখনো চলে (আলাদা আলাদা ছকের সাদামাটা শিট)।

- আয়-খরচের নিয়ম [Home](overview-home-networth.md)-এর মতো (`Ledger`)।
- আগের সময়ের সাথে তুলনা **সমান দিন সংখ্যায়** (অর্ধেক মাস বনাম গত মাসের অর্ধেক)।
- সঞ্চয়ের হার = `net / আয় × 100`।
- পরিবারের অ্যাড-অন কার্ড: "Where it went"-এ কার্ডের কেনা দুই সারিতে — "Credit card spending" (আপনার) ও "Family add-on cards" (`holder` আছে; লিংক `card_family?year=`); "Where it came from"-এ প্রতিজনের ফেরত "Rina paid back (add-on card)" (লিংক: মাসের report হলে সেই মাসের statement, বছরের হলে `card_family`)। ফেরত থাকলে আয়ের নিচের লেখাও বদলায় (`family_in`)। সবচেয়ে বড় খরচে কার্ডের সারিতে কে কিনেছেন তার নাম।
- উৎস ও খাতভিত্তিক ভাগ, সবচেয়ে বড় ৬টি খরচ, ঋণ নেওয়া-দেওয়া (আলাদা, আয়-খরচে মেশে না), লক্ষ্যে সঞ্চয়; বছরের report-এ ১২ মাসের ছক।

### কোথায় কম-বেশি হলো ("What made the difference", ২৯ ডিসেম্বর ২০২৬)

`report.differences()`: খরচের কোন খাত আগের সময়ের চেয়ে সবচেয়ে বেশি বাড়ল আর কমল, প্রতি দিকে সর্বোচ্চ ৪টি (`SHOWN`)।

- তুলনা উপরের মতোই সমান দিনে; চলতি মাসে "same days last month"।
- আগের মোট খরচের ১%-এর কম পার্থক্য দেখানো হয় না।
- আগের সময়ে কোনো খরচ না থাকলে অংশটাই আসে না।
- প্রতিটি সারি সেই খাতের পাতায় যায়। Excel-এও আলাদা অংশ আছে।
- আয়ের চেয়ে খরচ বেশি হলে ঋণাত্মক শতাংশের বদলে লেখা থাকে "more went out than came in" (Home-এর হিসাবেও)।

## Morning reminder ইমেইল

- Upcoming পাতা থেকে চালু করতে হয় (`UserProfile.money_reminders`); ইমেইল ঠিকানা লাগে।
- দিনে সর্বোচ্চ একবার (`reminders_sent_on`), সকাল ৭টার পরে। সময়টা admin বদলাতে পারেন (`ServerSettings.remind_hour`, `reminders.remind_hour()`; ডিফল্ট `REMIND_HOUR`)। ব্যাকগ্রাউন্ডের কাজ চালু থাকলে Home-এর catch-up না, worker পাঠায় (`reminders.run_due`)। দেখুন [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)।
- পাঠানো হয় কেবল যদি বলার মতো কিছু থাকে: বকেয়া/আজ/৩ দিনের মধ্যে due বা কিস্তি, অথবা টাকা ফুরোবে। শুধু recurring এন্ট্রি কারণ নয়।
- ৭ দিন সামনে দেখে; ব্যবহারকারীর ভাষায় লেখা হয়।

দুই পথে চলে:

1. `python manage.py send_money_reminders [--date YYYY-MM-DD]` (scheduled task)।
2. না চললে: ব্যবহারকারী Home খুললে (`catch_up`), ঘণ্টায় একবার চেষ্টা।

ইমেইল ব্যর্থ হলে log হয়, পাতা ভাঙে না।

## মাস কেমন গেল (ইমেইল)

কোড: [month_mail.py](../../apps/overview/month_mail.py), template `overview/email/month.html/.txt` (২৪ ডিসেম্বর ২০২৬)।

- মাসের **১–৭ তারিখে** (`UNTIL`; ১ তারিখে worker বন্ধ থাকলেও যাতে যায়), admin-এর `remind_hour`-এর পর, প্রত্যেককে মাসে একবার (`UserProfile.month_email_sent` = "2026-12")। **শুধু worker পাঠায়।**
- **কী থাকে:** আয়, ব্যয়, কত বাঁচল, আগের মাসের চেয়ে কত কম-বেশি খরচ, সবচেয়ে বড় ৫টি খাত (`TOP`), এ মাসে কত দিতে ও পেতে হবে (কতটি দেরিতে), পিছিয়ে থাকা লক্ষ্য (৩টি পর্যন্ত)।
- **খামার** (`farms()`, `Farm`): Business dashboard ও `view_finance` থাকলে প্রতিটি খামারের গত মাসের মাছ বিক্রি, অন্য আয়, খরচ (বড় ৩টি), লাভ বা লোকসান, আর আগের মাসের চেয়ে কত ভালো-খারাপ। অঙ্ক খামারের Income & expenses পাতারই (`finance.services.statement`)। কিছু লেখা না থাকলে সেই খামার আসে না। শুধু খামারে লেখা থাকলে ইমেইলের বিষয় খামারের লাভ-লোকসান।
- অঙ্ক আসে Money report থেকেই (`report.build`), তাই দুটো সবসময় মেলে। এ মাসের দেওয়া-পাওয়া `forecast()` থেকে।
- সাথে আসতে পারে [নিজের বাছা PDF ও Excel](../07-platform/files-every-month.md) (৩০ ডিসেম্বর ২০২৬)।
- ওই মাসে নিজের বা খামারের কিছু লেখা না থাকলে (আর কোনো ফাইল বাছা না থাকলে) ইমেইল যায় না, আর ওই মাসের জন্য আবার দেখাও হয় না। ইমেইল ব্যর্থ হলে পরের ঘণ্টায় আবার চেষ্টা।
- বন্ধ করা: সবার জন্য admin (`month_email_on`), নিজের জন্য Notifications পাতা (`UserProfile.month_email`)।
- Test: [test_month_mail.py](../../apps/overview/tests/test_month_mail.py)।
