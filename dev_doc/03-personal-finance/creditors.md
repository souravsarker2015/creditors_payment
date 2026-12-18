# পাওনাদার (Creditors) — যাদের কাছে আপনার দেনা

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

## কোড

[models.py](../../apps/creditors/models.py) · [views.py](../../apps/creditors/views.py) · [forms.py](../../apps/creditors/forms.py) · [urls.py](../../apps/creditors/urls.py)

## ডেটা মডেল

**Creditor**

| ঘর | অর্থ |
|---|---|
| `user` | মালিক |
| `name`, `phone`, `note` | পরিচয় |
| `category` | `CreditorCategory` (SET_NULL) |
| `due_date` | পরবর্তী পরিশোধের তারিখ (ঐচ্ছিক) |
| `interest_type` | ফাঁকা (সুদ নেই), `FIXED`, `MONTHLY`, `QUARTERLY`, `SEMI_ANNUAL`, `YEARLY` |
| `interest_basis` | `PERCENTAGE` বা `FIXED` (কিস্তিভিত্তিক ধরনের জন্য) |
| `interest_rate` | প্রতি মেয়াদে % |
| `interest_fixed_amount` | নির্দিষ্ট টাকা |
| `interest_from` | কবে থেকে সুদ গোনা হবে; ফাঁকা মানে প্রথম এন্ট্রি থেকে |
| `is_active` | সরিয়ে রাখা |

**Transaction:** `creditor`, `transaction_type` (`BORROW` / `REPAY`), `amount`, `wallet`, `receipt`, `date`, `note`, `created_at`।

## হিসাব

- `remaining = মোট BORROW − মোট REPAY`
- `is_overdue`: ব্যালেন্স > 0 এবং `due_date < আজ`
- `is_due_soon`: ব্যালেন্স > 0 এবং ৭ দিনের (`DUE_SOON_DAYS`) মধ্যে

## সুদের লজিক

সুদ হলো **চলমান আনুমানিক হিসাব** (`accrued_interest`)। এটি নিজে থেকে ledger-এ যোগ হয় না এবং অ্যাপের অন্য কোথাও `remaining`-এর সাথে মেশে না।

- সুদের ধরন না থাকলে বা ব্যালেন্স ≤ 0 হলে সুদ 0।
- **FIXED (একবারের):** `interest_fixed_amount` যেমন আছে তাই।
- **মেয়াদি ধরন:** দিনভিত্তিক। মেয়াদের দিন ধরা হয়: মাস 30, ত্রৈমাসিক 91, ষান্মাসিক 182, বছর 365।
  - `_owed_spans()` — `interest_from` (না থাকলে প্রথম এন্ট্রি) থেকে আজ পর্যন্ত "কত টাকা বাকি ছিল, কত দিন" এই টুকরাগুলো বানায়।
  - Percentage: `Σ (বাকি × rate/100 × দিন / মেয়াদ)`
  - Fixed amount: `fixed × (যেসব দিন বাকি > 0 ছিল) / মেয়াদ`
  - ফলে আংশিক পরিশোধ করলে **তার পর থেকে** সুদ কমে, আগে জমা হওয়া সুদ মুছে যায় না।
- ফলাফল ২ দশমিকে `ROUND_HALF_UP`।

### সুদ পোস্ট করা

`post_accrued_interest()` (URL: `creditors/<pk>/post-interest/`, শুধু POST):

1. সার্ভারে পরিমাণ নতুন করে গোনা হয় (form থেকে কোনো অঙ্ক নেওয়া হয় না)।
2. সেই পরিমাণের একটি `BORROW` এন্ট্রি তৈরি হয় ("Accrued interest (posted)")।
3. `interest_from = আজ`।
4. `FIXED` হলে `interest_type` ও `interest_fixed_amount` মুছে ফেলা হয়, যাতে একই চার্জ দুবার পোস্ট না হয়।

### সুদের শর্ত বদলানো (`CreditorForm`)

- শর্ত (`INTEREST_TERMS`) বদলালে নতুন শর্ত **আজ থেকে** গোনা হয়, যদি না ব্যবহারকারী অন্য তারিখ বেছে নেন।
- পুরনো শর্তে সুদ জমা থাকলে checkbox `post_old_interest` দেখায় (ডিফল্ট টিক)। টিক থাকলে আগে পুরনো শর্তের সুদ পোস্ট হয়।
- Validation: ভবিষ্যৎ তারিখ চলবে না। পুরনো সুদ পোস্ট করার সাথে অতীতের `interest_from` দিলে ত্রুটি (নাহলে একই দিনগুলোর সুদ দুবার ধরা হতো)।
- FIXED → amount লাগবে; মেয়াদি + FIXED basis → amount লাগবে; মেয়াদি + PERCENTAGE → rate লাগবে; অপ্রাসঙ্গিক ঘরগুলো `None` করে দেওয়া হয়।

