# কার্ডের দেখাশোনা: অভিযোগ, হারানো কার্ড, limit-এর ইতিহাস, লেখা অটো-ডেবিট, লাউঞ্জ

বানানো হয়েছে ২৪ ডিসেম্বর ২০২৬। কোড: [care.py](../../apps/cards/care.py), [letter.py](../../apps/cards/letter.py), [sms.py](../../apps/cards/sms.py)। migration: `cards/0028_card_care` (RunPython নেই, backup upgrader লাগে না)।

## ১. ব্যাংকে অভিযোগ (dispute)

কোনো কেনাকাটা, ব্যাংক চার্জ, নগদ তোলা বা merchant-এর এন্ট্রি (`care.DISPUTE_KINDS`) ভুল হলে ব্যাংককে জানানোর পর অ্যাপেও লিখে রাখা যায়।

### ডেটা (`CardEntry`)

| ঘর | কী |
|---|---|
| `disputed_on` | কবে ব্যাংককে জানানো হয়েছে |
| `dispute_ref` (৬০) | ব্যাংকের দেওয়া অভিযোগ নম্বর (ঐচ্ছিক) |
| `dispute_closed` | কবে মিটেছে |
| `dispute_result` | `back` = টাকা ফেরত এসেছে, `kept` = ব্যাংক বলেছে চার্জ ঠিক |

`CardEntry.disputing` = জানানো হয়েছে, এখনো মেটেনি।

### নিয়ম

- **বিলে গোনা হতেই থাকে।** ব্যাংক না মেটানো পর্যন্ত টাকাটা ধরে, তাই অ্যাপও ধরে। দেনা, বিল বা limit বদলায় না।
- তারিখ চার্জের আগের বা ভবিষ্যতের হতে পারে না (`DisputeForm`)।
- **মিটে যায় তিনভাবে:**
  - "Got it back" → ভরা refund ফর্ম (`care.back_url`: কেনাকাটায় `?refund_of=`, অন্যগুলোয় `?fee=`)। সেভ করলেই অভিযোগ বন্ধ (`care.got_back`)। কেনাকাটায় সাধারণ "Money back for this" দিয়ে ফেরত লিখলেও তাই।
  - ব্যাংক বলল চার্জ ঠিক (`action=kept`) → বন্ধ; ব্যাংক চার্জ হলে `fee_checked`-ও হয়, তাই আর "looks wrong" দেখায় না।
  - আসলে জানানো হয়নি (`action=forget`) → সব ঘর ফাঁকা।
- অভিযোগ করা চার্জ `watch.fee_flags`-এর "ভুল হতে পারে" তালিকায় আর আসে না।

### পাতায়

- এন্ট্রির নিজের পাতায় `#dispute` (`_dispute.html`): আগে "Is this one wrong?", জানানোর পরে "Waiting on the bank for 16 days"।
- কার্ডের পাতায় "Waiting on the bank" তালিকা (`_disputes.html`, `#complaints`)। রেকর্ডের সারিতে "Told the bank" ব্যাজ।
- POST `entry/<id>/complaint/` (`card_dispute`): `action` = `told` / `kept` / `forget`।

### ব্যাংকে চিঠি ([letter.py](../../apps/cards/letter.py))

GET `entry/<id>/letter/` (`card_letter`): অভিযোগের তৈরি চিঠি। "Is this one wrong?" আর "Waiting on the bank" দুই জায়গা থেকেই "Write the letter"।

