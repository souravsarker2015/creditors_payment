# merchant-এর কাছে কম cut চাওয়া

২৬ ডিসেম্বর ২০২৬-এ বানানো। কোড: [lower_cut.py](../../apps/cards/lower_cut.py), `claim_views.lower_cut_view` (`cards/merchants/<id>/lower-cut/`, POST), [_lower_cut.html](../../apps/cards/templates/cards/_lower_cut.html)। দেখায় [রিপোর্ট কার্ডে](merchant-report-card.md) আর merchant-এর নিজের পাতায়।

## কী দেখায় (`Lower`)

| ঘর | মানে |
|---|---|
| `rate` → `to` | এখনকার cut, আর যেটা চাইবেন (`rate − step`)। `step` = `ServerSettings.lower_cut` (০.২৫%), admin বদলাতে পারেন |
| `saved` | সে বছরের প্রতিটি পেমেন্টের `step`% যোগ করে। **কোনো পেমেন্টে নেওয়া cut-এর চেয়ে বেশি নয়** |
| `ahead` | আজ থেকে শোধ হওয়া পর্যন্ত কত বাঁচবে: কম cut ধরে **পুরো plan আবার বানিয়ে** (`with_rate`) দুটোর খরচের পার্থক্য। টাকা বেশি বাকি থেকে গেলে সেটাকে বাঁচানো ধরা হয় না |
| `other` | কেউ আগে থেকেই কম নিলে তাঁর নাম: বলার মতো কারণ |
| `text`, `link` | তৈরি মেসেজ, WhatsApp-এ |

দেখায় না: merchant নিষ্ক্রিয়, সে বছর কিছু দেননি, cut `step`-এর সমান বা কম, অথবা বছরটা গত বছরেরও আগের।

## রাজি হলে

নতুন হার সেভ করলে (`agree`) `Merchant.fee_rate` আর `Merchant.cut_from` (কখন) বসে। merchant-এর ফর্মে cut বদলালেও `cut_from` বসে।

**এখনকার cut** (`services.merchant_rate`): `cut_from`-এর পরে রেকর্ড করা শেষ পেমেন্টের হার; তেমন কিছু না থাকলে `fee_rate`। আগে সব সময় শেষ পেমেন্টের হার ধরা হতো, তাই নতুন হার লিখলেও plan পুরোনোটাই ধরত।

## টেস্ট

[test_lower_cut.py](../../apps/cards/tests/test_lower_cut.py): হাতে হিসাব, `ahead` = সত্যি রাজি হলে plan যা বলে, ভুল হার, অন্যের merchant, backup ফেরানোর পরেও একই cut।
