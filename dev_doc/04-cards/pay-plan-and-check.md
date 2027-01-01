# Pay plan ও Check

## Pay plan (`cards/plan/`, [plan.py](../../apps/cards/plan.py))

কোন টাকা দিয়ে কোন বিল দেওয়া হবে এবং কবে কার্ডগুলো পরিষ্কার হবে। সংরক্ষিত তথ্য কেবল `UserProfile.card_plan` (JSON — নতুন field নয়, backup-এ যেমন আছে তেমন যায়):

| key | কী |
|---|---|
| `monthly` | মাসে নিজের কত টাকা |
| `months` | `{"2027-01": টাকা}` — নির্দিষ্ট মাসের override, **পুরো মাসের টাকা** (এ মাসে আগেই যা দেওয়া হয়েছে তা-সহ); পেরিয়ে যাওয়া মাস বাদ |
| `kept` | `{"month": "2027-02", "amount": টাকা}` — ওই মাসের শুরুতে আগের মাসগুলো থেকে রাখা নিজের টাকা (নিচে "আগের মাসের রাখা টাকা") |
| `payday` | মাসের কোন দিন নিজের টাকা আসে (১–৩১; ছোট মাসে শেষ দিন) — না থাকলে পুরো মাস হাতে ধরা হয় |
| `since` | অগ্রগতি কোন দিন থেকে গোনা (ISO তারিখ) — প্রথমবার `monthly` সংরক্ষণে আজ; না থাকলে গত মাসের ১ তারিখ |
| `cheered` | দেখা হয়ে গেছে এমন অভিনন্দন (`pct:50@2026-12-02`, `card:City Amex@…`, `all@…`; শেষ ৪০টি) — কার্ডের **নাম** দিয়ে, id নয়: অন্য জায়গায় backup restore করলে id বদলায় |
| `asked` | "Did Rahim pay it?"-এর উত্তর দেওয়া হয়েছে এমন পেমেন্ট ও ফেরত টাকা (`plan.ask_key`: বিল — `কার্ডের নাম|তারিখ|টাকা`, ফেরত — `back|merchant-এর নাম|তারিখ|টাকা`; id নয়; শেষ `ASK_KEEP = 60`টি) |
| `healthy` | `true` হলে plan কার্ডগুলোকে বিল-দিনে সুস্থ সীমার মধ্যে রাখার চেষ্টা করে (নিচে "বিল-দিনে সুস্থ রাখা")। না থাকলে বন্ধ (`plan.healthy_from`) |
| `wallets` | `false` হলে plan বিকাশ/নগদ হয়ে পাঠায় না। না থাকলে চালু (`plan.wallets_from`) |
| `aside` | `{ওয়ালেটের নাম: ISO সময়}` — "It's for something else" চাপা; ওই সময়ের আগে আসা কার্ডের টাকা plan ধরে না (`held.set_aside`) |
| `cash_late` | merchant দেরিতে টাকা ফেরত দিলে: `[merchant-এর নাম, যে দিন পাওয়ার কথা, কত দিন দেরি]` (শেষ ৬০টি; `plan.cash_late` শুধু শেষ `LATE_DAYS = 180` দিনের গোনে) |

কার্ডের বিল পাওনাদার ও দোকানের সাথে এক হিসাবে দেখা: [কবে ঋণমুক্ত হবেন](../03-personal-finance/pay-back-plan.md) (`plan.prepare` থেকেই পড়ে, এখানকার `monthly` থেকে আলাদা পরিমাণ)।

### পাতার সাজ (২৬ ডিসেম্বর ২০২৬)

আগে ফোনে পাতাটা প্রায় ১০ পর্দা লম্বা ছিল। এখন উপরে প্রশ্ন (থাকলে) আর বড় করে দেনা শেষের দিন, তার নিচে চার ট্যাব (`views.PLAN_TABS`, `?tab=`):

| ট্যাব | কী |
|---|---|
| `do` What to do | মাসে নিজের কত টাকা না বলা থাকলে সেটাই আগে (হিসাব করা কয়েকটা অঙ্কসহ, `_first_picks`); এ মাসে ও পরের মাসে কী করবেন; "Bill by bill, step by step" ভাঁজ করা (`#soon`) |
| `money` My money | নিজের টাকা, বেতনের দিন, রোজকার কেনাকাটা, স্লাইডার |
| `months` Months | সব মাস, বিকাশ/নগদ, সুস্থ ব্যবহার |
| `ask` Buy or ask | কেনার আগে দেখা, AI |

পুরোনো লিংক (`#own`, `#sooner`, `#try`, `#ai`, `#m-2027-01`…) নিজে থেকেই ঠিক ট্যাব খোলে: [_tabs_js.html](../../apps/cards/templates/cards/_tabs_js.html)-এর `cardTabs`, যা dashboard-ও ব্যবহার করে।

### প্রতিটি বিল (due date ক্রমে) মেটানোর অগ্রাধিকার

0. কার্ড থেকে বিকাশ/নগদে পাঠানো, কিন্তু এখনো বিলে না যাওয়া টাকা (নিচে "ওয়ালেটে পড়ে থাকা কার্ডের টাকা")।
1. merchant-দের কাছে পাওনা টাকা (ওই কার্ডের জন্য যেটি, আগে)।
2. নিজের টাকা (আগের মাসের উদ্বৃত্ত + এ মাসের টাকা — `payday` থাকলে এ মাসের টাকা কেবল যদি তা due-র **আগের দিনের মধ্যে** আসে: `payday ≤ max(আজ, due − 1)`)।
3. অন্য কার্ড — merchant দিয়ে, সরাসরি কার্ড থেকে, বা বিকাশ/নগদ হয়ে (নিচে) — সস্তা পথ আগে, তারপর যেটিতে পরে শোধের সময় বেশি। **কখনো room-এর বেশি নয়।** সে কার্ডে নতুন বিল তৈরি হয়। পরিকল্পিত দিন পেরিয়ে গেলে (`pay_on > due − LEAD`: merchant-এর এক দিন লাগে) **কার্ড থেকে সরাসরি বিল দেওয়ার পথ আগে** (`_candidates`-এর `rush`) — জানা থাকলে; সেটা সঙ্গে সঙ্গে ব্যাংকে পৌঁছায়।
   কোন merchant, আর কত দিন আগে: প্রতিটি বিলে আলাদা, [merchant-choice.md](merchant-choice.md)।
4. কিছুই না পারলে `short` — সুদ ও late fee সহ পরের বিলে।
   - **`short` আর `unpaid` এক নয়** (৩০ ডিসেম্বর ২০২৬): `Plan.short` প্রতি মাসের না-দেওয়া টাকা যোগ করে, তাই একই টাকা পরের বিলে গেলে আবার গোনে।
     দুই পরিকল্পনার কোনটা খারাপ তা বোঝাতে এটা ঠিক, কিন্তু মানুষকে দেখানোর জন্য অনেক বেশি (মোট দেনার চেয়েও বেশি দেখাত)।
     **পাতায়, সতর্কতায় ও AI-কে সবসময় `Plan.unpaid`** (`pl.unpaid(bills)`): প্রতি টাকা একবার, আর কোনো এক সময়ে যত বাকি তার বেশি নয়।

**দুটো ক্রমের মধ্যে সস্তাটা** (`simulate` → `_settled` দুবার, `Plan.by_day`): "সস্তা পথ আগে" আর "প্রতি বাড়তি দিনে সস্তা"; কারণ ও উদাহরণ [merchant-choice.md](merchant-choice.md)-এ।

**পরের বিলের জন্য নিজের টাকা রেখে দেওয়া** (`_settled`, `_run(keep=…)`, ২৬ ডিসেম্বর ২০২৬): নিজের টাকা আগের বিলটাতেই আগে যায়। তাতে পরের কোনো বিল `short` হলে, অথচ আগেরটা অন্য কার্ডে নেওয়া যেত, plan আবার হিসাব করে: ঠিক ওই পরিমাণ টাকা পরের বিলটার জন্য রেখে। ফলাফল নেওয়া হয় **কেবল যদি** মোট `short` কমে আর আগের কোনো বিল নতুন করে `short` না হয়। সর্বোচ্চ ৪টি বিলের (`AGAIN`) জন্য। কিছু `short` না থাকলে একবারই হিসাব হয়, আগের মতোই।

### বিল-দিনে সুস্থ রাখা (`Setup.healthy`, `PlanBill.shows`, [_plan_health.html](../../apps/cards/templates/cards/_plan_health.html))

ব্যাংক বিলের দিনে (statement day) যত দেনা থাকে সেটাই জানায় — দেখুন [কার্ডের সুস্থ ব্যবহার](healthy-use.md)। Plan এখন প্রতিটি আসন্ন বিলের জন্য সেটা হিসাব করে।

**সবসময় (চালু হোক বা না হোক):** যে বিল এখনো তৈরি হয়নি (`not current`, `date ≥ আজ`), লিমিটওয়ালা চালু কার্ডের, তার জন্য:

- `shown` = বিলের অঙ্ক + `_owed_besides()`: পরে বিলে আসবে এমন EMI কিস্তি (`Setup.emis`, limit আটকে রাখে), আর পরের বিলের জন্য বিলের দিনের আগে আসন্ন নিয়মিত কেনাকাটা (`Setup.coming`)।
- `PlanBill.shows` / `shows_before` (লিমিটের %, সীমার বাইরে উপরে গোল — `_pct`), `level` (কার্ডের সীমা %), `healthy`, `tone`, `over_by` (বিলের দিনের আগে আরও কত দিলে সীমায় আসে, ৳১০০-এ গোল)।
- `Plan.bill_days` (দেখানো মাসগুলোর, বিলের দিন ক্রমে), `days_ok`, `days_over`, `early_total`।

**চালু থাকলে (`card_plan["healthy"]`, `Setup.healthy`):**

