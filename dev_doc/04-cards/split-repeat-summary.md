# এক কেনাকাটা কয়েক ধরনে ভাগ, নিয়মিত কেনাকাটা, সংক্ষেপে মাস

তিনটি জিনিস:

1. **ভাগ করা কেনাকাটা** — স্বপ্নে ৳3,000: ৳2,000 বাজার (Groceries), ৳1,000 গৃহস্থালি (Household)।
2. **নিয়মিত কেনাকাটা** — নেটফ্লিক্স, মোবাইল প্যাকেজ, জিম: প্রতি মাসে কার্ডে কাটে; নির্দিষ্ট দিনে আপনার হয়ে লেখা হয়, আর আসার আগেই সীমায় গোনা হয়।
3. **সংক্ষেপে মাস** — পাতা আর মাসে একবার ইমেইল: প্রতিটি কার্ডের খরচ ধরন অনুযায়ী, সীমা কেমন গেল, পরিবার, কার কাছে বাকি, নিয়মিত খরচ।

## ১. ভাগ করা কেনাকাটা (`CardSplit`)

### ডেটা

`CardSplit(entry → CardEntry CASCADE related "splits", category → ExpenseCategory SET_NULL, amount)`।

- ব্যাংকের কাছে এটা **একটাই কেনাকাটা**: `CardEntry.amount` পুরো টাকা, limit, বিল, পয়েন্ট — সব আগের মতো।
- ভাগ করলে **সব অংশ** `CardSplit`-এ থাকে, মূল অংশসহ: মূল অংশ = পুরো টাকা − অন্য অংশগুলো, ধরন = এন্ট্রির "What for?" (`CardEntry.category`)। ভাগ না করলে কোনো `CardSplit` নেই।
- শুধু `spend` (কেনাকাটা)। refund, charge ইত্যাদিতে নেই।
- ডলারের কেনাকাটায় ব্যাংকের ফি (`fee_entry`) ভাগ হয় না — মূল ধরনে যায়।

### ধরন অনুযায়ী যোগফল (`watch.cat_sums`, `watch.with_categories`)

`cat_sums(entries, by_holder=False)` → {category id: টাকা}: ভাগ না করা এন্ট্রি নিজের ধরনে, ভাগ করা এন্ট্রি প্রতিটি অংশের ধরনে। চিহ্ন `_signed` (refund বিয়োগ)। `by_holder=True` হলে key = (holder id, category id)।

যেখানে ব্যবহার হয় (সবখানে ভাগ মানা হয়): অ্যাড-অন কার্ডের ধরনের সীমা (`_cat_spent`), নিজের সীমা (`_card_cat_spent`), পরিবারের মাসের হিসাব (`statement().by_cat`), পরিবারের বছর (`family_year`), প্রবণতা (`cat_trends`), সংক্ষেপে মাস।

`entry_categories(entry)` = এন্ট্রির সব ধরন (ভাগ থাকলে অংশগুলোর) — সেভের পর সীমার message প্রতিটি ধরনের জন্য (`views._watch_notes`)।

### ফর্ম (`EntryForm`)

- লুকানো ঘর `splits` (JSON): `[{"category": id, "amount": "1000"}, …]` — শুধু **অন্য** অংশগুলো; বাকিটা "What for?"-এর।
- যাচাই (`_splits_clean`, ভুল হলে "What for?"-এর নিচে লেখা):
  - ভাগ থাকলে "What for?" লাগবে ("Pick what the rest is for…")।
  - প্রতিটি অংশের ধরন আপনার চালু ধরন হতে হবে, একই ধরন দুবার নয় (মূল ধরনসহ)।
  - প্রতিটি অংশ > ০; সব অংশ মিলে পুরো টাকার **কম** (মূল অংশের জন্য কিছু থাকতে হবে)।
  - JSON ভাঙা হলে "The split didn't come through. Try again."।