- `?why=` কারণ: `notme`, `twice`, `amount` (`?right=` ঠিক অঙ্ক), `missing`, `cancelled`, `fee`। ব্যাংক চার্জে শুধু `twice`, `amount`, `fee`, আর লেট ফি ও সুদে `rule` ([বাংলাদেশ ব্যাংকের নিয়ম](card-rules.md))। অ্যাপ চার্জটায় কোনো ভুল ধরে থাকলে চিঠি সেই কারণেই খোলে (`letter.reasons`)।
- `?lang=` `bn` / `en` — অ্যাপের ভাষা যা-ই হোক।
- চিঠিতে থাকে: ব্যাংকের নাম, কার্ডের নাম ও শেষ ৪ সংখ্যা, তারিখ, টাকা (ডলার হলে দুটোই), কোথায় কেনা, কারণ, অভিযোগ লেখা থাকলে তার তারিখ ও নম্বর, ব্যবহারকারীর নাম ও ফোন।
- পাতায় লেখা বদলানো যায়; copy, share, ইমেইলে খোলা, অথবা POST → **যা লেখা আছে তা-ই** PDF (A4)। কিছু জমা রাখা হয় না।
- PDF-এ প্রতি লাইনে font আবার বলা হয়: fpdf-এ বাংলা লাইনের পর পুরো ইংরেজি লাইন নাহলে খালি আসে।
- **ইমেইলের ঠিকানা:** ব্যাংকের অভিযোগের ইমেইল (`CardBank.email`) একবার রাখলে "Open in email" সেই ঠিকানায় খোলে; না রাখলে রাখার লিংক দেখায়, সেভ করলে চিঠিতেই ফেরে।

### মনে করানো

`dispute:<entry>:<n>` (warn, ইমেইল ও ঘণ্টায়): না মিটলে প্রতি `ServerSettings.card_dispute_days` দিনে (Never / ৭ / ১৪ / **১৫** / ৩০ / ৪৫) একবার। অভিযোগ নম্বর লেখাতেই থাকে। বোতাম: "Got it back"।

## ২. হারানো বা চুরি যাওয়া কার্ড

`Card.lost_on` = যেদিন ব্যাংকে ব্লক করা হয়েছে। ফাঁকা মানে ব্লক নয়। কার্ড `is_active` থেকেই যায়, কারণ দেনা ও বিল চলে।

| কাজ | কোথা থেকে | কী হয় |
|---|---|---|
| ব্লক (`care.block`) | কার্ডের পাতা → Details → "Card lost or stolen?" | `lost_on` বসে, ইতিহাসে এক লাইন (`CardChange.LOST`) |
| পাওয়া গেছে (`care.found`) | কার্ডের পাতার উপরে "Found it" (নিশ্চিত করে) | `lost_on` মুছে যায়, ওই ইতিহাসের লাইনও; অপেক্ষায় থাকা নিয়মিত কেনাকাটা লেখা হয় |
| নতুন কার্ড এলো (`care.replaced`) | একই জায়গায় "The new card came?" | নতুন শেষ ৪ অঙ্ক ও মেয়াদ, ইতিহাসে `CardChange.NEW` ("•••• 1111 → •••• 2222"), অপেক্ষায় থাকা কেনাকাটা লেখা হয় |

POST `<card>/lost/` (`card_lost`): `action` = `block` / `found` / `new`।

### ব্লক থাকলে

- **চলতে থাকে:** দেনা, বিল, বিল পরিশোধের মনে করানো, limit।
- **বন্ধ থাকে:**
  - কোনো পরামর্শে কার্ডটি আসে না: "কোন কার্ডে কিনবেন" (`services`), merchant-এ দেওয়ার আগের যাচাই (`check.py`), pay plan-এ অন্য কার্ডের বিল দেওয়া (`plan.py`; নিজের বিল প্ল্যানে থাকে)।
  - নিয়মিত কেনাকাটা লেখা হয় না (`repeats.make_one`)। দিন এলে `missed_on` হয়, আর লেখায় বলে কার্ড ব্লক। নতুন কার্ড বা "Found it"-এর পর নিজে থেকে লেখা হয়।
  - সামনের কেনাকাটা "আসছে" বলে গোনা হয় না: `coming`, `before_bill`, `coming_charges` (ফোনের ক্যালেন্ডার), `renewals`।
