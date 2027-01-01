# ভুল ব্যাংক চার্জ, লিমিট বাড়ানো, পরিবারের অ্যাড-অন কার্ড

কোড: [watch.py](../../apps/cards/watch.py)। Migration: `0010_addons_fees_limit`, `0011_family_caps_statement`, `0012_family_reminders_card_caps` (সবগুলো শুধু schema, কোনো RunPython নেই — তাই backup upgrader লাগেনি)।

নতুন ডেটা:

| মডেল / ঘর | অর্থ |
|---|---|
| `AddonCard` | একটি কার্ডে পরিবারের কারও অ্যাড-অন কার্ড: `card` (FK, `related_name="addons"`, CASCADE), `name`, `last4`, `month_cap` (ঐচ্ছিক, মাসে খরচের সীমা), `phone` (ঐচ্ছিক WhatsApp নম্বর), `pays_back` ("They pay me back", default চালু), `is_active`, `note`, `created_at` |
| `CardEntry.holder` | কে কার্ড ব্যবহার করেছেন — `AddonCard`-এর FK (null = আপনি)। `SET_NULL`: অ্যাড-অন কার্ড মুছলে এন্ট্রি থাকে, আপনার নামে |
| `CardEntry.fee_checked` | যে ব্যাংক চার্জ অ্যাপ সন্দেহ করেছিল, তা "ঠিক আছে" বলা হয়েছে বা ফেরত পাওয়া গেছে — আর সতর্ক করা হয় না |
| `Card.limit_nudged` | শেষ কবে "লিমিট বাড়াতে বলেছি" / "এখন না" চাপা হয়েছে, বা কার্ড এডিটে লিমিট বাড়ানো হয়েছে — তারপর ৬ মাস পরামর্শ আসে না |
| `CardEntry.category` | কিসের জন্য ("What for?") — ব্যবহারকারীর নিজের `expense.ExpenseCategory`, `SET_NULL`, `related_name="+"`। শুধু লেবেল: খরচের হিসাবে কিছু যোগ হয় না। `spend` ও `refund`-এ (আর তাদের বিদেশি ফির চার্জে) |
| `AddonCap` | অ্যাড-অন কার্ডধারীর এক ধরনের (যেমন Groceries) মাসিক সীমা: `addon` (FK, `related_name="caps"`, CASCADE), `category` (FK `expense.ExpenseCategory`, CASCADE), `month_cap` (≥ ১), `created_at`। একজনের একটা ধরনে একটাই (`cards_addoncap_one_per_category`) |
| `CardCap` | আপনার নিজের মাসিক সীমা এক ধরনে, সব কার্ড মিলিয়ে: `user` (FK, `related_name="card_caps"`), `category` (FK `expense.ExpenseCategory`, CASCADE), `month_cap` (≥ ১), `created_at`। একজনের একটা ধরনে একটাই (`cards_cardcap_one_per_category`) |
| `AddonSettle` | পরিবারের কেউ এক মাসের খরচ ফেরত দিলেন: `addon` (FK, `related_name="settles"`, CASCADE), `month` (মাসের ১ তারিখ), `amount`, `wallet` (FK, `SET_NULL`, ঐচ্ছিক — দিলে সেই ওয়ালেটে +amount), `date`, `note`, `created_at` |

সব নতুন টেবিল ও ঘর backup-এ যায় (`test_backup_coverage` পাস করে)। অ্যাড-অন কার্ড মুছলে Recently deleted-এ যায় (`delete_with_undo`), ফিরিয়ে আনলে এন্ট্রির `holder`-ও ফিরে আসে।

## ১. ভুল হতে পারে এমন ব্যাংক চার্জ (`watch.fee_flags(state, today)`)

কার্ডের প্রতিটি `charge` এন্ট্রি (আজ পর্যন্ত, `fee_checked` নয়, ভ্যাট নিজে নয়) কার্ডের নিজের বিলের সাথে মেলানো হয়। "আগের বিল" = যে বিলের শেষ তারিখ (`due`) চার্জের দিনে বা তার আগে, তার মধ্যে সবচেয়ে নতুনটা (`_bill_before`) — শেষ তারিখেই লেখা লেট ফি সেই বিলেরই।

| `why` | কখন ধরা পড়ে | কখন ধরা পড়ে না |
|---|---|---|
| `late_paid` | `late` চার্জ, আর আগের বিল `paid` / `partial` (ন্যূনতম সময়মতো) / `none` (দেনা ছিল না) | আগের বিল `missed` বা `late` (দেরিতে পুরো শোধ) |
| `interest_paid` | `interest` চার্জ, আগের বিল `paid`/`none`, **তার আগের বিলও** `paid`/`none` (না থাকলেও চলে) | আগের দুটোর কোনোটা সময়মতো পুরো শোধ না হলে (দেরির সুদ এক বিল পরে আসে); বা ওই সময়ে `cash` এন্ট্রি থাকলে (cash advance-এ প্রথম দিন থেকে সুদ) |
| `annual_more` | `annual` চার্জ > কার্ডের `annual_fee` × ১.১৫ + ১ (ফি + ১৫% ভ্যাটের বেশি) | — |
| `annual_waived` | `annual` চার্জ, আর সেই ফি-বছরের মওকুফ লক্ষ্য পূরণ হয়েছিল (`waiver_at`: চার্জের দিনের সবচেয়ে কাছের ফি-বিল ধরে গোনা — `services._counts` দিয়ে, তাই `waive_rule` ও `waive_min` মেনে) | লক্ষ্য দেওয়া নেই, বা পূরণ হয়নি |
| `twice` | একই ধরন (`late`, `annual`, `interest`, `other`) আর একই অঙ্ক, একই বিলে আগে আরেকটা আছে — পরেরটা ধরা পড়ে | `vat` ও `foreign` (বিদেশি ফি নিজে থেকে যোগ হয়, দুটো সমান ডলারের কেনাকাটায় সমান হয়) |
| `before_card`, `late_again`, `interest_high` | বাংলাদেশ ব্যাংকের নিয়মের বাইরে (কার্ড পাওয়ার আগের চার্জ, এক বিলে দ্বিতীয় লেট ফি, সর্বোচ্চ হারের বেশি সুদ) — দেখুন [নিয়ম ও অধিকার](card-rules.md) | — |