## পাতা ও URL

| URL | কাজ |
|---|---|
| `creditors/overview/` | ড্যাশবোর্ড |
| `creditors/` | লিস্ট |
| `creditors/add/`, `<pk>/edit/` | যোগ / সম্পাদনা |
| `creditors/<pk>/` | বিস্তারিত + নতুন এন্ট্রি |
| `creditors/<pk>/statement/` | প্রিন্ট/PDF বিবরণী |
| `creditors/<pk>/toggle-active/`, `delete/` | সরিয়ে রাখা / মোছা |
| `creditors/import/`, `import/template/` | CSV |
| `creditors/categories/` | ক্যাটাগরি |
| `transactions/<pk>/edit/`, `delete/` | এন্ট্রি |

### ড্যাশবোর্ড

- ফিল্টার: `category` (একাধিক), `filter_type=include|exclude`, `inactive=1`।
- দেখায়: মোট ধার / পরিশোধ / বাকি, ব্যক্তিভিত্তিক চার্ট, overdue ও due-soon তালিকা, সাম্প্রতিক ১০টি এন্ট্রি, গত ১২ মাসের trend, এবং `ledger_extras` (এ মাস বনাম গত মাস, ranking, পরিশোধের %)।

### লিস্ট (পাওনাদার ও দেনাদারের একই engine)

কোড: [core/party_list.py](../../apps/core/party_list.py) (`PartyList`, `creditors()` / `debtors()` শুধু শব্দ আর URL আলাদা করে), template [core/party_list.html](../../templates/core/party_list.html), ফিল্টার [partials/entity_filters.html](../../templates/partials/entity_filters.html)। পুরোনো `creditor_list.html` / `debtor_list.html` মুছে ফেলা হয়েছে।

- **উপরের ৪টি সংখ্যা:** মোট ধার, পরিশোধ, বাকি (কতজনের এখনো বাকি), আর চতুর্থটা লিংক — দেরি হলে "N past the due date — show" (লাল), নইলে "N coming up — show" (৭ দিনের মধ্যে), কিছু না থাকলে "Nothing is past its due date"। **সব সংখ্যা ফিল্টার মেনে চলে।**
- **নিষ্ক্রিয় (inactive):** Active / Inactive / All ট্যাব (`status`, `core/status.apply_status_filter`, প্রতিটিতে সংখ্যা)।
  - Active (ডিফল্ট): নিষ্ক্রিয়রা তালিকাতেও নেই, মোটেও নেই। মোটের নিচে একটা লাইন বলে "N inactive one(s) set aside: ৳X not counted above", পাশে **Count them too** (All ট্যাবে যায়)।
  - All: নিষ্ক্রিয়রাও মোটে ধরা, লাইনে "Includes N inactive (৳X)" আর **Leave them out**।
  - Inactive: শুধু নিষ্ক্রিয়রা।
- **ফিল্টার** (`more_filters`, "More filters"-এর ভেতরে):
  - সার্চ `q`: নাম, ফোন, নোট।
  - ক্যাটাগরি (একাধিক) + `filter_type=include|exclude`।
  - `payment_status=ALL|PAID|UNPAID`।
  - `due`: `late` (তারিখ পার) / `soon` (৭ দিনের মধ্যে) / `month` (এ মাসে) / `none` (তারিখ নেই)।
  - `min` / `max`: কত টাকা এখনো বাকি (উল্টো দিলে নিজে থেকে অদলবদল হয়; ভুল লেখা উপেক্ষা)।
  - `quiet=90|180|365`: বাকি আছে অথচ এত দিন কোনো দিকেই লেনদেন নেই — কার খোঁজ নেওয়া দরকার।
  - চালু ফিল্টারগুলো chip হয়ে দেখায়, প্রতিটির ✕ শুধু সেটা সরায় (`chips()` সরানোর URL দেয়)।
- **সাজানো** `sort`: `open` (ডিফল্ট: বাকি আগে), `name`, `-name`, `-remaining`, `remaining`, `due` (আগের তারিখ আগে), `-last` (সাম্প্রতিক লেনদেন), `progress` (সবচেয়ে কম শোধ আগে)।
- **দেখার ধরন** `view=cards|table`: প্রতি তালিকার জন্য session-এ মনে রাখে (`list_view:{side}`)। cards-এ ১২টি, table-এ ২৫টি করে পাতা।
  - Table: প্রথম কলাম (নাম) sticky, ফোনে পাশে সরানো যায়; শেষে `tfoot`-এ "Total of all N" — শুধু এই পাতার নয়, ফিল্টার করা সবার মোট।
  - Card: শোধের %, দেরি/শিগগির ব্যাজ, অনেক দিন চুপ থাকলে "Quiet N days"।
