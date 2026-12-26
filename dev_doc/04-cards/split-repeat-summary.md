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
- **টাকা ফেরতও ভাগ হয়** (`refund`-এ একই `splits` ঘর ও বাক্স): কেনাকাটার পাতায় "Money back for this" → `record/refund/?refund_of=<id>` — একই কার্ড, কে, ধরন, অংশ ও টাকা ("Back: …" নোট) ভরা থাকে; টাকা কমালে মূল অংশ কমে। প্রতিটি অংশ নিজের ধরন থেকে বিয়োগ হয় (`_signed`)।
- রেকর্ড পাতার `?category=` ফিল্টারে সেই ধরনের অংশ থাকা ভাগ করা কেনাকাটাও আসে; ফিল্টারের তালিকায় অংশের ধরনও।

## ২. নিয়মিত কেনাকাটা (`CardRepeat`, [repeats.py](../../apps/cards/repeats.py))

### ডেটা

`CardRepeat`: `card` (CASCADE, related "repeats"), `name` ("What is it?"), `account` ("Which account?" — একই সার্ভিস একাধিক লগইনের জন্য: "Office", "rafi@…"; ফাঁকা চলে), `amount` **বা** `usd` (একটাই), `day` (১–৩১; ছোট মাসে ৩১ মানে শেষ দিন), `every` ("How often": ১/৩/৬/১২ মাস, `REPEAT_EVERY`; `start`-এর মাস থেকে গোনা), `category`, `holder` (অ্যাড-অন কার্ড, ঐচ্ছিক), `start` ("From"), `trial_until` ("Free trial until"), `until` ("Stop after": শেষ যেদিন কাটা হবে), `yearly_price` ("Yearly price, if they sell one" — নিজের মুদ্রায়), `checked_on` (শেষ কবে "এখনো ব্যবহার করি" বলেছেন), `share_with` (M2M → `AddonCard`, ফ্যামিলি প্ল্যান) ও `share_me` ("I pay a part too"), `manage_url` ("Where to cancel it" — সার্ভিসের বাতিল/বদলানোর পাতার লিংক, ঐচ্ছিক), `day_fixed` (সার্ভিস বিলিংয়ের তারিখ বদলাতে দেয় না — "Can't change it"), `hold_until` ("Back on" — নির্দিষ্ট সময়ের বিরতি শেষে যেদিন আবার লেখা হবে; নিচে "কিছুদিনের বিরতি"), `last_made` (শেষ যে দিনটা সামলানো হয়েছে), `missed_on` (যে দিনটা লেখা যায়নি), `is_active` ("Still paying"), `created_at`।

`CardEntry.repeat` → `CardRepeat` (SET_NULL, related "entries"): কোন নিয়মিত কেনাকাটা থেকে এসেছে। `CardEntry.on_statement` ("On the bank's statement"): বিল মেলানোর সময় ব্যাংকের স্টেটমেন্টে দেখে টিক দেওয়া — নিচে "ব্যাংকের স্টেটমেন্টে টিক"।

`RepeatPart`: `repeat` (CASCADE, related "parts"), `addon` (CASCADE, related "repeat_parts"), `percent` (০.০১–১০০); (`repeat`, `addon`) একবারই (`repeat_part_once`)। ফ্যামিলি প্ল্যান শতাংশে ভাগ হলে প্রত্যেকের শতাংশ; না থাকলে সমান ভাগ।

`PlanAnswer`: `repeat` (CASCADE, related "answers"), `addon` (CASCADE, related "plan_answers"), `uses` ("Still uses it"), `on`; (`repeat`, `addon`) একবারই (`plan_answer_once`) — শুধু শেষ উত্তর।

`CardRepeat.label`: নাম, account থাকলে "Claude Pro — Office"। এন্ট্রির নোট, message, সতর্কতা, নিশ্চিত করার প্রশ্ন, সারাংশ (পাতা ও ইমেইল) সবখানে `label`।

### আপনার হয়ে লেখা (`make_due(user, today)`)

- `due_days(rep, today)`: `start` (বা `last_made`-এর পরের দিন) থেকে আজ পর্যন্ত যে মাসে কাটা হয় (`charged_on`: `in_cycle` — `every` মাস পরপর, `start` থেকে নয় আগে, `until`-এর পরে নয়) সেই মাসের তার দিন; একবারে সর্বোচ্চ ১২টি (`CATCH_UP`)। আগের `start` দিলে আগের মাসগুলোও লেখা হয়। `next_day` একই নিয়মে (`until`-এর পরে হলে None)।
- `per_month(rep)`: মাসে কত, ছড়িয়ে (বছরে ৳24,000 → মাসে ৳2,000) — পাতার "Every month" মোট, "More than one account", সংক্ষেপে মাসের "Repeats each month" এটা দিয়ে। এ মাসে বাকি (`coming`) আসল কাটা টাকা।
- প্রতিটি দিনের জন্য **আগে দাবি** (`UPDATE … WHERE last_made = আগের মান`) — দুটি পাতা একসাথে খুললেও দুবার লেখা হয় না (SQLite-এ আগে write)।
- লেখা হয় সাধারণ কেনাকাটার ফর্ম দিয়ে (`make_one` → `EntryForm`), তাই **limit যাচাই একই** (শিথিল করা হয়নি), ডলারের যাচাই ও ব্যাংকের ফি-ও। নোট = `label`।
- নিজের দিনে জায়গা না থাকলে আর সেই দিন আজকের আগে হলে **আজকের তারিখে** চেষ্টা করে (নোট "Netflix (due 5 Dec)")। তাও না হলে: `last_made` আগের মতো, `missed_on` = সেই দিন; সতর্কতা আর পাতায় "Record it" / "Skip this month"। পরের বার পাতা খুললে আবার চেষ্টা করে (জায়গা হলে নিজেই লেখা হয়); message শুধু প্রথমবার (`new_miss`)।
- কোথায় চলে: ড্যাশবোর্ড, কার্ডের পাতা, রেকর্ড, ধরনের পাতা, নিয়মিত কেনাকাটার পাতা, সংক্ষেপে মাস (`views._make_repeats` → message "Entered for you: Netflix, ৳1,200 on EBL Visa (5 Dec)."); দিনের প্রথম পাতার পরে ইমেইলের আগে (`email._after`); `send_card_alerts` কমান্ডে।
- বন্ধ কার্ড বা বন্ধ (`is_active=False`) নিয়মিত কেনাকাটা লেখা হয় না।
- **ব্লক করা কার্ডে** (`card.lost_on`, সেই দিন বা পরে) লেখা হয় না: `missed_on` হয়, সতর্কতায় বলে কার্ড ব্লক। নতুন কার্ড এলে বা কার্ড পাওয়া গেলে নিজে থেকে লেখা হয়। ততদিন `coming`, `before_bill`, `coming_charges` আর `renewals`-এও আসে না। দেখুন [looking-after-a-card.md](looking-after-a-card.md)।
- শেষে `end_due`: `until` দেওয়া, চালু, missed নয়, আর পরের কাটার দিন (`cutoff`) আজ বা আগে → নিজেই থামে (`is_active=False`, conditional update); `Made.ended` → message "… has stopped, as you set — it's paused now. Make sure it's cancelled with the provider too."।

### ফ্রি ট্রায়াল (`trial_until`)