1. নিজের টাকা: বিলের ভাগের নিজের টাকা থেকে `early = min(নিজের ভাগ, সীমার বাইরের অংশ ৳১০০-এ গোল, বিলের আগের দিনের মধ্যে আসা টাকা − এ পর্যন্ত খরচ)` বিলের দিনের **আগে** যায় — `Part("own", early, before=বিলের দিন)`। বাকি আগের মতো শেষ তারিখে। একই টাকা, শুধু আগে, তাই খরচ নেই। `own_by(months, day, today)` বলে কোন দিনের মধ্যে কত নিজের টাকা হাতে (payday মেনে)। হিসাব সাবধানী: পরে খরচ হবে এমন টাকাও বাদ ধরা হয়, তাই কোনো বিল কখনো টাকা হারায় না। বিলের দিন আজ হলে আগে দেওয়া যায় না।
2. অন্য কার্ড: দুই ধাপে। প্রথমে প্রতিটি কার্ড শুধু তার সুস্থ সীমা পর্যন্ত (`room − _keep_free()`, যেখানে `_keep_free` = limit − সুস্থ অঙ্ক), কয়েকটা কার্ডে ভাগ করে; তারপর বাকিটা আগের মতো পুরো room পর্যন্ত। একই কার্ড দুই ধাপেই এলে একটা ধাপে মিলিয়ে যায়। **limit কখনো পার হয় না** — নিয়ম আগের মতোই।
   - মূল্য: বেশি কার্ডে ভাগ হওয়ায় merchant-এর cut কিছুটা বাড়তে পারে। তাই এটা নিজে থেকে চালু হয় না; পাতায় আগে দেখায় কী বদলাবে।

**পাতা (`#healthy`, "What to do"-এর পরে):** "Your bill days ahead" — ব্যাজ "4 of 5 healthy"; switch "Keep my cards healthy on their bill days" (`role="switch"`, POST `action=healthy`, `on=1|0`); প্রভাবের লাইন (`views._health_offer` অন্য পছন্দে আরেকবার `simulate` করে): "Turn it on: 2 more bill days healthy (of 6) · about ৳1,600 more in merchants' cuts" বা "On: …"। তারপর প্রথম ৮টি বিল-দিনের টাইল: তারিখ, কার্ড, %, সীমার দাগসহ meter, আর "Pay ৳32,300 of your own money by 22 Dec — 47% becomes 30%" / "Under your 30% — healthy" / "Over your 30%: ৳800 more paid before 24 Dec would bring it under"। "How does this work?" ভাঁজ করা ব্যাখ্যা।

**অন্য জায়গায়:** প্রতিটি বিলের কার্ডে (`_plan_bill.html`) ডানে "✓ bill day 30%" chip, আর আগের টাকার ধাপ "৳32,300 from your own money, by 22 Dec — before the bill day. The bank then sees about 30% of the limit, not 47%…" ("Record the payment" বোতামসহ)। মাসের সারির chip-এ "own money ৳X by 22 Dec, before the bill day"। "What to do" (`Glance`)-এ আগের টাকা আলাদা ধাপ (কার্ড প্রতি, `Glance.before`), "By 22 Dec" আর "before the bill day" ব্যাজ। বেতনের দিনের মনে করানো (`payday_alert`) সেই কার্ডের জন্য আগের তারিখটা বলে।

সেটিং বদলালে বার্তা: "Done: the plan keeps your cards healthy…" আর `_health_impact`: "Healthy bill days: 5 of 6 — was 2. Merchants' cut ৳… — was ৳…"।

### বিকাশ, নগদ… হয়ে বিল দেওয়া (`Purses`, `WalletWay`, [_plan_purse.html](../../apps/cards/templates/cards/_plan_purse.html))

কার্ড → মোবাইল ওয়ালেট → বিল। ব্যাংকের চার্জ কার্ডে ওঠে, ওয়ালেটের চার্জ পাঠানো টাকা থেকে কাটে; দুটো মিলে মার্চেন্টের cut-এর চেয়ে কম হলে তবেই plan এটা নেয় (`Part.route = "wallet"`; `sent`, `fee_in`, `fee_out`, `out`)।

কখনো ব্যবহার হয় না: চার্জ অজানা (ফ্রি ধরা হয় না), `allowed` নয়, বা ব্যাংক প্রথম দিন থেকে সুদ নেয় (`interest_now`)। কখনো পার হয় না: কার্ডের limit, কার্ডের `cash_limit` (প্রতি বিল-সময়ে, চার্জসহ — `Purses.cash_left`), ওয়ালেটের দিনের ও মাসের সীমা (`_room`)। আজ বা এ মাসে যা গেছে তার সাথে সীমা পার হলে ধাপের তারিখ কাল বা পরের মাসের ১ তারিখ থেকে শুরু হয় (`Purses.opens`)।

**বড় টাকা কয়েক দিনে** (`Purses.days`, `split_from`): দিনের সীমা পেরোলে বাকিটা অন্য দিনে যেতে পারে — আজ ৳৫০,০০০, কাল বাকিটা। নিয়ম:

- আগে planned দিনটা, তারপর তার আগের দিনগুলো (একই কার্ডের একই বিলে পড়ে এমন), তারপর পরের দিনগুলো (due-র আগে)।
- প্রতিটি বাড়তি দিনকে অন্তত `BOTHER` টাকা বাঁচাতে হবে, নাহলে অন্য পথ নেওয়া হয়।
- `_day_by_day` দেখে, একই ওয়ালেটের দুই ধাপ মিলে কোনো দিনের সীমা পার করে না; ভাগ হলে `Part.piece` = (কততম, মোট) — "Part 1 of 2 — bKash takes ৳50,000 a day"।
- কত দিন: ব্যবহারকারীর বাছাই `card_plan["split"]` (POST `action=split`, `SPLIT_DAYS` = ১, ২, ৩, ৫, ৭), নাহলে admin-এর `ServerSettings.split_days` (৩)। পাতায় প্রতিটির মোট খরচ পাশাপাশি (`views._split_offer`)।

**গতি:** plan একবার পাতা খুলতে ৫০–৯০ বার হিসাব হয়, তাই `Purses.known` (কোন পথের চার্জ জানা) ও `Purses.best` (এই অঙ্কে কোনটা সস্তা) মনে রাখা হয়। মাসে কত গেছে (`_gone`) শুধু মাসভিত্তিক চার্জে (`free_upto`, `cap_upto`) দেখা হয়। নতুন কোনো নিয়ম মাসের অঙ্কের উপর নির্ভর করলে `_gone`-এর শর্তে যোগ করতে হবে।

- Switch `#wallets` (POST `action=wallets`): চালু/বন্ধে কত বাঁচে দেখায় (`views._purse_offer`)।
- "Mark as done" (`plan.wallet_done`) দুই ধাপে নেয়: আগে টাকা পাঠানোর ফর্ম, সেভ হলে নিজে থেকেই বিল দেওয়ার ফর্ম (`paycard`, `payroute`, `payamount`; তারপর `step=2`)।
- নিজের টাকার ধাপেও কোন ওয়ালেট থেকে দিলে চার্জ সবচেয়ে কম তা বলে (`own_sources`, `Part.src`)।
- যাচাই: [test_plan_wallets.py](../../apps/cards/tests/test_plan_wallets.py) — ৩০০ এলোমেলো সেটআপে সব সীমা।

### আগের মাসের রাখা টাকা (`plan.kept_from_before`, `Setup.pot`) — ২৫ ডিসেম্বর ২০২৬

জানুয়ারিতে বিল না থাকলে plan বলে "৳৩০,০০০ রাখুন, ফেব্রুয়ারির বিলের জন্য"। আগে ১ ফেব্রুয়ারি এলেই plan সেই টাকা ভুলে যেত, আর ততটা বেশি merchant দিয়ে পাঠাতে বলত। এখন মনে রাখে।

- হিসাব: `kept`-এ লেখা মাস থেকে প্রতি মাসে `আগের রাখা + ওই মাসের টাকা − ওই মাসে নিজের টাকা থেকে কার্ডে দেওয়া` (≥ ০)। কিছু সেভ করা হয় না, রেকর্ড থেকেই গোনা।
- মাস শেষে সব কার্ডে মোট যত দেনা ছিল, তার বেশি কখনো নয়। দেনা শূন্য হলে রাখা টাকাও শূন্য: রাখার আর কারণ নেই।
- এ মাসে মাসের বাজেটের বেশি দিলে বাড়তিটা রাখা টাকা থেকে গেছে ধরা হয় (`pot_now`)।
- `monthly` বা কোনো মাসের টাকা বদলানোর **আগে** রাখা টাকা লিখে ফেলা হয় (`set_kept`), তাই নতুন অঙ্ক পুরোনো মাসে লাগে না।
- `kept` না থাকলে `KEPT_FROM` ("2026-12") থেকে গোনা; `KEPT_MONTHS = 36` মাসের বেশি পেছনে নয়।
- পাতায় "The plan counts ৳30,000 you kept from the months before. Is it still there?" → "Change it" (POST `action=kept`, `amount`; খরচ হয়ে গেলে 0)। AI-এর FACTS-এও আছে।

**কোনো মাসে নিজে টাকা বসালে:** ফর্মে লেখা হয় "আরও কত দেবেন", আর সেভ হয় পুরো মাসের টাকা (`আরও কত + এ মাসে দেওয়া`)। আগে আগাম বসানো মাসের টাকা দেওয়ার পরেও আবার গোনা হতো; এখন একবারই।

**"Save ৳X on the way":** ওয়ালেটের যে টাকা plan আগেই ধরে নিয়েছে (রাখা টাকা, এ মাসের বেতন, কার্ডের টাকা), তা বাদ দিয়ে বাকিটা থেকে বলে (`views._spare`)।

### ওয়ালেটে পড়ে থাকা কার্ডের টাকা ([held.py](../../apps/cards/held.py), `Setup.held`, `Part.kind = "held"`)

