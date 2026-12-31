# Merchant চক্র ও মোবাইল ব্যাংকিং

## Merchant চক্র

```
কার্ড দিয়ে merchant-এর QR-এ pay  →  merchant cut রেখে বাকি ফেরত দেয়
                                      (ওয়ালেটে / নগদে)  অথবা আপনার কার্ড বিল দিয়ে দেয়
```

### Merchant-এর তালিকা (`/cards/merchants/`)

- **কোথা থেকে:** পাশের মেনুতে "Card merchants", কার্ড-পাতার উপরের বারে "Merchants", সব shortcut-এর পাতায়, "Money coming back to you"-এর পাশে "All merchants", আর উপরের খোঁজায় (নাম, ফোন বা নোট লিখে)। বিস্তারিত: [finding-things.md](finding-things.md)।
- **তালিকা সবার আগে**, মোট পাওনা তার শিরোনামে; মোট হিসাব, "Check first", report card ও প্র্যাকটিস তার নিচে।
- সারিতে চাপলে merchant-এর পাতা খোলে (`data-row-open`, [base.html](../../templates/base.html))। **⋮ মেনু:** Details, Edit, Stop using / Use again, Delete।
- **সারিতেই দুই বোতাম** (২৮ ডিসেম্বর ২০২৬), শুধু যাঁর কাছে টাকা আছে: **Got money back** (ফর্ম খোলে, merchant বাছা থাকে, সেভ করলে তালিকায় ফেরে) ও **Remind on WhatsApp** (কত টাকা, কবে দরকার লেখা মেসেজ তৈরি; পাঠান আপনি নিজে)। মেসেজ merchant-এর পাতার মতোই (`_nudge`); দরকারের দিন পার হলে "আজই পাঠান" লেখে। চাপলে `Merchant.reminded_on` = আজ, তালিকায় "Reminded today"। দুজন বা বেশি হলে **Remind them one after another** — [remind-round.md](../03-personal-finance/remind-round.md)। Merchant-এর পাতায় **Reminders and payments**: আপনি ও অ্যাপ কবে মনে করিয়েছেন, কবে টাকা ফেরত এসেছে। ছোট ফোনে দ্বিতীয়টি শুধু "Remind", যাতে পাশাপাশি ধরে।
- Delete-এর আগে বলে: তাঁর ফেরত দেওয়া টাকাও মুছবে, তাই ওয়ালেটে কত কমবে; কার্ডে দেওয়া টাকার রেকর্ড কার্ডে থাকে। "Recently deleted" থেকে ফেরানো যায়।
- **ট্যাব** (`_merchant_filter`, `?show=`): In use · Owe you · Late · Stopped। খালি ট্যাব দেখায় না। *Late* = ফেরতের দরকারি দিন বা তাঁর নিজের বলা সময় পার।
- **বন্ধ করা merchant লুকানো থাকেন, কিন্তু টাকা বাকি থাকলে কখনো নয়** (`abs(owed) ≥ 1`)। নিচে "N you stopped using is hidden. Show"।
- **সাজানো** (`?sort=`, session-এ মনে থাকে, `MERCHANT_SORTS`): বেশি পাওনা (ডিফল্ট), আগে দরকার, শেষ ব্যবহার, নাম।
- **খোঁজা** ৫ জনের বেশি হলে: নাম, নোট বা ফোন (৩ সংখ্যা থেকে); ট্যাব যা-ই হোক সবার মধ্যে খোঁজে, বন্ধ করাও।
- merchant-এর ফর্মে শুরুতে নাম, cut ও ফোন (`MERCHANT_FIRST`); বাকি "More"-এ, ভুল থাকলে নিজে খোলে।
- merchant-এর পাতায় কাজের বোতামগুলো (Paid them by card, Got money back…) পাওনার ঠিক নিচে।

### Merchant-এর পাওনা

```
owed = কার্ডে দেওয়া − merchant-এর cut − ফেরত (MerchantReturn) − তার দেওয়া বিল
```

