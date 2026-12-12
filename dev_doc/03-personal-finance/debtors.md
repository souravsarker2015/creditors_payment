# দেনাদার (Debtors) — যারা আপনার কাছে দেনা

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

পাওনাদার অ্যাপের আয়না-রূপ, তবে **সুদ নেই**।

## কোড

[models.py](../../apps/debtors/models.py) · [views.py](../../apps/debtors/views.py) · [forms.py](../../apps/debtors/forms.py) · [urls.py](../../apps/debtors/urls.py)

## ডেটা মডেল

- **Debtor:** `user`, `name`, `phone`, `note`, `category` (`DebtorCategory`), `due_date`, `is_active`।
- **Transaction:** `debtor`, `transaction_type` (`LEND` / `RECEIVE`), `amount`, `wallet`, `receipt`, `date`, `note`।

Starter ক্যাটাগরি: Family, Friend, Business Partner, Client, Employee, Tenant, Shopkeeper, Supplier, Student, Medical, Education, Other।

## হিসাব

- `remaining = মোট LEND − মোট RECEIVE`
- overdue / due-soon (৭ দিন) পাওনাদারের মতোই।

## ওয়ালেটে প্রভাব

`LEND` → টাকা বেরিয়ে যায় (তাই এখানে `warn_if_short` হয়); `RECEIVE` → টাকা আসে।

## পাতা

`debtors/dashboard/`, `debtors/debtors/` (লিস্ট), `add/`, `<pk>/` (বিস্তারিত), `edit/`, `statement/`, `toggle-active/`, `delete/`, `import/`, `categories/`, এবং `debtors/transactions/<pk>/edit|delete/`।

ড্যাশবোর্ড, লিস্ট, ফিল্টার, CSV export/import, statement — সব আচরণ [পাওনাদার](creditors.md)-এর মতো। লিস্টের ডিফল্ট সাজানো "Still to collect first"।

## অন্য ফিচারের সাথে সম্পর্ক

- একই ব্যক্তি পাওনাদারেও থাকলে set-off করা যায় — [overview](overview-home-networth.md)।
- পাওনা টাকা Home/Net worth ও [যাকাত](zakat.md) হিসাবে receivable।

## টেস্ট

[apps/debtors/tests/](../../apps/debtors/tests/)
