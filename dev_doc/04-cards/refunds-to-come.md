# যে রিফান্ড আসবে

১ জানুয়ারি ২০২৭-এ বানানো। দোকানে জিনিস ফেরত দিলে, অর্ডার বাতিল হলে, বা অফারের ক্যাশব্যাক পাওয়ার কথা থাকলে টাকা আসতে দিন-সপ্তাহ লাগে। কে, কত, কবের মধ্যে পাঠাবে তা লিখে রাখা যায়; দেরি হলে অ্যাপ জানায়।

কোড: [refunds.py](../../apps/cards/refunds.py), view [use_views.py](../../apps/cards/use_views.py), মডেল `RefundWait` (migration `cards/0055`)।

## নিয়ম

- **কার্ডের হিসাবে কিছুই বদলায় না।** দেনা কমে শুধু আসল রিফান্ড (`EntryKind.REFUND`) লেখা হলে। পাতাতেও বলা আছে: বিল যেমন আছে তেমনই দিন।
- "It came" চাপলে রিফান্ডের ফর্ম খোলে, ভরা অবস্থায় (`?refund_wait=<pk>`): কার্ড, টাকা, আর কেনাকাটাটা জানা থাকলে তার ধরন, ভাগ ও ডলার। সেভ হলে `rf.settle()` দুটোকে জোড়া লাগায়। কম এলে কত কম তা বলে।
- একই কার্ডে সমান অঙ্কের রিফান্ড আগেই লেখা থাকলে (যেমন SMS থেকে) "Is this it?" জিজ্ঞেস করে (`_refunds_like`)। একটা রিফান্ড একটাই অপেক্ষার উত্তর হয়; ওদের বলার দিনের আগের রিফান্ড ধরা হয় না।
- জোড়া লাগানো রিফান্ড মুছলে (`got` SET_NULL) আবার অপেক্ষায় ফিরে যায়।
- "It isn't coming": `stopped_on` বসে, তালিকা থেকে নামে। "Wait again" দিয়ে ফেরানো যায়।
- ভুল চার্জ নিয়ে ব্যাংকে অভিযোগ আলাদা জিনিস: [looking-after-a-card.md](looking-after-a-card.md)।

## ডেটা

| ঘর | কী |
|---|---|
| `card`, `amount` | কোন কার্ডে, কত |
| `why` | `shop` (দোকানের ফেরত), `back` (ক্যাশব্যাক), `other` |
| `who` | কে পাঠাবে |
| `of` | যে কেনাকাটার ফেরত (থাকলে) |
| `asked_on`, `by` | কবে বলেছে; কবের মধ্যে আসার কথা (ফাঁকা হলে কখনো "দেরি" হয় না) |
| `ref`, `note` | ওদের নম্বর, নোট |
| `got` | যে রিফান্ড এসেছে (OneToOne) |
| `stopped_on` | আর অপেক্ষা নয় |

## URL

| URL | নাম |
|---|---|
| `cards/refunds/` | `card_refunds` |
| `cards/refunds/add/` (`?entry=`, `?offer=`, `?card=`) | `card_refund_add` |
| `cards/refunds/<pk>/edit/` | `card_refund_edit` |
| `cards/refunds/<pk>/this-is-it/` (POST `entry`) | `card_refund_found` |
| `cards/refunds/<pk>/stop/` (আবার চাপলে ফেরত) | `card_refund_stop` |
| `cards/refunds/<pk>/delete/` | `card_refund_delete` |

## কোথায় দেখা যায়

- কার্ডের ওভারভিউ ("To do" ট্যাব) আর কার্ডের নিজের পাতা: সবচেয়ে কাছের তিনটা।
- কেনাকাটার পাতায় "Took it back? Refund to come"।
- ক্যাশব্যাক অফারে "Used it? Note the cashback to come"।

## মনে করানো

`alerts.refunds_late` (key `refund:<pk>:<n>`): আসার দিন পেরোনোর পরদিন, তারপর প্রতি `ServerSettings.card_dispute_days` দিনে। ঘণ্টা ও ইমেইলে যায়।

ফর্মে "কবের মধ্যে" ঘরে আজ থেকে `ServerSettings.refund_days` (১০) দিন ভরা থাকে; admin বদলাতে পারেন (ইমেইল ও কাজ → কার্ড ব্যবহার)।

## টেস্ট

[test_refunds_to_come.py](../../apps/cards/tests/test_refunds_to_come.py)