- ফর্মে "Free trial, or going to cancel it?" (`<details class="rp-opts">`, কিছু দেওয়া থাকলে বা ভুল হলে খোলা)। `trial_until` দিলে `start` = সেই দিন (আগে কিছু লেখা হয় না), দিন না দিলে `day` = ট্রায়ালের দিন। পার হয়ে যাওয়া দিন (নতুন বা বদলানো হলে) নেয় না।
- **সব ট্রায়াল এক জায়গায়** (`repeats.trials(reps, today)` → `[Trial]`, যেটা আগে শেষ সেটা আগে): চালু, চালু কার্ডে, `trial_until` ≥ আজ। পাতার উপরে `#rp-trials` অংশ — "2 free trials", "If you keep them all, that's ৳X a month more." (`per_month`-এর যোগফল, পূর্ণ টাকায়)। প্রতিটিতে "Your free … ends Fri, 18 Dec" (আজ হলে "ends today"), "Then $20 (every month) on EBL Visa · first charge 18 Dec", ডানে "4 days left" (≤৫ দিন — `TRIAL_DAYS` — হলে হলুদ), কতটা গেছে তার bar (`Trial.pct`: যোগ করার দিন `created_at` থেকে শেষ দিন পর্যন্ত), আর "Keep it" (`trial_until` মুছে, যথারীতি লেখা হয়) / "I cancelled it" (নিশ্চিত করে, থামায়) / "How to cancel" (লিংক থাকলে)। আগের মতো শুধু ≤৫ দিনের callout আর নেই — সব ট্রায়াল সবসময় দেখা যায়।
- সারিতে "Free until 18 Dec" চিপ। সতর্কতা `trial:<id>:<date>` (warn, ইমেইলেও) "Your free … ends in 4 days (…)"। ড্যাশবোর্ডের "Subscriptions" টাইলে "2 free trials"।

- **ট্রায়াল শেষে টাকা কাটা শুরু:** ট্রায়ালের দিন বা তার পরে প্রথম কেনাকাটা লেখা হলে একবার `paidnow:<id>:<দিন>` (info): "ChatGPT Pro is paid now: $20" — বোতাম "Keep or cancel"।

### মাসে মাসে (`repeats.by_month`, `_months_chart.html`, ২৫ ডিসেম্বর ২০২৬)

Repeating purchases পাতার উপরে শেষ ১২ মাসের বার: **Subscriptions** (টাকায়, সাবস্ক্রিপশন অনুযায়ী) আর **Dollars** (ডলারে, কার্ড অনুযায়ী, refund বাদ)। কোনো মাসে চাপ দিলে তাতে কী ছিল দেখায়; ৬টার বেশি হলে বাকিগুলো "Others"। কিছু না থাকলে chart আসে না।

### কিছুদিনের বিরতি (`hold_until`, `repeats/<id>/hold/`)

জিম বা অন্য মেম্বারশিপ কয়েক মাস বন্ধ রাখলে — "Pause for 2 months", তারপর নিজে থেকেই আবার চালু।

- সারির "Pause" এখন একটা মেনু (`menu-wrap`): "Take a break — back on by itself" → "For 1 / 2 / 3 / 6 months" (`HOLD_MONTHS`), প্রতিটির পাশে "back 28 Feb"; নিচে "Until I resume it" (আগের মতো পুরো থামানো, `card_repeat_pause`)। প্রতিটা নিশ্চিত করে (plain): "Pause Gym for 2 months? It isn't entered from 28 Dec, and it's back on by itself on 28 Feb 2027. Put it on hold with the provider too." — হ্যাঁ বোতামের লেখা "Pause for 2 months" (`data-confirm-ok`)।
- `hold_plan(rep, today, months)` → (বাদ যাওয়া দিনগুলো, ফেরার দিন): শুধু প্রতি মাসেরটা (`every` = ১), চালু, missed নয়; `next_day` থেকে পরের `months + 1`টা কাটার দিন (`upcoming`) — থামানোর তারিখের আগে শেষ হলে None (মেনুতে সেই অপশন নেই)।
- `hold(rep, today, months)`: `last_made` = শেষ বাদ যাওয়া দিন (তাই `due_days`/`coming`/ক্যালেন্ডার সেগুলো ধরে না — "Skip next"-এর মতোই), `hold_until` = ফেরার দিন। ফেরার দিনে কিছু করতে হয় না: যথারীতি লেখা হয়। `on_hold(rep, today)`: চালু, `hold_until` > আজ, `last_made` < `hold_until`।
- বিরতিতে সারিতে "On a break until 28 Feb" চিপ (info রঙ), "Not entered while it's on a break. Back on by itself: Sun, 28 Feb."; "Skip next" নেই; বোতাম "Back on now" (POST `action=end`, নিশ্চিত করে: `end_hold` — `last_made` আজকের আগে নামিয়ে, `hold_until` মুছে; message "Gym is back on now. Next: 28 Dec.") আর "Longer" মেনু ("A longer break" — ফেরার দিন থেকে আরও N মাস)। ফোনে "Longer" লেখা লুকানো, শুধু আইকন।
- পুরো থামানো বা আবার চালু করলে (`_set_on`) বিরতি শেষ: `hold_until` মোছে, বিরতির জন্য সামনে সরানো `last_made` গতকালে নামে — আবার চালু মানে এখন থেকেই।
- ভুল মাস (`5`) বা বছরে একবারেরটা → "Gym can't take a break like that — pause it instead.", কিছু বদলায় না।
- সতর্কতা `back:<id>:<ফেরার দিন>` (info), ফেরার ≤৫ দিন আগে (`BACK_DAYS`): "Gym starts again in 3 days (Thu, 28 Jan)" — "Its break ends: ৳2,500 is entered on EBL Visa again from 28 Jan. Still on hold with the provider? Pause it longer." বোতাম "Pause it longer" → সারি। সতর্কতা থেকেই "1 / 2 / 3 / 6 more months" চাপা যায় (২৫ ডিসেম্বর ২০২৬)।
- ড্যাশবোর্ডের টাইলে "1 on a break"। "Every month" মোট বিরতিতেও ধরে (চুক্তিটা আছে)।

### থামানোর তারিখ (`until`, `cutoff`)

- `cutoff(rep)`: `until`-এর পরে যেদিন আবার কাটা হতো — তার আগে সার্ভিসের কাছে বাতিল করতে হবে।
- সারিতে "Ends 30 Nov" চিপ, "Last one on or before …, then it stops by itself."; cutoff ≤৭ দিন (`STOP_DAYS`) হলে "Cancel it with the provider before … — or it's charged again."। সতর্কতা `stop:<id>:<cutoff>` (warn) "Cancel … with the provider in 6 days (…)"।
- থামার পরে আবার চালু করলে (`_set_on`) পার হয়ে যাওয়া `until` মুছে যায় ("The stop date you set is gone."), নইলে সাথে সাথে আবার থামত।

### হাতে লেখা (missed)

`cards/record/spend/?repeat=<id>`: ফর্মে কার্ড, টাকা/ডলার, ধরন, কে, নোট "Netflix (due 5 Dec)", তারিখ **আজ** (নিজের দিনে জায়গা ছিল না)। সেভ হলে `entry.repeat` বসে, `missed_on` মুছে `last_made` = বাদ পড়া দিন — পরের দিনগুলো আবার নিজে লেখা হয়।

### আসার আগেই সীমায় (`coming`, `CapRow.coming`)

