# সই করার ধারের কাগজ ("A loan paper to sign")

১ জানুয়ারি ২০২৭-এ বানানো। এক পাতার PDF: কত টাকা, কোন দিন, কী শর্ত, আর দুজন ও দুই সাক্ষীর সই করার জায়গা।

কোড: [core/loan_paper.py](../../apps/core/loan_paper.py), template [core/loan_paper_form.html](../../templates/core/loan_paper_form.html), [core/loan_paper.html](../../templates/core/loan_paper.html), মানুষের পাতার কার্ড [partials/papers.html](../../templates/partials/papers.html)। CSS `lnp-*`।

## ডেটা

abstract `LoanPaper` থেকে `creditors.CreditorPaper` আর `debtors.DebtorPaper` (`person`, `related_name="papers"`)। টাকার অঙ্ক, তারিখ, কারণ, কীভাবে শোধ (`back`: `day`/`parts`/`asked`), সুদ, শর্ত, দুজনের নাম-ঠিকানা-NID-ফোন, দুই সাক্ষী, `lang`, `stamp`, `file` (সই করা কাগজের ছবি)।

**এটা টাকা নয়।** কাগজ বানালে, বদলালে বা মুছলে কোনো বাকি বদলায় না।

## নিয়ম

- `content()` কাগজের কথা একবারই বানায়; পাতা আর PDF দুটোই সেটা দেখায়। খালি ঘর কাগজে ফোঁটা দেওয়া লাইন, হাতে লেখার জন্য।
- কাগজের ভাষা অ্যাপের ভাষা থেকে আলাদা। বাংলা কাগজে অঙ্ক, তারিখ আর নম্বর বাংলা সংখ্যায়; হাতে লেখা নাম, ফোন, NID যেমন আছে তেমন।
- ফর্ম আগে থেকে ভরা (`_start`): বাকি টাকা, শেষ ধারের তারিখ, শোধের দিন, কিস্তির পরিকল্পনা, আর আগের কাগজ থেকে আপনার নিজের তথ্য।
- **PDF সবসময় এক পাতা।** `SIZES` ক্রমে লেখা ছোট হয়, তারপর সইয়ের জায়গা কাছাকাছি আসে। তবু না ধরলে ফর্মই বলে ছোট করে লিখতে।
- `stamp`: স্ট্যাম্প পেপারের জন্য উপরের ১০৫ মিমি খালি থাকে।
- পাতায় লেখা আছে এটা আইনি পরামর্শ নয়।

URL `/people/paper/<kind>/…` (`kind`: `creditor`, `debtor`): `new/<person pk>/`, `<pk>/`, `<pk>/edit/`, `<pk>/pdf/`, `<pk>/photo/`, `<pk>/delete/`। ছবি অন্য রসিদের মতোই ব্যক্তিগত (`receipt_view`, kind `creditor-paper`, `debtor-paper`)। migration: `creditors/0020_paper`, `debtors/0017_paper_split_bill`।

## টেস্ট

[test_loan_paper.py](../../apps/core/tests/test_loan_paper.py)