- সেভ (`save_splits`): পুরোনো অংশ মুছে নতুন করে লেখে; ভাগ সরালে সব `CardSplit` মুছে যায়।
- এডিট: ফর্মে অংশগুলো আবার আসে (`other_parts`)। "Record again" (`?copy=`) একইভাবে ভাগ করে।

### পাতায়

- কেনার ফর্মে "What for?"-এর নিচে "+ Split it across categories" (উদাহরণসহ)। চাপলে বাক্স: ওপরে মূল ধরন আর "বাকিটা" (live), নিচে প্রতিটি অংশে ধরন + টাকা + ✕, "Add another part"। অংশগুলো পুরো টাকার সমান বা বেশি হলে লাল লেখা। সীমার live লেখা মূল অংশের টাকা ধরে।
- রেকর্ডের সারিতে অংশগুলোর ধরন "Groceries + Household" (`ao-split`)।
- এন্ট্রির পাতায় "Split": প্রতিটি অংশ, ধরন → `card_records?category=`।
- রেকর্ড পাতার `?category=` ফিল্টারে সেই ধরনের অংশ থাকা ভাগ করা কেনাকাটাও আসে; ফিল্টারের তালিকায় অংশের ধরনও।

## ২. নিয়মিত কেনাকাটা (`CardRepeat`, [repeats.py](../../apps/cards/repeats.py))

### ডেটা

`CardRepeat`: `card` (CASCADE, related "repeats"), `name` ("What is it?"), `amount` **বা** `usd` (একটাই), `day` (১–৩১; ছোট মাসে ৩১ মানে শেষ দিন), `category`, `holder` (অ্যাড-অন কার্ড, ঐচ্ছিক), `start` ("From"), `last_made` (শেষ যে দিনটা সামলানো হয়েছে), `missed_on` (যে দিনটা লেখা যায়নি), `is_active` ("Still paying"), `created_at`।

`CardEntry.repeat` → `CardRepeat` (SET_NULL, related "entries"): কোন নিয়মিত কেনাকাটা থেকে এসেছে।

### আপনার হয়ে লেখা (`make_due(user, today)`)

- `due_days(rep, today)`: `start` (বা `last_made`-এর পরের দিন) থেকে আজ পর্যন্ত প্রতি মাসে তার দিন; একবারে সর্বোচ্চ ১২টি (`CATCH_UP`)। আগের `start` দিলে আগের মাসগুলোও লেখা হয়।
- প্রতিটি দিনের জন্য **আগে দাবি** (`UPDATE … WHERE last_made = আগের মান`) — দুটি পাতা একসাথে খুললেও দুবার লেখা হয় না (SQLite-এ আগে write)।
- লেখা হয় সাধারণ কেনাকাটার ফর্ম দিয়ে (`make_one` → `EntryForm`), তাই **limit যাচাই একই** (শিথিল করা হয়নি), ডলারের যাচাই ও ব্যাংকের ফি-ও। নোট = নাম।
- নিজের দিনে জায়গা না থাকলে আর সেই দিন আজকের আগে হলে **আজকের তারিখে** চেষ্টা করে (নোট "Netflix (due 5 Dec)")। তাও না হলে: `last_made` আগের মতো, `missed_on` = সেই দিন; সতর্কতা আর পাতায় "Record it" / "Skip this month"। পরের বার পাতা খুললে আবার চেষ্টা করে (জায়গা হলে নিজেই লেখা হয়); message শুধু প্রথমবার (`new_miss`)।
- কোথায় চলে: ড্যাশবোর্ড, কার্ডের পাতা, রেকর্ড, ধরনের পাতা, নিয়মিত কেনাকাটার পাতা, সংক্ষেপে মাস (`views._make_repeats` → message "Entered for you: Netflix, ৳1,200 on EBL Visa (5 Dec)."); দিনের প্রথম পাতার পরে ইমেইলের আগে (`email._after`); `send_card_alerts` কমান্ডে।
- বন্ধ কার্ড বা বন্ধ (`is_active=False`) নিয়মিত কেনাকাটা লেখা হয় না।