- কার্ডে "Card blocked" ব্যাজ; পাতার উপরে `_lost.html` (`#lost`): নতুন কার্ডের ফর্ম, কোন কোন সাবস্ক্রিপশন এই কার্ডে কাটে, ব্যাংকে কলের বোতাম।

### মনে করানো

- `lost:<card>:<দিন>:<সপ্তাহ>` (warn): নতুন কার্ড না আসা পর্যন্ত সপ্তাহে একবার "has the new card come?"।
- `newnum:<change>` (info): নতুন কার্ড আসার পর ১৪ দিন (`NEW_NUMBER_DAYS`) — কোন সাবস্ক্রিপশনে নতুন নম্বর দিতে হবে। কার্ডের পাতাতেও এই তালিকা থাকে, দুই সপ্তাহ পরে নিজে চলে যায়।

## ৩. কার্ডের ইতিহাস (`CardChange`)

| ঘর | কী |
|---|---|
| `card`, `date`, `note` | কোন কার্ড, কবে, নোট |
| `kind` | `limit` = limit বদল, `lost` = ব্লক, `new` = নতুন কার্ড, `terms` = ব্যাংক সুদ বা চার্জ বদলেছে ([বিস্তারিত](card-rules.md)) |
| `limit_was`, `limit_now` | limit-এর আগের ও পরের মান |

- কার্ড edit করে limit বদলালে নিজে থেকে লাইন হয় (`care.limit_changed`)। এই feature-এর আগের বদলগুলো নেই।
- Details-এ `#history` (`_history.html`); উপরে এক লাইনে limit কোথা থেকে কোথায় (`care.limit_story`)।
- ভুল লাইন মোছা: POST `history/<id>/delete/` (`card_change_delete`), Undo সহ। কার্ডের কিছু বদলায় না। কার্ড এখনো ব্লক থাকলে সেই ব্লকের লাইন মোছা যায় না।

## ৪. অটো-ডেবিট নিজে থেকে লেখা

অটো-ডেবিটের সেটিং ও সতর্কতা: [alerts-dates-waiver.md](alerts-dates-waiver.md)।

- `Card.auto_pay_write` (ডিফল্ট চালু, ফর্মে "Write the payment down for me the day after")। `Card.auto_pay_done` = শেষ যে বিলের কাজ হয়ে গেছে।
- `care.record_auto_pay(user, today)`: শেষ দিনের **পরের দিন** থেকে পেমেন্ট লেখে — এন্ট্রির তারিখ শেষ দিন, নোট "Auto-debit", অটো-ডেবিটের ওয়ালেট থেকে।
- **কত:** পুরো বিল, বা শুধু ন্যূনতম (হাতে যা দেওয়া হয়েছে তা বাদ দিয়ে)।
- **লেখে না যখন:**
  - ওয়ালেটে যথেষ্ট টাকা নেই (ব্যাংকও নিতে পারত না) — তখন "বিল দেরি" সতর্কতা চলতে থাকে;
  - ন্যূনতম হাতে দেওয়া হয়ে গেছে;
  - শেষ দিন ৭ দিনের (`AUTO_PAY_DAYS`) বেশি আগের;
  - এই বিলের কাজ আগেই হয়েছে। তাই **আপনি মুছে দিলে আবার লেখা হয় না**।
- অটো-ডেবিট নতুন চালু করলে পুরোনো বিল লেখা হয় না (`care.start_auto_pay`)।
- **কে চালায়:** worker ঘণ্টায় (`jobs.keep_records`), সঙ্গে ঘণ্টায় "Auto-debit entered: ৳X to …" (`autopay:<entry>`), যাতে ব্যাংকের SMS-এর সাথে মিলিয়ে নেওয়া যায়। worker না চললে কার্ডের পাতা খুললে (`views._make_repeats`, `page=True`), বার্তাসহ।
- দুবার লেখা ঠেকাতে আগে `auto_pay_done` দাবি করা হয় (conditional update), তারপর এন্ট্রি।

