# অবদানকারী (Contributors) — যারা আপনাকে টাকা দেন

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

পরিবার, বন্ধু, sponsor, donor প্রমুখের দেওয়া টাকা — যা ঋণ নয় এবং কাজের আয়ও নয়। তাই এখানে **ফেরত দেওয়ার কোনো ব্যালেন্স নেই**, শুধু "কে কত দিল"।

## কোড

[models.py](../../apps/contributors/models.py) · [views.py](../../apps/contributors/views.py) · [forms.py](../../apps/contributors/forms.py) · [urls.py](../../apps/contributors/urls.py)

## ডেটা মডেল

- **Contributor:** `user`, `name`, `name_bn` (বাংলা নাম, ঐচ্ছিক; migration `contributors/0009_name_bn`), `language` ([নিজের ভাষা](language-for-each-person.md)), `category` (`ContributorCategory`), `phone`, `note`, `is_active`।
- **Contribution:** `contributor`, `amount` (> 0), `date`, `wallet`, `note`।

## বিজনেস লজিক

- মোট = `Σ contributions.amount`
- ড্যাশবোর্ড: অবদানকারীর সংখ্যা, মোট, গড় (প্রতি জন ও প্রতি দান), শীর্ষ ১০, ranking, ১২ মাসের trend, মাস তুলনা।
- Inactive অবদানকারী মোট থেকে বাদ যায় (`?inactive=1` দিলে গোনা হয়)। Toggle করার বার্তায় "open balance" শূন্য ধরা হয়।
- ওয়ালেটে প্রভাব: টাকা আসে।

## পাতা

`contributors/` (ড্যাশবোর্ড), `list/`, `add/`, `<pk>/`, `<pk>/edit/`, `<pk>/delete/` (GET-এ নিশ্চিতকরণ পাতা, POST-এ মোছা), `<pk>/statement/`, `contribution/<pk>/edit|delete/`, `categories/`, `import/`।

বিবরণী পাতায় **PDF** ও **Excel** (`<pk>/statement/?export=pdf|xlsx`, বছর/মাসের ফিল্টারসহ): কবে কত দিয়েছেন আর এ পর্যন্ত মোট ([core/statements.py](../../apps/core/statements.py) `respond_given`, ২৫ ডিসেম্বর ২০২৬)। Test: [test_statement_file.py](../../apps/contributors/tests/test_statement_file.py)।

লিস্টে সার্চ, ক্যাটাগরি, status, sort। `?export=pdf|xlsx`: ফিল্টারে যাঁরা আছেন তাঁদের তালিকা, কতবার ও শেষ কবে দিয়েছেন, মোট, বাংলা নাম আর রঙিন নোট (`views._list_report`, ২৫ ডিসেম্বর ২০২৬)।

## Excel import

কলাম: `Name, Name in Bangla, Phone, Category, Note, Opening Contribution, Date`।

অন্য ledger-এর মতোই `ImportRows` দিয়ে পড়া হয় (২৫ ডিসেম্বর ২০২৬): `5,000` বা `৳5000` ঠিকমতো পড়ে। অঙ্ক পড়া না গেলে মানুষটি যোগ হয়, আর কোন সারিতে সমস্যা তা বলে দেয়; চুপচাপ 0 ধরা হয় না। তারিখ না দিলে আজকের।

## টেস্ট

[apps/contributors/tests/](../../apps/contributors/tests/)

- আরও: [উপহারের খাতা](gift-book.md)।
