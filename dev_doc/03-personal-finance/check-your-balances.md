# ব্যালান্স মিলিয়ে নেওয়া ("Check your balances")

২৯ ডিসেম্বর ২০২৬-এ বানানো। সব ওয়ালেট আর ক্রেডিট কার্ড এক পাতায়: আসলে কত আছে (বা কার্ডে কত দেনা) লিখলে পার্থক্যগুলো একবারে ঠিক হয়। কিছু লিখতে ভুলে গেলে সব হিসাবই একটু একটু সরে যায়, এটা মাসে একবার তা ধরার জায়গা।

## কোড

| ফাইল | কাজ |
|---|---|
| [wallets/check.py](../../apps/wallets/check.py) | তালিকা (`rows`), ফর্ম (`CheckForm`), সেভ (`_save`), কবে শেষ মেলানো (`last_checked`, `overdue`) |
| [wallets/check.html](../../apps/wallets/templates/wallets/check.html), [_check_row.html](../../apps/wallets/templates/wallets/_check_row.html) | পাতা; CSS-এ `bal-*` |

| URL | কাজ |
|---|---|
| `/wallets/check/` (`wallet_check`) | দেখা ও সেভ |
| `/wallets/corrections/<pk>/delete/` (`wallet_adjustment_delete`) | ওয়ালেটের ইতিহাস থেকে একটি সংশোধন মোছা (Recently deleted-এ যায়) |

## নিয়ম

- **খালি ঘর মানে বাদ।** যেটা লেখা হয় শুধু সেটাই বদলায়। সেভ বোতাম চালু হয় একটা লিখলে।
- "It's the same" চাপলে অ্যাপের অঙ্কটাই বসে: কিছু বদলায় না, শুধু মেলানো হয়েছে বলে মনে থাকে।
- পার্থক্য রাখা হয় আগের নিয়মেই: ওয়ালেটে `Adjustment`, কার্ডে `ADJUST` এন্ট্রি। তাই ইতিহাস মেলে, আর পরে মোছা যায়।
- কার্ডের ঘরে **এখনকার মোট দেনা** লিখতে হয়, শেষ বিলের অঙ্ক নয়; পাতায় সেটা বলা আছে।
- ওয়ালেটে কম বা কার্ডে বেশি দেখালে "Remember what it was? Write it down instead": খরচের ফর্ম (`?wallet=` আগে থেকে বাছা) বা কার্ডের কেনার ফর্ম। মনে পড়লে সংশোধনের চেয়ে এটা ভালো।
- কার্ডে গরমিল হলে "Not sure? Match the records with the bank": লেখা অঙ্কসহ [ব্যাংকের সাথে মেলানো](../04-cards/match-with-the-bank.md) খোলে।
- ওয়ালেটে গরমিল হলে "Not sure? Match the records one by one": [একটা একটা করে মেলানো](match-a-wallet.md)।
- `checked_on` (`Wallet`, `Card`): কবে শেষ মেলানো; সাথে [তখনকার অবস্থা](match-a-wallet.md) (`matched`), পরের মেলানো সেখান থেকে শুরু হয়। ওয়ালেট বা কার্ডের নিজের পাতা থেকে ঠিক করলেও বসে।
- সেভে আগে লেখা, পরে ব্যালান্স পড়া (SQLite-এ "database is locked" এড়াতে)। একই ফর্ম দুবার গেলে দ্বিতীয়বার পার্থক্য শূন্য।
- নিষ্ক্রিয় ওয়ালেট ও কার্ড আসে না।
- পাতাটা offline-এ রাখা হয় না (`SKIP_NAMES`): পুরোনো অঙ্কের সাথে মেলালে ভুল হবে।

## এসএমএস পেস্ট করে ([sms_balance.py](../../apps/wallets/sms_balance.py))

ওপরের "Have the SMS? Paste it"-এ ব্যাংক, bKash, Nagad বা Rocket-এর এক বা অনেক মেসেজ দিলে ব্যালান্স নিজে থেকে ঘরে বসে (`wallet_check_read`, POST, JSON)। **কিছুই সেভ হয় না**, মেসেজও রাখা হয় না; সেভ আগের মতো নিচের বোতামে।

- ব্যালান্স চেনা হয় আগের শব্দ দেখে: Balance, Avl Bal, NetBal, ব্যালেন্স; কার্ডে শুধু "outstanding"। **"Available limit" থেকে দেনা বের করা হয় না**: আটকে থাকা (hold) অঙ্ক তাতে মিশে থাকে।
- কার সেটা (`_score`): আগে নম্বরের শেষ সংখ্যা, তারপর নাম, তারপর মেসেজের ধরন (bKash "TrxID", Nagad "TxnID", Rocket "NetBal")। মেসেজে অন্য হিসাবের নম্বর থাকলে সেখানে বসে না।
- সমান সমান হলে বা কিছু না মিললে পাতা জিজ্ঞেস করে "Whose is it?"।
- একই ওয়ালেটের অনেক মেসেজে সবচেয়ে নতুনটা, দিন আর সময় দেখে। আজকের না হলে পাতা তারিখটা বলে, কারণ পরের লেনদেন তাতে নেই।

টেস্ট: [test_sms_balance.py](../../apps/wallets/tests/test_sms_balance.py)

## মনে করানো

`ServerSettings.balance_check_days` (শুরুতে ৩০, ০ = কখনো না) দিন কেউ না মেলালে ঘণ্টা একবার জানায়, তারপর আবার তত দিন পরে (`sources.balances`, key `balances:`)। কখনো মেলানো না হলে প্রথম ওয়ালেট বা কার্ড যোগের দিন থেকে গোনা হয়।

**যেটা বারবার ভুল হয়, সেটা আগে** (৩০ ডিসেম্বর ২০২৬): শেষ ৩ বার মেলানোর অন্তত ২ বারে ৳১ বা বেশি ঠিক করতে হলে (`matched.Past.often_off`, `match_log` থেকে) সেই ওয়ালেট বা কার্ডের কথা অর্ধেক দিন পরেই বলা হয় (`check.sooner`, `half`): ঘণ্টা (key `balances-soon:`, একবার), "This week" পাতা, আর মেলানোর পাতায় নামের নিচে "Corrected in most of its last checks: look at it every 15 days."। সবগুলো মেলানোর সময় হয়ে গেলে শুধু সেটাই বলা হয়।


## ঢোকার পথ

ওয়ালেটের তালিকার "Check balances", ওয়ালেট ও কার্ডের "All" বাক্স, খোঁজা, shortcut, ঘণ্টা।

## টেস্ট

[test_check.py](../../apps/wallets/tests/test_check.py)
