# ক্রেডিট কার্ড মডিউল

URL: `/cards/`

কার্ডে কত দেনা, প্রতিটি বিল, bKash/Nagad-এ তোলা টাকা, merchant-এর মাধ্যমে cash, বিল পরিশোধ, EMI ও প্রতিটি fee।

## ডক

1. [data-model-and-entries.md](data-model-and-entries.md) — মডেল ও এন্ট্রির ধরন
2. [billing-and-limits.md](billing-and-limits.md) — বিল চক্র, status, limit guard
3. [emi.md](emi.md)
4. [merchants-and-mobile-banking.md](merchants-and-mobile-banking.md)
5. [pay-plan-and-check.md](pay-plan-and-check.md) — পরিশোধ পরিকল্পনা ও "নেওয়ার আগে যাচাই"
6. [alerts-dates-waiver.md](alerts-dates-waiver.md) — সতর্কতা, ইমেইল, calendar, annual fee মওকুফ
7. [dollar-part.md](dollar-part.md) — ডলার অংশ (dual-currency কার্ড): ডলার লিমিট, কার্ডভিত্তিক রেট, রেটের পার্থক্য, যেকোনো কার্ডে "Currency conversion" (BDT → USD / USD → BDT), টাকার লিমিট আর ডলার লিমিট আলাদা, ডলার কেনাকাটার ফি, পড়ে থাকা ডলারের মনে করানো, বছরের ডলার কোটা
8. [card-list.md](card-list.md) — "আমার কার্ড" পাতা (`/cards/all/`): বন্ধ কার্ডসহ সব কার্ড, খোঁজা, সাজানো; cash limit-এর live হিসাব
9. [points-and-statement-check.md](points-and-statement-check.md) — রিওয়ার্ড পয়েন্ট (প্রতি কার্ডে নিয়ম, ব্যবহার → বিলে ক্রেডিট), ব্যাংকের মাসিক স্টেটমেন্টের সাথে বিল মেলানো, ডলারে কেনার সময় "কোন কার্ডে?" পরামর্শ; পয়েন্টের মেয়াদ ও যাওয়ার আগে সতর্কতা; নতুন কার্ডে একই ব্যাংকের নিয়ম এক চাপে; স্টেটমেন্ট মেলানোর মনে করানো
10. [review-and-big-purchase.md](review-and-big-purchase.md) — বছরের কার্ড হিসাব-নিকাশ (খরচ বনাম পয়েন্টে ফেরত, কোন কার্ড রাখার মতো, টিপস, জানুয়ারির সতর্কতা); বড় কেনাকাটায় দাম দিয়ে কোন কার্ড, বিলের দিন পর্যন্ত অপেক্ষার পরামর্শ
11. [fees-limit-addons.md](fees-limit-addons.md) — ভুল হতে পারে এমন ব্যাংক চার্জ (সময়মতো শোধের পরেও লেট ফি/সুদ, মওকুফ হওয়ার কথা এমন বার্ষিক ফি, দুবার চার্জ) ও "Got it back"; টানা ৬ বিল সময়মতো হলে লিমিট বাড়াতে বলার পরামর্শ; পরিবারের অ্যাড-অন কার্ড ("Who used it?", মাসিক সীমা, ধরন অনুযায়ী সীমা, মাসের হিসাব WhatsApp-এ পাঠানো ও হিসাব মেটানো, বছরের হিসাব); নোট থেকে "What for?"; WhatsApp-এ মনে করানো; নিজের ধরন অনুযায়ী মাসিক সীমা ও খরচের প্রবণতা; লিমিট বাড়লে নতুন ব্যবহারের হার
12. [split-repeat-summary.md](split-repeat-summary.md) — এক কেনাকাটা কয়েক ধরনে ভাগ (`CardSplit`, টাকা ফেরতও একইভাবে); নিয়মিত কেনাকাটা (নেটফ্লিক্স, মোবাইল প্যাকেজ, Claude/ChatGPT/Gemini একাধিক অ্যাকাউন্টে — নির্দিষ্ট দিনে আপনার হয়ে লেখা, আসার আগেই সীমায় গোনা, জায়গা না থাকলে missed, থামানো/পরেরটা বাদ/মোছা সতর্কতাসহ, দাম বদলালে জানানো, সাবস্ক্রিপশনের মতো কেনাকাটার প্রস্তাব, AI presets, ডলার সীমা ও বার্ষিক কোটা, অন্য কার্ডে সরানো; বছরে/৩/৬ মাসে একবার, ফ্রি ট্রায়াল, থামানোর তারিখ, সার্ভিসের সব অ্যাকাউন্ট একসাথে থামানো, ফ্যামিলি প্ল্যান ভাগ, বছরে একবারে বাঁচানো, "এখনো ব্যবহার করছেন?", ডলারের ফি, সাবস্ক্রিপশনের ক্যালেন্ডার); সংক্ষেপে মাস (পাতা, মাসে একবার ইমেইল — নিজের সুইচ, "এখনই ইমেইল")

## কোড

| ফাইল | দায়িত্ব |
|---|---|
| [models.py](../../apps/cards/models.py) | ডেটা |
| [services.py](../../apps/cards/services.py) | সব হিসাব: বিল, EMI, limit, merchant, রুট |
| [forms.py](../../apps/cards/forms.py) | যাচাই (limit guard এখানে) |
| [plan.py](../../apps/cards/plan.py) | pay plan simulation |
| [check.py](../../apps/cards/check.py) | merchant-এ দেওয়ার আগে যাচাই |
| [review.py](../../apps/cards/review.py) | বছরের কার্ড হিসাব-নিকাশ |
| [watch.py](../../apps/cards/watch.py) | ভুল ব্যাংক চার্জ, লিমিট বাড়ানোর পরামর্শ, অ্যাড-অন কার্ডের হিসাব, ধরন অনুযায়ী যোগফল (`cat_sums`, ভাগসহ) |
| [repeats.py](../../apps/cards/repeats.py) | নিয়মিত কেনাকাটা: দিন, আপনার হয়ে লেখা, এ মাসে বাকি |
| [summary.py](../../apps/cards/summary.py) | সংক্ষেপে মাস |
| [alerts.py](../../apps/cards/alerts.py), [email.py](../../apps/cards/email.py) | সতর্কতা |
| [views.py](../../apps/cards/views.py) | পাতা |

## মূল নীতি

1. কার্ডে দেনা **কখনো হাতে লেখা হয় না** (শুরুর balance ছাড়া); এন্ট্রি থেকে হিসাব হয়।
2. **কোনো কার্ড limit পার করতে পারবে না।** এই যাচাই শিথিল করবেন না।
3. কার্ডের পুরো নম্বর কখনো রাখা হয় না — ঐচ্ছিকভাবে শেষ ৪ সংখ্যা।
4. Merchant চক্র (কার্ড → merchant → টাকা ফেরত / বিল পরিশোধ) সচল রাখতে হবে; merchant-এর কাছে পাওনা Home ও যাকাতে receivable।

## টেস্ট

[apps/cards/tests/](../../apps/cards/tests/)