টাকা বিকাশে পাঠানো হলো, কিন্তু বিল এখনো দেওয়া হয়নি: plan যেন আবার পাঠাতে না বলে, তাই এই টাকা **সবার আগে** বিলে ধরা হয়।

- গোনা হয় কার্ড থেকে **মোবাইল ওয়ালেটে** পাঠানো টাকা, আর যে টাকা **"বিলের জন্য রাখা"** বলে টিক দেওয়া: merchant-এর ফেরত দেওয়া (`MerchantReturn.for_bills`), বা কার্ড থেকে তোলা নগদ ও ব্যাংকে পাঠানো টাকা (`CardEntry.for_bills`, যেকোনো ওয়ালেটে)। টিক ছাড়া নগদ আর ফেরত টাকা গোনা হয় না: সেগুলো সংসারের খরচও হতে পারে, তাই নিজের টাকা।
- `CardEntry.for_bills`: ফাঁকা = সাধারণ নিয়ম (মোবাইল ওয়ালেট হলে বিলের জন্য, নাহলে নিজের), `True` = বিলের জন্য, `False` = নিজের খরচের জন্য (মোবাইল ওয়ালেটে হলেও)।
- **কার জন্য রাখা** (`for_card`): শুধু সেই কার্ডের বিলে যায় (`Purse.marks`, `there`, `spend`); ফাঁকা হলে যে বিল আগে আসে। এমন টাকা `KEPT = 62` দিন পর্যন্ত গোনা হয়। ওয়ালেট থেকে খরচ হলে আগে অন্য টাকা, সবশেষে রাখা টাকা কমে।
- পরে দেওয়ার বিল হলে "What to do"-তে "coming"-এ থাকে, due-র ৭ দিন আগে ওপরে ওঠে।
- পুরোনোটা আগে খরচ ধরা হয়; নিজের ওয়ালেটের মধ্যে transfer করলে সাথে যায়; `KEEP = 35` দিনের পুরোনো টাকা আর গোনা হয় না; ওয়ালেটে এখন যা আছে তার বেশি কখনো নয়; ৳১০০-র কম হলে বাদ (`LEAST`)।
- **নিজের টাকা নয়:** এই টাকায় দেওয়া বিল `paid_this_month`, অগ্রগতি ও বছরের হিসাবে নিজের টাকা হিসেবে ধরা হয় না (`CardMoney.own`)।
- "What to do", "Card step today", বিলের কার্ড, নতুন বিল, "কার্ডের টাকা কোথায়", মাসিক ইমেইল ও AI — সবখানে দেখায়; বিল না দেওয়া পর্যন্ত একবার মনে করানো হয় (`plan:held:…`)।
- "It's for something else" চাপলে বাদ যায় (POST `action=aside`), "Count it again"-এ ফেরে।
- যাচাই: [test_held_money.py](../../apps/cards/tests/test_held_money.py)।

### ধ্রুবক

`HORIZON = 36` মাস, `SHOW = 12`, `LEAD = 2` (due-র ২ দিন আগে অন্য কার্ড ব্যবহার; দেরি করা merchant-এর জন্য বেশি, সর্বোচ্চ `MAX_LEAD = 7`), `CRUMB = 100`, `AGAIN = 4`, `LATE_DAYS = 180`, `PACE_DAYS = 7`, `POCKET = 200` (কোনো ধাপে merchant-এর মাধ্যমে ৳২০০-এর কম লাগলে তা আলাদা সারিতে নিজের পকেট থেকে দিতে বলে; `Glance.pocket`। এটা শুধু বলার ধরন: টাকা না দেওয়া পর্যন্ত plan-এর হিসাবে ওটা ওই কার্ডেই থাকে, তাই `charge` ও `cut` বদলায় না আর মাসের যোগফল মেলে)।

### আরও যা ধরা হয়

- **আগাম দেওয়া টাকা** (পুরো বিল দিয়ে পরে EMI করলে, রিফান্ড এলে): সামনের বিলগুলো থেকে একটার পর একটা বাদ যায় (`_less`, ১ জানুয়ারি ২০২৭)। আগে শুধু প্রথম বিল থেকে বাদ যেত, তাই plan-এ দেনা বেশি দেখাত।
- আসন্ন EMI কিস্তি; EMI সুদ ও annual fee-র জন্য room আলাদা রাখা হয়।
- annual fee ধরা হয় না যদি আগে রেকর্ড হয়ে থাকে বা মওকুফের লক্ষ্য পূর্ণ।
- অন্য কার্ড দিয়ে সরাসরি বিল দেওয়ার পথ গোনা হয় **কেবল আগে একবার করা থাকলে** (fee জানা নেই বলে)।
- limit ছাড়া কার্ড অন্যের বিল দিতে ব্যবহার হয় না।

### আউটপুট

`free_by` (কবে সব শোধ), `own_from` (কবে থেকে নিজের টাকাই যথেষ্ট), মোট cut, short, এবং ৩/৬/১২ মাসে চক্র শেষ করতে মাসে কত লাগবে (`targets`, ১০০-র ধাপে binary search)। `free_by` শেষ আসল দেনার দিন; ভবিষ্যতের annual fee বা মাসের কেনাকাটা দেনা নয় — [everyday-shopping.md](everyday-shopping.md)।

**What-if:** `with_purchase()` + `what_if()` — একটি কেনা করলে plan কীভাবে বদলায়। `simulate()` pure ফাংশন; database ছোঁয় না। ফেরত `Plan`-এ `setup` ও `overrides` থাকে, তাই একই তথ্য থেকে আবার হিসাব করা যায় (`emi_compare.tip`)।

### AI সহকারী (`#ai`)

"What to do, this month and next"-এর পরে "Ask the AI helper": নিজের ভাষায় প্রশ্ন, AI এই plan-এর সংখ্যাগুলোই বুঝিয়ে বলে, নিজে কোনো হিসাব করে না। দেখুন [ai-helper.md](ai-helper.md)।

### "এই মাসে ও পরের মাসে কী করবেন" (`PlanMonth.glance`, [_plan_glance.html](../../apps/cards/templates/cards/_plan_glance.html))

Plan পাতার ওপরে (`#glance`) এ মাস ও পরের মাস পাশাপাশি (ফোনে একটার নিচে আরেকটা); কার্ড ড্যাশবোর্ডের Pay plan কার্ডে ছোট রূপ (`compact`) — এ মাসে বিল না থাকলে দুই মাস।

- প্রতিটি সারি একটি কাজ: নিজের টাকা (`own`), merchant-এর পাওনা (`merchant`), কোন কার্ড দিয়ে কত (`roll` — merchant বা কার্ড পথে), আর যা দেওয়া যাচ্ছে না (`short`)। ক্রম: held (ওয়ালেটে পড়ে থাকা কার্ডের টাকা) → merchant → own → roll → short। ওয়ালেট হয়ে যাওয়া ধাপ কখনো জোড়া দেওয়া হয় না (একসাথে দিনের সীমা পার হতে পারে)।
- `Glance` একই কার্ড/পথ/merchant/হারের roll জোড়া দেয় **কেবল তারিখের সীমা মিললে** (start = সবচেয়ে দেরি, on = সবচেয়ে আগে); প্রতিটি সারিতে কোন বিলে কত (`bills`), কার্ডে মোট কত (`charge`), cut, কবে, আর কোন বিলের সাথে শোধ (`back_by`)।
- তথ্যের লাইন: নিজের টাকা, আগের মাসের উদ্বৃত্ত, এ মাসে আগেই দেওয়া, merchant-এর cut, পরের জন্য রাখা, এরপরও বাকি।

- **"Mark as done"** (শুধু এ মাসের সারিতে, ড্যাশবোর্ডেও): `Glance.items` = [(PlanBill, Part)] — প্রতিটি বিলের জন্য ভরা ফর্ম: নিজের টাকা → `pay?amount=`; merchant-এর পাওনা → `pay?source=merchant&merchant=…`; কার্ড পথ → `pay?source=card&from_card=…`; merchant পথ → `<কার্ড>/record/merchant/?amount=<charge>&merchant=…&then=bill&then_card=<বিলের কার্ড>&then_amount=<amount>`। অন্য কার্ডের ধাপে বোতাম আসে কেবল `start ≤ আজ` হলে (তার আগে limit-এর জায়গা নিশ্চিত নয়)। কয়েক বিলের সারিতে প্রতিটি বিলের আলাদা বোতাম ("Done: City Amex")। সংরক্ষণ করে ফেরত আসে প্ল্যানে (`next`); প্ল্যান নিজে থেকে বদলায়।
- দিন শুরু হয়ে গেলে "NOW · any day until 23 Dec"।
- প্রতিটি মাসের নিচে **"More or less in January?"** — সেখানেই ওই মাসের টাকা বদলানো (`action=month`, `to=glance`), হাতে বসানো থাকলে "Use the usual amount"।
- মনে করানো: ইমেইল ও ফোনের ক্যালেন্ডার — দেখুন [alerts-dates-waiver.md](alerts-dates-waiver.md) (`plan_steps`, `_ics_plan`)।
- **Merchant-কে আগেই জানানো** (`Glance.tells`, `tell_from`, `tell_text`, `tell_link`): merchant-এর মাধ্যমে অন্য কার্ডের ধাপে (সরাসরি কার্ড থেকে নয়, merchant জানা) — ধাপ খোলার আগের দিন থেকে শেষ দিন পর্যন্ত সবুজ WhatsApp বোতাম: আগের দিন "Tell Rahim it's coming tomorrow", পরে "Tell Rahim on WhatsApp"। লেখা তৈরি: "Hi Rahim, heads-up: I'll pay you ৳1,85,988 by card by 23 Dec, for the City Amex bill (৳1,83,198) due 25 Dec. Please pay it the same day. Thanks!" (কয়েকটা বিল হলে তালিকা)। নম্বর থাকলে সরাসরি তাঁর chat (`watch.wa_link`)। আগের দিনে একবার ইমেইলও — key `tell:<কার্ড>:<বিল>:<start>`, info, ড্যাশবোর্ডে নয়, বোতাম "Send on WhatsApp"।
  - **পাঠানো মনে রাখা** ([_plan_tell.html](../../apps/cards/templates/cards/_plan_tell.html), plan পাতা ও "Card step today" দুই জায়গায় একই): বোতাম চাপলে WhatsApp খোলার সাথে পেছনে POST `card_plan` `action=told`, `key=Glance.tell_key` (header `X-FT-Told` → 204; script ছাড়া `card_today`-এ ফেরে)। `card_plan["told"]` = {"Rahim|2026-12-23": "2026-12-19"} — key-তে merchant-এর নাম আর ধাপের **শেষ দিন** (`on`; শুরুর দিন ধাপ খোলার পরে সরে যায়), pk নয়; `TOLD_KEEP_DAYS = 60` দিনের পুরনো মুছে যায়। এরপর সবুজ চিপ "✓ Told Rahim on 19 Dec" আর ছোট "Send again" — দুবার পাঠানোর ভুল হয় না। `plan.told_from(data)` → {key: date}, template-এ `told|lookup:g.tell_key` (`ui.lookup` filter)।

