# পাওনাদার (Creditors) — যাদের কাছে আপনার দেনা

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

## কোড

[models.py](../../apps/creditors/models.py) · [views.py](../../apps/creditors/views.py) · [forms.py](../../apps/creditors/forms.py) · [urls.py](../../apps/creditors/urls.py)

**উপরের বার:** Overview, তালিকা, যোগ করা, টাকা লেখা ও "All" বাক্স (তিন খাতার সব পাতা); নিজের মতো সাজানো যায় — [page-bar.md](../07-platform/page-bar.md)। নতুন পাতা হলে [ledger_nav.py](../../apps/core/ledger_nav.py)-তে একটি লাইন।

## ডেটা মডেল

**Creditor**

| ঘর | অর্থ |
|---|---|
| `user` | মালিক |
| `name`, `phone` | পরিচয় |
| `name_bn` | **বাংলায় নাম** (ঐচ্ছিক, "Name in Bangla")। নামের নিচে দেখায়, সার্চে ধরা পড়ে, Excel-এ আলাদা কলাম, PDF-এ নামের নিচে |
| `serial` | নিজের সিরিয়াল নম্বর (ঐচ্ছিক); খালি = তালিকা আগের মতোই |
| `language` | তাঁর [নিজের ভাষা](language-for-each-person.md): মেসেজ, বিবরণী, রসিদ (ঐচ্ছিক) |
| `note` | নোট — ছোট rich-text editor: যেকোনো অংশ **মোটা**, *বাঁকা*, নিচে দাগ, নিজের **লেখার রং** ও **হাইলাইট** ([রঙিন নোট](../07-platform/shared-utilities.md#রঙিন-নোট-colornote--ছোট-rich-text-editor)); পাতায় ও PDF-এ হুবহু, Excel-এ লেখার ধরন হুবহু আর cell-এ প্রধান হাইলাইট |
| `category` | `CreditorCategory` (SET_NULL) |
| `due_date` | পরবর্তী পরিশোধের তারিখ (ঐচ্ছিক) |
| `interest_type` | ফাঁকা (সুদ নেই), `FIXED`, `MONTHLY`, `QUARTERLY`, `SEMI_ANNUAL`, `YEARLY` |
| `interest_basis` | `PERCENTAGE` বা `FIXED` (কিস্তিভিত্তিক ধরনের জন্য) |
| `interest_rate` | প্রতি মেয়াদে % |
| `interest_fixed_amount` | নির্দিষ্ট টাকা |
| `interest_from` | কবে থেকে সুদ গোনা হবে; ফাঁকা মানে প্রথম এন্ট্রি থেকে |
| `is_active` | সরিয়ে রাখা |

**CreditorContact:** কবে দেবেন বলেছেন (`day`, `amount`): "I gave a day" (২৯ ডিসেম্বর ২০২৬)। সেই দিন পর্যন্ত দেরি ধরা হয় না, আগের দিন মনে করানো হয় — [remind-round.md](remind-round.md)।

**Transaction:** `creditor`, `transaction_type` (`BORROW` / `REPAY`), `amount`, `wallet`, `receipt`, `date`, `note`, `created_at`।

[টাকা কোথায় পাঠাবেন](pay-to.md): `pay_to` ঘরে তাঁর বিকাশ বা ব্যাংক নম্বর, পাতায় কপি করার বোতামসহ (১ জানুয়ারি ২০২৭)।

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
| `creditors/overview/` | ড্যাশবোর্ড; উপরে [কবে ঋণমুক্ত হবেন](pay-back-plan.md) |
| `creditors/` | লিস্ট |
| `creditors/add/`, `<pk>/edit/` | যোগ ([প্রথম টাকাসহ](00-shared-ledger-rules.md#যোগ-করার-সময়ই-টাকা-৩১-ডিসেম্বর-২০২৬)) / সম্পাদনা |
| `creditors/<pk>/` | বিস্তারিত + নতুন এন্ট্রি |
| `creditors/<pk>/statement/` | প্রিন্ট বিবরণী; `?export=pdf|xlsx` (+ `sign=1…`) সরাসরি PDF/Excel ফাইল |
| `creditors/<pk>/toggle-active/`, `delete/` | সরিয়ে রাখা / মোছা |
| `creditors/import/`, `import/template/` | Excel থেকে আনা / নমুনা Excel শিট |
| `creditors/categories/` | ক্যাটাগরি |
| `transactions/<pk>/edit/`, `delete/` | এন্ট্রি |

### ড্যাশবোর্ড

- ফিল্টার: `category` (একাধিক), `filter_type=include|exclude`, `inactive=1`।
- দেখায়: মোট ধার / পরিশোধ / বাকি, ব্যক্তিভিত্তিক চার্ট, overdue ও due-soon তালিকা, সাম্প্রতিক ১০টি এন্ট্রি, গত ১২ মাসের trend, এবং `ledger_extras` (এ মাস বনাম গত মাস, ranking, পরিশোধের %)।

### লিস্ট (পাওনাদার ও দেনাদারের একই engine)

কোড: [core/party_list.py](../../apps/core/party_list.py) (`PartyList`, `creditors()` / `debtors()` শুধু শব্দ আর URL আলাদা করে), template [core/party_list.html](../../templates/core/party_list.html), ফিল্টার [partials/entity_filters.html](../../templates/partials/entity_filters.html)। পুরোনো `creditor_list.html` / `debtor_list.html` মুছে ফেলা হয়েছে।

- **উপরের বোতাম:** নতুন যোগ, আর ⋮ মেনুতে ক্যাটাগরি, Excel থেকে আনা, নমুনা শিট (৩১ ডিসেম্বর ২০২৬; তিন তালিকাতেই)।
- **উপরের ৪টি সংখ্যা:** মোট ধার, পরিশোধ, বাকি (কতজনের এখনো বাকি), আর চতুর্থটা লিংক — দেরি হলে "N past the due date — show" (লাল), নইলে "N coming up — show" (৭ দিনের মধ্যে), কিছু না থাকলে "Nothing is past its due date"। **সব সংখ্যা ফিল্টার মেনে চলে।**
- **প্রতিজনের দুই বোতাম** (২৮ ডিসেম্বর ২০২৬), যাঁর হিসাব খোলা ও চালু: **Paid back / Got money back / Paid the shop** (তাঁর পাতায় ফর্ম খোলে) আর WhatsApp মেসেজ — দেনাদারে **Remind**, পাওনাদার ও দোকানে **Message** ("ভুলিনি, … তারিখের মধ্যে দেব")। কার্ডে ও টেবিলে দুই জায়গাতেই; টেবিলে নামের নিচে, কারণ পাশে সরালেও ওই কলাম দেখা যায়। টেমপ্লেট [_party_quick.html](../../templates/core/_party_quick.html), লেখা [nudges.py](../../apps/core/nudges.py) ([বিস্তারিত](remind-round.md#মেসেজের-ভাষা))।
- **এক চাপের ট্যাব** (`PartyList.tabs()`, ২৮ ডিসেম্বর ২০২৬): In use · You owe (দেনাদারে Owe you) · Late · Due soon · Paid up · Inactive · All। প্রতিটিতে কতজন; খালি ট্যাব দেখায় না (যেটি খোলা সেটি বাদে)।
  - ট্যাব আসলে ফিল্টারই (`status`, `due`, `payment_status`), তাই লিংক, download আর পুরোনো ঠিকানা একই থাকে। খোঁজা ও বাকি ফিল্টার বজায় থাকে, সংখ্যাও সেগুলো মেনে।
  - ট্যাব জ্বলা থাকলে একই কথা chip-এ আর লেখা হয় না (`chips(tab=True)`); download-এ লেখা থাকে।
- **নিষ্ক্রিয় (inactive)** (`status`, `core/status.apply_status_filter`):
  - In use (ডিফল্ট): নিষ্ক্রিয়রা তালিকাতেও নেই, মোটেও নেই। মোটের নিচে একটা লাইন বলে "N inactive one(s) set aside: ৳X not counted above", পাশে **Count them too** (All ট্যাবে যায়)।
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
- **সাজানো** `sort`: `open` (ডিফল্ট: বাকি আগে), `name`, `-name`, `-remaining`, `remaining`, `due` (আগের তারিখ আগে), `-last` (সাম্প্রতিক লেনদেন), `progress` (সবচেয়ে কম শোধ আগে)। বাক্সটি তালিকার ঠিক উপরে; প্রতি তালিকার জন্য session-এ মনে থাকে (`list_sort:{side}`)।
- **দেখার ধরন** `view=cards|table`: প্রতি তালিকার জন্য session-এ মনে রাখে (`list_view:{side}`)। cards-এ ১২টি, table-এ ২৫টি করে পাতা।
  - Table: প্রথম কলাম (নাম) sticky, ফোনে পাশে সরানো যায়; শেষে `tfoot`-এ "Total of all N" — শুধু এই পাতার নয়, ফিল্টার করা সবার মোট।
  - Card: শোধের %, দেরি/শিগগির ব্যাজ, অনেক দিন চুপ থাকলে "Quiet N days"।
- প্রতিটি সারিতে DB-তেই গোনা হয় (`annotate`): `out_amt`, `back_amt`, `remaining_amt`, `last_date`; তারপর `pct`, `due_status`, `days_quiet`। N+1 query নেই।

### Download (Excel, PDF)

নিজের ক্রম (সিরিয়াল নম্বর) আর ফাইলের চেহারা (ওপরে-নিচে লেখা, কলাম, কাগজ, রং, সই) সাজানো যায়: [Excel ও PDF নিজের মতো](../07-platform/file-looks.md)। কিছু না সাজালে নিচে যা আছে তা-ই।

Toolbar-এর **Download** মেনু: `?export=xlsx|pdf` + এখনকার সব ফিল্টার (`export_query`)। ফিল্টার যা দেখায় **তার সবটা** যায়, শুধু এই পাতা নয়। কোড: [core/exports.py](../../apps/core/exports.py) (`Report`, `Col`, `Signature`, `respond`)। CSV আর নেই (মালিকের সিদ্ধান্ত, ২২ ডিসেম্বর ২০২৬) — পুরোনো `?export=csv` লিংক এখন কিছু নামায় না, তালিকাই খোলে।

- কলাম: #, নাম, (বাংলায় নাম), ক্যাটাগরি, ফোন, শেষ তারিখ, ধার/দেওয়া, শোধ/আদায়, বাকি, %, শেষ লেনদেন, অবস্থা, (নোট)।
  - **বাংলায় নাম** শুধু তখনই আসে যখন অন্তত একজনের আছে। Excel-এ আলাদা কলাম (সাজানো/ফিল্টার করা যায়); PDF-এ নামের নিচে দ্বিতীয় লাইনে (`Col.only="xlsx"|"pdf"`)।
  - **নোট** কলাম শুধু তখনই, যখন অন্তত একজনের নোট আছে; `Col(kind="note")` — রঙিন অংশ রঙেই যায়।
  - অবস্থার কলাম `Col(tone=True)` — সারির রং (দেরি লাল, শিগগির হলুদ, শোধ সবুজ) এই কলামেই বসে।
- **শেষে মোটের সারি**। নিষ্ক্রিয় বাদ গেলে নিচে নোট: "Not counted: N inactive, ৳X …"।
- **Excel** (`openpyxl`): শিরোনাম, কার জন্য, কখন তৈরি, কোন ফিল্টার; PDF-এর মতো **সারাংশের বাক্স** (ছোট লেবেল, বড় রঙিন অঙ্ক); রঙিন header; একটা বাদে একটা সারি হালকা রং; লাখ-কোটির ধাঁচে সংখ্যা; **কলামের চওড়া লেখার মাপে** (`_xlsx_widths` — তারিখ/টাকা কখনো `####` হয় না); নোট wrap হয় আর সারির উচ্চতা লেখা অনুযায়ী (`_lines`); রঙিন নোট = **rich text** (`CellRichText`, প্রতিটি অংশের নিজের রং, bold)। header জমানো, autofilter, grid line বন্ধ, landscape A4-এ প্রস্থে মানানো, প্রিন্টে নিচে "FinTrack · শিরোনাম" ও "Page x of y"। লেখা সবসময় text হিসেবে বসে (`=` দিয়ে শুরু হলেও সূত্র হয় না)।
- **PDF** (`fpdf2` + `uharfbuzz`): উপরে ৳ চিহ্ন ও শিরোনাম, সারাংশের বাক্স, পাতা ভাঙলে header আবার, মোট, নোট, নিচে "Page x of y"। **বাংলা ঠিকমতো জোড়া লাগে** (Noto Sans Bengali, text shaping)। রঙিন নোট: নোটের লেখায় রঙের অংশ দুটি private-use অক্ষরে (`CN_OPEN` U+E000, `CN_CLOSE` U+E001) মোড়ানো হয়, আর `ReportPDF._parse_chars` সেই অংশে `text_color` বদলায়। ফলে শুধু নোটের ঘরেই রং হয় — কেউ নামে `[[red]]` লিখলে সেটা যেমন লেখা তেমনই থাকে।
- **সই করার জায়গা** ("With a place to sign…"): Download মেনুর ভেতরে ছোট ফর্ম — প্রস্তুতকারীর নাম (ডিফল্ট নিজের নাম), পদবি (ঐচ্ছিক), দ্বিতীয় জন (ঐচ্ছিক; Receiver / Checked by / Witness / Creditor সাজেশন), তারিখের লাইন (টিক)। তারপর PDF বা Excel। প্যারামিটার: `sign=1&sign_name=&sign_title=&sign_second=&sign_date=1` (`exports.signature_from`, প্রতিটি ৮০ অক্ষরে কাটা)। PDF-এ টেবিলের পরে বাঁয়ে "PREPARED BY", সই করার ফাঁকা জায়গা, লাইন, নাম, পদবি, "Date: ____"; দ্বিতীয় জন থাকলে ডানে একই রকম। জায়গা না থাকলে নতুন পাতায়। Excel-এ শেষে একই লাইনগুলো।
- ফাইলের নাম: `creditors-YYYY-MM-DD.xlsx` ইত্যাদি।

### বিস্তারিত

- সর্বকালের মোট কখনো period-ফিল্টার হয় না; `year`/`month` শুধু তালিকা ও "এই সময়ের" অঙ্ক বদলায়।
- POST-এ `TransactionForm`; সেভের পর অতিরিক্ত পরিশোধ সতর্কতা, `REPAY` হলে ওয়ালেট সতর্কতা।
- একই ব্যক্তি দেনাদারেও থাকলে `both_ways` বক্স দেখায় — [set-off](overview-home-networth.md)।
- লেনদেনের তালিকার Excel (`?export=xlsx`, period ফিল্টারের পাশের বাটন) — "Balance after" কলামসহ।
- **বিবরণী ফাইল** (`creditors/<pk>/statement/?export=pdf|xlsx`): [core/statements.py](../../apps/core/statements.py) — প্রতিটি এন্ট্রি ও তার পরের বাকি, period বাছলে শুরুতে "Brought forward" (আগের বাকি), সারাংশের বাক্স, ব্যক্তির রঙিন নোট নিচে, আর চাইলে সই করার জায়গা। বিবরণী পাতার উপরের বারে "PDF" / "Excel" / "With a place to sign…"।

## Excel থেকে আনা (import)

**Import from Excel** একটি `.xlsx` নেয় (পুরোনো `.csv`-ও চুপচাপ চলে) — [core/sheets.py](../../apps/core/sheets.py) `dict_reader`। **Sample sheet** একটি সাজানো Excel নমুনা নামায়। কলাম: `Name, Name in Bangla, Phone, Category, Note, Opening Balance, Date, Due date`। Opening balance থাকলে একটি `BORROW` এন্ট্রি "Opening balance (imported)" হয়; তারিখ ভবিষ্যতের হলে আজ ধরা হয়। অচেনা ক্যাটাগরি নাম নতুন ক্যাটাগরি হয়।

## ওয়ালেটে প্রভাব

`BORROW` → ওয়ালেটে টাকা আসে; `REPAY` → ওয়ালেট থেকে যায়।

মানুষের পাতা থেকে [সই করার ধারের কাগজ](loan-paper.md) বানানো যায়।

## ডেভেলপার সতর্কতা

- সুদকে `remaining`-এ যোগ করবেন না; অন্য সব রিপোর্ট ধরে নেয় শুধু পোস্ট হওয়া সুদই দেনা।
- সুদের কোনো ঘর যোগ করলে `INTEREST_TERMS` ও `CreditorForm.clean()` দুটোই আপডেট করুন।
- লিস্টে নতুন ফিল্টার যোগ করলে `PartyList`-এর `chips()`, `filter_words()` (রিপোর্টের "Showing: …" লাইন) আর `export_query` তিনটেই মেলান।
- টেস্ট: [apps/creditors/tests/](../../apps/creditors/tests/), লিস্ট ও download: [core/tests/test_party_list.py](../../apps/core/tests/test_party_list.py)