- `coming(user, today, holder=False)`: এ মাসে এখনো আসেনি এমন নিয়মিত কেনাকাটা `[(rep, দিন)]` (missed-গুলো বাদ — ওগুলো আপনার অপেক্ষায়)। `coming_by_cat` → {ধরন: টাকা}; টাকা = `amount`, ডলারে হলে `usd × কার্ডের রেট × (১ + ডলার ফি%)` (`taka()`)।
- `CapRow.coming`: নিজের সীমা (`card_cap_rows`) আর অ্যাড-অন কার্ডের ধরনের সীমায় (`cap_rows`, শুধু তাঁর `holder` হলে)। `after` = spent + coming; `tone`: পার হলে `critical`, ≥৮০% **বা** coming মিলে পার হলে `warn`। `cat_cap_text` যোগ করে "৳1,500 more is coming from repeating purchases — that takes it ৳500 over." বা "৳… of that is already promised to repeating purchases."।
- সতর্কতা: ৮০%-এর নিচে কিন্তু coming মিলে পার → key `cap:<id>:<YYYY-MM>:coming` (info) "Repeating purchases will take your … cap over this month"।
- ড্যাশবোর্ডে "Every month" কার্ড: এ মাসে বাকি থাকা (প্রথম ৪টি, দিন ও টাকা), আর "Your month in short" ও "Repeating purchases" লিংক।
- ড্যাশবোর্ডের উপরের টাইলগুলোর শেষে **"Subscriptions"** (`views._subs_tile`, চালু কার্ডের চালু নিয়মিত কেনাকাটা থাকলে): "৳41,683 a month" (`per_month`-এর যোগফল, পূর্ণ টাকায়), নিচে "10 repeating purchases · 2 free trials · 1 on a break"; পুরো টাইল চাপলে `card_repeats` (`.stat-a::after` প্রসারিত লিংক)। পাঁচটা টাইল হলে বড় পর্দায় ৩ + ২ সারিতে।
- ঠিক করা ভুল: ড্যাশবোর্ডের context-এ `"coming"` দুবার ছিল — পরেরটা (এ মাসের নিয়মিত কেনাকাটার তালিকা) প্রথমটা (বিল না থাকলে পরের বিলের কার্ড) ঢেকে দিত, ফলে "Next bill, so far" টাইল খালি দেখাত। প্রথমটা এখন `next_bill`।

### বিলের দিনের আগে আসা (`before_bill`, `Coming`)

`before_bill(card, today, end, reps=None)` → `[Coming(rep, day, amount)]`: আজ থেকে `end` (পরের বিলের শেষ দিন) পর্যন্ত এই কার্ডে যেগুলো এখনো কাটেনি। কার্ডের সুস্থ ব্যবহারের হিসাব (`CardState.coming`, `to_healthy`) আর pay plan-এর বিল-দিন এটা ব্যবহার করে — দেখুন [কার্ডের সুস্থ ব্যবহার](healthy-use.md)।

### পাতা ও URL

| URL | কাজ |
|---|---|
| `repeats/` (`card_repeats`) | তালিকা (প্রতি মাসে মোট, এ মাসে বাকি, missed-এর callout), যোগ করার ফর্ম (`RepeatForm`); "AI tools" (Claude Pro $20, Claude Max $100, ChatGPT Plus $20, ChatGPT Pro $200, Gemini (Google AI Pro) $19.99 — `repeats.AI_PRESETS`, সাধারণ দাম; ডলার-অংশওয়ালা প্রথম কার্ড আর নামে "subscri"/"সাবস্ক্রিপশন" থাকা ধরন বেছে দেয়; ডলার-অংশের কার্ড না থাকলে দাম ছাড়া শুধু নাম) আর "Others" (Netflix, YouTube Premium, Spotify, Mobile package…)। GET `?name=&account=&card=&amount=&usd=&day=&category=&holder=&start=` দিয়ে ফর্ম ভরা যায়; `?copy=<id>` = **আরেকটি অ্যাকাউন্ট** (account ছাড়া বাকি সব সেটা থেকে, account-এ ফোকাস, "Another account of …") |
| `repeats/<id>/` (`card_repeat_edit`) | একই পাতা, বদলানোর ফর্ম |
| `repeats/<id>/pause/` (`card_repeat_pause`) | POST, নিশ্চিত করে ("Pause …? It won't be entered from now on…"): থামানো / আবার চালু ("Resume"; নিশ্চিত করে)। চালু করলে থামানো মাসগুলো লেখা হয় না (`last_made` = গতকাল; আজ তার দিন হলে আজ লেখা হয়)। `next` থাকলে সেখানে ফেরে (বিল মেলানোর পাতা থেকে) |
| `repeats/<id>/skip/` (`card_repeat_skip`) | POST: missed থাকলে সেই দিনটা বাদ (`last_made` = সেই দিন); নইলে **পরেরটা বাদ** ("Skip next", নিশ্চিত করে, কবে আবার আসবে বলে) — `last_made` = পরের দিন |
| `repeats/<id>/price/` (`card_repeat_price`) | POST: দাম বদলেছে — শেষ কেনাকাটার টাকা (ডলারে হলে ডলার) এখন থেকে |
| `repeats/not/` (`card_repeat_not`) | POST (`key`, `name`): "Not monthly" — প্রস্তাবটা আর দেখাবে না (`UserProfile.card_not_repeats`, শেষ ৩০০টি) |
| `repeats/all/` (`card_repeat_group`) | POST (`key` = `key_of(name)`, `action` = pause/resume): একটি সার্ভিসের সব অ্যাকাউন্ট একসাথে থামানো / চালু ("Pause all 3 ChatGPT Plus accounts?" — নিশ্চিত করে)। `offline.SKIP_NAMES`-এ |
| `repeats/<id>/hold/` (`card_repeat_hold`) | POST `months` (১/২/৩/৬) = নির্দিষ্ট সময়ের বিরতি, বা `action=end` = এখনই আবার চালু (উপরে "কিছুদিনের বিরতি") |
| `repeats/<id>/trial/` (`card_repeat_trial`) | POST `action` = keep / cancel: ট্রায়াল রাখা (`trial_until` মুছে) বা বাতিল (থামানো) |
| `repeats/<id>/move/` (`card_repeat_move`) | POST `card`: অন্য কার্ডে নেওয়া (নিজের, চালু; ডলারেরটা শুধু ডলার-অংশের কার্ডে; সেখানে একই নাম+account থাকলে না)। অ্যাড-অন কার্ড আগের কার্ডের হলে `holder` মুছে যায়। message বলে সার্ভিসের বিলিং সেটিংসেও কার্ড বদলাতে |
| `repeats/<id>/delete/` (`card_repeat_delete`) | POST, নিশ্চিত করে (আগে কয়টি লেখা হয়েছে তা বলে); Recently deleted-এ যায়। আগে লেখা এন্ট্রিগুলো কার্ডে থাকে (`repeat` → null) |

`RepeatForm`: টাকা **বা** ডলার (ডলার শুধু ডুয়াল-কারেন্সি কার্ডে; দুটো একসাথে নয়), অ্যাড-অন কার্ড সেই কার্ডেরই হতে হবে, `start` এক বছর আগে থেকে এক বছর পরের মধ্যে — শুধু নতুন হলে বা `start` বদলালে (সংরক্ষিত মানের সাথে তুলনা; পুরোনোটা বদলানো যায়), `until` ≥ `start`, `every` খালি = প্রতি মাসে, `day` খালি চলে শুধু ট্রায়াল দিলে ("Which day of the month does the bank charge it?")। `start` বদলালে (আর তখনও কিছু লেখা না হলে) `last_made` মুছে যায়।

