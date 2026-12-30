# টেস্ট ও কোড লেখার নিয়ম

## টেস্ট

- প্রতি app-এর **`tests/` ফোল্ডারে** `test_*.py`। কোডের পাশে `tests.py` বা `tests_*.py` নয়।
- টেস্ট চালায় [config/test_runner.py](../../config/test_runner.py) (`TEST_RUNNER`): প্রতিটি টেস্টের আগে ভাষা ইংরেজিতে ফেরে (`translation.deactivate`) আর locmem cache খালি হয় (সীমার গোনা আর আগের test-এর জিনিস না থাকে; আসল cache কখনো নয়), `--parallel` দিলেও। কারণ: sign-in বা ভাষা বদলের view `translation.activate` করে, Django সেটা ফেরায় না — তাই আগের টেস্ট বাংলা চালু রেখে গেলে পরেরটা ভুল ভাষা পেত। বাংলা দেখতে হলে টেস্টের ভেতরে `translation.override("bn")` দিন।
- **টেস্টে password hash করা হয় দ্রুত নিয়মে** (MD5, ওই runner-এই; ৩০ ডিসেম্বর ২০২৬)। আসল hasher ইচ্ছা করেই ধীর, আর টেস্টের সময়ের ৯০% তাতেই যেত। সাইটে এর কোনো প্রভাব নেই।

```bash
python manage.py test                 # সব
python manage.py test apps.cards      # একটি app
```

## নতুন feature-এর checklist

1. সব query মালিক/খামারে সীমিত।
2. টাকার ঘরে যাচাই model বা form-এ (শূন্যের বেশি, ভবিষ্যৎ তারিখ নয়)।
3. ডিলিট: ব্যক্তিগতে trash, ব্যবসায় soft delete।
4. backup, CSV, import — [checklist](../07-platform/backup-restore.md)।
5. ডেটা migration হলে backup upgrader।
6. বাংলা অনুবাদ।
7. Tailwind rebuild।
8. টাকার নতুন উৎস হলে ব্যালেন্স, রিপোর্ট, যাকাত/net worth-এ যোগ।
9. **`dev_doc/` হালনাগাদ** — এটি ছাড়া কাজ শেষ নয়।

## কিছু স্থায়ী নিয়ম

- কোনো ক্রেডিট কার্ড limit পার করতে পারবে না।
- download মানেই Excel (`core/sheets.py` বা `core/exports.py`); CSV শুধু backup zip-এ, সেখানে `csvsafe`। টেস্টে শিট পড়তে `sheets.as_text(r.content)`।
- ব্যবসার regular bill আর কার্ডের সুদ অ্যাপ নিজে থেকে পোস্ট করে না — ব্যবহারকারী নিশ্চিত করেন। (ব্যক্তিগত recurring schedule আলাদা: সেগুলোর এন্ট্রি পাতা খুললে নিজে তৈরি হয়।)

(ব্যক্তিগত অংশের স্বয়ংক্রিয় recurring-এর আচরণ: [recurring-schedules](../03-personal-finance/recurring-schedules.md)।)