- ফেরত টাকা **সবচেয়ে পুরনো** দেওয়া টাকা আগে শোধ করে (FIFO)।
- যে পুরনো অঙ্ক এখনো ফেরত আসেনি তার কার্ড বিলের due date = `needed_by` (এই দিনের মধ্যে টাকা লাগবে)।
- fee হার: আগের বারের হার (`last_merchant_rate`), নাহলে আজকের ঠিক হওয়া cut (`Merchant.cut_now`, [lower-cut.md](lower-cut.md))।
- **পয়সার নিয়ম** (`_then_clean`): "ফেরত দিল" অঙ্ক হিসাবের net-এর চেয়ে ১ টাকার কম কম হলে (যেমন net ২,১০,০০০.০৩, ফেরত ২,১০,০০০) সেই পয়সা merchant-এর cut-এ যোগ হয় (`fee`) — পাওনা ০, "৳০.০৩ পাওনা" থাকে না।
  - ফেরত বা merchant-এর দেওয়া বিল পরে আলাদা করে লিখলেও একই: `keep_paisa(merchant, today)` — পাওনা ০-র বেশি কিন্তু ৳১-এর কম হলে তা merchant-এর শেষ কার্ড পেমেন্টের cut-এ যোগ হয় (কার্ডের দেনা বদলায় না)। ডাকা হয় এন্ট্রি যোগ/সম্পাদনা ও ফেরত সংরক্ষণের পরে। ৳১ বা বেশি হলে পাওনাই থাকে।
- **"Money back" ফর্ম কী নিয়ে খোলে** (`views._return_start`, ৩১ ডিসেম্বর ২০২৬): একজনের কাছেই টাকা থাকলে তিনি বাছা থাকেন; ওয়ালেট হলো আগেরবার (এই merchant-এর, নইলে যে কারো) যেটায় এসেছিল, নইলে Cash। **পুরোনোটা সম্পাদনায় কোনো ডিফল্ট বসে না**: ModelForm-এর `initial` জমা মানের ওপরে বসে, আগে তাতে তারিখ আজ আর ওয়ালেট Cash হয়ে যেত।
- **"Is it for a card bill?"** ([_keep.html](../../apps/cards/templates/cards/_keep.html), `forms.read_keep`): টাকা ফেরত পেলে (ফেরতের ফর্মে, বা merchant-কে দেওয়ার ফর্মে "Gave me the money" বাছলে) এক চাপে বিলের জন্য রাখা যায় — যেকোনো বিল, বা একটি কার্ডের (`MerchantReturn.for_bills`, `for_card`)। pay plan তখন সেই বিলটা আগে এই টাকায় দেয়: [pay-plan-and-check.md](pay-plan-and-check.md)। merchant-এর পাতায় "kept for the … bill" ব্যাজ।
- টাকা কোনো ওয়ালেটে না গেলে (বাসায় দেওয়া, খরচ হয়ে যাওয়া) "Given at home, or used already" বাছা যায় (`MerchantReturn.wallet = NULL`)। কিছুই লেখা না হলে অ্যাপ নিজে জিজ্ঞেস করে: [merchant-money-question.md](merchant-money-question.md)।
- কবে, কয়টায় ফেরত দেবেন লেখা যায়; না এলে merchant ইমেইল পান, আপনি সতর্কতা ও ইমেইল পান: [merchant-give-back-time.md](merchant-give-back-time.md)। সাধারণত কত দিন লাগে তা অ্যাপ শেখে: [merchant-turnaround.md](merchant-turnaround.md) (merchant তালিকায় ও তাঁর পাতায় দেখায়)।
- ধনাত্মক পাওনা Home-এর receivable ও যাকাতে ধরা হয়।

### "তাঁরা কবে করেছেন?" (`then_date`) ও merchant-এর রেকর্ড (`plan.merchant_record`)