রেকর্ডের সারিতে "every month" ট্যাগ; এন্ট্রির পাতায় "Repeats" → `card_repeats`। নিয়মিত কেনাকাটা থেকে না আসা কেনাকাটার পাতায় "Repeat every month" → ফর্ম ভরা (নাম, কার্ড, টাকা, তারিখ, ধরন, কে; এ মাসের হলে "From" = পরের মাসের ১ তারিখ, যাতে দুবার না হয়)।

### একাধিক অ্যাকাউন্ট (Claude, ChatGPT, Gemini — অফিস আর বাসার)

- প্রতিটি অ্যাকাউন্ট আলাদা `CardRepeat` (নিজের কার্ড, দিন, দাম); সারিতে account-এর চিপ (`.rp-acct`), আর "Add another account" (`?copy=<id>#add`)। ফর্মের account বাক্সে আগে ব্যবহার করা নাম (`<datalist id="rp-accounts">`)।
- **একই জিনিস দুবার** (`RepeatForm.clean`): একই কার্ডে একই নাম (`repeats.key_of` = `norm_note`) আর একই account (বড়/ছোট হাতের অক্ষর এক) থাকলে ভুল — account ফাঁকা হলে "If this is another account, say which one under “Which account?”"; থামানোটা হলে "you can resume it instead"।
- **"More than one account"** (`repeats.groups`): সক্রিয় কার্ডের, একই নামের ২+টি (থামানোগুলোও) → "Claude Pro · 3 accounts", account-এর চিপ (থামানোটা "· paused", "1 not named"), চালুগুলোর মাসে (সব ডলারে হলে ডলারে, ≈ টাকা) আর বছরে, "2 still paying"; বোতাম "Pause all" (কোনোটা চালু থাকলে) / "Resume all" (সব থামানো হলে) → `card_repeat_group`।
- সারাংশে "That's ৳… a year." আর ডলারে কত ("$… a month of it is in dollars — $… a year.")।

### ফ্যামিলি প্ল্যান (`share_with`, `CardShare`)

ফর্মে (অ্যাড-অন কার্ড থাকলে) "A family plan?" — নামের পিল টিক দিয়ে (`.rp-who`), তারপর "Equal parts" / "By percentage" (`share_how`, কেউ টিক থাকলে দেখায়)।

- **সমান ভাগে**: "I pay a part too" (`share_me`) — দিলে আপনিও একটা ভাগ। সারিতে "Family plan with Abba, Rina · ৳400 each"।
- **শতাংশে**: টিক দেওয়া প্রত্যেকের বাক্স `pct_<addon id>` (১–১০০); নিচে চলতে চলতে "You pay the rest: 25%" (Alpine `rpShare`; ১০০ পার হলে "More than all of it")। `RepeatForm._clean_share`: খালি/ভুল → "Put Rina's part, from 1 to 100%."; মোট > ১০০ → "Their parts come to 110% — more than all of it."; `share_me` = মোট < ১০০। `_save_parts` আগেরগুলো মুছে নতুন `RepeatPart`; "Equal parts"-এ ফিরলে সব মুছে যায়। সারিতে "Family plan: Abba ৳600 50% · Rina ৳300 25% · you ৳300 25%"।
- **যিনি ব্যবহার করেন (`holder`) তিনি পুরোটা দেন** (তাঁর হিসাবে পুরো কেনাকাটাটাই ওঠে), তাই অন্যদের সাথে ভাগ চলে না: "Abba pays all of it — it's on their statement. To share it, set “Who uses it?” to “Me”." (শুধু তাঁকেই টিক দিলে চুপচাপ বাদ)। `share_plan` এমনটায় `[]` দেয় — আগে ভাগ ধরে দুবার হিসাব হতো।
- `repeats.share_plan(rep)` → `[Part(addon, pct)]` (ওঁরা, তারপর আপনি `addon=None` — শতাংশে হলে বাকিটা, সমানে হলে `100/n`); `share_amounts(rep, amount)` → `[(Part, টাকা)]`, আপনার ভাগ = অঙ্ক − ওঁদের (যাতে মোট ঠিক মেলে: ৳1,000 তিনজনে = 333.33 + 333.33 + 333.34); `by_pct(rep)`।
- লেখার সময় `share_entry` ওঁদের ভাগ (`CardShare`) বানায় — বিস্তারিত [fees-limit-addons.md](fees-limit-addons.md)-এর "ফ্যামিলি প্ল্যানে ভাগ"। কেনাকাটার পাতায় "You" = অঙ্ক − ওঁদের ভাগ (৳১-এর কম হলে দেখায় না)।

### ফ্যামিলি প্ল্যান এখনো ব্যবহার হয়? (`PlanAnswer`, `plans/<token>/`)

- **লিংক** (`repeats.ask_token(addon)`): `django.core.signing` (salt `cards.family-plans`) দিয়ে সই করা addon id, `ASK_LINK_DAYS` = ১২০ দিন চলে; ডাটাবেসে কিছু রাখা হয় না (ব্যাকআপে টোকেনের ঝামেলা নেই; restore-এর পরে পুরোনো লিংক চলে না)। `addon_from(token)` → চালু অ্যাড-অন কার্ড (চালু কার্ডে), নইলে None।
- **পাতা** `plans/<token>/` (`card_plan_ask`, `views.plan_ask_view`) — **সাইন-ইন ছাড়া**, নিজের ছোট টেমপ্লেট `cards/plan_ask.html` (অ্যাপের মেনু নেই, `noindex`)। "Hi Rina!", প্রতিটি প্ল্যান (`plans_of(addon)`: চালু, তাঁর ভাগ আছে — `holder` থাকলে ফ্যামিলি প্ল্যান নয়) আর "Your part: ৳275 a month", আগের উত্তর, "Yes, I use it" / "Not any more" (POST `rep`, `uses` = yes/no → `repeats.answer`, আগে লেখে — SQLite; শুধু তাঁর প্ল্যান চলে)। তারপর `?said=` দিয়ে ফিরে "Thank you — noted…"। ভুল/পুরোনো লিংক → 404 "This link doesn't work any more"।
- `X-Robots-Tag: noindex, nofollow`, `Referrer-Policy: same-origin` — **`no-referrer` নয়**: তাতে ব্রাউজার ফর্মে `Origin: null` পাঠায় আর CSRF আটকে দেয় (টেস্টে ধরা)।
- **আপনার দিকে** — নিয়মিত কেনাকাটার পাতায় "Family plans — still used?" (`#rp-family`, `family_plans` → `PlanRow`/`Member`): প্রতিজনের অবস্থা "Abba uses it · 2 Dec" (৯১ দিনের মধ্যে হ্যাঁ, `ASK_DAYS`), "Rina: not any more", "not asked lately"; কেউ সম্প্রতি হ্যাঁ না বললে "Not confirmed lately"। "না" বললে "Take Rina off" (নিশ্চিত করে) / "Keep them on" → POST `repeats/<id>/member/` (`card_repeat_member`, `addon`, `action` = off/keep): off হলে `share_with` থেকে বাদ, তাঁর `RepeatPart` মুছে; দুটোতেই উত্তর মুছে যায়। নিচে "Ask them on WhatsApp" — প্রত্যেকের জন্য লেখা বার্তা (`ask_text`) আর তাঁর লিংক (`_plan_asks`, নম্বর থাকলে সেই নম্বরে)।
- পরিবারের সদস্যের মাসিক হিসাবের শেয়ার/WhatsApp লেখায়ও (`addon_statement_view`) শেষে সেই প্রশ্ন আর লিংক।
- সতর্কতা `planno:<rep>:<addon>:<দিন>` (info, ইমেইলেও): "Rina doesn't use Netflix any more" → "Have a look"।

