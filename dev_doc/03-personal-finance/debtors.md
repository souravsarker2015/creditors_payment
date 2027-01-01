# দেনাদার (Debtors) — যারা আপনার কাছে দেনা

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

পাওনাদার অ্যাপের আয়না-রূপ, তবে **সুদ নেই**।

## কোড

[models.py](../../apps/debtors/models.py) · [views.py](../../apps/debtors/views.py) · [forms.py](../../apps/debtors/forms.py) · [urls.py](../../apps/debtors/urls.py)

**উপরের বার:** Overview, তালিকা, যোগ করা, টাকা লেখা ও "All" বাক্স (তিন খাতার সব পাতা); নিজের মতো সাজানো যায় — [page-bar.md](../07-platform/page-bar.md)। নতুন পাতা হলে [ledger_nav.py](../../apps/core/ledger_nav.py)-তে একটি লাইন।

## ডেটা মডেল

- **Debtor:** `user`, `name`, `phone`, `note`, `category` (`DebtorCategory`), `due_date`, `reminded_on` (শেষ কবে মনে করানো হলো — [remind-round.md](remind-round.md)), `is_active`।
- **DebtorContact:** কবে মনে করানো হলো, কবে দেবেন বললেন (`day`, `amount`) — [remind-round.md](remind-round.md)।
- **Transaction:** `debtor`, `transaction_type` (`LEND` / `RECEIVE`), `amount`, `wallet`, `receipt`, `date`, `note`।

Starter ক্যাটাগরি: Family, Friend, Business Partner, Client, Employee, Tenant, Shopkeeper, Supplier, Student, Medical, Education, Other।

## হিসাব

- `remaining = মোট LEND − মোট RECEIVE`
- overdue / due-soon (৭ দিন) পাওনাদারের মতোই, তবে দেনাদার কোনো দিন বলে থাকলে `due_date`-এর বদলে সেই দিন ধরা হয় (`promises.expected`; তালিকার Late/Due soon ট্যাব ও Overview-ও)।

- এন্ট্রির ফর্মের উপরে এক লাইনে তিনি আগে কেমন দিয়েছেন — [কে সময়মতো দেন](who-pays-on-time.md)।

## ওয়ালেটে প্রভাব

`LEND` → টাকা বেরিয়ে যায় (তাই এখানে `warn_if_short` হয়); `RECEIVE` → টাকা আসে।

## পাতা

`debtors/dashboard/`, `debtors/debtors/` (লিস্ট), `add/`, `<pk>/` (বিস্তারিত), `edit/`, `statement/`, `toggle-active/`, `delete/`, `import/`, `categories/`, এবং `debtors/transactions/<pk>/edit|delete/`।

ড্যাশবোর্ড, লিস্ট, ফিল্টার, statement (প্রিন্ট পাতা আর সরাসরি PDF/Excel ফাইল, `debtors/<pk>/statement/?export=pdf|xlsx`), Excel import (`Name in Bangla` কলামসহ) — সব আচরণ [পাওনাদার](creditors.md)-এর মতো। `name_bn` (বাংলায় নাম), `language` ([নিজের ভাষা](language-for-each-person.md)) আর rich-text `note` (মোটা/বাঁকা/দাগ, লেখার রং, হাইলাইট — [রঙিন নোট](../07-platform/shared-utilities.md#রঙিন-নোট-colornote--ছোট-rich-text-editor)) সবই আছে। লিস্ট একই engine-এ চলে ([core/party_list.py](../../apps/core/party_list.py), `debtors()`), তাই নিষ্ক্রিয়দের আলাদা রাখা/ধরা, নতুন ফিল্টার (কবে পাওনা, কত বাকি, কত দিন চুপ), cards/table, আর Excel/PDF download (মোটসহ, বাংলায় নাম ও রঙিন নোটসহ, চাইলে সই করার জায়গা) — সব [পাওনাদারের লিস্ট](creditors.md#লিস্ট-পাওনাদার-ও-দেনাদারের-একই-engine)-এ বর্ণিত। শব্দগুলো শুধু উল্টো: "Lent", "Collected", "still to collect"।

যোগ করার ফর্মে [কত ধার দিয়েছেন](00-shared-ledger-rules.md#যোগ-করার-সময়ই-টাকা-৩১-ডিসেম্বর-২০২৬) একসাথে লেখা যায়।

## অন্য ফিচারের সাথে সম্পর্ক

- [বিল ভাগ করা](split-a-bill.md), [সই করার ধারের কাগজ](loan-paper.md)।

- ড্যাশবোর্ডের উপরে সম্ভাব্য ফেরতের মাস — [কবে ফেরত পাব](pay-me-back.md)।
- একই ব্যক্তি পাওনাদারেও থাকলে set-off করা যায় — [overview](overview-home-networth.md)।
- পাওনা টাকা Home/Net worth ও [যাকাত](zakat.md) হিসাবে receivable।

## টেস্ট

[apps/debtors/tests/](../../apps/debtors/tests/)

- আরও: [বিল ভাগ করা](split-a-bill.md), [ট্যুর](trips.md), [ধার দেওয়া জিনিস](things-lent.md)।