- কার্ডে merchant-কে দেওয়ার ফর্মে, "Paid one of my card bills" / "Gave me the money" বাছলে **"When did they do it?"** (ঐচ্ছিক; ফাঁকা = একই দিন)। merchant-এর দেওয়া বিল (`PAY`, `route=MERCHANT`) বা ফেরত (`MerchantReturn`) সেই তারিখে লেখা হয় (`save_then`)। কার্ডে দেওয়ার দিনের আগে বা ভবিষ্যতে হলে ভুল দেখায়। নতুন field নয় — form-এর field, তারিখ রেকর্ডেই থাকে।
- `merchant_record(states, today)` → `{merchant pk: MerchantRecord}` গত এক বছরের বিল থেকে: merchant-এর দেওয়া কোনো পেমেন্ট বিলের সময়ে (statement cutoff থেকে পরের cutoff) — pay-by date-এর মধ্যে হলে **on time**; বিলটা due-তে পুরো ঢাকা ছিল না আর তাঁরটা পরে এলে **late** (কত দিন পরে)। ইচ্ছে করে টাকা ধরে রাখা (পরে ফেরত) দেরি গোনা হয় না — শুধু বিল দেরিতে পৌঁছালে।
- `worst` = শেষ `LATE_DAYS = 180` দিনের সবচেয়ে বেশি দেরি; `lead` = `LEAD (২) + worst`, সর্বোচ্চ `MAX_LEAD = 7`। পে প্ল্যান সেই merchant-কে ততদিন আগে বলে (দেখুন [pay-plan-and-check.md](pay-plan-and-check.md))। দুজন merchant সমান সস্তা হলে যিনি দেরি করেননি তিনি আগে (`_best_merchant`)।
- রেকর্ড নিজে থেকেই ভরে: পরের দিন অ্যাপ জিজ্ঞেস করে "Did Rahim pay the City Amex bill?" — Yes, on time / Yes, later (কোন দিন — পেমেন্ট সেই দিনে সরে) / Not yet (পেমেন্ট সরে, Undo সহ)। ফেরত টাকাতেও একই প্রশ্ন ("Did Rahim hand you the ৳2,10,000?"); দেরি হলে `card_plan["cash_late"]`-এ (নাম দিয়ে) থাকে, merchant পাতায় "Cash they handed back late" আর check পাতার "Who pays on time"-এ দেখায়। দেখুন [pay-plan-and-check.md](pay-plan-and-check.md)-এর "Did Rahim pay it?"।
- Merchant-এর পাতায় তাঁরা পাওনা থাকলে "Remind on WhatsApp" (বার্তা: "Hi Rahim, you still have ৳1,83,198 of mine. Please send it by …")। `note` ফর্মে: "e.g. weekdays only, bKash only" — check পাতা, plan-এর ধাপ ও প্রশ্নে দেখায়।
- Merchant-এর পাতায় "How they pay your bills": "5 on time · 1 late", শেষ ৫টি দেরি ("City Amex bill due 25 Dec 2026 — 2 days late"), আর প্ল্যান এখন কত দিন আগে বলে।

## মোবাইল ব্যাংকিং

চার্জের পুরো ব্যাপার: [টাকা সরানোর চার্জ](moving-money-charges.md) — প্রতিটি ব্যাংকের প্রতিটি ওয়ালেটের জন্য, আর প্রতিটি ওয়ালেটের নিজের।

`MfsFees` (প্রতি ওয়ালেটে): `bill_rate` (সরাসরি বিল), `bank_rate` (ব্যাংকে পাঠানো), `pays_bills`, `day_limit`, `month_limit`।

মোবাইল ব্যাংকিং পাতা প্রতি ওয়ালেটে দেখায়: ব্যালেন্স, কার্ড থেকে এসেছে, কার্ডের fee, বিল দেওয়া, তার fee, কার্ডভিত্তিক ভাগ, আর "Your cards in bKash": কোন কার্ড কখন যোগ করা, নতুন হলে কখন থেকে পুরো টাকা পাঠানো যাবে।

তালিকায় আসে `mobile` ধরনের ওয়ালেট এবং যেকোনো ওয়ালেট যা কার্ডে ব্যবহৃত হয়েছে।

## কোন পথে বিল দিলে সবচেয়ে সস্তা