### একই দামে পরিশোধের বেশি সময় (`better_days`, `repeats/<id>/day/`)

- কার্ডের বিল বন্ধের ঠিক পরের দিনে কাটা হলে পরিশোধে সবচেয়ে বেশি সময় (`best_date`: `cutoff(bill_on)` + ১, ২৮-এর বেশি হলে পরের মাসের ১ তারিখ)। চালু, ট্রায়ালে নয়, missed নয়, `day_fixed` নয় এমনটার পরের কাটায় এখন < ৩০ দিন (`SHORT_PAY`) আর সেই দিনে ≥ ১৪ দিন বেশি (`DAY_GAIN`) → `DayTip` (বেশি লাভ আগে, ৩টি পর্যন্ত)।
- পাতায় "More time to pay, same price" (`#rp-days`): "+23", "Day 28 on EBL Visa now: 28 days to pay. On day 5: 51 days.", "Its billing settings" (`cancel_link`), "Moved it to day 5" (নিশ্চিত করে) আর "Can't change it"।
- POST `repeats/<id>/day/` (`card_repeat_day`): `day` → `move_day` (নতুন দিন, `last_made` = আজ বা আগেরটা — যাতে এ মাসে দুবার না হয়, আর পার হওয়া দিন না লেখে; পরেরটা আজকের পরের সেই দিন); `action=fixed` → `day_fixed` = True (আর প্রস্তাব নয়)।

### বছরে/৬ মাসে একবারেরটা নবায়নের আগে (`renewals`)

- `every` ≥ ৬, চালু, ট্রায়ালে নয়, পরের কাটা ১৪ দিনের মধ্যে (`RENEW_DAYS`), তার আগে থামানোর তারিখ নেই → পাতায় callout "Domain renewal renews on Sun, 27 Dec" ("How to cancel", "I cancelled it" = থামানো, নিশ্চিত করে), সারিতে "Renews 27 Dec"।
- সতর্কতা `renew:<id>:<দিন>` (info, ইমেইলেও): "Claude Pro renews in 8 days (Tue, 22 Dec): ৳24,000" — বোতাম বাতিলের লিংক (বাইরের পাতা) বা না থাকলে পাতায়।
- ফোনের ক্যালেন্ডারে এমন কাটায় ১৪ দিন আগে মনে করানো (`-P14D`) আর বিবরণে বাতিলের লিংক।

### দাম বদলালে সতর্কতা (`price:`)

শেষ কেনাকাটার দাম নিয়মিত কেনাকাটার দামের থেকে আলাদা (`new_price`) আর সেটা ৪০ দিনের মধ্যে (`alerts.PRICE_DAYS`) → `price:<rep>:<entry>` (info, ইমেইলেও): "Netflix costs more now: ৳1,200" / "costs less now", "It's set at ৳1,100, but the one on 5 Dec was ৳1,200…" → "Use the new price" (সারিতে নিয়ে যায়, যেখানে "Use ৳1,200 from now on" বোতাম)। দাম ধরলে সতর্কতা চলে যায়।

### কার সাবস্ক্রিপশনে কত (`per_person`, `cards/_people.html`)

"Subscriptions, person by person" — নিয়মিত কেনাকাটার পাতায় (ফ্যামিলির কেউ থাকলে) আর পরিবারের বছরের পাতায় (`card_family`)। চালু, চালু কার্ডের প্রতিটির বছরের টাকা (`per_month × 12`): `holder` থাকলে পুরোটা তাঁর ("all of it"), ফ্যামিলি প্ল্যান হলে প্রত্যেকের ভাগ ("25% of it"), নইলে আপনার। `PersonCost` (`addon` বা None = "You"; `items`, `year`, `month`, `bar` = সবচেয়ে বেশির %): আপনি আগে, তারপর বেশি খরচ আগে। সারিতে বছরে ও মাসে, bar; চাপলে খোলে — প্রতিটি সাবস্ক্রিপশন ও তাঁর অংশ।

### এ বছরের দাম (`price_history`, `price_histories`)

- প্রতিটির জন্য তার কেনাকাটা (`kind` spend, `date` ≥ `start` — বছরে-একবারে বদলালে নতুন `start` থেকে নতুন করে; ডলারেরটা ডলারে তুলনা, টাকারটা টাকায়, অন্য মুদ্রায় লেখা বাদ): গত ৩৬৫ দিনের আগের শেষটা শুরু, তারপর প্রতিবার দাম বদলের ধাপ (`PriceStep`)। দুই বা বেশি ধাপ হলে `PriceHistory` (`first`, `last`, `up`, `pct`, `year_more` = বদল × ১২/every, টাকায়)। পাতা একবারে গত ৪০০ দিনের এন্ট্রি আনে।
- সারিতে "Price this year: ৳950 → ৳1,000 from May → ৳1,100 from Sep **+16%**" (বাড়লে হলুদ, কমলে সবুজ)।
- সারাংশে, চালুগুলোর কোনোটা বাড়লে: "2 went up this year: ৳2,400 more a year than before. Netflix +16%, …" (সারির লিংক)।

### কোথায় বাতিল করবেন (`cancel_link`, `CANCEL_LINKS`)

- `cancel_link(rep)` = নিজের `manage_url`, নইলে পরিচিত সার্ভিসের পাতা (`known_link`: নামের শব্দে মেলে — Netflix, YouTube, Spotify, Claude, ChatGPT/OpenAI, Gemini/Google AI/Google One, Microsoft 365, GitHub, Canva, Adobe, Dropbox, Zoom, LinkedIn, Apple/iCloud, Google Play; লিংকগুলো ডিসেম্বর ২০২৬-এ দেখা)। ফর্মের "Free trial, yearly price, or going to cancel it?"-এর ভেতরে "Where to cancel it"।
- "How to cancel" (নতুন ট্যাবে) দেখায়: "Still using these?"-এ "Not any more"-এর পাশে, ফ্রি ট্রায়াল শেষের callout-এ, আর "Cancel it with the provider before …" লাইনে। "Still using these?"-এ আরও: "Paid through your phone's app store? Cancel it there: Google Play · Apple" (`STORE_LINKS`)।

### ফোনের ক্যালেন্ডারে (`calendar.ics`)

`cards/calendar.ics`-এ বিলের তারিখের সাথে (`?only=bills` দিলে শুধু বিল) — `views._ics_repeats`:
- প্রতিটি কাটা, আগামী ১২ মাস (`repeats.coming_charges`: চালু, missed নয়, এখনো লেখা হয়নি, থামানোর তারিখের পরে নয়): "Netflix: ৳1,100 on EBL Visa", বিবরণে "It's on the bill of 5 Jan: pay by 25 Jan 2027."; মনে করানো ছাড়া। UID `rep-<id>-<YYYYMMDD>`।
- ফ্রি ট্রায়াল শেষের আগের দিন: "Free ChatGPT Plus ends tomorrow" (UID `rep-<id>-trial-…`), থামানোর তারিখ থাকলে পরের কাটার আগের দিন: "Cancel Gym with the provider" (`rep-<id>-stop-…`) — দুটোতেই ২ দিন আগে ও সেদিন সকালে মনে করানো, আর "Where to cancel it: <লিংক>"।
- সাবস্ক্রিপশনের ক্যালেন্ডার পাতায় "Add to my phone's calendar" আর তার ব্যাখ্যা।

