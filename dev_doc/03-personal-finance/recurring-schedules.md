# পুনরাবৃত্ত (Recurring) সময়সূচির নিয়ম

আয়, খরচ এবং সঞ্চয় লক্ষ্যের auto-save — তিনটিই একই ধাঁচে কাজ করে।

| মডেল | কী বানায় |
|---|---|
| `RecurringIncome` ([income/models.py](../../apps/income/models.py)) | `IncomeTransaction` |
| `RecurringExpense` ([expense/models.py](../../apps/expense/models.py)) | `Expense` |
| `AutoSave` ([goals/models.py](../../apps/goals/models.py)) | `GoalEntry` (DEPOSIT) |

## কে বকেয়া এন্ট্রি লেখে

দুই অবস্থা, `jobs.pages_do_it()` (= `not jobs.background()`) দিয়ে ঠিক হয় — দেখুন [ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md):

**Worker চালু (admin-এর সুইচ + worker সাড়া দিচ্ছে):** `jobs.keep_records(today)` ঘণ্টায় একবার **সবার জন্য** লেখে: recurring income, recurring expense, কার্ডের নিয়মিত কেনাকাটা, goal-এর auto-save। পাতা খোলায় কিছু লেখা হয় না, তাই পাতা দ্রুত খোলে। প্রত্যেকে প্রতি ধরনের জন্য একটা ঘণ্টার notification পান ("Income entered: Salary, ৳50,000" বা "3 regular spending entries entered: ৳4,500 in all"; লক্ষ্য পূরণ হলে "Goal reached")।

**Worker নেই বা থেমে গেছে (ডিফল্ট):** আগের মতোই পাতা খোলার সময় ("catch up"):

| কোন পাতা | কী চলে |
|---|---|
| আয় ড্যাশবোর্ড, উৎস লিস্ট, recurring লিস্ট | recurring income |
| খরচ ড্যাশবোর্ড, লিস্ট, recurring লিস্ট | recurring expense |
| লক্ষ্য লিস্ট/বিস্তারিত, Net worth | auto-save (`catch_up_autosaves(request, page=True)`) |
| কার্ডের ড্যাশবোর্ড, বিস্তারিত, ক্যাটাগরি, সারাংশ, নিয়মিত কেনাকাটা, ক্যালেন্ডার, রেকর্ড | কার্ডের নিয়মিত কেনাকাটা (`_make_repeats(request, today, page=True)`) |
| Upcoming ([overview/upcoming.py](../../apps/overview/upcoming.py)) | আয় ও খরচ |
| Money reminders | `reminders.catch_up` |

worker থেমে গেলে (`stale_minutes`) অ্যাপ নিজে থেকেই আবার পাতায় ফিরে যায় — কোনো এন্ট্রি হারায় না।

**ব্যবহারকারীর নিজের কাজে সবসময় তখনই:** নতুন সময়সূচি সেভ, edit বা resume করলে, যা আজ বা আগে পড়েছে তা সঙ্গে সঙ্গে লেখা হয় (`income/expense views._enter_now`, worker থাকুক বা না থাকুক), সঙ্গে "N entries entered" বার্তা। নইলে worker-এর পরের ঘণ্টা পর্যন্ত অপেক্ষা করতে হতো।

দুই পথই একই `generate_due_transactions()` / `make_due` / `run_due_autosaves` চালায়, আর একই তারিখ দাবি করার নিয়ম মানে (নিচে ৫ নম্বর), তাই একসাথে চললেও একই এন্ট্রি দুবার হয় না।

## ঘরগুলো

`frequency` (WEEKLY, BIWEEKLY, MONTHLY, QUARTERLY, YEARLY), `start_date`, `end_date` (ঐচ্ছিক), `next_run_date`, `skip_weekend`, `is_active`।

## নিয়ম

1. **একবারে সর্বোচ্চ ৬০টি** (`RECURRING_CATCHUP_LIMIT`)। বাকি পরের ভিজিটে।
2. `end_date`-এর পরে কিছু তৈরি হয় না (`has_ended`)।
3. **Weekend সরানো:** `skip_weekend` থাকলে শুক্র/শনিবারের এন্ট্রি আগের কর্মদিবসে পড়ে। সময়সূচির নিজের তারিখ (anchor) বদলায় না, তাই মাসগুলো সরে যায় না।
4. **মাসের শেষ দিন:** start date ২৮-এর পরে হলে ৩১ জানু → ২৮ ফেব → ৩১ মার্চ (`_anchored_months`)।
5. **দুবার তৈরি ঠেকানো:** আগে `filter(pk=..., next_run_date=পুরনো).update(next_date)` চালানো হয়; যে request এটি বদলাতে পারে কেবল সে-ই এন্ট্রি তৈরি করে। এটি SQLite-এ "আগে write" নিয়মও মানে। নতুন কোনো সময়সূচি যোগ করলে এই ধরনটি অনুসরণ করুন।
6. Pause করা সময়সূচি কিছু বানায় না।

## Form নিয়ম (`ScheduleDatesMixin`, [schedule_forms.py](../../apps/core/schedule_forms.py))

- `start_date` বাধ্যতামূলক। নতুন সময়সূচিতে `next_run_date = start_date`।
- Edit-এ `next_run_date` সরানো যায়, কিন্তু start-এর আগে নয়।
- `end_date < start_date` হলে ত্রুটি।
- পুরনো form (যেমন offline-এ রাখা) শুধু `next_run_date` পাঠালে সেটিই start ধরা হয়।

## Auto-save-এর বাড়তি নিয়ম

- লক্ষ্যের বাকি পরিমাণের বেশি কখনো জমা হয় না (`min(amount, remaining)`)।
- লক্ষ্য পূর্ণ হলে সময়সূচি নিজে থেমে যায়।
- অতীত তারিখ দেওয়া যায় না (পুরনো জমা হাতে যোগ করুন)।
- **Resume করলে থেমে থাকা সময়ের জমা back-fill হয় না** — পরের আসন্ন তারিখ থেকে শুরু। (আয়/খরচের toggle-এ এমন নেই: resume করলে বকেয়াগুলো তৈরি হয়ে যায়।)
