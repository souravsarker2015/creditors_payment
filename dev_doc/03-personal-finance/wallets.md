# ওয়ালেট (Wallets) — আপনার টাকা কোথায় আছে

হাতে নগদ, ব্যাংক, bKash/Nagad ইত্যাদি।

## কোড

[models.py](../../apps/wallets/models.py) · [services.py](../../apps/wallets/services.py) · [forms.py](../../apps/wallets/forms.py) · [views.py](../../apps/wallets/views.py)

## ডেটা মডেল

| মডেল | ঘর |
|---|---|
| `Wallet` | `user`, `name` (ব্যবহারকারীপ্রতি unique), `kind` (cash/bank/mobile/other), `number`, `opening_balance`, `opening_date`, `is_default`, `is_active`, `note`, `checked_on` (আসলের সাথে শেষ মেলানো) |
| `Transfer` | `user`, `from_wallet`, `to_wallet`, `amount`, `fee`, `date`, `note` |
| `Adjustment` | `wallet`, `amount` (+/−), `date`, `note` |

## সবচেয়ে গুরুত্বপূর্ণ নিয়ম

```
ব্যালেন্স = opening_balance + টাকা ঢোকা − টাকা বেরোনো
```

ব্যালেন্স কখনো সংরক্ষণ করা হয় না। **`opening_date`-এর আগের কোনো এন্ট্রি ওয়ালেটকে নড়ায় না** — কারণ opening balance-এই সেগুলো ধরা আছে।

## কোন এন্ট্রি কোন দিকে

[সমিতিতে](samity.md) জমা (`PAY`) ওয়ালেট থেকে যায়, পাওয়া (`GET`) ওয়ালেটে আসে; কোনোটাই আয় বা খরচ নয়।

| উৎস | দিক |
|---|---|
| আয় (IncomeTransaction) | + |
| অবদান (Contribution) | + |
| পাওনাদার `BORROW` / `REPAY` | + / − |
| দেনাদার `LEND` / `RECEIVE` | − / + |
| খরচ (Expense) | − |
| দোকান `PAYMENT` (শুধু) | − |
| বাজার Purchase (**শুধু যেখানে `buyer` নেই**) | − |
| সদস্যকে Settlement | − |
| Transfer | from: −(amount + fee), to: +amount |
| Adjustment | ± |
| ক্রেডিট কার্ড থেকে ওয়ালেটে টাকা / ওয়ালেট থেকে বিল / merchant-এর ফেরত / পরিবারের অ্যাড-অন কার্ডের খরচ ফেরত | [cards](../04-cards/README.md) (`wallet_moves`, `wallet_querysets`) |

সদস্য নিজের পকেট থেকে কিনলে আপনার ওয়ালেট থেকে টাকা যায় না; যায় যখন আপনি তাঁকে ফেরত দেন (Settlement)।

## দুটি সমান্তরাল হিসাব — সাবধান

- `movements()` — প্রতিটি লেনদেনের তালিকা (ওয়ালেটের ইতিহাস), `_sources()` থেকে।
- `balances()` — database-এ যোগফল (দ্রুত; Home ও প্রতিটি form-এ লাগে), `_signed_totals()` থেকে। সব উৎসের যোগফল এক `UNION ALL` query-তে আসে (২৮ ডিসেম্বর ২০২৬; আগে উৎসপ্রতি একটি)। প্রশ্নের লেখাটা ধরে রাখা হয়, উত্তর নয় ([kept_sql.py](../07-platform/shared-utilities.md), ২৯ ডিসেম্বর ২০২৬)।

**টাকা সরায় এমন নতুন কোনো মডেল যোগ করলে দুই জায়গাতেই যোগ করতে হবে**, নাহলে ইতিহাস ও ব্যালেন্স মিলবে না।

## Form-এ ওয়ালেট (`WalletFieldMixin`)