### বছরে একবার দিয়ে বাঁচান (`savings`, `yearly_offer`)

- বছরের দাম = নিজের `yearly_price`, নইলে একই নামের অন্য অ্যাকাউন্টের বছরে-একবারের দাম (একই মুদ্রা) — "the price your other account pays"।
- মাসে/৩/৬ মাসে দেওয়া, চালু: এখন বছরে (`দাম × 12/every`) > বছরের দাম → "Pay yearly and save": "−16%", "$240 a year now · $200 paid yearly", "save $40" (≈ টাকা)।
- **"Switch to yearly"** (`repeats/<id>/yearly/`, `card_repeat_yearly`, POST, নিশ্চিত করে): `every` = 12, দাম = বছরের দাম, `start` = পরের কাটার দিন, `yearly_price` মুছে। missed বা পরের দিন না থাকলে কিছু করে না। message বলে সার্ভিসের কাছেও প্ল্যান বদলাতে।

### এখনো ব্যবহার করছেন? (`to_check`, `checked_on`)

- চালু, ট্রায়ালে নয়, আর `checked_on` (না থাকলে `start`/তৈরির দিনের পরেরটা) থেকে ≥৯১ দিন (`CHECK_DAYS`) → "Still using these?" (দামি আগে, ৪টি পর্যন্ত): "Yes" (`checked_on` = আজ, তিন মাস পরে আবার), "Not any more" (নিশ্চিত করে, থামায়), কয়েকটা হলে "I use them all"। URL `repeats/check/` (`card_repeat_check`, POST `rep` এক বা একাধিক, `action` yes/pause; `offline.SKIP_NAMES`-এ)।
- সতর্কতা কোয়ার্টারে একবার: key `check:YYYY-qN` (info) "Still using all your subscriptions?" → "Have a look"।

### সাবস্ক্রিপশনের ক্যালেন্ডার (`month_plan`, `repeats/calendar/`)

- URL `repeats/calendar/?month=YYYY-MM` (`card_repeats_calendar`), নিয়মিত কেনাকাটার পাতার উপরে "Calendar"। ১১ মাস আগে থেকে ১২ মাস পরে (`month_ok`), নইলে এ মাস।
- মাসের ঘর (রবি থেকে; শুক্র-শনি ছায়া): কাটার দিনে বিন্দু (ভরা = আসবে, ফাঁপা = লেখা হয়েছে; বড় পর্দায় টাকাও), কার্ডের বিলের দিনে "bill"। ঘরে চাপলে নিচের "Day by day"-এর সেই দিনে।
- প্রতিটি কাটা: কার্ড, "pay by 25 Dec — 23 days" (`services.due_for(bill_for(...))`; ৩০ দিনের কম হলে হলুদ)।
- **বিল বন্ধের ঠিক আগে** (`CalTip`): বিলের শেষ দিনের (`services.cutoff`) ৭ দিনের মধ্যে কাটা (`LATE_DAYS`) → "1 charged just before EBL Visa's bill closes": কত টাকা, এখন কত দিন পান, পরের দিন থেকে কাটা হলে কত দিন পেতেন।

### ডলার: কার্ডের ডলার সীমা আর বার্ষিক কোটা (`dollar_check`)

- এক কার্ডে সামনের ১২ মাসের যেকোনো এক মাসে ডলারের নিয়মিত কেনাকাটা (`peak`, বছরে একবারেরটা তার মাসে) > সেই কার্ডের `usd_limit` → callout "More dollars a month than … allows"। সাথে **এক ট্যাপে সরানো** (`Over.move`/`Over.to`, `_move`): সেই কার্ডের যেটা সরালে সীমায় আসে (তার মধ্যে সবচেয়ে ছোট; না হলে সবচেয়ে বড় যেটা অন্য কোথাও আঁটে) আর যে ডলার-কার্ডে তা আঁটে → "Move ChatGPT Pro ($200) to City Amex" (নিশ্চিত করে) → `card_repeat_move`।
- `UsdQuota` থাকলে: এ বছরে বাকি (`quota_state`) বনাম ৩১ ডিসেম্বর পর্যন্ত আর কতবার কাটা হবে (`times_left`: আজ থেকে, এখনো লেখা হয়নি এমন দিন; missed বাদ) × ডলার → "leaving $… for everything else", কম পড়লে warn "Your dollar quota won't last until the end of …" ("$… more than you have")। সাথে পুরো এক বছরে কোটার কত %।
- **ব্যাংকের ফি**: সামনের ১২ মাসে ডলারেরগুলোর ওপর ফি (`usd × কয়বার × কার্ডের রেট × usd_fee_rate%`) → সারাংশে "The bank's fee on the dollar ones adds ৳576 a year."। কম ফির ডলার-কার্ড থাকলে (`fee_card`, `fee_save`) "City Amex takes a lower fee on dollars (1%)… about ৳288 less a year — if it has the dollar room."।
- শুধু জানায়; কোনো যাচাই শিথিল বা কড়া করে না।

### দাম বদলালে (`new_price`, `price_text`)

নিয়মিত কেনাকাটার **শেষ** কেনাকাটার টাকা (ডলারেরটায় ডলার) তার ধরা টাকা থেকে আলাদা হলে (যেমন এডিট করে ৳1,100 → ৳1,250):
- এডিটের পর message "Netflix is set at ৳1,100 a month, but the last one was ৳1,250. …"।
- সেই কেনাকাটার পাতায় callout "Did the price change?" → "Yes, ৳1,250 a month" (`card_repeat_price`)।
- নিয়মিত কেনাকাটার পাতায় সেই সারিতে "Set at …, but the last one was …" → "Use ৳1,250 from now on"।

### ব্যাংকের স্টেটমেন্টে টিক (`on_statement`, `on_bill`)

বিল মেলানোর পাতায় (`bill_check.html`, `#subs`) "Subscriptions on this bill": সেই বিলের সময়ে (`covers`) এই কার্ডে নিয়মিত কেনাকাটা থেকে লেখা কেনাকাটাগুলো (`repeats.on_bill(card, first, end)`, দিন অনুযায়ী) — প্রতিটার পাশে টিক বক্স, "2 / 3 ticked", "Tick all", "Save"।

- POST `<pk>/bills/<day>/check/subs/` (`card_bill_subs`, `seen` = এন্ট্রির id-গুলো): শুধু এই বিলের এন্ট্রি; টিক দেওয়াগুলো `on_statement=True`, বাকিগুলো `False` (আগে write)। ফেরে `?subs=1#subs`-এ, message "All 3 ticked off — on the bank's statement." বা "1 isn't on the bank's statement — see below what to do."।
- টিক না দেওয়া থাকলে (`?subs=1`) "Not on the bank's statement?": প্রতিটার জন্য "Take it off" (এন্ট্রি মোছা, নিশ্চিত করে, Recently deleted-এ যায়, এই পাতায় ফেরে) আর চালু থাকলে "Pause" (এই পাতায় ফেরে)।
- "Charged on this card, not set up here": `likely` (নিচে) থেকে এই কার্ডেরগুলো (≤৪) — "Bought in 3 months — looks like it repeats." + "Add it as repeating" (ফর্ম ভরা)। আর সবসময় একটা লাইন: স্টেটমেন্টে প্রতি মাসে আসে এমন কিছু তালিকায় না থাকলে "Set it up as repeating" (`card_repeats?card=<id>#add`)। PDF পড়া হয় না — ব্যবহারকারী নিজে দেখে টিক দেন।
- নিয়মিত কেনাকাটার সারিতে শেষ টিক দেওয়া দিন: "Seen on the bank's statement · 20 Nov" (সবুজ)।

