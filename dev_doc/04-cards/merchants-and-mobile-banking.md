# Merchant চক্র ও মোবাইল ব্যাংকিং

## Merchant চক্র

```
কার্ড দিয়ে merchant-এর QR-এ pay  →  merchant cut রেখে বাকি ফেরত দেয়
                                      (ওয়ালেটে / নগদে)  অথবা আপনার কার্ড বিল দিয়ে দেয়
```

### Merchant-এর পাওনা

```
owed = কার্ডে দেওয়া − merchant-এর cut − ফেরত (MerchantReturn) − তার দেওয়া বিল
```

- ফেরত টাকা **সবচেয়ে পুরনো** দেওয়া টাকা আগে শোধ করে (FIFO)।
- যে পুরনো অঙ্ক এখনো ফেরত আসেনি তার কার্ড বিলের due date = `needed_by` (এই দিনের মধ্যে টাকা লাগবে)।
- fee হার: আগের বারের হার (`last_merchant_rate`), নাহলে `Merchant.fee_rate`।
- **পয়সার নিয়ম** (`_then_clean`): "ফেরত দিল" অঙ্ক হিসাবের net-এর চেয়ে ১ টাকার কম কম হলে (যেমন net ২,১০,০০০.০৩, ফেরত ২,১০,০০০) সেই পয়সা merchant-এর cut-এ যোগ হয় (`fee`) — পাওনা ০, "৳০.০৩ পাওনা" থাকে না।
  - ফেরত বা merchant-এর দেওয়া বিল পরে আলাদা করে লিখলেও একই: `keep_paisa(merchant, today)` — পাওনা ০-র বেশি কিন্তু ৳১-এর কম হলে তা merchant-এর শেষ কার্ড পেমেন্টের cut-এ যোগ হয় (কার্ডের দেনা বদলায় না)। ডাকা হয় এন্ট্রি যোগ/সম্পাদনা ও ফেরত সংরক্ষণের পরে। ৳১ বা বেশি হলে পাওনাই থাকে।
- ধনাত্মক পাওনা Home-এর receivable ও যাকাতে ধরা হয়।

### "তাঁরা কবে করেছেন?" (`then_date`) ও merchant-এর রেকর্ড (`plan.merchant_record`)

- কার্ডে merchant-কে দেওয়ার ফর্মে, "Paid one of my card bills" / "Gave me the money" বাছলে **"When did they do it?"** (ঐচ্ছিক; ফাঁকা = একই দিন)। merchant-এর দেওয়া বিল (`PAY`, `route=MERCHANT`) বা ফেরত (`MerchantReturn`) সেই তারিখে লেখা হয় (`save_then`)। কার্ডে দেওয়ার দিনের আগে বা ভবিষ্যতে হলে ভুল দেখায়। নতুন field নয় — form-এর field, তারিখ রেকর্ডেই থাকে।
- `merchant_record(states, today)` → `{merchant pk: MerchantRecord}` গত এক বছরের বিল থেকে: merchant-এর দেওয়া কোনো পেমেন্ট বিলের সময়ে (statement cutoff থেকে পরের cutoff) — pay-by date-এর মধ্যে হলে **on time**; বিলটা due-তে পুরো ঢাকা ছিল না আর তাঁরটা পরে এলে **late** (কত দিন পরে)। ইচ্ছে করে টাকা ধরে রাখা (পরে ফেরত) দেরি গোনা হয় না — শুধু বিল দেরিতে পৌঁছালে।
- `worst` = শেষ `LATE_DAYS = 180` দিনের সবচেয়ে বেশি দেরি; `lead` = `LEAD (২) + worst`, সর্বোচ্চ `MAX_LEAD = 7`। পে প্ল্যান সেই merchant-কে ততদিন আগে বলে (দেখুন [pay-plan-and-check.md](pay-plan-and-check.md))। দুজন merchant সমান সস্তা হলে যিনি দেরি করেননি তিনি আগে (`_best_merchant`)।
- রেকর্ড নিজে থেকেই ভরে: পরের দিন অ্যাপ জিজ্ঞেস করে "Did Rahim pay the City Amex bill?" — Yes, on time / Yes, later (কোন দিন — পেমেন্ট সেই দিনে সরে) / Not yet (পেমেন্ট সরে, Undo সহ)। ফেরত টাকাতেও একই প্রশ্ন ("Did Rahim hand you the ৳2,10,000?"); দেরি হলে `card_plan["cash_late"]`-এ (নাম দিয়ে) থাকে, merchant পাতায় "Cash they handed back late" আর check পাতার "Who pays on time"-এ দেখায়। দেখুন [pay-plan-and-check.md](pay-plan-and-check.md)-এর "Did Rahim pay it?"।
- Merchant-এর পাতায় তাঁরা পাওনা থাকলে "Remind on WhatsApp" (বার্তা: "Hi Rahim, you still have ৳1,83,198 of mine. Please send it by …")। `note` ফর্মে: "e.g. weekdays only, bKash only" — check পাতা, plan-এর ধাপ ও প্রশ্নে দেখায়।
- Merchant-এর পাতায় "How they pay your bills": "5 on time · 1 late", শেষ ৫টি দেরি ("City Amex bill due 25 Dec 2026 — 2 days late"), আর প্ল্যান এখন কত দিন আগে বলে।

## মোবাইল ব্যাংকিং

`MfsFees` (প্রতি ওয়ালেটে): `bill_rate` (সরাসরি বিল), `bank_rate` (ব্যাংকে পাঠানো), `pays_bills`।

মোবাইল ব্যাংকিং পাতা প্রতি ওয়ালেটে দেখায়: ব্যালেন্স, কার্ড থেকে এসেছে, কার্ডের fee, বিল দেওয়া, তার fee, কার্ডভিত্তিক ভাগ।

তালিকায় আসে `mobile` ধরনের ওয়ালেট এবং যেকোনো ওয়ালেট যা কার্ডে ব্যবহৃত হয়েছে।

## কোন পথে বিল দিলে সবচেয়ে সস্তা

- `pay_routes(user, amount)` — ওয়ালেটভিত্তিক সব পথ; যেগুলোতে টাকা আছে আগে, তারপর fee কম।
- `card_routes(user, card, amount)` — অন্য কার্ড দিয়ে; room আছে এমন আগে, তারপর fee কম।
- Form-এ প্রস্তাবিত হার: ওই কার্ড+ওয়ালেট+পথে **শেষবার যা নেওয়া হয়েছিল**, নাহলে ডিফল্ট।

## ওয়ালেটের সাথে সংযোগ

`wallet_moves()` (ইতিহাস) ও `wallet_querysets()` (ব্যালেন্স): `cash` → +amount, `pay` → −(amount+fee), `MerchantReturn` → +amount, `AddonSettle` (পরিবারের কেউ অ্যাড-অন কার্ডের খরচ ফেরত দিলে, ওয়ালেট দেওয়া থাকলে) → +amount। দুটি ফাংশন একসাথে বদলাতে হবে।

## খরচ হিসাবে কী ধরা হয় (`money_out_querysets`)

`spend` ও `charge`-এর amount, এবং সব এন্ট্রির fee। `cash` তোলা ঋণ (খরচ ওয়ালেট থেকে পরে হবে) এবং বিল পরিশোধ ঋণ শোধ — কোনোটিই খরচ নয়।