- একটা চার্জে একাধিক কারণ মিললে প্রথমটা।
- ভ্যাট: একই বিলে চার্জের ~১৫% (±৳১) ভ্যাট লেখা থাকলে `FeeFlag.vat`; লেখায় "The ৳75 VAT on it should come back with it."; `FeeFlag.back` = চার্জ + ভ্যাট।
- `FeeFlag`: `entry`, `why`, `title`, `text`, `vat`, `back`, `key` (`fee:<entry pk>`)।
- `flag_for(entry, today)`: একটা এন্ট্রির flag বা `None`।

### কোথায় দেখায়

- কার্ডের পাতা (Overview, উপরের অংশের ঠিক নিচে): `_fee_flags.html` — প্রতিটায় কারণ, আর দুটো বোতাম:
  - **"Got ৳X back"** → `card_entry_add <card> refund?fee=<pk>`: refund ফর্ম, অঙ্ক (চার্জ + ভ্যাট) আর নোট ("Back: Late fee of 27 Feb") বসানো। সেভ হলে চার্জ ও তার ভ্যাট `fee_checked = True`।
  - **"It's right"** → POST `card_fee_ok` (`entry/<pk>/fee-ok/`): `fee_checked = True`।
- চার্জের নিজের পাতা (`entry_detail`): একই অংশ ("This charge may be a mistake"); যাচাই হয়ে গেলে "Checked" সারি।
- চার্জ লেখা বা এডিটের পরপরই warning message (`_watch_notes`)।
- সতর্কতা ও ইমেইল: key `fee:<entry pk>`, `warn`, বোতাম "Got it back"।
- বছরের হিসাব-নিকাশ: সেই বছরের এমন চার্জ থাকলে প্রথম টিপস "N bank charge(s) (৳X) may be a mistake…" (`CardYear.flagged`)।

## ২. লিমিট বাড়ানোর পরামর্শ (`watch.limit_nudge(state, today)`)

শর্ত (সব মিললে `LimitNudge`, নইলে `None`):

- কার্ড চালু, লিমিট দেওয়া, লিমিট পার নয়;
- `limit_nudged` নেই, বা ১৮২ দিনের বেশি আগে;
- `pay_record([state], today, days=3 বছর).streak ≥ 6` (টানা পুরো সময়মতো শোধ হওয়া বিল; শূন্য বিল গোনা হয় না, ভাঙেও না);
- সেই বিলগুলোর মধ্যে সর্বোচ্চ `closing ÷ limit` বা এখনকার ব্যবহার **≥ কার্ডের সুস্থ সীমা** (`st.target`, সাধারণ ৩০% — [healthy-use.md](healthy-use.md)) — কম ব্যবহৃত কার্ডে বড় লিমিট দরকার নেই।

`LimitNudge`: `streak`, `milestone` (৬, ১২, ১৮…), `used_pct`, `peak_pct`, `new_limit` (উদাহরণ: লিমিট × ১.৫), `peak_after`, `used_after`।

- কার্ডের পাতা: `_limit_nudge.html` (`#limit-nudge`) — "এখন" বনাম "৳X হলে" দুটো meter, "৩০%-এর নিচে ভালো, কিন্তু বেশি খরচের জন্য চাইবেন না"। বোতাম:
  - ব্যাংকের নম্বর (`CardBank.hotline`) রাখা থাকলে প্রথমে "Call UCB 16419" (`_call_bank.html`); না থাকলে কার্ডের নিচে নম্বর রাখার লিংক;
  - পুরো পাতায় যাওয়ার বোতাম (`card_limit_nudge`, নিচে);
  - "Not now" → POST একই URL, `did=later`: `limit_nudged = আজ`।
- সতর্কতা: key `limit:<card>:<milestone>`, info, ইমেইলসহ — প্রতি ৬ বিলে একবার। ব্যাংককে বলা হয়ে থাকলে (`limit_asked`) আসে না।

### লিমিট বাড়াতে বলা ([limit_ask.py](../../apps/cards/limit_ask.py), ১ জানুয়ারি ২০২৭)

- `/cards/higher-limit/` (`card_higher_limit`): সব কার্ড, কোনটায় আগে বলা ভালো।
- `/cards/<id>/higher-limit/` (`card_limit_nudge`): এক কার্ডের পাতা। কার্ড ব্লক বা বন্ধ হলে, বা লিমিট লেখা না থাকলে খোলে না।

**এখন ভালো সময়?** (`Look.verdict`) ব্যাংক সাধারণত যা দেখে:

| দেখা হয় | কখন ঠিক আছে |
|---|---|
| টানা পুরো শোধ | `watch.LIMIT_STREAK` (৬) বিল |
| কার্ড কত দিনের | `YOUNG` (১৮২ দিন); `opened_on` থাকলে |
| আগে কবে বেড়েছে | `watch.LIMIT_REST_DAYS`-এর আগে (`CardChange.LIMIT`) |
| এখন কত ভরা | `FULL` (৮০%)-এর কম, লিমিট পার নয় |
| দেরি হওয়া বিল | নেই |

- `GOOD`; `WAIT`: শুধু সময় লাগবে, `when` = কবে; `NO`: আগে কিছু ঠিক করতে হবে।
- বিলগুলো এমনিতেই সুস্থ সীমায় থাকলে (`enough`) বলে: চাইতে পারেন, কিন্তু দরকার নেই।

**কত চাইবেন** (`Try`): লিমিটের ১.২৫, ১.৫, ২ গুণ, আর যেটায় গত ১২ মাসের সবচেয়ে বড় বিল সুস্থ সীমায় থাকে; ৳৫,০০০-এ গোল। নিজের অঙ্কও দেখা যায় (`?to=`)।

