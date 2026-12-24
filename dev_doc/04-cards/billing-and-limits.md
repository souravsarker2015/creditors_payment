# বিল চক্র ও Limit guard

সব কোড [services.py](../../apps/cards/services.py)-এ।

## বিলের দিন

- `bill_on(card, y, m)` — ছোট মাসে ৩১ তারিখ মানে শেষ দিন।
- `cutoff(card, s)` — ওই বিলে গোনা শেষ দিন (`bill_covers` অনুযায়ী s বা s−1)।
- `bill_for(card, d)` — d তারিখের খরচ কোন বিলে যাবে।
- `due_for(card, s)` — `due_day > statement_day` হলে একই মাসে, নাহলে পরের মাসে।

**কোনো জায়গায় "কোন বিলে পড়বে" নিজে হিসাব করবেন না — এই ফাংশনগুলো ব্যবহার করুন।**

## বিলের হিসাব (`bills()`)

```
closing = আগের বিলের বাকি + নতুন চার্জ − পেমেন্ট − (refund / EMI-তে সরানো)
min_due = min(closing, max(closing × min_due_rate%, min_due_floor))
```

### Status

| status | অর্থ |
|---|---|
| `none` | দেওয়ার কিছু নেই |
| `open` | due date আসেনি, বাকি আছে |
| `paid` | due date-এর মধ্যে পুরো পরিশোধ |
| `late` | due date-এর পরে পুরো পরিশোধ |
| `partial` | due date-এ অন্তত minimum দেওয়া, বাকি আছে |
| `missed` | minimum-ও দেওয়া হয়নি |

`interest` = বাকি × বার্ষিক হার / 1200 (আনুমানিক)। অ্যাপ নিজে সুদ বা late fee **পোস্ট করে না**; ব্যাংক যা নেয় ব্যবহারকারী `charge` হিসেবে রেকর্ড করেন।

## কার্ডের অবস্থা (`card_state()` → `CardState`)

| মান | অর্থ |
|---|---|
| `owed` | মোট দেনা (EMI-র বাকি সহ) |
| `billable` | বিলে আসা অংশ |
| `emi_left` | owed − billable |
| `available` | limit − owed |
| `over` | limit-এর বেশি হলে কত (চার্জ বা সংশোধনে ঘটতে পারে) |
| `used_pct` | ব্যবহার % |
| `target`, `target_amount`, `use_pct`, `use_room`, `to_healthy`, `use_level`, `use_tone`, `use_nudge` | সুস্থ ব্যবহারের হিসাব — দেখুন [healthy-use.md](healthy-use.md) |
| `tone` | critical (বকেয়া বা over) / warn (৭ দিনে due বা ≥৭০%) / good |
| `usd` | dual-currency কার্ডে `UsdState` (ডলার দেনা, খালি ডলার) |

`Bill.usd` — বিলের দিনে ডলার অংশের দেনা (টাকার হিসাবে আগেই ধরা); `Bill.usd_new` — এই বিলে নতুন ডলার। `fx` ইভেন্ট (ডলার রেটের পার্থক্য) বিলে চার্জ বা credit হিসেবে আসে।

## Limit guard

`free_limit(card, on, exclude=None)`:

- `on` তারিখ **এবং তার পরের আজ পর্যন্ত প্রতিটি দিন** — সর্বোচ্চ দেনার বিন্দু ধরে খালি জায়গা। তাই পুরনো তারিখে এন্ট্রি দিয়েও পরে কোনো দিন limit পার করানো যায় না।
- `exclude`: যে এন্ট্রি edit হচ্ছে তার পুরনো অঙ্ক বাদ।
- limit না থাকলে `None`।

- নিজে রূপান্তর করা কার্ডে (`usd_convert`) রূপান্তর করা কিন্তু খরচ না হওয়া ডলারের টাকাও জায়গা নেয় (`CardState.held`; `available = limit − (owed + held)`)।
- `extra` / `skip_move` / `extra_move`: সংরক্ষণের আগে একটা এন্ট্রি বা রূপান্তর ধরে / বাদ দিয়ে হিসাব।

সব হিসাব একটাই timeline থেকে: `_points()`। ডলার অংশের জন্য একই ধাঁচে `usd_room()` ও `free_usd()` — [dollar-part.md](dollar-part.md)।

`forms.over_limit()` এই মান থেকে ত্রুটি বার্তা বানায়। **যে নতুন পথেই কার্ডে দেনা বাড়বে, সেখানে এটি ডাকতে হবে।**

### যেকোনো বদলে limit পার নয় ([guard.py](../../apps/cards/guard.py), ২৪ ডিসেম্বর ২০২৬)

উপরের যাচাই শুধু **নতুন দেনা** লেখার সময়ের। কিন্তু আগের একটা পেমেন্ট কমালে, মুছলে, অন্য দিনে বা অন্য কার্ডে সরালেও কার্ড limit পার হতে পারত। সেই সব পথ এখন `guard.py` দেখে।

