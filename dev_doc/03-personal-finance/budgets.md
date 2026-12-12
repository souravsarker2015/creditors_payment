# মাসিক বাজেট (Budgets)

## কোড

[models.py](../../apps/budgets/models.py) · [services.py](../../apps/budgets/services.py) · [views.py](../../apps/budgets/views.py) · [forms.py](../../apps/budgets/forms.py)

## ডেটা মডেল

`Budget`: `user`, `scope` (`expenses` = সব খরচ, `category` = একটি ক্যাটাগরি, `bazar` = পরিবারের বাজার), `category`, `amount` (≥ 1), `alert_at` (১০–১০০%, ডিফল্ট ৮০), `rollover`।

প্রতি ক্যাটাগরিতে একটি, এবং অন্য প্রতিটি scope-এ একটি করে বাজেট (database constraint + form যাচাই)।

## বিজনেস লজিক

বাজেট প্রতি ক্যালেন্ডার মাসে নিজে reset হয়।

- `bazar` বাজেট গোনে `household_purchases`; বাকি দুটি গোনে `expenses`।
- চলতি মাসে আজ পর্যন্ত, পুরনো মাসে পুরো মাস।
- **Rollover:** `carry = amount + আগের carry − ওই মাসের খরচ`। বাজেট তৈরির মাস থেকে শুরু, সর্বোচ্চ ১২ মাস পেছনে। বেশি খরচ ঋণাত্মক হয়ে পরের মাসে যায়।
- `limit = max(amount + carry, 0)`
- `projected = spent / আজকের দিন × মাসের দিন`
- `per_day = বাকি / বাকি দিন`

### অবস্থা

| অবস্থা | শর্ত |
|---|---|
| `over` | spent > limit |
| `warn` | pct ≥ `alert_at`, অথবা চলতি মাসে projected > limit |
| `ok` | বাকি সব |

তালিকা সাজে over → warn → ok, তারপর pct বেশি আগে।

## সতর্কবার্তা

খরচ বা বাজার যোগ করলে `alert_message()` প্রাসঙ্গিক বাজেট দেখে (সব-খরচ + ওই ক্যাটাগরি, অথবা বাজার) এবং `over` বা `alert_at` পার হলে বার্তা দেয়। শুধু চলতি মাসের তারিখের এন্ট্রিতে।

## পাতা

`budgets/` (`?month=2026-08` দিয়ে পুরনো মাস; ভবিষ্যতে যাওয়ার বোতাম নেই), যোগ, সম্পাদনা, মোছা (undo সহ)।

**প্রস্তাবিত বাজেট:** যেসব সক্রিয় ক্যাটাগরির বাজেট নেই তাদের শীর্ষ ৩টি; গত ৩ পূর্ণ মাসের গড়, ৳৫০০-এর ধাপে উপরের দিকে।

## টেস্ট

[apps/budgets/tests/](../../apps/budgets/tests/)