**চিঠি** (`letter.higher_limit`): বাংলা বা ইংরেজি, বদলানো যায়, PDF। জমা থাকে না।

**বলার পর** (`Card.limit_asked`, `limit_asked_for`):

| `did` | কী হয় |
|---|---|
| `asked` | তারিখ ও অঙ্ক রাখে |
| `raised` | নতুন লিমিট বসে, ইতিহাসে এক লাইন, তারপর নিচের "well done" মেসেজ |
| `refused` | ছয় মাস আর পরামর্শ আসে না |
| `forget` | ভুলে চাপা হয়েছিল |

সতর্কতা `limitask:` ব্যাংক উত্তর না দেওয়া পর্যন্ত প্রতি `ServerSettings.card_dispute_days` দিনে একবার। **লিমিট যাচাইয়ের নিয়ম বদলায়নি।** ব্যাংক না বাড়ানো পর্যন্ত পুরোনো লিমিটই চলে।

Test: [test_looking_after.py](../../apps/cards/tests/test_looking_after.py) (`HigherLimit`)।

### লিমিট বাড়ানোর পর ("well done") — `views._limit_note`

কার্ড এডিটে (`card_form_view`) সেভের আগের লিমিট মনে রাখা হয়। সেভের পর:

- **লিমিট বেড়েছে** → success message: "EBL Visa's limit raised from ৳1,00,000 to ৳1,50,000 — well done!", সাথে:
  - এখন দেনা থাকলে: "What you owe now, ৳X, is 20% of it (it was 30%).";
  - নইলে সাম্প্রতিক সবচেয়ে বড় বিল থাকলে: "Your biggest recent bill, ৳X, would be 26% (it was 40%)." (`limit_nudge`-এর মতো একই হিসাব);
  - তারপর টিপস: ৩০%-এর নিচে থাকলে "Keep spending as before…", নইলে ৩০%-এর নিচে নামানোর পরামর্শ।
  - `limit_nudged = আজ` — তাই পরের ৬ মাস "লিমিট বাড়াতে বলুন" আর আসে না।
- **লিমিট কমেছে** → info message নতুন হার দিয়ে; দেনা নতুন লিমিট পার হলে warning ("you're over it — new purchases will be blocked until you pay")। **লিমিট যাচাইয়ের নিয়ম বদলায়নি।**
- লিমিট একই → আগের মতো "Saved: …"।

## ৩. পরিবারের অ্যাড-অন কার্ড

অ্যাড-অন (supplementary) কার্ডের লিমিট ও বিল মূল কার্ডেরই। তাই আলাদা কার্ড নয় — মূল কার্ডের এন্ট্রিতে শুধু "কে ব্যবহার করেছেন"। **লিমিট যাচাই আগের মতোই** — তাঁদের কেনাকাটাও মূল কার্ডের লিমিটে গোনা হয়।

### পাতা ও URL

| URL | কাজ |
|---|---|
| `<pk>/add-on/` (`card_addon_add`) | যোগ — `AddonForm` (নাম, শেষ ৪ সংখ্যা, মাসিক সীমা, নোট) |
| `add-on/<id>/edit/` (`card_addon_edit`) | এডিট (+ "In use") ও মোছা |
| `add-on/<id>/delete/` (`card_addon_delete`) | POST, Recently deleted-এ যায়; এন্ট্রি থাকে, `holder` খালি |

- একই কার্ডে একই নাম দুবার নয় (case বাদে)। শেষ ৪টি সংখ্যা হলে ঠিক ৪টি অঙ্ক।
- কার্ডের পাতা:
  - Overview-এ "Family add-on cards" (`_addons.html`, `#addons`): প্রতিজনের এ মাসের খরচ, সীমা থাকলে meter (৮০%-এ হলুদ, পার হলে লাল), সর্বশেষ বিলে তাঁর অংশ, "Bought" বোতাম (`?holder=<id>` দিয়ে কেনার ফর্ম), এডিট।
  - Details-এ: কোনো অ্যাড-অন না থাকলে যোগ করার আমন্ত্রণ।
- ড্যাশবোর্ড: চালু কার্ডের চালু অ্যাড-অন থাকলে "Family add-on cards" অংশ (`watch.all_addon_rows`)।
- সব রেকর্ড: "Used by" ফিল্টার (`?holder=<id>`); সারিতে নামের ট্যাগ; কার্ডের রেকর্ডে "used by Rina"।
- রেকর্ডের পাতা: "Used by" সারি।
- বছরের হিসাব-নিকাশ: "Of what was spent: Rina ৳X" (`CardYear.family`; কেনা − ফেরত)।

### কেনার ফর্ম ("Who used it?")

- `spend`, `merchant`, `refund`-এ `holder` ঘর — শুধু তখন, যখন ব্যবহারকারীর কোনো চালু অ্যাড-অন আছে (এডিটে সেই এন্ট্রিরটাও)।
- ঘরটা hidden; পাতায় "Me / Rina / …" বোতাম, বাছাই করা কার্ডের অ্যাড-অন থেকে (`guide.holders[card]`)। কার্ড বদলালে অন্য কার্ডের নাম মুছে যায়।
- সীমা থাকলে live লেখা: "৳8,500 of ৳10,000 used this month — ৳1,500 left after this" / পার হলে হলুদ।
- সার্ভার: অন্য কার্ডের অ্যাড-অন এলে `holder = None` (আপনার)।
- ডলারে কেনায় ব্যাংকের বিদেশি ফির চার্জও একই `holder` পায়।
- সেভের পর সীমা থাকলে message: "Rina: ৳X of the ৳Y cap used this month — ৳Z left." (পার হলে warning)।

### মাসের হিসাব (`AddonRow`)