- **নিয়ম: আগে বনাম পরে।** বদলের পর কোনো দিনের শেষে কার্ড limit-এর উপরে থাকলে **এবং** আগের চেয়ে বেশি উপরে গেলে বদলটা হয় না, সব আগের মতো থাকে। আগে থেকেই উপরে থাকা কার্ড ধাপে ধাপে ঠিক করা যায়।
- `within(cards, on)`: বদলটা এর ভিতরে করুন। না আঁটলে `OverLimit` ওঠে, সব rollback হয়। শুরুতে কার্ডে একটা write করে, তাই একসাথে দুটো সেভ একে অন্যকে পাশ কাটাতে পারে না।
- `without(entry)`: এন্ট্রিটা মোছা গেলে `None`, নাহলে কারণ।
- **দিনের শেষ ধরে দেখা হয়** (`_points`): একই দিনে আগে পেমেন্ট না আগে কেনাকাটা, তা জানা যায় না। নতুন দেনা লেখার সময়ের `free_limit`-ও একইভাবে দেখে।
- ডলার অংশও একইভাবে দেখা হয়।

| পথ | কী হয় |
|---|---|
| এন্ট্রি বদলানো, মোছা; merchant-এর "Not yet" বা দেরিতে; পয়েন্টের credit মোছা; ডলারের ভাগ ফেরানো; EMI-র ফি; ব্যাংকের SMS থেকে ঠিক করা; নিয়মিত কেনাকাটা | limit পার হলে হয় না |
| Undo / Recently deleted থেকে ফেরানো | জায়গা এর মধ্যে ব্যবহার হয়ে গেলে ফেরে না ([trash](../07-platform/trash-undo.md)-এর `GUARDS`) |
| ব্যাংকের নিজের চার্জ, balance মেলানো | লেখা হয় (ঘটনা ঘটে গেছে), সঙ্গে সতর্কতা: কত শোধ করতে হবে |
| কার্ডের শুরুর balance | limit-এর বেশি হলে ফর্মে ত্রুটি |

**কার্ডের দেনা বদলায় এমন নতুন পথ বানালে `guard.within` বা `guard.without` ব্যবহার করুন।** Test: [test_never_over.py](../../apps/cards/tests/test_never_over.py) (২ / ৩ / ২ লাখের তিন কার্ডের পুরো চক্র, আর ২০০টি এলোমেলো কাজ)।

**একই দিনের পেমেন্ট ও কেনাকাটা (২৪ ডিসেম্বর ২০২৬):** আগে `free_limit` ধরে নিত কেনাকাটা আগে, পেমেন্ট পরে, তাই আঁটলেও কখনো না বলত। এখন প্রতিটি দিনের শেষের দেনা দেখে। দিনের শেষে limit-এর এক টাকাও উপরে থাকলে আগের মতোই হয় না। Test: `test_from_sms.SameDayTests`।

## বিল ও সব রেকর্ড ডাউনলোড — PDF/Excel ([statements.py](../../apps/cards/statements.py))

- **একটি বিল:** কার্ডের পাতার বিলের সারিতে PDF / Excel (`.bc-dl`) — `GET /cards/<id>/statement/?bill=YYYY-MM-DD&export=pdf|xlsx` (`card_export`)। ভুল বা নেই এমন বিলের তারিখ দিলে 404।
  - `card_report`: কলাম #, Date, What, Charged, Paid or credited। সারাংশ: Left from the bill before, New on this bill, Paid in this period, The bill, Minimum। উপশিরোনামে শেষ ৪ সংখ্যা · Pay by · অবস্থা · বাকি।
  - নিচের নোট অবস্থা অনুযায়ী: paid / overdue / to_pay (`bill_status`)।
- **সব রেকর্ড:** রেকর্ডের শিরোনামে "Search & filter"-এর পাশে Download মেনু (`?bill` ছাড়া একই URL)। `card_history_report`: কলাম Added, Paid or credited, Owed after; সারাংশ You owe now, Limit, To pay by।
- দুটোতেই সই করার জায়গা যোগ করা যায় ("With a place to sign…")।

## অন্য সুবিধা

- `use_today()` — আজ কোন কার্ড ব্যবহারে সবচেয়ে বেশি দিন সময় পাবেন (বকেয়াওয়ালা কার্ড শেষে); প্রতিটায় `wait` (বিলের দিন কাছে হলে অপেক্ষার পরামর্শ) — দেখুন [review-and-big-purchase.md](review-and-big-purchase.md)।
- `pay_record()` — গত এক বছরে সময়মতো/দেরি/আংশিক/missed এবং টানা সময়মতো পরিশোধ (streak)।
- `borrowing_cost()` — cash তোলার fee-কে বার্ষিক হারে দেখায়: `rate × 365 / গড় দিন`।
- `series()` — ১২ মাসের তোলা, খরচ, পরিশোধ, fee।