- ব্যবহারকারীর কোনো ওয়ালেট না থাকলে ঘরটিই দেখায় না।
- অপশনে ব্যালেন্সসহ নাম ("bKash · ৳2,000")।
- নতুন এন্ট্রিতে default ওয়ালেট আগে থেকে বাছা থাকে।
- ঘরটি ঐচ্ছিক ("Not from a wallet")। ওয়ালেটবিহীন এন্ট্রি অন্য সব হিসাবে থাকে।

## বিভিন্ন কাজ

- **Default:** প্রথম ওয়ালেট default হয়; একজনের একটিই default থাকে।
- **Correct balance:** আসলে কত আছে লিখলে পার্থক্যটি `Adjustment` হিসেবে রেকর্ড হয়। ইতিহাস থেকে সংশোধন মোছা যায়।
- **সব একসাথে মেলানো:** [ব্যালান্স মিলিয়ে নেওয়া](check-your-balances.md) (`/wallets/check/`)।
- **Transfer validation:** দুই ওয়ালেট আলাদা হতে হবে, amount > 0, fee ≥ 0, ভবিষ্যৎ তারিখ নয়।
- **বন্ধ করা (toggle):** নতুন এন্ট্রিতে আর দেখায় না, default থাকে না। টাকা থেকে থাকলে তা মোটে গোনা চলতে থাকে (`holding()`)।
- **ডিলিট:** Recently deleted-এ যায়; এর এন্ট্রিগুলো থেকে যায়, `wallet` ফাঁকা হয় (SET_NULL)। Undo করলে লিংক ফিরে আসে।
- ব্যালেন্স ঋণাত্মক হলে `warn_if_short` সতর্ক করে (সেভ আটকায় না)।

## বিবরণী: PDF ও Excel (৩০ ডিসেম্বর ২০২৬)

ব্যাংকের বিবরণীর মতো: প্রতিটা লেনদেন, আর তার পরে কত থাকল। কোড [wallets/report.py](../../apps/wallets/report.py)।

- ওয়ালেটের পাতায় সময় বাছা: সব, এই মাস, গত মাস, এই বছর (`?when=month|last|year`)। তালিকার উপরে এসেছে, গেছে আর শেষে কত।
- সময় বাছলে ফাইল শুরু হয় **"Held before"** থেকে: ওই সময়ের আগে যা ছিল। তাই `আগে + এসেছে − গেছে = শেষে` সব সময় মেলে।
- পাতায় নতুনটা উপরে, ফাইলে পুরোনোটা উপরে (ব্যাংকের মতো)। পাতায় সর্বশেষ ৩০০টা, ফাইলে সব।
- Download মেনু অন্যদের মতোই: ভাষা, পাঠানো, সই, নিজের সাজ (`look="wallet"`)। দেখুন [ফাইল সাজানো](../07-platform/file-looks.md)।

## পাতা

`wallets/`, `check/`, `corrections/<pk>/delete/`, `add/`, `<pk>/` (ইতিহাস, সর্বশেষ ৩০০), `<pk>/edit/`, `correct/`, `toggle/`, `delete/`, `transfer/`, `transfer/<pk>/edit|delete/`।

## টেস্ট

[apps/wallets/tests/](../../apps/wallets/tests/)

## ট্রান্সফারে মোবাইল ব্যাংকিংয়ের চার্জ

মোবাইল ব্যাংকিং → ব্যাংক ট্রান্সফারে, কার্ডের চার্জ পাতায় সেভ করা ব্যাংক/ডেবিট কার্ডের চার্জ fee-র ঘরে বসে (`_transfer_guide`, `wallets/_transfer_fee.html`)। হাতে লেখা fee বদলায় না। দেখুন [টাকা সরানোর চার্জ](../04-cards/moving-money-charges.md)।

ক্যাটাগরি ছাড়া খরচ বা বাজার ওয়ালেটের তালিকা ও খোঁজায় "General" বা "Bazar" নামে আসে ([test_no_category.py](../../apps/wallets/tests/test_no_category.py))।