`month` = এই ক্যালেন্ডার মাসে তাঁর `spend` + `merchant` + `charge` − `refund`; `count` = কেনাকাটার সংখ্যা; `bill` = সর্বশেষ (বা পরিশোধের) বিলে তাঁর এন্ট্রির অংশ; `tone`: সীমা নেই/৮০%-এর নিচে `good`, ৮০%+ `warn`, পার `critical`।

সতর্কতা: সীমার ৮০%+ → key `addon:<id>:<YYYY-MM>:near` (info), পার → `:over` (warn) — মাসে একবার করে; বোতাম নেই, লিংক `card_records?holder=<id>`।

মাসিক সীমা এক চাপে: সব কার্ড শেষ হওয়ার পরে আবার দেনা জমলে "Keep them clear" কার্ডে যাঁর অ্যাড-অন কার্ডে খরচ, সীমা না থাকলে প্রস্তাবিত অঙ্কের বোতাম — POST `card_addon_month_cap` (দেখুন [pay-plan-and-check.md](pay-plan-and-check.md))।

### অ্যাড-অন কার্ডের নিজের বার্ষিক ফি (২৫ ডিসেম্বর ২০২৬)

অনেক ব্যাংক প্রথম এক-দুটো অ্যাড-অন কার্ড ফ্রি দেয়, বাকিগুলোর ফি মূল কার্ডের বিলেই আসে।

- `AddonCard`: `annual_fee`, `fee_vat`, `annual_fee_month` (খালি = মূল কার্ডের মাস), `waive_with_card` (মূল কার্ডের ফি মাফ হলে এটাও), `waive_count`, `waive_spend`, `waive_rule`, `opened_on`, `first_year_free`। ফর্মে "Its yearly fee" ভাঁজ।
- `services.addon_fee_card(addon)` মূল কার্ডের একটা কপি বানায় যেখানে ফি, মাস আর টার্গেট অ্যাড-অনের। **কপিটা কখনো সেভ করবেন না।** `fee_cards(card)` একটা কার্ডের বিলে আসা সব ফি দেয়; `fee_for(c)` বলে কোনটা কার।
- **নিজের টার্গেট** থাকলে (`own_target`) তাঁর কেনাকাটা শুধু তাঁর টার্গেটে গোনা হয়, মূল কার্ডেরটায় নয়। নাহলে মূল কার্ডের টার্গেটে গোনা হয়।
- Pay plan-এ ফি আগে থেকে ধরা হয় (`plan._annual_fees`), তারিখের পাতা, মনে করানো (`annual:`/`waive:` key-তে `<card>-<addon>`), মওকুফের বাক্স আর ভুল চার্জ ধরা — সবখানে মূল কার্ডের ফি-র মতোই।
- চার্জ লেখার সময় "Whose card is it for?" (`holder`)। না বললে অঙ্ক মিলিয়ে ধরে (`fee_owners`)।
- Test: [test_addon_fee_lounge.py](../../apps/cards/tests/test_addon_fee_lounge.py)।

### ধরন অনুযায়ী সীমা (`AddonCap`, `watch.CapRow`)

একজনের মোট সীমার পাশাপাশি নির্দিষ্ট ধরনে আলাদা সীমা — যেমন "Rina · Groceries ৳8,000 a month"। ধরনগুলো ব্যবহারকারীর খরচের ধরন (`expense.ExpenseCategory`, চালু ও নিজের), আলাদা তালিকা নেই।

| URL | কাজ |
|---|---|
| `add-on/<id>/caps/` (`card_addon_cap_add`) | POST, `AddonCapForm` (ধরন + "Up to, a month"); যেসব ধরনে আগেই সীমা আছে সেগুলো তালিকায় আসে না |
| `add-on/caps/<cap>/delete/` (`card_addon_cap_delete`) | POST, Recently deleted-এ যায় |

- অ্যাড-অন এডিট পাতায় "Caps by category" অংশ (`#caps`): সীমার তালিকা (এ মাসে কত হলো), যোগের ফর্ম, মাসের হিসাবের লিংক।
- `CapRow(cap, spent)`: `limit`, `left`, `over`, `pct`, `tone` (৮০%-এ `warn`, পার `critical`)। `spent` = এই মাসে সেই ধরনে তাঁর `spend` + `merchant` + `charge` − `refund` (`_cat_spent`)।
- `AddonRow.cats` = তাঁর `CapRow`-গুলো; `AddonRow.tone` = নিজের মোট সীমা ও ধরনের সীমার মধ্যে সবচেয়ে খারাপটা।
- কার্ডের পাতা ও ড্যাশবোর্ডের "Family add-on cards"-এ প্রতিটা ধরনের ছোট meter (`.ao-cat`)।
- কেনার ফর্মে "What for?" বাছলে আর সেই মানুষের সেই ধরনে সীমা থাকলে live লেখা: "Groceries: ৳6,500 of ৳8,000 this month — ৳1,500 left after this" (`guide.holders[card][i].cats`)।
- সেভের পর message: "Rina · Groceries: ৳X of the ৳Y cap used this month — ৳Z left." (পার হলে warning)।
- সতর্কতা: key `addoncat:<cap pk>:<YYYY-MM>:near|over`; লিংক `card_records?holder=<id>&category=<id>`।
- খরচের ধরন মুছলে তার সীমাও মোছে (CASCADE); এন্ট্রির `category` খালি হয়।
- সব রেকর্ডে "What for?" ফিল্টার (`?category=<id>`; শুধু ব্যবহৃত ধরন দেখায়); সারিতে ধরনের ট্যাগ; রেকর্ডের পাতায় "What for?" সারি।

### পরিবারের মাসের হিসাব ও হিসাব মেটানো (`watch.statement`, `AddonSettle`)

একজন অ্যাড-অন কার্ডধারী এক ক্যালেন্ডার মাসে কী কিনলেন — পাঠানো বা টাকা ফেরত নেওয়ার জন্য।