- **দিন পেরিয়ে গেলে ("I missed the window")**: plan প্রতিদিন রেকর্ড থেকে নতুন করে হয় — না করা ধাপ পরদিন আজকের জন্য আবার আসে (pay_on = আজ), নিরাপদ পথসহ। `Glance.missed` (roll, `p.on > due − LEAD`), `planned` (= due − LEAD), `late` (due পেরিয়ে গেছে), `due`। সারি লাল (`is-missed`): "Due 25 Dec — do it today · It was planned for 23 Dec. This is the safe way now:", merchant পথে "Tell them it has to reach the bank by 25 Dec.", আর প্রতিটি বিলের জন্য "Paid the City Amex bill another way?" (`pay?amount=`)। ইমেইল একবারই (নিচে)।
- নিজের টাকার সারিতে তারিখ: "By 25 Dec" (`Glance.on` = বিলগুলোর সবচেয়ে আগের due); payday সামনে থাকলে "After payday (20 Dec), by 25 Dec"; due পেরোলে "Today — it's late"।

### বেতনের দিন (`payday`; `plan.payday_of/payday_from/payday_in`, `PlanMonth.payday`, `Plan.payday`)

"Your own money for the cards each month" কার্ডে "Your money comes on [day 1–31]" (`action=payday`, ফাঁকা = সরানো); Income › Recurring-এ মাসিক আয় থাকলে "Your income “Acme” (৳50,000) comes on day 25 — use that" (`views._payday_hint`, সবচেয়ে বড়টা)। সংরক্ষণে `_impact` বার্তা (`dataclasses.replace(setup, payday=…)` দিয়ে আগে-পরে)।

- **হিসাব:** বেতন ২৬ আর City বিল due ২৫ Dec → ডিসেম্বরের ৳৩০,০০০ ওই বিলে যায় না, পুরোটা কার্ড ঘুরে; সেই টাকা থাকে UCB-র ১০ Feb বিলের জন্য। বেতন ২০ হলে ১০ Feb-এর বিলে কেবল জানুয়ারির রাখা টাকা (৳৩০,০০০, ৳৬০,০০০ নয়) — ফেব্রুয়ারির টাকা আসে ২০ Feb।
- **মনে করানো** (`alerts.payday_step`): payday-র দিন থেকে `PAYDAY_DAYS = 7` দিন, যতক্ষণ কিছু দেওয়ার বাকি — পরের payday-র আগে due এমন বিলের নিজের-টাকার অংশ: "Payday: put ৳30,000 on City Amex" (একটা কার্ড → "Paid it" = ভরা pay ফর্ম) বা "Payday: ৳45,000 for your cards" + প্রতিটি "City Amex ৳30,000 by 25 Dec"। key `plan:payday:YYYYMMDD` — ইমেইল একবার, ড্যাশবোর্ডেও (দেওয়া হলে `paid_this_month` বাজেট কমায়, তাই নিজে থেকে চলে যায়)। ফোনের ক্যালেন্ডারে পরের payday (`plan-payday-…`, সকাল ৯টায়)।

### আপনার অগ্রগতি (`plan.Progress`, `progress()`, `cheers()`, [_plan_progress.html](../../apps/cards/templates/cards/_plan_progress.html))

- `then` = `since`-এর আগের দিন শেষে সব কার্ডে দেনা (`sv._upto(st.events, since − 1, "owed")`, প্রতি কার্ড ≥ ০; EMI-র বাকি সহ), `now` = এখন (`st.owed`), `own` = তখন থেকে নিজের টাকায় দেওয়া (`OWN_ROUTES`)। সব রেকর্ড থেকে — কিছু জমা রাখা হয় না, কখনো পুরোনো হয় না। `then < ১` হলে কিছু দেখায় না।
- `pct` = (then − now) / then, ০–১০০ (পূর্ণ সংখ্যা); `milestone` ২৫/৫০/৭৫/১০০; `next_goal` = (পরের ধাপ, আর কত কমলে) — "৳46,599 less owed and you reach 50%."; দেনা বাড়লে "৳X more" ও কেন বাড়ে।
- Plan পাতার ওপরে `#progress` (plan সংরক্ষিত থাকলে): বড় %, "৳2,13,198 then → ৳1,53,198 now", ২৫·৫০·৭৫·Debt-free দাগসহ বার, "Counting from" (এ মাস ও আগের ৫ মাসের ১ তারিখ, আজ, বর্তমানটি; `action=since`, ভবিষ্যৎ নয়)। ড্যাশবোর্ডের Pay plan কার্ডে ছোট রূপ (লিংক → `#progress`)।
- **অভিনন্দন** (`cheers`): সব কার্ড শেষ (`all`), কোনো কার্ড তখন দেনা ছিল আর এখন নেই (`card`), ২৫/৫০/৭৫% (`pct`) — confetti (reduced-motion-এ বন্ধ), "Thanks!" (`action=cheered`) দিলে আর দেখায় না। key-তে `since` থাকে: গোনার দিন বদলালে আবার নতুন করে।

### দেরি করা merchant-কে আগে বলা (`Setup.lead`, `Part.lead`, `Plan.way_late`)

প্রত্যেক merchant-এর নিজের `lead` (`Way.lead`), তাই একজনের দেরিতে অন্যদের ধাপ সরে না ([merchant-choice.md](merchant-choice.md))। একজন merchant শেষ ১৮০ দিনে কোনো বিল দেরিতে দিয়ে থাকলে (`merchant_record`, দেখুন [merchants-and-mobile-banking.md](merchants-and-mobile-banking.md)) `lead` = ২ + সবচেয়ে বেশি দেরি (সর্বোচ্চ ৭): প্রতিটি বিলের `pay_on = due − lead`, `Part.lead`-এ রাখা — "দিন পেরিয়ে গেছে" (`Glance.missed`, `planned`) ও `_candidates`-এর `rush` সেটাই ধরে। Plan পাতায় নোট: "Rahim paid the City Amex bill of 25 Dec late, so the plan asks them 4 days before each pay-by date instead of 2." + "See how they've done"।

টাকা ফেরত দিতে সাধারণত এক দিনের বেশি লাগালেও `lead` বাড়ে (`Turn.lead`, সর্বোচ্চ ১৪): দুটোর মধ্যে বড়টা, `plan.lead_of`। তখন `Plan.way_slow` থাকে আর নোটে সেই কারণটা লেখা হয় ([merchant-turnaround.md](merchant-turnaround.md))।

### এ মাসের গতি (`plan.Pace`, `pace()`, [_plan_pace.html](../../apps/cards/templates/cards/_plan_pace.html))

- `meant` = এ মাসে নিজের টাকা থেকে এ পর্যন্ত দেওয়া (`Plan.paid_now`) + এ মাসের বাকি বাজেট + আগের মাসের রাখা টাকা। `bills` = এ মাসের বিলে নিজের টাকার অংশ (কার্ড, টাকা, due); `left`, `kept` (এ মাসে লাগবে না — পরের বিলের জন্য), `pct`, `days_left`।
- `behind` = মাসের শেষ `PACE_DAYS = 7` দিন আর কিছু বাকি। তখন হলুদ: "৳12,000 still to put in, and 6 days left this month: City Amex ৳12,000 by 25 Dec", "Pay ৳12,000 on City Amex" আর "Less this month? Change it" (`#m-YYYY-MM`)। দেওয়া হলে "This month's share is in. Well done." বা কত আলাদা রাখবেন।
- Plan পাতায় অগ্রগতির কার্ডে (না থাকলে আলাদা কার্ড `#pace`), আর "Card step today" পাতায়।
- **মনে করানো** (`alerts.pace_step`): `behind` হলে key `plan:pace:YYYY-MM` — ইমেইল মাসে একবার, ড্যাশবোর্ডে দেওয়া পর্যন্ত: "December: ৳12,000 of your own money still to put in", বোতাম "Pay ৳12,000" (এক কার্ড)। payday-র মনে করানো চললে এটা আসে না (`payday_step(...) or pace_step(...)`)।

### আপনার সাফল্য (`plan.wins`)

অগ্রগতি গোনার দিন থেকে দিনে দিনে রেকর্ড থেকে: প্রতিটি ধাপ (২৫/৫০/৭৫/১০০% শোধ) আর প্রতিটি কার্ডের দেনা শেষ — **প্রথম যেদিন** হলো। পরে নতুন খরচে আবার নিচে নামলেও জেতা ধাপ থাকে। অগ্রগতি কার্ডে "Your wins · 5" (৩টি পর্যন্ত খোলা), নতুনটা আগে, তারিখসহ। কিছুই জমা থাকে না।

### "Card step today" (`cards/today/`, `views.today_view`, `_today_steps`, [today.html](../../apps/cards/templates/cards/today.html))

