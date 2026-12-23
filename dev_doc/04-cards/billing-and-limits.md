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