- **পরপর দুই স্টেটমেন্টে টিক না পড়লে** (`repeats.unseen(reps, today)`): শুধু মাসে একবারের, চালু, বিরতিতে নয়। কোনো বিলে অন্তত একটি টিক থাকলে তবেই সেটা "মিলিয়ে দেখা" ধরা হয়; শেষ ৪ বিলের মধ্যে এমন সবচেয়ে নতুন দুটি নেওয়া হয়। দুটোতেই এই কেনাকাটা লেখা আছে কিন্তু টিক নেই → সতর্কতা `unseen:<id>:<বিলের দিন>`: "Is Netflix still charged?"।

### সাবস্ক্রিপশনের মতো দেখায় (`likely`)

গত ৪ মাসে (`HINT_MONTHS`, এ মাসসহ) একই কার্ডে একই নোট (`norm_note`) অন্তত ৩ মাসে (`HINT_TIMES`), টাকা একে অপরের ১৫%-এর মধ্যে (`HINT_SPREAD`), নিয়মিত কেনাকাটা থেকে নয়, আর সেই নামে নিয়মিত কেনাকাটা নেই, "Not monthly" বলা হয়নি → প্রস্তাব: নাম, কার্ড, শেষ টাকা, মাঝামাঝি তারিখ। নিয়মিত কেনাকাটার পাতায় "These look like they repeat every month" (সর্বোচ্চ ৫টি: "Add it" / "Not monthly"), ড্যাশবোর্ডের "Every month"-এ প্রথমটি ("… — a subscription? Add it as repeating")। "Add it" ফর্ম ভরে দেয় (ডলারে কেনা হলে ডলারে, `Likely.usd`); এ মাসে কাটা হয়ে থাকলে "From" = পরের মাস। এক মাসে একাধিকবার (`Likely.per_month`, যেমন ৩টি ChatGPT অ্যাকাউন্ট) → "3 each month — one for each account? Add it, then “Add another account” for the rest."

## ৩. সংক্ষেপে মাস ([summary.py](../../apps/cards/summary.py))

### হিসাব (`month_summary(user, month, today)`)

`MonthSummary`: `month`, `end` (শেষ দিন, বা চলতি মাসে আজ), `so_far`, `cards` (`CardMonth`: কার্ড, ধরন অনুযায়ী, মোট, সেই মাসে পরিশোধ), `by_cat` (সব কার্ড), `total`, `before` (আগের পুরো মাস; চলতি মাসে আগের মাসের একই দিনগুলো), `change` (%), `caps` (আগের মাসে `CapRow` coming ছাড়া; চলতি মাসে `card_cap_rows`), `family` (সেই মাসের `statement`-গুলো), `owing` (আজ পর্যন্ত কার কাছে বাকি — `watch.owing`), `repeats` (চালু নিয়মিত কেনাকাটা), `paid`, `headline` ("৳9,000 on your cards in November — 80% more than October. Most on Groceries (৳6,000).")।

গোনা `cat_sums` দিয়ে — প্রবণতা আর সীমার মতোই (`spend` + `charge` − `refund`, ভাগসহ)।

**মার্চেন্টকে দেওয়া নিজের টাকা খরচ নয়** (২৪ ডিসেম্বর ২০২৬): টাকাটা ফেরত আসে, তাই মোটে ধরা হয় না; আলাদা করে `taken` ("Taken as cash", বিকাশ/ক্যাশসহ) দেখানো হয়, পাতায় ও ইমেইলে। পরিবারের কারও অ্যাড-অন কার্ডে মার্চেন্ট-পেমেন্ট আগের মতোই তার খরচ।

### পাতা (`summary/`, `card_summary`)

`?month=YYYY-MM` (ভবিষ্যৎ মাস হলে চলতি মাস)। না দিলে মাসের ১–১০ তারিখে আগের মাস, পরে চলতি মাস (`default_month`)। আগের/পরের মাসের বোতাম (প্রথম এন্ট্রির মাস থেকে এ মাস)। অংশ: মোট ও পরিবর্তন, headline, পরিশোধ / সীমার মধ্যে / পরিবারের কাছে বাকি / প্রতি মাসের নিয়মিত খরচ; প্রতিটি কার্ড ধরন অনুযায়ী (bar); সীমা কেমন গেল; পরিবারের অ্যাড-অন কার্ড (মেটানো / বাকি, মাসের হিসাবের লিংক); কার কাছে বাকি (হোয়াটসঅ্যাপ বোতাম); নিয়মিত কেনাকাটা।

**শোধের কত কাছে** (`#closer`, ২৬ ডিসেম্বর ২০২৬): কত দিলেন, cut ও চার্জ, আর মাসটা দেনা কতটা কমাল। যে মাসে কিছু কেনেননি সেখানেও দেখায়। ইমেইলেও এক লাইনে। বিস্তারিত: [month-review.md](month-review.md)।

**প্ল্যান বনাম আপনি** (`#plan`, ২৫ ডিসেম্বর ২০২৬): সে মাসে pay plan কী বলেছিল, আপনি কী করেছেন, আর পার্থক্যে কত গেল বা বাঁচল; ইমেইলেও — [month-review.md](month-review.md)।

### ইমেইল (`email.send_summary`)

- মাসের ১–১০ তারিখে (`EMAIL_BY_DAY`), আগের মাসের, **একবার**: key `summary:YYYY-MM` `UserProfile.card_alerts_sent`-এ।
- **নিজের সুইচ** `UserProfile.card_summary_email` (default চালু) — দৈনিক সতর্কতা (`card_alerts`) থেকে আলাদা; সতর্কতা বন্ধ থাকলেও সারাংশ যেতে পারে। `summary_due(profile, today)` = সুইচ চালু, ১–১০ তারিখ, এ মাসেরটা যায়নি। আগের মাসে কিছু না থাকলে যায় না (key তবুও রাখা হয়, আর জিজ্ঞেস করে না)।
- দিনের প্রথম পাতার পরে (`email.wanted`: সতর্কতা আজ বাকি **বা** `summary_due`; `_after`: আগে `make_due`, তারপর সতর্কতা — `card_alerts` চালু থাকলে, তারপর সারাংশ) আর `send_card_alerts` কমান্ডে (`pending` = সতর্কতা চালু ও আজ দেখা হয়নি, অথবা সারাংশ চালু)।
- সারাংশ পাতার নিচে "This summary by email" (`#sm-mail`): চালু/বন্ধ আর "Email <মাস> to me now" — POST `summary/email/` (`card_summary_email`, `action` = on/off/send, `month`); "send" যেকোনো মাস এখনই পাঠায় (`force`; চলতি মাস হলে বিষয় "… so far")। ড্যাশবোর্ডের "Email warnings" কার্ডে সারাংশের অবস্থা ও লিংক।
- নিয়মিত কেনাকাটার অংশে (পাতা ও ইমেইল) সে মাসে দাম বেড়েছে এমনগুলো (`MonthSummary.price_ups`: `price_histories(…, end)`-এর শেষ ধাপ সে মাসে আর আগেরটার চেয়ে বেশি; `before`, `month_pct`, `rep_year_more`): "A price went up in November — ৳1,200 more a year: Netflix ৳1,100 → ৳1,200 (+9%)" (`price_up_year`)।
- পরিবারের অংশে প্রতিজনের ফ্যামিলি প্ল্যানের ভাগ (`Statement.share_total`): "৳600 family plans"। শুধু ফ্যামিলি প্ল্যানের ভাগ আছে এমন সদস্যও এখন আসে (আগে শুধু নিজের কেনাকাটা থাকলে আসত)।
- বিষয়: "Your cards in November: ৳9,000 spent"। টেমপ্লেট `cards/email/summary.html` / `.txt`: মোট, headline, প্রতিটি কার্ড ধরন অনুযায়ী, সীমা, পরিবার ও কার কাছে বাকি (হোয়াটসঅ্যাপ লিংক), নিয়মিত কেনাকাটা, এ মাসের পে প্ল্যান (plan সংরক্ষিত থাকলে — `alerts.plan_digest`, দেখুন [pay-plan-and-check.md](pay-plan-and-check.md)), "See the whole month"।