হোম স্ক্রিনের জন্য ছোট পাতা: দিন ও তারিখ; জরুরি সতর্কতা (critical, plan-এর বাদে, ২টি); **এখন করার একটা কাজ** — দিন পেরোনো ধাপ আগে, তারপর দিন খোলা অন্য-কার্ডের ধাপ, merchant-এর পাওনা, নিজের টাকা, যা দেওয়া যাচ্ছে না — "Mark as done"-সহ (একই [_plan_step.html](../../apps/cards/templates/cards/_plan_step.html), glance-এর সারি); "Also this month" (৩টি পর্যন্ত); "Coming next" (দিন শুরু হয়নি এমন, তারিখের ছোট ক্যালেন্ডারসহ); এ মাসের গতি; ছোট অগ্রগতি; প্ল্যান খোলার বোতাম; আর "Put this on your phone's home screen" — অ্যাপ ইনস্টল, "All shortcuts"-এ "Card step today" বাছাই (`launcher.SHORTCUTS["card_today"]`), তারপর আইকনে চেপে ধরে শর্টকাট হোম স্ক্রিনে টেনে রাখা। (ওয়েব অ্যাপ Android-এ আসল widget বানাতে পারে না; এটাই সবচেয়ে কাছের।) ড্যাশবোর্ডের Pay plan কার্ডে লিংক।

কোনো ধাপ না থাকলে পাতা পরের বিলটার নাম, এ পর্যন্ত কত আর কোন তারিখের মধ্যে, তা বলে (`ahead`, ৩১ ডিসেম্বর ২০২৬)। আগে লেখা থাকত নিজের টাকাতেই হয়ে যাবে, যা সব সময় সত্যি ছিল না।

### "Did Rahim pay it?" (`plan.merchant_asks`, `views.merchant_ask_view`, [_merchant_ask.html](../../apps/cards/templates/cards/_merchant_ask.html))

- **নিজের টাকায় হয়ে যায় কি না (৩১ ডিসেম্বর ২০২৬):** কোনো বিল দেরি হয়ে গেলে আর প্রথম ধাপ মার্চেন্ট দিয়ে হলে (`roll`) বা টাকা কম পড়লে (`short`), ওয়ালেটে সব দেরি হওয়া বিলের টাকা থাকলে ওপরে বলে দেয় (`_own_enough`): নিজে দিলে আজই সুদ থামে, কেউ cut রাখে না।
- কাকে জিজ্ঞেস: merchant-এর দেওয়া বিল (`PAY`, `route=MERCHANT`, merchant আছে) যেটা **সেই দিনেই বা আগে** লেখা হয়েছিল (`localtime(created_at).date() ≤ date` — পরে লেখা মানে তখন জানাই ছিল), তারিখের **পরের দিন থেকে** `ASK_DAYS = 10` দিন, আর `card_plan["asked"]`-এ নেই। প্রতিটিতে `.due` = যে বিল মেটায় তার pay-by date (`due_for(bill_before(bill_for(date)))`)।
- কোথায়: "Card step today" (`#asks`, সবার ওপরে), ড্যাশবোর্ড (Pay plan কার্ডের আগে), Plan পাতা (ওপরে)। লেখা: "Did Rahim pay the City Amex bill? ৳1,83,198 · marked paid 23 Dec · pay by 25 Dec"।
- উত্তর (`POST cards/merchant-ask/<pk>/`, `answer=`; `next` দিয়ে ফেরত, নাহলে `card_today#asks`):
  - `ontime` — যেমন আছে থাকে, `asked`-এ যোগ: "Good — Rahim paid on time."।
  - `late` + `date` (তারিখের পরে, আজের পরে নয়; নাহলে ভুল দেখায়) — পেমেন্টের তারিখ সেই দিনে সরে, `asked`-এ **নতুন তারিখে** রাখা হয়। due পেরোলে: "That's after the pay-by date (25 Dec): from now on the plan asks Rahim a few days earlier." — `merchant_record` সেটা দেরি হিসেবে গোনে, `lead` বাড়ে।
  - `notyet` (`data-confirm`) — পেমেন্টটা Recently deleted-এ যায় (`delete_with_undo`, Undo সহ): বিলে আবার বাকি দেখায়, merchant আবার পাওনা। তারপর যে পাতায় ফেরে সেখানে **একবার** ([_merchant_remind.html](../../apps/cards/templates/cards/_merchant_remind.html), session-এ `card_remind`, `views._remind`): "Send Rahim a reminder?" — লেখা বার্তা (`_remind_text`: "Hi Rahim, the City Amex bill (৳1,83,198) is due 25 Dec…" / ফেরতের জন্য "I haven't got the ৳2,10,000 yet…") আর "Send on WhatsApp" (`watch.wa_link`, merchant-এর `phone` থাকলে সরাসরি — ০১… হলে ৮৮ যোগ; না থাকলে chat বাছাই ও "Add Rahim's number")।
- ইমেইল (`alerts.ask_steps`): key `ask:<pk>`, info, **ড্যাশবোর্ডে নয়** (সেখানে প্রশ্নটা নিজেই আছে), বোতাম "Answer" → `card_today#asks`।
- **ফেরত টাকাও** (`.ask = "back"`, `views.merchant_ask_back_view`, `POST cards/merchant-ask-back/<pk>/`): merchant-এর হাতে ফেরত (`MerchantReturn`, ≥ ৳১) একই নিয়মে — "Did Rahim hand you the ৳2,10,000? into Bank account · marked received 1 Dec"। `late` হলে ফেরতের তারিখ সেই দিনে সরে (ওয়ালেট তখন পায়) আর `card_plan["cash_late"]`-এ যায়: "Rahim's record shows the cash came 2 days late."; `notyet` হলে ফেরতটা Recently deleted-এ, merchant আবার পাওনা। ইমেইল key `askback:<pk>`। দুই রকম প্রশ্নই তারিখ ক্রমে একই বাক্সে (`views._ask_answer` একই নিয়ম চালায়)।

### আপনার বছর (`plan.YearJourney`, `year_journey()`, [_year_journey.html](../../apps/cards/templates/cards/_year_journey.html))

**ডিসেম্বরের শেষ সপ্তাহ** (`alerts.year_end_step`, ২৪–৩১ Dec, `YEAR_END_DAY`): "Your 2026 on the cards" — বছরের লাইন (`year_line`) আর পরের বছরের লক্ষ্য (`alerts.next_year_goal`), key `yearend:<বছর>` (info, ইমেইল + ড্যাশবোর্ড), বোতাম "See your year" → `card_year?year=…` ([এক পেজে পুরো বছর](year-on-one-page.md))। লক্ষ্য plan থেকে: কার্ড শেষ ও AutoSave চালু — "2027 goal: ৳3,60,000 into “Emergency fund” — ৳30,000 a month."; শেষ কিন্তু AutoSave নেই — মাসিক টাকা সঞ্চয়ে, বছর শেষে কত; `free_by` পরের বছরে — "every card clear by June 2027 — keep ৳30,000 a month going in."; আরও পরে — "keep ৳30,000 a month going in — the cards are clear by …"; ৩ বছরেও না — "put in more each month"; মাসিক টাকা নেই — pay plan-এ লিখতে বলে। ডিসেম্বরে চলতি বছরের review পাতার যাত্রা-কার্ডেও এই লক্ষ্য (`next_goal`, সোনালি বাক্স)।

Card review পাতায় (`#journey`, hero-র পরে): বছরের শুরুতে (১ জানুয়ারির আগের দিন শেষে) সব কার্ডে দেনা → বছরের শেষে (চলতি বছরে আজ); শোধ ও % বা "বেশি দেনা"; নিজের টাকা (`OWN_ROUTES`), merchant-দের cut (`MERCHANT`-এর `fee`), কার্ডের ফি (অন্য কার্ডে বিল দেওয়া + নগদ তোলার `fee`), ব্যাংকের চার্জ (`CHARGE`); এগুলোর যোগফল ("Moving the bills around cost ৳3,198 this year."); মাসে মাসে নিজের টাকার বার (সেরা মাস গাঢ়, hover-এ মাস ও টাকা); বছরের সাফল্য (`wins`, ১ জানুয়ারি থেকে `Progress` দিয়ে)। কিছু না থাকলে (`empty`) দেখায় না; ভবিষ্যৎ বছরে `None`। Plan পাতার অগ্রগতিতে "Your 2026 on the cards" লিংক। জানুয়ারির "card review is ready" সতর্কতার লেখার শুরুতে এক লাইন (`alerts.year_line`): "2027 on your cards: ৳2,13,198 paid off, 5 wins."।

### কার্ড শেষ — এবার সঞ্চয় (`views._goal_offer`, `plan_goal_view`, [_plan_goal.html](../../apps/cards/templates/cards/_plan_goal.html))