| URL | কাজ |
|---|---|
| `add-on/<id>/statement/?month=YYYY-MM` (`card_addon_statement`) | মাসের হিসাব। ভুল/ভবিষ্যৎ মাস → এ মাস (`_month`) |
| `add-on/<id>/settle/` (`card_addon_settle`) | POST, `AddonSettleForm` (অঙ্ক, ওয়ালেট বা "Not into a wallet", তারিখ — ভবিষ্যৎ নয়, নোট) + hidden `month` |
| `add-on/paid-back/<id>/delete/` (`card_addon_settle_delete`) | POST, Recently deleted-এ যায় |
| `add-on/<id>/settle/many/` (`card_addon_settle_many`) | POST: এক চাপে কয়েক মাস (`month` = YYYY-MM, একাধিক) বা ফ্যামিলি প্ল্যানের অগ্রিম (`ahead` = ১–১২); সাথে `wallet`, `date` (ভবিষ্যৎ নয়) — নিচে "এক চাপে হিসাব মেটান" |

`Statement`: `entries` (তাঁর `spend`/`merchant`/`refund`/`charge`, তারিখ অনুযায়ী), `shares` (ফ্যামিলি প্ল্যানে তাঁর ভাগ — `CardShare`, আপনার কার্ডের কেনাকাটা; নিচে দেখুন), `spent` (ভাগসহ), `refunds`, `net` = spent − refunds, `by_cat` (ধরন অনুযায়ী, বেশি থেকে কম; ধরন না দেওয়া থাকলে "Not given"), `caps` (`CapRow`), `settles`, `paid`, `left` = net − paid (০-এর নিচে নয়), `settled`, `prev`/`next` (প্রথম এন্ট্রির মাস থেকে এ মাস পর্যন্ত)।

পাতা (`addon_statement.html`):

- উপরে মোট, কয়টা কেনাকাটা, আর অবস্থা: "All settled" / "৳X paid back · ৳Y to settle" / "৳Y to settle" (চলতি মাস info রঙে, পুরোনো মাসে বাকি থাকলে হলুদ)।
- মাস বদলের তীর; "What it was for" (ধরনের bar); ধরনের সীমা; কেনাকাটার তালিকা (`_entry_row.html`)।
- **Share**: `text()` দিয়ে তৈরি সাদা লেখা (নাম, কার্ড, মাস, প্রতিটা কেনাকাটা "j M · কী · ৳", মোট, ফেরত, বাকি — `pays_back` বন্ধ হলে বাকির লাইন নেই) — বোতাম: WhatsApp (`watch.wa_link`: নম্বর থাকলে "Send to Rina", সরাসরি তাঁর চ্যাটে), ফোনের share (`navigator.share`, থাকলে), Copy। লেখাটা পাতায় দেখা যায়। কিছু বাইরে পাঠানো হয় না যতক্ষণ না ব্যবহারকারী নিজে পাঠান।
- **Settle up**: "Paid back" ফর্ম, অঙ্ক আগে থেকে বাকি অঙ্কে বসানো; ফেরতের তালিকা, মুছার বোতাম। আগে কখনো ফেরত দিয়ে থাকলে, সব মাস মিলিয়ে বাকি (`watch.owed_by`) এই মাসের বাকির থেকে আলাদা হলে একই পাতায় "Over all months, Rina has ৳X still to pay back."।
- **এক চাপে হিসাব মেটান** (`#settle-many`, `pays_back` চালু থাকলে):
  - "Every month still to settle": বাকি থাকা সব মাস (`unsettled` + এ মাসের বাকি, "so far" ট্যাগ সহ), পুরোনো আগে, সব টিক দেওয়া; টিক বদলালে "Paid back ৳X" সাথে সাথে বদলায় (Alpine)। শুধু একাধিক মাস বাকি থাকলে দেখায়। "Record what they paid" (plain নিশ্চিত করা) → প্রতিটা টিক দেওয়া মাসের জন্য একটা `AddonSettle`, অঙ্ক = সেই মাসের বাকি (সার্ভারে আবার হিসাব; বাকি নেই, ভবিষ্যৎ বা ভুল মাস বাদ)। message "Rina paid back ৳1,500 for 2 months (Oct 2026 – Nov 2026). bKash goes up by ৳1,500."। কিছু না বাছলে "Pick at least one month."।
  - "Paid ahead for family plans": তাঁর ফ্যামিলি প্ল্যানগুলোর মাসিক ভাগ (`repeats.plans_of`, "Rina's part of 1 family plan comes to ৳600 a month." + প্রতিটা প্ল্যানের ট্যাগ) — ১/২/৩/৬/১২ মাসের বোতাম, প্রতিটায় অঙ্ক আর কোন মাস থেকে কোন মাস। অগ্রিম শুরু হয় পরের মাস থেকে, বা আগে অগ্রিম দেওয়া শেষ মাসের পরের মাস থেকে (`watch.ahead_from`)। প্রতিটা মাসে একটা `AddonSettle` (অঙ্ক = মাসিক ভাগ, নোট "Paid ahead for family plans")। message "Rina paid ৳1,800 ahead for family plans: Jan 2027 – Mar 2027."। তাঁর নিজের কার্ডের অন্য কেনাকাটা আলাদা করে মেটাতে হয় (পাতায় বলা আছে)।
  - "Already paid ahead": ভবিষ্যৎ মাসের `AddonSettle`-গুলো (মাস, অঙ্ক, কবে দিলেন, কোন ওয়ালেটে) — মুছার বোতাম (Recently deleted)। সেই মাস এলে statement-এ সেটা "paid" হিসেবে ধরা থাকে; `owed_by` সব ফেরত ধরে, তাই অগ্রিম দিলে মোট বাকি কমে।