### হাতে লেখা (missed)

`cards/record/spend/?repeat=<id>`: ফর্মে কার্ড, টাকা/ডলার, ধরন, কে, নোট "Netflix (due 5 Dec)", তারিখ **আজ** (নিজের দিনে জায়গা ছিল না)। সেভ হলে `entry.repeat` বসে, `missed_on` মুছে `last_made` = বাদ পড়া দিন — পরের দিনগুলো আবার নিজে লেখা হয়।

### আসার আগেই সীমায় (`coming`, `CapRow.coming`)

- `coming(user, today, holder=False)`: এ মাসে এখনো আসেনি এমন নিয়মিত কেনাকাটা `[(rep, দিন)]` (missed-গুলো বাদ — ওগুলো আপনার অপেক্ষায়)। `coming_by_cat` → {ধরন: টাকা}; টাকা = `amount`, ডলারে হলে `usd × কার্ডের রেট × (১ + ডলার ফি%)` (`taka()`)।
- `CapRow.coming`: নিজের সীমা (`card_cap_rows`) আর অ্যাড-অন কার্ডের ধরনের সীমায় (`cap_rows`, শুধু তাঁর `holder` হলে)। `after` = spent + coming; `tone`: পার হলে `critical`, ≥৮০% **বা** coming মিলে পার হলে `warn`। `cat_cap_text` যোগ করে "৳1,500 more is coming from repeating purchases — that takes it ৳500 over." বা "৳… of that is already promised to repeating purchases."।
- সতর্কতা: ৮০%-এর নিচে কিন্তু coming মিলে পার → key `cap:<id>:<YYYY-MM>:coming` (info) "Repeating purchases will take your … cap over this month"।
- ড্যাশবোর্ডে "Every month" কার্ড: এ মাসে বাকি থাকা (প্রথম ৪টি, দিন ও টাকা), আর "Your month in short" ও "Repeating purchases" লিংক।

### পাতা ও URL

| URL | কাজ |
|---|---|
| `repeats/` (`card_repeats`) | তালিকা (প্রতি মাসে মোট, এ মাসে বাকি, missed-এর callout), যোগ করার ফর্ম (`RepeatForm`); দ্রুত নাম: Netflix, Mobile package, Home internet, Gym…। GET `?name=&card=&amount=&day=&category=&holder=` দিয়ে ফর্ম ভরা যায় |
| `repeats/<id>/` (`card_repeat_edit`) | একই পাতা, বদলানোর ফর্ম |
| `repeats/<id>/pause/` (`card_repeat_pause`) | POST: বন্ধ / আবার চালু। চালু করলে বন্ধ থাকা মাসগুলো লেখা হয় না (`last_made` = গতকাল; আজ তার দিন হলে আজ লেখা হয়) |
| `repeats/<id>/skip/` (`card_repeat_skip`) | POST: missed দিনটা বাদ (`last_made` = সেই দিন) |
| `repeats/<id>/delete/` (`card_repeat_delete`) | POST, নিশ্চিত করে; Recently deleted-এ যায়। আগে লেখা এন্ট্রিগুলো কার্ডে থাকে (`repeat` → null) |

`RepeatForm`: টাকা **বা** ডলার (ডলার শুধু ডুয়াল-কারেন্সি কার্ডে; দুটো একসাথে নয়), অ্যাড-অন কার্ড সেই কার্ডেরই হতে হবে, `start` এক বছর আগে থেকে এক বছর পরের মধ্যে। `start` বদলালে (আর তখনও কিছু লেখা না হলে) `last_made` মুছে যায়।

রেকর্ডের সারিতে "every month" ট্যাগ; এন্ট্রির পাতায় "Repeats" → `card_repeats`।