- কখন: `monthly` সংরক্ষিত, আর কোনো বিল নেই **অথবা** `free_by` আজ থেকে `GOAL_SOON = 92` দিনের মধ্যে। Plan পাতায় (glance-এর পরে বা "Nothing to pay" এর নিচে, `#goal`) ও "Card step today"-তে।
- প্রস্তাব: "You've been putting ৳30,000 a month into the cards. Keep putting it aside — into savings this time. In six months that's ৳1,80,000…" — ফর্ম: নতুন লক্ষ্য (নাম "Emergency fund", লক্ষ্য = মাসিক × ৬) বা চলতি লক্ষ্য বাছাই, মাসে কত, প্রথম জমা (কার্ড শেষ হওয়ার পরের payday, payday না থাকলে পরের মাসের ১ তারিখ)।
- `POST cards/plan/goal/`: `SavingsGoal` (নতুন হলে) + `AutoSave` (`update_or_create`, monthly, `next_run_date = start_date = প্রথম জমা`), `catch_up_autosaves`, তারপর লক্ষ্যের পাতা। প্রথম জমা আজের আগে বা লক্ষ্যের টাকা না দিলে ভুল দেখায়। নতুন model/field নয় — goals অ্যাপেরই, backup-এ আগে থেকেই আছে।
- চালু AutoSave থাকলে প্রস্তাবের জায়গায় **আপনার সঞ্চয়** (`goal["p"]` = `goals.services.progress`): লক্ষ্যের নাম, বড় %, সবুজ বার, "৳30,000 of ৳1,80,000", "৳30,000 goes in on 20 Jan", "At this pace you get there by May 2027." (পূর্ণ হলে "Reached — well done!") — লক্ষ্যের পাতার লিংক। Plan পাতা, "Card step today" (সেখানে তখন দেনার বার দেখায় না — সঞ্চয়ই) আর কার্ডের ড্যাশবোর্ড (`compact`: প্রস্তাব এক লাইনে "Cards clear — save ৳30,000 a month now?" → `card_plan#goal`)।
- `_goal_offer(user, plan, today)` — মাসিক টাকা ও payday `Plan` থেকে।
- **লক্ষ্য পূর্ণ হলে** (`reached_at` শেষ `GOAL_CHEER_DAYS = 60` দিনে, auto-save তখন নিজেই থামে): confetti-সহ "You did it — “Emergency fund” is full! ৳1,80,000 saved, reached on 20 Jan…", তিনটি পথ — **Raise the target** (`POST cards/plan/goal/<pk>/more/`, `plan_goal_more_view`: নতুন লক্ষ্য জমানোর চেয়ে বেশি হতে হবে, প্রস্তাব = লক্ষ্য + মাসিক × ৬; `sync_reached` পূর্ণতা মোছে, AutoSave আবার চালু — পরের তারিখ থেকে, পেছনের মাস ভরে না), **Start a new goal** (একই ফর্ম, [_plan_goal_form.html](../../apps/cards/templates/cards/_plan_goal_form.html), নাম ফাঁকা), **Not now** (`action=cheered`, key `goal:<নাম>@<reached_at>` — `card_plan["cheered"]`-এ; তারপর সাধারণ প্রস্তাব)। ড্যাশবোর্ডে এক লাইনে।
- **পথের মাইলফলক** (`SAVE_MILESTONES = (25, 50, 75)`): চালু AutoSave-এর লক্ষ্যে জমা ২৫ / ৫০ / ৭৫ % ছুঁলে সঞ্চয়ের কার্ডের ওপরে একটি অভিনন্দন — "A quarter of “Emergency fund” saved!" / "Halfway to …!" / "Three-quarters of … — the last stretch!" (৭৫-এ সোনালি রিং), "৳30,000 of ৳1,20,000 put away — money that used to go on interest and merchants' cuts. Keep going and it's full by …"। একসঙ্গে কয়েকটা পার হলে শুধু সবচেয়ে বড়টা। **Thanks!** = `action=cheered`, key `save:<লক্ষ্যের নাম>:<target>@<২৫|৫০|৭৫>` (`card_plan["cheered"]`; লক্ষ্য বাড়ালে target বদলায় — নতুন মাইলফলক আবার দেখায়)। পূর্ণ হলে এটা নয় — পূর্ণতার নিজের অভিনন্দন। সঞ্চয়ের বারে ২৫/৫০/৭৫-এ ছোট দাগ (`.pg-save-tick`, পার হলে হালকা)। Plan পাতা, "Card step today", ড্যাশবোর্ড — "Thanks!" যে পাতা থেকে সেখানেই ফেরে (`next`)।

### আবার দেনা জমছে (`plan.Guard`, `guard()`, [_card_guard.html](../../apps/cards/templates/cards/_card_guard.html))

রেকর্ড থেকে দিনে দিনে: সব কার্ডের মোট দেনা আগে ≥ ৳১ ছিল, তারপর < ৳১ হয়েছে (শেষ এমন দিন = `cleared_on`, `GUARD_DAYS = 365`-এর মধ্যে), আর এখন আবার ≥ ৳১। `due`/`bills` = প্রথম যে pay-by date-এ দিতে হবে আর কত; `needs_merchant` = plan আবার অন্য কার্ড/merchant চায় (`plan.last_roll`)। Plan সংরক্ষিত থাকলে ড্যাশবোর্ড ও "Card step today"-তে: "Keep them clear — ৳20,000 on your cards since you cleared them on 20 Dec. Pay ৳20,000 in full by 2 Feb and they stay clear…"; নিজের টাকায় না কুলালে হলুদ "Card debt is building up again" + "Open the pay plan", আর একবার ইমেইল (`alerts.guard_step`, key `guard:<cleared_on>`, warn, ড্যাশবোর্ডে নয়)।

**পরিবারের অংশ** (`Guard.family`, `plan.family_since(states, after, today)`): `cleared_on`-এর পরে অ্যাড-অন কার্ডে (`CardEntry.holder`) যা কেনা/তোলা হয়েছে, তাঁদের রিফান্ড বাদে — [(নাম, টাকা)], বেশিটা আগে, ৳১-এর কম বাদ। কার্ডে ছোট গোল চিপ: "**৳15,000** of it on Mitu's add-on card"; ইমেইলের শেষে "Of it: ৳15,000 on Mitu's add-on card, …" (`alerts._family_line`)। নতুন field নয়।

**এক চাপে মাসিক সীমা** (`Guard.family_cards`, `Guard.caps()`): যাঁর কার্ডে খরচ, সেই অ্যাড-অন কার্ডে (`AddonCard.month_cap`) সীমা না থাকলে চিপের নিচে "Set Mitu a monthly cap: [৳7,000] [৳11,000] · Another amount" — প্রস্তাব খরচের ৫০% আর ৭৫%, হাজারে নামিয়ে (অন্তত ৳1,000)। চাপলে POST `/cards/add-on/<addon>/month-cap/` (`card_addon_month_cap`, `month_cap`, `next`) → "Mitu's add-on card: up to ৳7,000 a month. You'll get a word when they come near it." (৮০%/পার হলে আগের অ্যাড-অন সতর্কতা)। "Another amount" → অ্যাড-অন ফর্মের `#id_month_cap`। সীমা থাকলে শুধু "Capped at ৳7,000 a month"।

### নতুন বিল এল — plan কীভাবে দেবে (`plan.FreshBill`, `fresh_bills()`, [_fresh_bill.html](../../apps/cards/templates/cards/_fresh_bill.html))

কোনো কার্ডের বিল শেষ `FRESH_DAYS = 3` দিনের মধ্যে তৈরি, এখনো বাকি আর due পেরোয়নি → "Card step today" ও ড্যাশবোর্ডে (plan সংরক্ষিত থাকলে) একটি কার্ড: "Your City Amex bill is ready: **৳2,13,198** · Made 5 Dec · pay by 25 Dec — paid in full, no interest."। নিচে plan-এর ওই বিলের (`current` `PlanBill`) ভাগ:
- পুরোটা নিজের টাকায় (`all_own`) → সবুজ "Your plan covers it from your own money." + "Paid it already?" (pay ফর্ম, টাকা বসানো)।
- নইলে "Your plan pays it:" চিপ — "৳30,000 own money", "৳X that Rahim owes you", "৳1,83,198 via UCB + Rahim, from 20 Dec" (বা "straight from UCB"), আর জোগাড় না হলে হলুদ "৳X not covered yet" + EMI/বেশি টাকার পরামর্শ; লিংক "See the steps in the pay plan"।
- ইমেইল: বিলের "new" (আর তখনো ৩ দিনের মধ্যে হলে "due in a week"-ও) সতর্কবার্তার শেষে একই কথা এক বাক্যে — `alerts.cover_line`: "Your pay plan covers it: ৳30,000 from your own money, ৳1,83,198 through UCB and Rahim, from 20 Dec."। `alerts.build` এখন plan একবারই হিসাব করে (`_plan_for`) আর `plan_steps`-কে দেয়।
- **সেখানেই স্টেটমেন্ট মেলানো**: "Got the bank's statement? Type its total:" — ৳ ঘর + "Check" → POST `card_bill_check` (শুধু `total`), ফলাফল check পাতায় (`?done=1`)। এরপর বিল-কার্ডে `FreshBill.checked` (সর্বশেষ `BillCheck`, `ok` = ৳১-এর কম পার্থক্য): সবুজ "The bank's statement says ৳2,13,198 too — it matches." বা হলুদ "…— it doesn't match. See why"। `FreshBill.bill_total` = বিলের `closing`।

### "Card step today"-তে "Thinking of buying something?"

ভাঁজ করা বাক্স (`td-try`) — একই [_plan_try.html](../../apps/cards/templates/cards/_plan_try.html) (`bare=True`, `try_action=card_today`), হিসাব `views._try` (Plan পাতার সাথে ভাগ করা)। কিস্তিতে কিনলে (`try_months`, `try_rate`, `try_fee`, `try_flat`) কী হয় তা-ও দেখায় — [emi.md](emi.md)। `?try_card=…&try_amount=…` থাকলে খোলা অবস্থায় ফলাফলসহ।

### মাসিক ইমেইলে পে প্ল্যান (`alerts.plan_digest`)

মাসের শুরুর সারাংশ ইমেইলে (`email.send_summary`, plan সংরক্ষিত থাকলে): "Your pay plan for December" — অগ্রগতি ("4% paid off since 2 Dec · ৳2,13,198 → ৳2,03,198"), এ মাসের প্রতিটি ধাপ এক লাইনে (এ মাসে বিল না থাকলে পরের মাসের), মাসিক টাকা · payday · merchant কবে পর্যন্ত · কবে শেষ, আর "Open the pay plan"। ব্যর্থ হলে ইমেইল এটা ছাড়াই যায় (log হয়)।

### কোনো মাসে আলাদা টাকা ("One month different?")

"Your own money for the cards each month" কার্ডে: মাস বাছাই (আগামী ১২ মাস, এখনকার টাকাসহ) + টাকা (০-ও চলে) → `action=month`, `to=own`। হাতে বসানো মাসগুলোর তালিকা, প্রতিটিতে "Use the usual amount"। পেরিয়ে যাওয়া মাস নেওয়া হয় না।