- ওয়ালেট দিলে ফেরতটা ওয়ালেটের ব্যালেন্সে (+amount) আর ইতিহাসে ("Paid back by Rina", লিংক এই পাতায়) — `services.wallet_moves` ও `wallet_querysets`।
- **Reminders and payments** (২৮ ডিসেম্বর ২০২৬): কবে মনে করানো হলো আর কবে টাকা ফেরত এলো (`AddonContact`) — [remind-round.md](../03-personal-finance/remind-round.md)।
- **They gave a day** (২৯ ডিসেম্বর ২০২৬): কবে দেবেন বললে এক চাপে রাখা; সেদিন পর্যন্ত মনে করানোর সতর্কতা নেই — [remind-round.md](../03-personal-finance/remind-round.md)। উপরে এক লাইনে তিনি সাধারণত কেমন দেন — [who-pays-on-time.md](../03-personal-finance/who-pays-on-time.md)।
- কার্ডের পাতা ও ড্যাশবোর্ডে প্রতিজনের পাশে হিসাবের আইকন।

- ফেরত Money report ও Home-এ **আয়** হিসেবে গোনা হয় (যে তারিখে দিলেন) — দেখুন [overview-home-networth.md](../03-personal-finance/overview-home-networth.md)। তাঁর কেনাকাটা আগের মতোই আপনার খরচ ("Family add-on cards" সারি)।

- `pays_back` বন্ধ ("They pay me back" নয়): উপরে "Yours to pay — nothing to settle", Settle up অংশ নেই, বছরের পাতায় "to settle" নেই (`YearRow.left` = ০), মনে করানো নেই।

### ফ্যামিলি প্ল্যানে ভাগ (`CardShare`)

নেটফ্লিক্স/ইউটিউব বাসার সবার জন্য, আপনার কার্ডে: নিয়মিত কেনাকাটায় "A family plan?" — কারা ভাগ করে (`CardRepeat.share_with`, অ্যাড-অন কার্ডধারী) আর "I pay a part too" (`share_me`)। প্রতিবার লেখা হলে প্রত্যেকের ভাগ (`repeats.share_entry`): সমান ভাগে (`amount / ভাগের সংখ্যা`, আপনি দিলে আপনিও একটা ভাগ), বা শতাংশে (`RepeatPart` — যেমন Abba ৫০%, Rina ২৫%, বাকিটা আপনার)। যিনি `holder` তাঁর কেনাকাটা ভাগ হয় না — পুরোটা তাঁরই, ফর্মও অন্যদের সাথে ভাগ করতে দেয় না। কেনাকাটা যেমন ছিল তেমনই থাকে (আপনার খরচ, আপনার ধরন); শুধু তাঁর হিসাবে ভাগটা যোগ হয়:

- `statement`: `spent`, `by_cat` (কেনাকাটার ধরনে), `text()` ("Netflix — your part · ৳400"), পাতায় "Rina's part of family plans" অংশ (উপশিরোনাম "… — their part of each", সমান বা শতাংশে) আর উপরে "1 family plan"। "Paid ahead for family plans" দিয়ে কয়েক মাসের ভাগ আগেই নেওয়া যায় (উপরে)।
- `owed_by`, `unsettled` (মাস অনুযায়ী), `family_year` (খরচ, সংখ্যা, মাস, ধরন), `family_years` — সবখানে ভাগ ধরা। তাই মনে করানো ও "Settle up"-এ এটাও আসে।
- তাঁর অ্যাড-অন কার্ডের মাসিক সীমা (`AddonRow.month`) ও ধরনের সীমায় **ধরা হয় না** — ওগুলো তাঁর নিজের কার্ডের খরচ।
- কেনাকাটা বদলালে (`entry_edit_view`) ভাগ থাকলে নতুন অঙ্কে আবার ভাগ; হাতে লেখা missed-টাও ভাগ হয়। কেনাকাটার পাতায় "Family plan": কে কত, আর "You"।
- সদস্য নিজেই জানাতে পারেন এখনো ব্যবহার করেন কিনা — সাইন-ইন ছাড়া লিংকে (`plans/<token>/`, `PlanAnswer`); "না" বললে আপনি "Take Rina off" করতে পারেন — বিস্তারিত [split-repeat-summary.md](split-repeat-summary.md)-এর "ফ্যামিলি প্ল্যান এখনো ব্যবহার হয়?"। তাঁর মাসিক হিসাবের WhatsApp লেখায়ও সেই প্রশ্ন আর লিংক।
- কেনাকাটা মুছলে ভাগও যায় (CASCADE), ফিরিয়ে আনলে ফেরে। ব্যাকআপে `CardShare` আর `share_with` আসে (`test_repeat_family_calendar.FamilyPlanBackupTests` — আসল round trip)।

### মনে করানো (`watch.unsettled`, `Owing`, `wa_link`)

- `unsettled(addon, today)` = আগের মাসগুলোর (এ মাস বাদে) মধ্যে যেগুলোর খরচ − সেই মাসের `AddonSettle` > ০: `[(মাস, বাকি)]`, নতুন আগে। `pays_back` বন্ধ হলে `[]`।
- `reminder_text`: "Hi Rina! A gentle reminder about the EBL Visa add-on card: ৳4,050 is left to settle for November 2026." — কয়েক মাস হলে মোট আর প্রতি মাসের লাইন; শেষে "Thank you!"।
- `wa_number`: শুধু অঙ্ক; `01XXXXXXXXX` → `8801XXXXXXXXX`, `1XXXXXXXXX` → `8801…`। `wa_link(text, phone)` = `https://wa.me/<নম্বর>?text=…` (নম্বর না থাকলে চ্যাট বাছার জন্য `https://wa.me/?text=…`)।
- `AddonRow.owes` = `Owing` (বা `None`): `total`, `oldest`, `text`, `wa`।
- দেখায়: ড্যাশবোর্ড ও কার্ডের পাতার "Family add-on cards"-এ প্রতিজনের নিচে হলুদ অংশ (`_owes.html`): "Owes ৳7,000 for 2 months" + সবুজ "Remind on WhatsApp" + "They paid" (সবচেয়ে পুরোনো বাকি মাসের statement-এর `#settle`)। পুরোনো মাসের statement-এ বাকি থাকলে "Send a reminder"।
- অ্যাড-অন ফর্মে `phone` (১০–১৫ অঙ্ক; `+ - ( )` ও ফাঁকা চলে) ও `pays_back`।
- কিছুই আপনা থেকে পাঠানো হয় না — বোতাম চাপলে WhatsApp খোলে, বার্তা লেখা থাকে, পাঠান আপনি।