- প্রতিটি সারিতে DB-তেই গোনা হয় (`annotate`): `out_amt`, `back_amt`, `remaining_amt`, `last_date`; তারপর `pct`, `due_status`, `days_quiet`। N+1 query নেই।

### Download (Excel, PDF, CSV)

Toolbar-এর **Download** মেনু: `?export=xlsx|pdf|csv` + এখনকার সব ফিল্টার (`export_query`)। ফিল্টার যা দেখায় **তার সবটা** যায়, শুধু এই পাতা নয়। কোড: [core/exports.py](../../apps/core/exports.py) (`Report`, `Col`, `respond`)।

- কলাম (১১টি): #, নাম, ক্যাটাগরি, ফোন, শেষ তারিখ, ধার/দেওয়া, শোধ/আদায়, বাকি, %, শেষ লেনদেন, অবস্থা।
- **শেষে মোটের সারি** (আগে CSV-তে মোট ছিল না — এটাই ঠিক করা হয়েছে)। নিষ্ক্রিয় বাদ গেলে নিচে নোট: "Not counted: N inactive, ৳X …"।
- **Excel** (`openpyxl`): শিরোনাম, কার জন্য, কখন তৈরি, কোন ফিল্টার; রঙিন header; একটা বাদে একটা সারি হালকা রং; অবস্থার কলামে রং (দেরি লাল, শিগগির হলুদ, শোধ সবুজ); লাখ-কোটির ধাঁচে সংখ্যা (`#,##,##0`); header জমানো (freeze), autofilter, landscape A4-এ প্রস্থে মানানো। লেখা সবসময় text হিসেবে বসে (`=` দিয়ে শুরু হলেও সূত্র হয় না)।
- **PDF** (`fpdf2` + `uharfbuzz`): পেশাদার রিপোর্ট — উপরে ৳ চিহ্ন ও শিরোনাম, সারাংশের ৪টি বাক্স, পাতা ভাঙলে header আবার, মোট, নোট, নিচে "Page x of y"। **বাংলা ঠিকমতো জোড়া লাগে** (Noto Sans Bengali, text shaping চালু)। font রাখা আছে [core/fonts/](../../apps/core/fonts/) (OFL-1.1, ~১.৪ MB)।
- **CSV:** BOM সহ (Excel-এ বাংলা ঠিক দেখায়), `safe_writer` (formula injection থেকে রক্ষা), শেষে মোটের সারি।
- ফাইলের নাম: `creditors-YYYY-MM-DD.xlsx` ইত্যাদি।

### বিস্তারিত

- সর্বকালের মোট কখনো period-ফিল্টার হয় না; `year`/`month` শুধু তালিকা ও "এই সময়ের" অঙ্ক বদলায়।
- POST-এ `TransactionForm`; সেভের পর অতিরিক্ত পরিশোধ সতর্কতা, `REPAY` হলে ওয়ালেট সতর্কতা।
- একই ব্যক্তি দেনাদারেও থাকলে `both_ways` বক্স দেখায় — [set-off](overview-home-networth.md)।
- `?export=csv` এ "Balance after" কলাম থাকে।

## CSV import

কলাম: `Name, Phone, Category, Note, Opening Balance, Date, Due date`। Opening balance থাকলে একটি `BORROW` এন্ট্রি "Opening balance (imported)" হয়; তারিখ ভবিষ্যতের হলে আজ ধরা হয়। অচেনা ক্যাটাগরি নাম নতুন ক্যাটাগরি হয়।

## ওয়ালেটে প্রভাব

`BORROW` → ওয়ালেটে টাকা আসে; `REPAY` → ওয়ালেট থেকে যায়।

## ডেভেলপার সতর্কতা

- সুদকে `remaining`-এ যোগ করবেন না; অন্য সব রিপোর্ট ধরে নেয় শুধু পোস্ট হওয়া সুদই দেনা।
- সুদের কোনো ঘর যোগ করলে `INTEREST_TERMS` ও `CreditorForm.clean()` দুটোই আপডেট করুন।
- লিস্টে নতুন ফিল্টার যোগ করলে `PartyList`-এর `chips()`, `filter_words()` (রিপোর্টের "Showing: …" লাইন) আর `export_query` তিনটেই মেলান।
- টেস্ট: [apps/creditors/tests/](../../apps/creditors/tests/), লিস্ট ও download: [core/tests/test_party_list.py](../../apps/core/tests/test_party_list.py)