### টাকা বদলালে কী বদলাল (`views._impact`)

মাসিক টাকা, কোনো মাসের টাকা বা "usual"-এ ফেরার পরে বার্তা: "Merchants needed until Mar 2027 — was Jun 2027. Cards clear by 10 May 2027 — was 10 Aug 2027. Merchants' cut ৳4,971 — was ৳6,953." — যা বদলেছে শুধু সেটুকু; এই টাকায় কোনো বিল short হলে তা-ও। `to` (`glance` / `own` / `sooner`) থাকলে সেখানে ফেরত।

### "What if I pay more, or less?" — স্লাইডার (`plan.sooner()`, `plan.slower()`, `views._sooner`, [_plan_sooner.html](../../apps/cards/templates/cards/_plan_sooner.html))

- `SOONER` = ১,০০০ … ২,০০,০০০ — মাসিক টাকার ওপর এত বেশি দিলে (হাতে বসানো মাস যেমন আছে) পুরো প্ল্যান আবার (`simulate`, ~১ ms)। যে ধাপে দেখার মতো কিছু বদলায় না (merchant কবে পর্যন্ত, কবে শেষ, cut, short) তা বাদ। থামে যখন merchant লাগে কেবল এ মাসে বা একদমই না (এরপর বেশি টাকা শুধু এ মাসের ধাপ ছোট করে), বা বাড়তি টাকা মোট দেনার বেশি।
- **কম দিলে** (`LESS`, `slower`): এখনকার টাকা থেকে ধাপে ধাপে ০ পর্যন্ত। `at` = এখন যে ধাপে; `−`/`+` বোতাম, "Back to now"। খারাপ দিকে গেলে `until_w`/`free_w`/`cost_w` রং বদলায়। দুই মাসের টাকা একই বিলে যায় বলে সামান্য কমে শেষ দিন না-ও বদলাতে পারে, তখন শুধু cut বাড়ে।
- প্রতিটি ধাপের সব লেখা ও টাকা server-এ তৈরি (`json_script`) — স্লাইডার কেবল একটা বেছে নেয়; ইন্টারনেট ছাড়াও চলে, বাংলাতেও। দেখায়: "+৳10,000 a month · ৳40,000 a month in all", merchant কবে পর্যন্ত / কার্ড কবে শেষ / cut — "3 months sooner", "৳1,982 less"।
- চার্ট: প্রতি মাসের শেষে কার্ডে কত বাকি (`left_after`), সবচেয়ে উঁচু মাস = ১০০%; সর্বোচ্চ ২৪ মাস, আগে শেষ হওয়া প্ল্যানে বাকি মাস ০। স্লাইডার সরালে "As now" ড্যাশ দেওয়া রেখায় পেছনে। প্রতিটি বারে hover/focus-এ মাস ও টাকা।
- "Use ৳40,000 a month" → `action=monthly`, `to=sooner`। নিচে আগের মতো ৩/৬/১২ মাসের লক্ষ্য (`targets`)।

### "Cards clear by"-এর ব্যাখ্যা

`Plan.emis` এখন সত্যি কেবল যখন শেষ বিলটাই শেষ EMI কিস্তির বিল (`Setup.emi_due` ≥ `free_by`) — তখন "The last EMI installment", নাহলে "The last bill paid"। (আগে EMI না থাকলেও merchant-এর শেষ ধাপ পরের মাসে শোধ হলে ভুল করে "EMI" দেখাত।)

### তারিখের সীমা কখনো limit পার করে না (`earliest()`, `Part.after`)

"X থেকে Y-এর মধ্যে করুন" — সেই সীমার **যেকোনো দিনে** (এমনকি সব ধাপ সবচেয়ে আগের দিনে একসাথে করলেও) কোনো কার্ড limit পার হয় না।

- `simulate()` প্রতিটি কার্ডে `moves` রাখে: (দিন, room-এর বদল, বিল) — roll-এ −charge, সুদ −, বিল দিলে +।
- `earliest(pk, charge, first, on)` পেছন দিকে হাঁটে; যে বিল শোধ না হলে room যথেষ্ট নয়, ধাপটা তার pay_on-এর আগে শুরু হয় না, এবং `Part.after` = সেই বিল → UI: "আগে … বিলটা দিন — তাতে কার্ডে জায়গা খালি হবে।"
- ঋণাত্মক বদল (অন্য roll) "হয়ে গেছে" ধরা হয় — তাই একসাথে আগে করা ধাপও নিরাপদ।

### এ মাসে আগেই নিজের টাকা দেওয়া (`paid_this_month`, `PlanMonth.paid`)

এ মাসে নিজের টাকা থেকে কার্ডে যা দেওয়া হয়েছে (`OWN_ROUTES` = সরাসরি, MFS বিল, MFS→ব্যাংক) তা এ মাসের বাজেট থেকে বাদ — দুবার গোনা হয় না। মাসের টাকা হাতে বসানো (override) থাকলে বাদ যায় না: সেই অঙ্কটাই "এখনও দেওয়ার বাকি"। Wallet hint-ও এই বাকি বাজেট দেখায়।

### Cut-এর হিসাব

`cut = charge − net` — দুই পথেই। merchant যে পয়সা ফেরত দেয় না তা-ও তার cut (দেখুন [merchant চক্র](merchants-and-mobile-banking.md))। তাই "merchant-এর কাছে ৳০.০৩ পাওনা" জাতীয় অবশিষ্ট থাকে না।

### আলাদা ডকে

- [বেতন এলে: কত টাকা কার্ডের জন্য](salary-to-plan.md) (`#income`, `card_plan["income"]`)
- [মাস শেষে: প্ল্যান কী বলেছিল, কী করেছেন](month-review.md) (`PlanMonthSaid`)
- [plan আগে থেকে তৈরি রাখা](plan-kept-ready.md) (`simulate_kept`)
- [merchant পারছেন না, পরের ভালো জন](merchant-choice.md) (`Setup.refused`, `backup`)
- [কার্ডে রোজকার কেনাকাটা প্ল্যানে ধরা](everyday-shopping.md) (`#usual`, `card_plan["usual"]`)
- [merchant টাকাটা দিয়েছেন কি না](merchant-money-question.md) (`#back`, `card_plan["back_quiet"]`)
- [merchant সাধারণত কত দিনে ফেরত দেন, আর প্ল্যান কীভাবে মানে](merchant-turnaround.md) (`Setup.turns`, `Setup.arrivals`, `Plan.waits`, `Part.comes`)
- [merchant কবে, কয়টায় ফেরত দেবেন](merchant-give-back-time.md) (`Setup.said`)
- [প্রথমবার হাত ধরে দেখানো](plan-walk.md) (`?tour=1`, `card_plan["tour"]`)
- [মার্চেন্ট নাকি ইএমআই?](emi.md) (`cards/emi/compare/`)

### যাচাই (tests)