সতর্কতা: মাসের ১–৭ তারিখে, যিনি টাকা ফেরত দেন (`pays_back`) আর আগের মাসের টাকা বাকি, key `famstmt:<id>:<YYYY-MM>` (info, ইমেইলসহ): "Rina's November statement: ৳X" — লেখায় বাকি অঙ্ক, আগের মাসও বাকি থাকলে মোট; বোতাম "Remind on WhatsApp" (WhatsApp লিংক — `Alert.external`: ড্যাশবোর্ডে নতুন ট্যাবে, ইমেইলে সাইটের ঠিকানা ছাড়া), শিরোনামের লিংক statement-এ।

### পরিবারের বছর (`watch.family_year`, `card_family`)

URL: `family/?year=YYYY` (`card_family`)। ভুল বা ভবিষ্যৎ বছর → এ বছর। বছর বদলের বোতাম (`family_years`: যে বছরগুলোতে অ্যাড-অন কার্ডের এন্ট্রি বা ফেরত আছে, আর এ বছর)।

- উপরে: পরিবারের মোট খরচ, কয়টা কেনাকাটা, কয়জন; ফেরত থাকলে "৳X paid back · ৳Y to settle" / "All settled"।
- প্রতিজনের অংশ (`YearRow`, বেশি খরচ আগে; সে বছর কিছু না থাকলে বাদ): মোট (`net` = কেনা + তাঁর চার্জ − ফেরত পাওয়া refund), কেনাকাটার সংখ্যা (চার্জ বাদে), গড়ে মাসে (এ বছর হলে আজকের মাস পর্যন্ত, নইলে ১২ দিয়ে ভাগ), সবচেয়ে বেশি কোন মাসে; ১২ মাসের bar (প্রতিটা সেই মাসের statement-এর লিংক, ভবিষ্যৎ মাস ঝাপসা); ধরন অনুযায়ী bar; ফেরত (`AddonSettle.month` সে বছরের); WhatsApp / Share / Copy (`YearRow.text()`); "Monthly statements"।
- কেউ না থাকলে: অ্যাড-অন কার্ড না থাকলে যোগ করার আমন্ত্রণ, থাকলে "Nothing on a family card in 2026"।
- নিচে "Subscriptions, person by person" (`repeats.per_person`, `cards/_people.html`; ফ্যামিলির কারো সাবস্ক্রিপশন থাকলে): প্রত্যেকের (আপনিও) সাবস্ক্রিপশনে বছরে কত — নিজেরগুলো আর ফ্যামিলি প্ল্যানে ভাগ — বিস্তারিত [split-repeat-summary.md](split-repeat-summary.md)।
- যেখান থেকে যাওয়া যায়: ড্যাশবোর্ডের "Family add-on cards" ("The year"), মাসের statement ("2026 in all"), বছরের হিসাব-নিকাশ ("By category"), Money report-এর "Family add-on cards" সারি, Home-এর Lifetime Cash Flow।

অ্যাড-অন কার্ড মুছলে তাঁর সীমা ও ফেরতের রেকর্ডও যায় (CASCADE) — মোছার নিশ্চিতকরণে তা বলা হয়; ফিরিয়ে আনলে সব ফিরে আসে।

- **অগ্রিম (২৫ ডিসেম্বর ২০২৬):** এ মাসের পরের কোনো মাসের `AddonSettle` থাকলে এ বছরের পাতায় "Paid ahead until the end of February 2027" (`watch.paid_until`)। বছরের তালিকায় সামনের বছর আসে না।

## ৪. আপনার নিজের মাসিক সীমা ও ধরন অনুযায়ী খরচের প্রবণতা

### সীমা (`CardCap`, `watch.card_cap_rows`)

"Eating out up to ৳5,000 a month" — আপনার কার্ডে সেই "What for?" দিয়ে কেনা **সবকিছু** গোনা হয়, পরিবারের অ্যাড-অন কার্ডসহ (বিল আপনারই); পরিবারের কারও আলাদা সীমা `AddonCap`। গোনা: এ মাসে `spend` + `merchant` + `charge` − `refund` (`_card_cat_spent`, `cat_sums` দিয়ে — ভাগ করা কেনাকাটার অংশসহ)। `CapRow` একইভাবে কাজ করে।

| URL | কাজ |
|---|---|
| `categories/` (`card_categories`) | ধরন অনুযায়ী কার্ডের খরচ, সীমা দেওয়া/বদলানো। `?category=<id>` দিলে ফর্মে সেই ধরন (সীমা থাকলে "Change the … cap", অঙ্ক বসানো) |
| `categories/caps/` (`card_cap_save`) | POST, `CardCapForm`। সেই ধরনে সীমা থাকলে বদলায়, নইলে নতুন ("%(cat)s: cap changed to …" / "… up to … a month on your cards") |
| `categories/caps/<id>/delete/` (`card_cap_delete`) | POST, নিশ্চিত করে; Recently deleted-এ যায় |

- কেনার ফর্মে "What for?" বাছলে আর সেই ধরনে সীমা থাকলে live লেখা "Your Groceries cap: ৳5,000 of ৳6,000 this month — ৳1,000 left after this." (`guide.myCats`, এডিটে নিজের এন্ট্রি বাদ দিয়ে)। সেভের পর message "Your cap · …"।
- সতর্কতা: ≥৮০% → key `cap:<id>:<YYYY-MM>:near` (info), পার → `:over` (warn); লিংক `card_categories#caps`।
- এ মাসে বাকি নিয়মিত কেনাকাটা আগেই গোনা হয় (`CapRow.coming`, অ্যাড-অন কার্ডের ধরনের সীমাতেও); ভাগ করা কেনাকাটার প্রতিটি অংশ নিজের ধরনে — দেখুন [split-repeat-summary.md](split-repeat-summary.md)।

