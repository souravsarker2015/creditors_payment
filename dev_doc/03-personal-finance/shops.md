# দোকান বাকি (Shops)

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

স্থানীয় দোকান থেকে বাকিতে কেনা ও পরে শোধ করার খাতা।

## কোড

[models.py](../../apps/shops/models.py) · [views.py](../../apps/shops/views.py) · [forms.py](../../apps/shops/forms.py) · [urls.py](../../apps/shops/urls.py)

## ডেটা মডেল

- **Shop:** `user`, `name`, `category` (`ShopCategory`), `phone`, `note`, `due_date`, `is_active`।
- **Transaction:** `shop`, `transaction_type` (`PURCHASE` = বাকিতে কেনা / `PAYMENT` = পরিশোধ), `amount`, `wallet`, `receipt` (দোকানের খাতার ছবি), `date`, `note`।

Starter ক্যাটাগরি: Grocery, Pharmacy, Vegetable & Fruit, Bakery, Hardware Store, Clothing, Electronics, Stationery, Restaurant, Other।

## বিজনেস লজিক

- `remaining = মোট PURCHASE − মোট PAYMENT`
- **বাকিতে কিনলে কোনো টাকা সরে না:** `TransactionForm.clean()` `PURCHASE` হলে `wallet = None` করে দেয়। শুধু `PAYMENT` ওয়ালেট থেকে টাকা কমায়।
- সেই একই কারণে ওয়ালেট হিসাবে শুধু `PAYMENT` ধরা হয়।
- overdue / due-soon ৭ দিন।

## পাতা

`shops/` (ড্যাশবোর্ড), `shops/list/`, `add/`, `<pk>/`, `<pk>/edit/`, `<pk>/statement/`, `<pk>/toggle-active/`, `<pk>/delete/`, `import/`, `categories/`, `transactions/<pk>/edit|delete/`।

দোকানের বিবরণী পাতায় **PDF** ও **Excel** (`<pk>/statement/?export=pdf|xlsx`, বছর/মাসের ফিল্টারসহ): প্রতিটা বাকি ও পরিশোধ, পাশে বাকি কত ([core/statements.py](../../apps/core/statements.py) `respond_statement`, ২৫ ডিসেম্বর ২০২৬)। Test: [test_statement_file.py](../../apps/shops/tests/test_statement_file.py)।

### বিস্তারিত পাতার "Balance Summary" ফিল্টার

`_parse_balance_summary_filter` আলাদা ফিল্টার দেয়: `due_year`, `due_month` (একাধিক), `due_date_from`, `due_date_to`। এর যেকোনো একটি সেট থাকলে এটি Transaction History-র সাধারণ year/month ফিল্টারের **জায়গা নেয়**। from > to হলে দুটো অদলবদল হয়।

## Excel

ড্যাশবোর্ড/লিস্ট/Excel download ও import আচরণ পাওনাদারের মতো; opening balance হলে `PURCHASE` এন্ট্রি হয়।

## টেস্ট

[apps/shops/tests/](../../apps/shops/tests/)