- `pay_routes(user, amount, card=…)` — ওয়ালেটভিত্তিক সব পথ; যেগুলোতে টাকা আছে আগে, তারপর যেগুলোর চার্জ জানা, তারপর fee কম। চার্জ ঠিক করা না থাকলে "Free" নয়, "charge not set"। ডেবিট কার্ডের পথ আসে শুধু তার নিজের চার্জ দেওয়া থাকলে।
- `card_routes(user, card, amount)` — অন্য কার্ড দিয়ে; room আছে এমন আগে, তারপর fee কম।
- Form-এ প্রস্তাবিত fee: `Book.charge` — সেভ করা চার্জ আগে, না থাকলে পুরোনো হার বা শেষবারেরটা।

## ওয়ালেটের সাথে সংযোগ

`wallet_moves()` (ইতিহাস) ও `wallet_querysets()` (ব্যালেন্স): `cash` → +amount, `pay` → −(amount+fee), `MerchantReturn` → +amount, `AddonSettle` (পরিবারের কেউ অ্যাড-অন কার্ডের খরচ ফেরত দিলে, ওয়ালেট দেওয়া থাকলে) → +amount। দুটি ফাংশন একসাথে বদলাতে হবে।

## খরচ হিসাবে কী ধরা হয় (`money_out_querysets`)

`spend` ও `charge`-এর amount, এবং সব এন্ট্রির fee। `cash` তোলা ঋণ (খরচ ওয়ালেট থেকে পরে হবে) এবং বিল পরিশোধ ঋণ শোধ — কোনোটিই খরচ নয়।


## merchant-কে ইমেইলে মনে করানো ([merchant_mail.py](../../apps/cards/merchant_mail.py))

কার্ডে merchant-কে দেওয়া টাকা একটা কার্ড-বিলে যায়, তাই সেই বিলের pay-by date-এর মধ্যে ফেরত লাগবে। উদাহরণ: বিলের দিন ৬, pay-by ২০ — ৭ ডিসেম্বর দেওয়া টাকা ৬ জানুয়ারির বিলে, লাগবে ২০ জানুয়ারির মধ্যে (৪৪ দিন)। প্রতিটি কার্ডের নিজের তারিখ থেকে হিসাব (`services.merchant_open`) — ফেরত আসা টাকা আগে সবচেয়ে পুরোনোটা শোধ করে।

| ঘর | মানে |
|---|---|
| `Merchant.email` | ঐচ্ছিক। থাকলে মনে করানো তাঁর কাছে যায় |
| `Merchant.mail_on` | তাঁকে ইমেইলে মনে করানো (চালু, default) |
| `Merchant.mail_sent` | `{"<needed by>:<ধাপ>": পাঠানোর দিন}` — প্রতিটি ধাপ একবার, ২০০ দিন মনে রাখা |

- **কবে** (admin, `ServerSettings`, `/accounts/account/email-and-jobs/#carduse` → "Merchants who hold your money"):
  - `merchant_mail_days` ("2, 1") — টাকা লাগার এত দিন আগে; key `…:d2`, `…:d1`।
  - `merchant_mail_today` — সেই দিনে (`…:d0`)।
  - `merchant_mail_late` (০ = কখনো না, ১/২/৩/৭) — দেরি হলে প্রথম দিন, তারপর প্রতি n দিনে (`…:late0`, `…:late1`…)।
- **ইমেইল:** বাংলায়, নিচে ইংরেজিতে (`email/merchant.html`, `merchant_part.html/.txt`)। কত ফেরত দিতে হবে, কবে, প্রতিটি পেমেন্ট (দিন, অঙ্ক, তাঁর কমিশন, এখনো তাঁর কাছে, কবে লাগবে), আগে কত ফেরত দিয়েছেন। Bcc-তে আপনি, Reply-To আপনার ইমেইল।
- **চলে:** `email.run_merchants()` (worker-এর দৈনিক `run_daily`, আপনার নিজের ইমেইল-সুইচ যা-ই হোক) আর দিনের প্রথম পাতা (`_after`)।
- **SMS বা WhatsApp (২৫ ডিসেম্বর ২০২৬):** একই দিনগুলোতে ফোনেও মনে করানো যায়, admin চালু করলে — [SMS ও WhatsApp](../07-platform/sms-and-whatsapp.md)।
- **আপনার নিজের সতর্কতা** একই দিনে: `alerts.merchant_step()` — ৭ দিন আগে, admin-এর দিনগুলোতে, সেই দিনে, দেরি হলে। লেখায় "Rahim Store is reminded by email too." (ইমেইল থাকলে)।
- **merchant-এর পাতা** (`#reminders`, `_merchant_mail.html`): "What they hold, and by when" — প্রতিটি পেমেন্ট দিন → কবে লাগবে, কোন কার্ড ও বিল, কত দিন সময়, কত দিন বাকি/দেরি (লাল/হলুদ); নিচে ইমেইল-মনে-করানোর অবস্থা ("Rahim gets a reminder at … on 18 Jan, 19 Jan, 20 Jan — you get a copy.", শেষটি কবে), "Email a reminder now" (`card_merchant_mail`, POST; key `…:now<দিন>`), আর ইমেইল যোগ/বদল।