### প্রবণতা (`watch.cat_trends`)

এ মাসের ১ তারিখ থেকে আজ পর্যন্ত বনাম গত মাসের একই দিনগুলো (গত মাস ছোট হলে তার শেষ দিন পর্যন্ত), আপনার কার্ডে কেনা সবকিছু (পরিবারসহ), ধরন অনুযায়ী। মাসের প্রথম ৩ দিন (`EARLY = 4`) % বদল দেখায় না: এক-দুই দিনের তুলনায় কিছু বোঝা যায় না। `TrendRow`: `category` (বা `None` = "“What for?” not given", সবার শেষে), `now`, `before`, `change` (%; আগে কিছু না থাকলে `None` → "New"), `cap`। সীমা আছে কিন্তু খরচ নেই এমন ধরনও আসে।

- `Trends.headline`: যে ধরনের পরিবর্তন ≥ ২০% (`TREND_PCT`) আর এখন বা আগে ≥ ৳১,০০০ (`TREND_MIN`), তাদের মধ্যে টাকায় সবচেয়ে বড় পরিবর্তন → "Groceries on your cards is up 30% from the same days last month: ৳9,000 → ৳11,700." (বাড়লে হলুদ, কমলে সবুজ)।
- ড্যাশবোর্ড ("Which card to use today?"-এর পরে): "Card spending by category" — headline, প্রথম ৫টি ধরন (`_trend_row.html`: ↑/↓ chip, সীমা থাকলে meter, নইলে bar, "৳X by now last month"), "Caps & all" বোতাম। ধরন না দেওয়া থাকলে "What for?" বাছার পরামর্শ।
- `categories/` পাতা: এ মাস বনাম গত মাস মোট, headline, সব ধরন (প্রতিটায় সীমা দেওয়া/বদলানো/সরানো), নিচে সীমার ফর্ম (`#caps`)। প্রতিটা ধরনের নাম `card_records?category=&start=&end=`-এ যায়।
- **আগের মাস দেখা (৩১ ডিসেম্বর ২০২৬):** ওপরের তীর বা `?month=2026-12` — পুরো মাস বনাম তার আগের পুরো মাস (`Trends.whole`)। এ মাসে এখনো কিছু না থাকলে "See December" বোতাম। আগে মাসের ১ তারিখে ভুল করে "এ মাসে বা গত মাসে কিছু কেনা হয়নি" লেখা আসত। Money report-ও ফাঁকা মাসে আগের মাসের বোতাম দেয়।

### "What for?" নোট থেকে (`watch.category_hints`)

নতুন কেনাকাটার ফর্মে (এডিটে নয়) `guide.catHints` = {নোটের শব্দ: ধরনের id}:

- উৎস: আপনার কার্ডের এন্ট্রি আর Expense, যেগুলোতে নোট ও চালু ধরন আছে — প্রতিটা থেকে নতুন ১৫০০টা (`HINT_ROWS`)।
- নোট → শব্দ (`norm_note`): ছোট হাতের অক্ষর, যতিচিহ্ন/চিহ্ন/ফাঁকা (Unicode category P, S, Z, C) বাদ, প্রথম ৬টি শব্দ। বাংলা কার-চিহ্ন শব্দের মধ্যেই থাকে। JS-এ একই নিয়ম (`/[\p{P}\p{S}\p{Z}\p{C}]+/gu`)।
- প্রতিটা নোট থেকে তিনটে key: পুরো নোট, প্রথম দুই শব্দ, প্রথম শব্দ (৩+ অক্ষর হলে)। একটা key-এর পুরোনো ব্যবহারের অন্তত দুই-তৃতীয়াংশ একই ধরনে হলে তবেই ধরা হয় (যেমন "Daraz" একবার Groceries, একবার Medicine → কিছু না)।
- ফর্মে: নোট লেখার ২৫০ms পরে, লম্বা থেকে ছোট শব্দগুচ্ছ মিলিয়ে দেখে; মিললে "What for?"-এ সেই ধরন বসে (picker-কে `change` পাঠানো হয়) আর নোটের নিচে লেখা "🛒 Groceries is filled in under “What for?” — your past “Shwapno” purchases were that."। নোট বদলে আর না মিললে নিজের বসানো ধরন মুছে দেয়।
- ব্যবহারকারী নিজে ধরন বাছলে (বা ফর্ম ধরন নিয়ে খুললে, যেমন "Record again") আর কিছু বসায় না (`catOff`)।

### যা করা হয়নি

দুটো আলাদা ইউজার অ্যাকাউন্টের মধ্যে কার্ড শেয়ার (পরিবারের সদস্য নিজে লগইন করে দেখবেন) — এখন নেই। অ্যাড-অন কার্ডধারীর কেনাকাটা মূল ব্যবহারকারীই লেখেন।

## টেস্ট

- [apps/cards/tests/test_fees_limit_addons.py](../../apps/cards/tests/test_fees_limit_addons.py)
- [apps/cards/tests/test_family_statement.py](../../apps/cards/tests/test_family_statement.py) — লিমিট বাড়ার message, ধরনের সীমা, মাসের হিসাব, ফেরত ও ওয়ালেট, `famstmt` সতর্কতা
- [apps/cards/tests/test_family_year.py](../../apps/cards/tests/test_family_year.py) — ফেরত Money report ও Home-এ আয়, পরিবারের বছর, নোট থেকে ধরন
- [apps/cards/tests/test_reminders_caps_trends.py](../../apps/cards/tests/test_reminders_caps_trends.py) — মনে করানো ও WhatsApp, নিজের সীমা, প্রবণতা
- [apps/cards/tests/test_split_repeat_summary.py](../../apps/cards/tests/test_split_repeat_summary.py) — ভাগ করা কেনাকাটা, নিয়মিত কেনাকাটা, সংক্ষেপে মাস
