# সঞ্চয় লক্ষ্য (Goals)

## কোড

[models.py](../../apps/goals/models.py) · [services.py](../../apps/goals/services.py) · [views.py](../../apps/goals/views.py) · [forms.py](../../apps/goals/forms.py)

## ডেটা মডেল

- **SavingsGoal:** `user`, `name`, `target_amount` (≥ 1), `target_date`, `color`, `note`, `is_active` (false = archive), `reached_at`।
- **GoalEntry:** `goal`, `kind` (`DEPOSIT`/`WITHDRAW`), `amount` (≥ 1), `date`, `note`, `is_auto`।
- **AutoSave:** লক্ষ্যপ্রতি সর্বোচ্চ একটি। [recurring-schedules.md](recurring-schedules.md)।
- `is_jar`: [বছরের বড় খরচের](big-costs.md) জমানো টাকা, প্রতিজনের একটাই। target নিজে বদলায়।
- একই অ্যাপে আছে [সমিতি](samity.md) (`Samity`, `SamityTurn`, `SamityEntry`)।

## মূল ধারণা

`saved = জমা − তোলা`। আয়-খরচ থেকে অনুমান করা হয় না; **লক্ষ্যে টাকা রাখা খরচ নয়** এবং ওয়ালেটের ব্যালেন্সও নড়ায় না।

## বিজনেস লজিক

- জমার চেয়ে বেশি তোলা যায় না (edit করার সময় পুরনো অঙ্ক হিসাবে ধরা হয়)।
- নতুন লক্ষ্যের `target_date` অতীতে হতে পারে না; edit-এ পারে।
- `sync_reached()`: saved ≥ target হলে `reached_at` বসে ও auto-save থামে; টাকা তুলে নিলে `reached_at` মুছে যায়। এন্ট্রি যোগ, বদল, মোছা এবং restore-এর পর এটি চলে।

### গতি (pace) ও অবস্থা

- `pace` = শেষ ৩ মাসের (বা লক্ষ্য নতুন হলে তার বয়সের) নিট জমা ÷ মাস। সক্রিয় auto-save থাকলে তার মাসিক সমপরিমাণ (`per_month`) এর চেয়ে কম ধরা হয় না।
- `needed_per_month = বাকি ÷ বাকি মাস` (পূর্ণ টাকায় উপরের দিকে)।
- `projected_date = আজ + ceil(বাকি ÷ pace)` মাস।

| অবস্থা | অর্থ |
|---|---|
| `reached` | পূর্ণ |
| `overdue` | target date পার |
| `on_track` | pace যথেষ্ট বা projected ≤ target date |
| `behind` | পিছিয়ে |
| `saving` | তারিখ নেই, জমছে |
| `idle` | শুরুই হয়নি |

**ঘণ্টায় জানানো:** `overdue` হলে একবার (`goal-late:`), `behind` হলে মাসে একবার (`goal-behind:`) — মাসে কত লাগবে আর এখন কত জমছে। দেখুন [Notification](../07-platform/notifications.md)।

তালিকায় সমস্যাওয়ালাগুলো আগে। ট্যাব: active / reached / archived।

## পাতা

`goals/`, `new/`, `<pk>/`, `<pk>/edit/`, `<pk>/add/` (দ্রুত জমা), `<pk>/toggle-active/`, `<pk>/delete/`, `<pk>/autosave/...`, `entries/<pk>/edit|delete/`।

## টেস্ট

[apps/goals/tests/](../../apps/goals/tests/)

- **ব্যাকগ্রাউন্ডের কাজ চালু থাকলে** worker ঘণ্টায় একবার সবার due auto-save লিখে দেয় (`core.jobs.keep_records` → `run_due_autosaves`), অ্যাপ না খুললেও। পাতা খুললে আগের মতোই catch-up হয়। দেখুন [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)।
