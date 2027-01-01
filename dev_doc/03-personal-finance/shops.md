# দোকান বাকি (Shops)

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

স্থানীয় দোকান থেকে বাকিতে কেনা ও পরে শোধ করার খাতা।

## কোড

[models.py](../../apps/shops/models.py) · [views.py](../../apps/shops/views.py) · [forms.py](../../apps/shops/forms.py) · [urls.py](../../apps/shops/urls.py)

**উপরের বার:** Overview, তালিকা, যোগ করা, টাকা লেখা ও "All" বাক্স (তিন খাতার সব পাতা); নিজের মতো সাজানো যায় — [page-bar.md](../07-platform/page-bar.md)। নতুন পাতা হলে [ledger_nav.py](../../apps/core/ledger_nav.py)-তে একটি লাইন।

## ডেটা মডেল

- **Shop:** `user`, `name`, `name_bn` (বাংলা নাম, ঐচ্ছিক; migration `shops/0010_name_bn`), `language` ([নিজের ভাষা](language-for-each-person.md)), `category` (`ShopCategory`), `phone`, `note`, `due_date`, `is_active`।
- **ShopContact:** কবে দেবেন বলেছেন (`day`, `amount`): "I gave a day" (২৯ ডিসেম্বর ২০২৬) — [remind-round.md](remind-round.md)।
- **Transaction:** `shop`, `transaction_type` (`PURCHASE` = বাকিতে কেনা / `PAYMENT` = পরিশোধ), `amount`, `wallet`, `receipt` (দোকানের খাতার ছবি), `date`, `note`।

Starter ক্যাটাগরি: Grocery, Pharmacy, Vegetable & Fruit, Bakery, Hardware Store, Clothing, Electronics, Stationery, Restaurant, Other।

[টাকা কোথায় পাঠাবেন](pay-to.md): `pay_to` ঘরে তাঁর বিকাশ বা ব্যাংক নম্বর, পাতায় কপি করার বোতামসহ (১ জানুয়ারি ২০২৭)।

## বিজনেস লজিক

- `remaining = মোট PURCHASE − মোট PAYMENT`
- **বাকিতে কিনলে কোনো টাকা সরে না:** `TransactionForm.clean()` `PURCHASE` হলে `wallet = None` করে দেয়। শুধু `PAYMENT` ওয়ালেট থেকে টাকা কমায়।
- সেই একই কারণে ওয়ালেট হিসাবে শুধু `PAYMENT` ধরা হয়।
- overdue / due-soon ৭ দিন; দোকানকে কোনো দিন দিয়ে থাকলে `due_date`-এর বদলে সেই দিন (`promises.expected`)।

## পাতা

`shops/` (ড্যাশবোর্ড), `shops/list/`, `add/`, `<pk>/`, `<pk>/edit/`, `<pk>/statement/`, `<pk>/toggle-active/`, `<pk>/delete/`, `import/`, `categories/`, `transactions/<pk>/edit|delete/`।

দোকানের বিবরণী পাতায় **PDF** ও **Excel** (`<pk>/statement/?export=pdf|xlsx`, বছর/মাসের ফিল্টারসহ): প্রতিটা বাকি ও পরিশোধ, পাশে বাকি কত ([core/statements.py](../../apps/core/statements.py) `respond_statement`, ২৫ ডিসেম্বর ২০২৬)। Test: [test_statement_file.py](../../apps/shops/tests/test_statement_file.py)।

যোগ করার ফর্মে [এখন কত বাকি](00-shared-ledger-rules.md#যোগ-করার-সময়ই-টাকা-৩১-ডিসেম্বর-২০২৬) একসাথে লেখা যায়। ড্যাশবোর্ডের উপরে [কবে ঋণমুক্ত হবেন](pay-back-plan.md)।

### বিস্তারিত পাতার "Balance Summary" ফিল্টার

`_parse_balance_summary_filter` আলাদা ফিল্টার দেয়: `due_year`, `due_month` (একাধিক), `due_date_from`, `due_date_to`। এর যেকোনো একটি সেট থাকলে এটি Transaction History-র সাধারণ year/month ফিল্টারের **জায়গা নেয়**। from > to হলে দুটো অদলবদল হয়।

## তালিকা, PDF ও Excel (২৫ ডিসেম্বর ২০২৬)

- তালিকা এখন পাওনাদার ও দেনাদারের একই engine-এ চলে ([party_list.py](../../apps/core/party_list.py) `shops()`, template `core/party_list.html`): একই ফিল্টার, কার্ড বা টেবিল, একই PDF ও Excel (সারাংশ, বাংলা নাম, রঙিন নোট, সইয়ের জায়গা)। নিয়মগুলো [পাওনাদারের ডকে](creditors.md)।
- দোকানের নোট এখন রঙিন ([shared-utilities.md](../07-platform/shared-utilities.md))।
- Import-এ "Name in Bangla" কলাম আছে; opening balance হলে `PURCHASE` এন্ট্রি হয়।
- Test: [test_shop_list.py](../../apps/shops/tests/test_shop_list.py)।

## টেস্ট

[apps/shops/tests/](../../apps/shops/tests/)