## ৩. সংক্ষেপে মাস ([summary.py](../../apps/cards/summary.py))

### হিসাব (`month_summary(user, month, today)`)

`MonthSummary`: `month`, `end` (শেষ দিন, বা চলতি মাসে আজ), `so_far`, `cards` (`CardMonth`: কার্ড, ধরন অনুযায়ী, মোট, সেই মাসে পরিশোধ), `by_cat` (সব কার্ড), `total`, `before` (আগের পুরো মাস; চলতি মাসে আগের মাসের একই দিনগুলো), `change` (%), `caps` (আগের মাসে `CapRow` coming ছাড়া; চলতি মাসে `card_cap_rows`), `family` (সেই মাসের `statement`-গুলো), `owing` (আজ পর্যন্ত কার কাছে বাকি — `watch.owing`), `repeats` (চালু নিয়মিত কেনাকাটা), `paid`, `headline` ("৳9,000 on your cards in November — 80% more than October. Most on Groceries (৳6,000).")।

গোনা `cat_sums` দিয়ে — প্রবণতা আর সীমার মতোই (`spend` + `merchant` + `charge` − `refund`, ভাগসহ)।

### পাতা (`summary/`, `card_summary`)

`?month=YYYY-MM` (ভবিষ্যৎ মাস হলে চলতি মাস)। না দিলে মাসের ১–১০ তারিখে আগের মাস, পরে চলতি মাস (`default_month`)। আগের/পরের মাসের বোতাম (প্রথম এন্ট্রির মাস থেকে এ মাস)। অংশ: মোট ও পরিবর্তন, headline, পরিশোধ / সীমার মধ্যে / পরিবারের কাছে বাকি / প্রতি মাসের নিয়মিত খরচ; প্রতিটি কার্ড ধরন অনুযায়ী (bar); সীমা কেমন গেল; পরিবারের অ্যাড-অন কার্ড (মেটানো / বাকি, মাসের হিসাবের লিংক); কার কাছে বাকি (হোয়াটসঅ্যাপ বোতাম); নিয়মিত কেনাকাটা।

### ইমেইল (`email.send_summary`)

- মাসের ১–১০ তারিখে (`EMAIL_BY_DAY`), আগের মাসের, **একবার**: key `summary:YYYY-MM` `UserProfile.card_alerts_sent`-এ।
- ইমেইল সতর্কতা চালু থাকলেই (`card_alerts`) — একই সুইচ। আগের মাসে কিছু না থাকলে যায় না।
- দিনের প্রথম পাতার পরে (`_after`: আগে `make_due`, তারপর সতর্কতা, তারপর সারাংশ) আর `send_card_alerts` কমান্ডে।
- বিষয়: "Your cards in November: ৳9,000 spent"। টেমপ্লেট `cards/email/summary.html` / `.txt`: মোট, headline, প্রতিটি কার্ড ধরন অনুযায়ী, সীমা, পরিবার ও কার কাছে বাকি (হোয়াটসঅ্যাপ লিংক), নিয়মিত কেনাকাটা, "See the whole month"।

## ব্যাকআপ

`CardSplit`, `CardRepeat`, `CardEntry.repeat` — সবই schema-only (মাইগ্রেশন `0013_repeats_splits`), ব্যাকআপ/ইমপোর্টে নিজে থেকেই আসে (`apps/core/tests/test_backup_coverage.py`)।

## টেস্ট

[apps/cards/tests/test_split_repeat_summary.py](../../apps/cards/tests/test_split_repeat_summary.py) — ভাগ (সেভ, সব হিসাবে গোনা, ভুল ভাগ, এডিট, Record again), নিয়মিত কেনাকাটা (দিন, আগের মাস, জায়গা না থাকা, হাতে লেখা, বাদ, বন্ধ/চালু, সীমায় coming, পাতা, ডলারে), সংক্ষেপে মাস (হিসাব, পাতা, মাসে একবার ইমেইল)।