## merchant-এর হিসাবের কাগজ (statement) — PDF/Excel ([statements.py](../../apps/cards/statements.py))

- **কোথায়:** merchant-এর পাতার উপরে "Statement" মেনু (`templates/partials/download_menu.html`) — PDF, Excel, আর "With a place to sign…" (নিচে সই করার জায়গা)। শুধু কোনো লেনদেন থাকলে দেখায়।
- **URL:** `GET /cards/merchants/<id>/statement/?export=pdf|xlsx` (`card_merchant_export`); অন্যের merchant হলে 404।
- **ভেতরে** (`merchant_report`): কলাম #, Date, What, Paid by card, Their cut, Came back, Still with them, By when। নিচে মোট সারি, উপরে সারাংশ বাক্স।
  - প্রতিটি কার্ড-পেমেন্টের অবস্থা `services.merchant_open` থেকে আসে: "Settled", "৳… still with them · by 20 Jan" (হলুদ), বা "৳… late — was due 20 Jan" (লাল)।
- **merchant-এর কপি** (`to_merchant=True`, `merchant_pdf`): "Prepared for Rahim Store", উপশিরোনামে "From <আপনার নাম>", কলামে "Your cut" / "Still with you"।
- **ইমেইলে পাঠানো:** merchant পাতার `#reminders` বাক্সে "Email the statement" (`POST /cards/merchants/<id>/statement/email/`, `card_merchant_statement_mail` → `merchant_mail.send_statement`)।
  - বাংলা ও ইংরেজি ইমেইল (`email/merchant_statement_part.html/.txt`), সাথে PDF; Bcc-তে আপনি।
  - ফল "sent" / "failed" / "no-email" — পাতায় বার্তা দেখায়।