## ৫. ব্যাংকের SMS-এর সাথে মেলানো ([sms.py](../../apps/cards/sms.py))

এখনো লেখা হয়নি এমন কিছুর SMS হলে: [SMS থেকে নতুন রেকর্ড](record-from-sms.md)।

টাকায় দেওয়া যেকোনো বিল-পেমেন্টের পাতায় `#sms` (`_sms.html`): SMS paste করলে অঙ্ক, তারিখ ও শেষ ৪ সংখ্যা পড়া হয়। অটো-ডেবিট সদ্য লেখা হলে (৭ দিন) বাক্সটা খোলা থাকে।

- POST `entry/<id>/sms/` (`card_entry_sms`): `action=read` শুধু মেলায়, কিছু বদলায় না; `action=fix` অঙ্ক ও তারিখ ঠিক করে, `guard.within`-এর ভিতরে। SMS কোথাও রাখা হয় না।
- অঙ্ক বাছা (`sms.read`): "BDT / Tk / ৳ / টাকা"-র পাশের সংখ্যা; balance, limit, due, fee শব্দের পাশেরটা বাদ (আর কিছু না থাকলে তবেই দেখায়)। বাংলা সংখ্যাও পড়ে।
- তারিখ: আজকের পরের তারিখ ধরা হয় না; পেমেন্টের তারিখ থেকে ১০ দিনের (`SMS_DAYS`) বেশি দূরের হলে পুরনো তারিখই থাকে।
- "insufficient", "failed", "declined" থাকলে: ব্যাংক টাকা নিতে পারেনি — পেমেন্ট মোছার বোতাম।

## ৬. এয়ারপোর্ট লাউঞ্জ (২৫ ডিসেম্বর ২০২৬)

- `Card.lounge_free`: বছরে কতবার ফ্রি (খালি = দেখানো হয় না, ৯৯ = `LOUNGE_ANY`, সীমা নেই)। কার্ডের ফর্মে "Airport lounge"।
- `LoungeVisit` (`card.lounge_visits`): তারিখ, কতজন (অতিথিসহ, প্রতিজনে একবার), কোন লাউঞ্জ।
- `care.lounge(card, today)` → `Lounge`: জানুয়ারি–ডিসেম্বর ধরে `used`, `left`, আর ফ্রির বেশি হলে `extra` (ব্যাংক টাকা নেবে)।
- কার্ডের পাতায় `#lounge` (`_lounge.html`): গোল দাগে কতটা বাকি, "I used one"। POST `<pk>/lounge/` (`card_lounge`), `lounge/<visit>/delete/` (`card_lounge_delete`, Undo সহ)।
- migration `cards/0030`। Test: [test_addon_fee_lounge.py](../../apps/cards/tests/test_addon_fee_lounge.py)।

## Backup

নতুন সব ঘর ও `CardChange` "My data" আর পুরো backup-এ যায় (`test_backup_coverage`)।

## Test

[test_care.py](../../apps/cards/tests/test_care.py): অভিযোগ (মনে করানো, বিলে থাকা, টাকা ফেরত, ব্যাংকের "ঠিক আছে", ভুল তারিখ, অন্যের এন্ট্রি), হারানো কার্ড (নতুন কার্ড, পাওয়া গেছে, ব্লক থাকলে কিছু "আসছে" নয়), ইতিহাস, বার্ষিক ফি-র VAT / প্রথম বছর / জানুয়ারি–ডিসেম্বর, অটো-ডেবিট (একবার, কম টাকা, ন্যূনতম, পুরোনো বিল, worker, পাতা), সাবস্ক্রিপশনের দুটি নতুন সতর্কতা। [test_where_sms_letter.py](../../apps/cards/tests/test_where_sms_letter.py): SMS-এর নানা ধরন, এক চাপে ঠিক করা, limit পার নয়, চিঠি (দুই ভাষা, কারণ, PDF)।