## ব্যাকআপ

`CardSplit`, `CardRepeat`, `CardEntry.repeat` (মাইগ্রেশন `cards.0013_repeats_splits`), `CardRepeat.account` (`cards.0014_repeat_account`, `every`/`trial_until`/`until` (`cards.0015_repeat_every_trial_until`), `yearly_price`/`checked_on`/`share_with`/`share_me` আর `CardShare` (`cards.0016_repeat_yearly_check_share`), `manage_url` আর `RepeatPart` (`cards.0017_repeat_parts_cancel_link`), `day_fixed` আর `PlanAnswer` (`cards.0018_plan_answers_day_fixed`), `hold_until` আর `CardEntry.on_statement` (`cards.0019_hold_and_on_statement`)), `UserProfile.card_summary_email`, `card_not_repeats` (`accounts.0011_card_summary_email`) — সবই schema-only, ব্যাকআপ/ইমপোর্টে নিজে থেকেই আসে (`apps/core/tests/test_backup_coverage.py`)।

## টেস্ট

[apps/cards/tests/test_split_repeat_summary.py](../../apps/cards/tests/test_split_repeat_summary.py) — ভাগ (সেভ, সব হিসাবে গোনা, ভুল ভাগ, এডিট, Record again), নিয়মিত কেনাকাটা (দিন, আগের মাস, জায়গা না থাকা, হাতে লেখা, বাদ, বন্ধ/চালু, সীমায় coming, পাতা, ডলারে), সংক্ষেপে মাস (হিসাব, পাতা, মাসে একবার ইমেইল)।
[apps/cards/tests/test_repeat_extras.py](../../apps/cards/tests/test_repeat_extras.py) — দাম বদলানো, পরেরটা বাদ, থামানো/মোছার সতর্কতা, সাবস্ক্রিপশনের প্রস্তাব ও "Not monthly", কেনাকাটা থেকে "Repeat every month", ফেরতের ভাগ, সারাংশের নিজের সুইচ ও "Email it to me"।
[apps/cards/tests/test_repeat_accounts.py](../../apps/cards/tests/test_repeat_accounts.py) — একাধিক অ্যাকাউন্ট (নোট, একই জিনিস দুবার, "Add another account", একসাথে যোগফল), AI presets, এক মাসে কয়েকবার/ডলারে প্রস্তাব, কার্ডের ডলার সীমা ও বার্ষিক কোটা।
[apps/cards/tests/test_repeat_plans.py](../../apps/cards/tests/test_repeat_plans.py) — বছরে/৩ মাসে একবার (দিন, মোট ছড়ানো), ফ্রি ট্রায়াল (start ও দিন, মনে করানো, রাখা/বাতিল), থামানোর তারিখ (পরে লেখা হয় না, মনে করানো, নিজে থামা, আবার চালু), পুরোনোটা বদলানো, সব অ্যাকাউন্ট একসাথে থামানো/চালু, অন্য ডলার-কার্ডে সরানো।
[apps/cards/tests/test_repeat_family_calendar.py](../../apps/cards/tests/test_repeat_family_calendar.py) — ফ্যামিলি প্ল্যান (ভাগ, হিসাব, বাকি, বছর, নতুন অঙ্কে আবার ভাগ, ফর্ম, ব্যাকআপ round trip), বছরে একবারে বাঁচানো ও বদলানো, এখনো ব্যবহার করছেন কিনা, ডলারের ফি, ক্যালেন্ডার ও বিল বন্ধের আগের পরামর্শ।
[apps/cards/tests/test_repeat_split_price.py](../../apps/cards/tests/test_repeat_split_price.py) — শতাংশে ভাগ (হিসাব, ফর্ম ও তার ভুল, আবার দেখানো, `holder` থাকলে ভাগ নয়, ঠিক মেলা), এ বছরের দাম (বাড়া, ডলারে, বছরে-একবারে বদল), বাতিলের লিংক, কার সাবস্ক্রিপশনে কত, ফোনের ক্যালেন্ডারে কাটা ও মনে করানো, ব্যাকআপ round trip।
[apps/cards/tests/test_repeat_answers_days.py](../../apps/cards/tests/test_repeat_answers_days.py) — পরিবারের সদস্যের লিংক (সাইন-ইন ছাড়া উত্তর, শুধু নিজের প্ল্যান, ভুল/পুরোনো লিংক, Referrer-Policy), আপনার দিকে দেখা/বাদ দেওয়া/রাখা, সতর্কতা, হিসাবের লেখায় প্রশ্ন; বেশি সময়ের দিন (প্রস্তাব, বদলানো, দুবার না লেখা, বদলানো যায় না); নবায়নের আগে; দাম বদলের সতর্কতা; মাসের সারাংশে দাম বাড়া আর ফ্যামিলি প্ল্যানের ভাগ; ব্যাকআপ round trip।
[apps/cards/tests/test_repeat_hold_bill.py](../../apps/cards/tests/test_repeat_hold_bill.py) — কিছুদিনের বিরতি (মেনু, বাদ যাওয়া দিন, নিজে ফেরা, সতর্কতা, আরও লম্বা ও এখনই চালু, থামানো/চালুতে শেষ, শুধু প্রতি মাসের ও নির্দিষ্ট মাস), সব ট্রায়াল এক জায়গায়, বিলের সাবস্ক্রিপশনে টিক (শুধু সেই বিলের, না থাকলে কী করবেন, এখানে সেট না করা), এক চাপে কয়েক মাসের হিসাব আর ফ্যামিলি প্ল্যানের অগ্রিম, ড্যাশবোর্ডের টাইল ও "Next bill, so far", ব্যাকআপ round trip।

- **ব্যাকগ্রাউন্ডের কাজ চালু থাকলে** worker ঘণ্টায় একবার সবার নিয়মিত কেনাকাটা লিখে দেয় (`core.jobs.keep_records` → `repeats.make_due`)। একই দিন দুবার হয় না, কারণ `last_made` আগে claim করা হয়। দেখুন [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)।
