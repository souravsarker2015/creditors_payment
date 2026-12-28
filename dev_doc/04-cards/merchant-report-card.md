# merchant-দের রিপোর্ট কার্ড

২৬ ডিসেম্বর ২০২৬-এ বানানো। কোড: [report_card.py](../../apps/cards/report_card.py), `claim_views.report_view` (`cards/merchants/report/?year=`), [merchant_report.html](../../apps/cards/templates/cards/merchant_report.html), [_report_card.html](../../apps/cards/templates/cards/_report_card.html)। merchant-এর নিজের পাতাতেও এ বছরেরটা থাকে (`#report`)।

## কী দেখায়

- কথা রেখেছেন কতবার, শতাংশে: ৯০%+ "কথা রাখেন", ৬০%+ "বেশির ভাগ সময় ঠিক সময়ে দেন", নিচে "প্রায়ই দেরি করেন"।
- আপনার খরচ: মোট cut, আর হাতে আসা প্রতি ৳১০০-তে কত (`cut × 100 ÷ (দেওয়া − cut)`)।
- একই টাকা সবচেয়ে কম খরচের merchant দিয়ে নিলে কত বাঁচত (`than`, `more`)।
- সাধারণত কত দিনে ফেরত দেন ([merchant-turnaround.md](merchant-turnaround.md)), আর আপনার কয়টা বিল সময়মতো দিয়েছেন (`plan.merchant_record`)। এ দুটো গত ১২ মাসের।
- যে সময়গুলো রাখেননি তার তালিকা।
- প্রায়ই দেরি করলে plan কী করে: [merchant-choice.md](merchant-choice.md)।
- কম cut চাইলে কত বাঁচত, তৈরি মেসেজসহ: [lower-cut.md](lower-cut.md)।

## নিয়ম

- যে বছরে কার্ডে টাকা দেওয়া হয়েছে, পেমেন্টটা সেই বছরের।
- **রেখেছেন:** বলা দিনের মধ্যে টাকা এসেছে। ২% পর্যন্ত (অন্তত ৳১) কম হলেও ধরা হয় (`turnaround.crumb`)। দিন ধরা হয়, ঘণ্টা নয়, কারণ ফেরত লেখা হয় দিন ধরে।
- **রাখেননি:** পরে এসেছে, বা দিন পেরিয়ে গেছে আর আসেনি। পেরিয়ে যাওয়ার পরে নতুন সময় দিলে আগেরটা `CardEntry.back_missed`-এ গোনা থাকে।
- সময় এখনো বাকি থাকলে কোনো দিকেই গোনা হয় না। সময় না বলা থাকলে শতাংশ নেই।
- কোন ফেরত কোন পেমেন্টের তা `settled` ঠিক করে: পুরোনোটা আগে, `services.merchant_open`-এর মতো একই ক্রমে (`date`, `id`)। টেস্ট দুটো মিলিয়ে দেখে।
- cut তুলনায় আসে সেই বছরের আসল হার; সেই বছরে ব্যবহার না হলে merchant-এর লেখা হার।

## টেস্ট

[test_report_card.py](../../apps/cards/tests/test_report_card.py)

## সব মানুষের সাথে পাশাপাশি (২৯ ডিসেম্বর ২০২৬)

দেনাদার ও পরিবারের সাথে merchant-দের তুলনা: [কে সময়মতো দেন](../03-personal-finance/who-pays-on-time.md)। **Cash through a merchant** ফর্মে merchant বাছলেই তাঁর আগের রেকর্ড এক লাইনে দেখায় ("Often late · On time 1 of 4 times")।
