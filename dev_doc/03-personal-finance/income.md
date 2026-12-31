# আয় (Income)

## কোড

[models.py](../../apps/income/models.py) · [views.py](../../apps/income/views.py) · [forms.py](../../apps/income/forms.py) · [urls.py](../../apps/income/urls.py)

## ডেটা মডেল

- **IncomeSource:** `user`, `name`, `description`, `is_active`। উদাহরণ: চাকরিদাতা, client।
- **IncomeTransaction:** `source`, `amount` (> 0), `wallet`, `date`, `note`, `recurring_source`।
- **RecurringIncome:** [recurring-schedules.md](recurring-schedules.md) দেখুন।

## বিজনেস লজিক

- উৎসের মোট = `Σ transactions.amount`।
- উৎস inactive করলে শুধু লিস্ট ও picker থেকে লুকায়; আগের আয় সব হিসাবে থাকে।
- উৎস ডিলিট করলে সব এন্ট্রিসহ Recently deleted-এ যায়।
- একই নামে দুটি উৎস হয় না।
- ওয়ালেটে প্রভাব: টাকা আসে।

## পাতা

| URL (`income/` এর নিচে) | কাজ |
|---|---|
| `dashboard/` | মোট, উৎসভিত্তিক ভাগ, ১২ মাসের trend, মাস তুলনা, আগামী ৩০ দিনের recurring (সর্বোচ্চ ৫) |
| `sources/` | উৎসের লিস্ট, `?export=xlsx` বা `pdf` ([report.py](../../apps/income/report.py)): কতবার, শেষ কবে, মোটের কত %, মোট |
| `sources/<pk>/` | ইতিহাস + নতুন এন্ট্রি, `?export=xlsx` বা `pdf` |
| `sources/<pk>/statement/` | প্রিন্ট বিবরণী |
| `transactions/<pk>/edit|delete/` | এন্ট্রি |
| `recurring/...` | সময়সূচি যোগ/সম্পাদনা/pause/মোছা |

### ফিল্টার

`source` (একাধিক) + `filter_mode=include|exclude`, `year`, `month` (শুধু উৎসের বিস্তারিত পাতায়), `date_from`, `date_to` (উল্টো দিলে অদলবদল), `q` (নাম/বিবরণ), লিস্টে `status` ও `sort` (ডিফল্ট: মোট আয় বেশি থেকে কম)। অন্যের উৎসের id দিলে উপেক্ষা হয়।

"এ মাস বনাম গত মাস" অঙ্ক তারিখ-ফিল্টার মানে না, শুধু উৎস-ফিল্টার মানে।

## Excel import

কলাম: `Name, Description, Opening Income`। Opening income থাকলে আজকের তারিখে একটি এন্ট্রি। ডুপ্লিকেট/ফাঁকা নাম skip। টাকায় `,` থাকলে মান পড়া যায় না এবং সতর্কতা ছাড়াই বাদ যায়।

## টেস্ট

[apps/income/tests/](../../apps/income/tests/)

## কার্ড থাকলে

আয় লেখার পর উৎসের পাতাতেই (`views._for_cards`) জিজ্ঞেস করে, এর কত টাকা এ মাসে কার্ড শোধে যাবে — [বেতন এলে](../04-cards/salary-to-plan.md)। তার উপরে, কারো কাছে ঋণ থাকলে, এই মাসে কাকে কত ফেরত দেবেন — [টাকা এলে জানানো](pay-back-plan.md)।
