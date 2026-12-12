# পুনরাবৃত্ত (Recurring) সময়সূচির নিয়ম

আয়, খরচ এবং সঞ্চয় লক্ষ্যের auto-save — তিনটিই একই ধাঁচে কাজ করে।

| মডেল | কী বানায় |
|---|---|
| `RecurringIncome` ([income/models.py](../../apps/income/models.py)) | `IncomeTransaction` |
| `RecurringExpense` ([expense/models.py](../../apps/expense/models.py)) | `Expense` |
| `AutoSave` ([goals/models.py](../../apps/goals/models.py)) | `GoalEntry` (DEPOSIT) |

## কোনো cron নেই

পাতা খোলার সময় বকেয়া এন্ট্রি তৈরি হয় ("catch up"):

| কোন পাতা | কী চলে |
|---|---|
| আয় ড্যাশবোর্ড, উৎস লিস্ট, recurring লিস্ট | recurring income |
| খরচ ড্যাশবোর্ড, লিস্ট, recurring লিস্ট | recurring expense |
| লক্ষ্য লিস্ট/বিস্তারিত, Home | auto-save |
| Upcoming ([overview/upcoming.py](../../apps/overview/upcoming.py)) | আয় ও খরচ |
| Money reminders | `reminders.catch_up` |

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
