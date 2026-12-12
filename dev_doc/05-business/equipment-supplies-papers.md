# যন্ত্রপাতি, গুদামের সামগ্রী, কাগজপত্র

## যন্ত্রপাতি — `/business/equipment/`

কোড: [apps/business/assets/](../../apps/business/assets/)

- `Equipment` (aerator, pump, generator, জাল, নৌকা, গাড়ি, অন্যান্য): অবস্থা `working` / `repair` / `out`, ঐচ্ছিক পুকুর, কেনার দাম ও account, `service_every_days`।
- `Service` (service / repair / নতুন part) — খরচ ও account।
- পরের service = শেষ service (না থাকলে কেনার তারিখ) + ব্যবধান; `out` হলে নেই।
- নষ্ট যন্ত্র ও ৭ দিনের মধ্যে service → Home-এর কাজ।
- কেনা ও মেরামত খরচে ও account-এ যায়; মেরামত (যন্ত্রের পুকুরে, নাহলে ভাগ হয়ে) cycle-এর খরচ, কেনা নয়।
- যন্ত্র মুছলে তার টাকাও হিসাব থেকে যায়।

## Supplies — `/business/supplies/`

কোড: [apps/business/supplies/](../../apps/business/supplies/)

চুন, সার, লবণ, ওষুধ ইত্যাদি।

```
স্টক = কেনা − পুকুরে দেওয়া (Treatment.item সহ)     (base unit-এ)
গড় দাম = মোট খরচ ÷ মোট পরিমাণ
```

- কেনা = টাকা বেরোনো (`paid_now`) + বাকি থাকলে দোকানের বাকি খাতা।
- পুকুরে ব্যবহার = ওই cycle-এর খরচ (গড় দামে); তখন আর টাকা যায় না।
- ব্যবহারের unit একই ধরনের হতে হবে।
- `low_stock`, পুকুরের শতকপ্রতি সাধারণ মাত্রা, অপেক্ষাকাল।
- ফুরিয়ে গেলে/কম হলে Home-এ; ঋণাত্মক স্টক মানে কেনা রেকর্ড বাকি।

## কাগজপত্র — `/business/papers/`

কোড: [apps/business/papers/](../../apps/business/papers/)

`FarmPaper`: trade licence, মৎস্য নিবন্ধন, lease দলিল, জমির কাগজ, কর, ব্যাংক, বীমা; ছবি/PDF, ইস্যু ও মেয়াদ, `remind_days` (ডিফল্ট ৩০, সর্বোচ্চ ৩৬৫)।

- অবস্থা: `expired` / `soon` / `valid` / `forever`।
- ফাইল কেবল অনুমতি-যাচাই করা view দিয়ে খোলে।
- কেবল `manage_settings` (মালিক, manager)।