- [test_plan_fuzz.py](../../apps/cards/tests/test_plan_fuzz.py)-এর `KeptBackTests` — পরের বিলের জন্য টাকা রাখলে কখনো বেশি বাকি থাকে না; সব বিল হয়ে গেলে plan হুবহু একই।
- [test_plan_cycle.py](../../apps/cards/tests/test_plan_cycle.py) — ৩ কার্ড (City Amex ৩ লাখ, EBL ২ লাখ, UCB ২ লাখ), Rahim ১.৫%, বেতন থেকে ৳৩০,০০০: ২,১৩,১৯৮ নেওয়া → মাসে মাসে হাতে হিসাব করা প্রতিটি অঙ্ক; plan মেনে চললে plan একই থাকে; কম বেতনের মাস; অপেক্ষার সীমা।
- [test_plan_sooner.py](../../apps/cards/tests/test_plan_sooner.py) — মাসে ৳১০,০০০ বেশি দিলে প্রতিটি মাস হাতে হিসাব করা; বেশি টাকায় কখনো খারাপ হয় না; স্লাইডারের লেখা; কোনো মাসে কম; "Mark as done" লিংক; দিন শুরু ও শেষ দিনের ইমেইল key; ক্যালেন্ডার ইভেন্ট।
- [test_plan_progress.py](../../apps/cards/tests/test_plan_progress.py) — payday ২৬ ও ২০-এ বিলের নিজের টাকা/কার্ড ভাগ; payday সংরক্ষণ ও ভুল দিন; payday মনে করানো (১৯/২০/২৩ Dec, দেওয়ার পরে নেই) ও ক্যালেন্ডার; দিন পেরোনো ধাপ (২৩ নয়, ২৪-এ হ্যাঁ, পাতার লেখা, ইমেইল key একবার, late) ও তখন কার্ড-থেকে-সরাসরি পথ আগে; অগ্রগতি (১৪%, পরের লক্ষ্য ৳23,299.50), প্রথম সংরক্ষণে `since`, ভুল দিন, ৫০%-এর অভিনন্দন ও "Thanks!", সব শেষ; মাসিক ইমেইলে প্ল্যান।
- [test_plan_pace_wins.py](../../apps/cards/tests/test_plan_pace_wins.py) — Rahim ২ দিন দেরিতে বিল দিলে রেকর্ড, lead ৪, প্রতিটি পরের ধাপ due − ৪, plan ও merchant পাতার লেখা; সময়মতো হলে lead ২; ১৮০ দিন পরে দেরি আর গোনা হয় না; "When did they do it?" আগের দিন হলে ভুল; এ মাসের গতি (১৬ Dec, ২৫ Dec-এ ৳18,000 দিয়ে পিছিয়ে, মনে করানো, পুরো দিলে শেষ); সাফল্যের তারিখ (২৫% ১৬ Dec … সব শেষ ২২ Dec) ও নতুন খরচেও থেকে যাওয়া; "Card step today"-এর কাজ, দিন পেরোনো ধাপ আগে, কার্ড ছাড়া, শর্টকাট।
- [test_plan_year_goal.py](../../apps/cards/tests/test_plan_year_goal.py) — "Did Rahim pay it?": দিনেই নয়, পরের দিন থেকে (তিন পাতায় ও ইমেইলে), সময়মতো, পরে (তারিখ সরে, lead ৪; due-র আগে হলে বাড়তি কথা নেই; ভুল তারিখ), এখনো না (Recently deleted, merchant আবার পাওনা, বিল বাকি), পরে লেখা বা ১০ দিন পেরোলে জিজ্ঞেস নয়, অন্যের পেমেন্টে 404, শেষ ৬০টি; আপনার বছর (২০২৬-এ দেনা বেড়েছে আর cut, ২০২৭-এ পুরো শোধ ও ৫টি সাফল্য, পাতার লেখা, ভবিষ্যৎ বছর, জানুয়ারির লাইন, plan পাতার লিংক); সঞ্চয়ের প্রস্তাব (দেনা থাকলে নয়, ১০ Feb-এ শেষ হলে ১ Mar থেকে, সব শেষ হলে লক্ষ্য ও AutoSave তৈরি, payday-তে শুরু, চলতি লক্ষ্যে, ভুল তারিখ/লক্ষ্য); today পাতায় "Thinking of buying?"।
- [test_plan_board_saving.py](../../apps/cards/tests/test_plan_board_saving.py) — ফেরত টাকার প্রশ্ন (পরের দিন, পাতা ও ইমেইল, সময়মতো, পরে — তারিখ সরে ও `cash_late`, merchant পাতায়, ১৮০ দিন পরে গোনা নয়; এখনো না — merchant আবার পাওনা; অন্যের 404); "Who pays on time" (সময়মতো আগে ও Best pick ও আগে থেকে বাছা, দেরি করলে শেষে, একজন নতুন merchant-এ তালিকা নেই); ডিসেম্বরের শেষ সপ্তাহ (২৩-এ নয়, ২৪-এ হ্যাঁ, review পাতায় লক্ষ্য, নভেম্বরে নয়) ও লক্ষ্যের লেখা; কার্ড শেষ হলে ড্যাশবোর্ডে প্রস্তাব, AutoSave-এর পর তিন পাতায় সঞ্চয় (১৬%, পরের জমা)।
- [test_plan_remind_guard.py](../../apps/cards/tests/test_plan_remind_guard.py) — "Not yet"-এর পর WhatsApp বার্তা (একবারই, নম্বর না থাকলে "Add Rahim's number", নম্বরে 88 যোগ), merchant পাতায় "Remind on WhatsApp", টাকা ফেরতের বার্তা; merchant-এর note check পাতায়, plan-এর ধাপে, ফর্মের লেখা; লক্ষ্য পূর্ণ (অভিনন্দন, প্রস্তাবিত নতুন লক্ষ্য, ড্যাশবোর্ড), লক্ষ্য বাড়ানো (AutoSave আবার, পরের তারিখ), কম লক্ষ্য ভুল, "Not now", নতুন লক্ষ্য; আবার দেনা (কখনো শেষ হয়নি/শেষ হয়ে কিছু নেই — না, অল্প — info ও ইমেইল নয়, বেশি — warn ও ইমেইল, plan না থাকলে না)।
- [test_plan_heads_up.py](../../apps/cards/tests/test_plan_heads_up.py) — ডলারের ব্যাজ (records, কার্ড, রেকর্ডের পাতা "Paid in dollars · $100", ডলারের subscription, টাকার রেকর্ডে নয়); merchant-কে আগেই জানানো (লেখা, আগের দিন বোতাম ও একবার ইমেইল, আগে নয়, ধাপ চলাকালে বোতাম, নম্বরে সরাসরি); সঞ্চয়ের ২৫/৫০/৭৫ % (দাগ, ড্যাশবোর্ড, Thanks!, অর্ধেক, তিন-চতুর্থাংশ, পূর্ণ হলে নয়); নতুন বিল (ভাগের চিপ, ইমেইলের বাক্য, পুরো নিজের টাকায়, ৩ দিন পরে নয়); আবার দেনায় পরিবারের অংশ (রিফান্ড বাদ, ইমেইল, পরিষ্কারের আগেরটা নয়)।
- [test_plan_fuzz.py](../../apps/cards/tests/test_plan_fuzz.py) — ১০০০টি এলোমেলো সেটআপ: অংশের যোগফল = বিল, charge/cut/back_by, room পুনরায় চালিয়ে দেখা, সীমার প্রতিটি দিনে ও সবচেয়ে খারাপ অবস্থায় limit পার না হওয়া, `after`, glance-এর যোগফল, merchant-এর পাওনার বেশি না, নিজের টাকা বাজেটের বেশি না।

## Check (`cards/check/`, [check.py](../../apps/cards/check.py))

merchant-এ কার্ড দিয়ে দেওয়ার **আগে**: পরের মাসে কি শোধ করা যাবে?

ইনপুট: কার্ডে কত (বা হাতে কত চান), merchant-এর cut, কার্ড (ঐচ্ছিক), কবে দেবেন, মাসে নিজের টাকা, merchant বিলের জন্য রেখে দেবে কিনা (`keep`)।

- সবচেয়ে বেশি কত নেওয়া যায় (`_most`) খুঁজতে plan অনেকবার হিসাব হয়: আগে শুধু পরের বিল পর্যন্ত (`simulate(horizon=…)`, অনেক দ্রুত), সেটা ঠিক থাকলে আর দরকার হলে তবেই পুরো ৩৬ মাস।

**"Who pays on time"** (`plan.merchant_board` → `BoardRow`): merchant বাছার নিচে প্রতিটি merchant — নাম, cut, আর রেকর্ড: "1 bill on time · cash back 1 time" (গত বছর; `merchant_record` + `MerchantReturn` গোনা), "Paid the City Amex bill of 25 Dec 2 days late", "Cash of 1 Dec came 3 days late" (`cash_late`), বা "Nothing paid through them yet"। ক্রম: কখনো দেরি করেননি (`good`) → নতুন (`muted`) → শেষ ১৮০ দিনে দেরি (`warn`); প্রতিটির মধ্যে কম cut আগে। প্রথমজন `good` আর একাধিক merchant থাকলে "Best pick", আর পাতা খুললে তিনিই বাছা থাকেন। চাপলে merchant ও cut বদলায় (Alpine, `aria-pressed`)। একজনই নতুন merchant হলে তালিকা দেখায় না। merchant-এর **note** ("weekdays only", "bKash only") সারিতে দেখায় — plan-এর ধাপে ("Rahim: weekdays only") আর "Did Rahim pay it?" প্রশ্নেও।

প্রতিটি সক্রিয় কার্ডে:

1. **ধরবে কি?** free limit − due date-এর আগে আসবে এমন annual fee ও EMI সুদ।
2. **পরের মাস:** pay plan এই পেমেন্টসহ আবার চালানো; ওই due date পর্যন্ত সব বিল পুরো দেওয়া যাচ্ছে কিনা।
3. **তার পরে:** পরে কোনো বিল short কিনা, বাড়তি cut, আর কত মাস বেশি merchant লাগবে।

| tone | অর্থ |
|---|---|
| `good` | নিরাপদ |
| `warn` | পরে সমস্যা, বা কার্ডের বিল বকেয়া |
| `critical` | ধরবে না বা পরের মাসে short |

কার্ড বাছাইয়ের ক্রম: tone → বকেয়াহীন → কম বাড়তি খরচ → বেশি দিন → বেশি room।

- `safe_max` / `next_max`: কার্ডটি সর্বোচ্চ কত নিতে পারে (১০০-র ধাপে, প্রতিটি মান আসলেই যাচাই করা)।
- একটি কার্ডে না ধরলে **split** (ন্যূনতম টুকরা ৳১,০০০), তারপর টুকরাগুলো একসাথে আবার যাচাই।
- বিল দিন ১০ দিনের মধ্যে থাকলে "কয়েক দিন পরে দিলে এক মাস বেশি সময়" পরামর্শ।

কার্ডের হিসাব বদলালে plan ও check দুটোই প্রভাবিত হয় — [tests](../../apps/cards/tests/) চালান।
- [test_plan_told_caps.py](../../apps/cards/tests/test_plan_told_caps.py) — রেকর্ড পাতায় শুধু ডলার/টাকা ও এ মাসের ডলার, merchant-কে জানানো মনে রাখা ("Told Rahim on 19 Dec", পুরনো মোছা, script ছাড়া), guard থেকে এক চাপে সীমা (ভুল অঙ্ক, অন্যের কার্ড), নতুন বিল-কার্ডে স্টেটমেন্ট মেলানো (মিলেছে / মেলেনি)।
- [test_plan_life.py](../../apps/cards/tests/test_plan_life.py), [test_plan_life_bank.py](../../apps/cards/tests/test_plan_life_bank.py) — **মাসের পর মাস plan মেনে চলা**, আলাদা একটা খাতার (`Book`, অ্যাপের কোনো হিসাব ব্যবহার করে না) সাথে পয়সা পর্যন্ত মিলিয়ে: ৳২.১ লাখ merchant দিয়ে নিয়ে শোধ, তারপর নতুন কেনাকাটা ও আবার; EBL ২ লাখ / UCB ৩ লাখ / DBBL ২ লাখে ৪০/৬০/৪০ হাজার; বেতন প্রতি মাসে আলাদা (শূন্যসহ); merchant নিজে বিল দেন, বা টাকা ব্যাংকে ফেরত দেন। প্রতিটি ধাপে plan, dashboard, Today, মনে করানো আর AI-এর FACTS একই অঙ্ক বলে কি না তা-ও।
- [test_plan_kept.py](../../apps/cards/tests/test_plan_kept.py) — আগের মাসের রাখা টাকা, নিজে বসানো মাস একবারই গোনা।