- **প্রতিটি মনে-করানো ইমেইলেও** একই PDF যায় (`_attach_statement`, নাম `statement-<slug>-<date>.pdf`)। PDF বানাতে ভুল হলে log হয়, কিন্তু মনে-করানো তবুও যায়।
- **মাসে একবার নিজে থেকে:** admin `merchant_statement_day` বাছলে (`#carduse` → "Email each merchant their statement every month on day": Off, ১–২৮, বা মাসের শেষ দিন = ৩১) সেই দিনে ইমেইল আছে এমন প্রত্যেক merchant-কে statement যায় — যাঁর কাছে টাকা আছে, বা গত ৩৫ দিনে লেনদেন হয়েছে (মিটে যাওয়ার খবরও জানানোর মতো)।
  - চালায় `merchant_mail.run` (worker-এর দৈনিক card check), মাসে একবার: `Merchant.mail_sent["statement:<YYYY-MM>"]`। worker সেদিন বন্ধ থাকলে পরের ৫ দিনের মধ্যে যায় (`STATEMENT_LATE_DAYS`), পরে নয়।
  - merchant-এর পাতায়: "Their monthly statement goes on 1 Feb — …" আর শেষটি কবে। মনে-করানোর "Last one"-এ statement গোনা হয় না।
  - **প্রতি merchant-এর নিজের দিন** (`Merchant.statement_day`, ২৪ ডিসেম্বর ২০২৬, migration `cards/0026`): merchant ফর্মে "Email them their statement every month" — "Same as all merchants (day 1)" (খালি = admin-এর দিন), "Never" (0), ১–২৮, বা মাসের শেষ দিন (31)।
  - **ইমেইল নেই এমন merchant (২৫ ডিসেম্বর ২০২৬):** ফোন নম্বর থাকলে তাঁর statement-এর দিনে আপনাকে মনে করানো হয় (`merchant_mail.by_hand`, সতর্কতা `wastmt:<merchant>:<YYYY-MM>`): বাংলায় লেখা হিসাব (`statement_text`) সহ "Send on WhatsApp", পাঠানোর পর "I've sent it" (POST `card_merchant_statement_sent` → `mark_sent`)। অ্যাপ নিজে WhatsApp পাঠায় না।
    - `merchant_mail.day_for(m)`: নিজের দিন থাকলে সেটা — **মনে-করানো বন্ধ থাকলেও** যায়; খালি হলে admin-এর দিন, কিন্তু শুধু মনে-করানো চালু থাকলে (আগের মতো)। ইমেইল ও "In use" লাগে।
    - `statement_day(today, day)` আর `next_statement(today, m)` merchant-এর দিন নেয়। পাতায় "(Their own day.)", বা Never হলে "No monthly statement for them — you turned it off…"।
    - দৈনিক run (`email.run_merchants`) এখন সেই মানুষদেরও ধরে যাঁদের কোনো merchant-এর নিজের দিন আছে। আগে কোনো একটি merchant-এর ইমেইল না থাকলে (`exclude` বহু-মানের সম্পর্কে) পুরো মানুষটিই বাদ পড়তেন — সেটা ঠিক করা হয়েছে (একই `filter()`-এ সব শর্ত)।
- বাটনগুলো ("Email a reminder now", "Email the statement") admin-এর ঘণ্টার সীমায় পড়ে — [অপব্যবহার ঠেকানোর সীমা](../07-platform/rate-limits.md)।

## একই দিনে কয়েকবার দিলে (৩০ ডিসেম্বর ২০২৬)

QR-এ একবারে সীমিত টাকা যায়, তাই একই মার্চেন্টকে একদিনে কয়েকবার দেওয়া হয়। ফর্মে ("Cash through a merchant") পরিমাণের নিচে **"Paid them more than once? Add another amount"**:

- বাকি পরিমাণগুলো লুকানো ঘর `more`-এ যায় ("5000,7000")। একবারে সর্বোচ্চ `MOST_AT_ONCE` = ২০টা। নতুন এন্ট্রিতেই শুধু; বদলানোর ফর্মে নেই।
- **যাচাই মোট টাকার ওপর:** লিমিট, cut, "What did the merchant do with it?" (বিল দিল বা ফেরত দিল = একটাই রেকর্ড, মোট টাকার)।
- **সেভ হয় আলাদা আলাদা** `CardEntry` (`EntryForm.save_others`), কারণ ব্যাংকের তালিকায় আলাদা থাকে ও মেলাতে হয়। cut আকার অনুযায়ী ভাগ হয় (`_share`), পয়সা মিলিয়ে, কোনোটা শূন্যের নিচে নয়। কার্ড, দিন, নোট, ফেরতের সময় সবগুলোর একই।
- ভুল হলে কিছুই সেভ হয় না, ঘরগুলো যেমন ছিল থাকে (`guide.more`)।
- পাতায় `first` + `more` = `amount`; বাকি সব হিসাব (`amount` থেকে) আগের মতোই।

**নিজে থেকে বাছা:** একটাই চালু মার্চেন্ট থাকলে, বা আজ যাকে দেওয়া হয়েছে, সে আগে থেকেই বাছা থাকে (`_likely_merchant`)। `?card=<pk>` দিলে কার্ডটা বাছা থাকে।

**মার্চেন্টের পাতা ও তালিকায় cut:** সেভ করা হার আর শেষবার নেওয়া হার আলাদা হলে শেষবারেরটা বলা হয়: "Kept 1.5% last time" (`MerchantRow.took`, বাড়তি query ছাড়া)।

টেস্ট: [test_paid_more_than_once.py](../../apps/cards/tests/test_paid_more_than_once.py)
