# রিওয়ার্ড পয়েন্ট, স্টেটমেন্ট মেলানো, ডলারের জন্য কোন কার্ড, একই ব্যাংকের নিয়ম

Migration `0008_points_and_bill_checks` আর `0009_points_expiry` — দুটোই শুধু schema, backup upgrader লাগে না।

## ১. রিওয়ার্ড পয়েন্ট

বেশিরভাগ ব্যাংক প্রতি ৳১০০ কেনাকাটায় কিছু পয়েন্ট দেয় (অনেক ব্যাংক QR / POS পেমেন্টেও)। পয়েন্ট দিয়ে বিলে ক্রেডিট, ভাউচার বা মাইলস নেওয়া যায়। অ্যাপ এন্ট্রি থেকে পয়েন্ট গোনে — হাতে ব্যালান্স লিখতে হয় না।

### ডেটা

`Card`-এ (কার্ড ফর্মের "Reward points" গ্রুপ, ভাঁজ করা; `points_per` থাকলে খোলা):

| ঘর | অর্থ |
|---|---|
| `points_per` | প্রতি ৳১০০-তে কত পয়েন্ট (খালি = এই কার্ডে পয়েন্ট গোনা হয় না) |
| `points_value` | এক পয়েন্টের দাম টাকায় (ঐচ্ছিক; থাকলে "worth about ৳X" দেখায়) |
| `points_opening` | কার্ড যোগ করার সময় ব্যাংকে যত পয়েন্ট ছিল (ডিফল্ট ০) |
| `points_on_qr` | merchant (QR / POS) পেমেন্টেও পয়েন্ট (ডিফল্ট হ্যাঁ) |
| `points_expire_months` | পয়েন্ট কত মাস থাকে, পাওয়ার মাস থেকে গুনে (১–১২০; খালি = কখনো যায় না) |

`PointsMove` (`card.points_moves`): পয়েন্টের হাতে লেখা ঘটনা।

| ঘর | অর্থ |
|---|---|
| `kind` | `use` (ব্যবহার), `bonus` (বোনাস), `fix` (ব্যাংকের সাথে মেলানো) |
| `points` | `use`/`bonus`-এ ধনাত্মক; `fix`-এ ± (ব্যাংক − অ্যাপ) |
| `value` | ব্যবহারে কত টাকার জিনিস পেলেন (ঐচ্ছিক) |
| `credit` | বিলে ক্রেডিট হলে কার্ডে লেখা `refund` এন্ট্রি (OneToOne, **CASCADE**) |
| `date`, `note` | |

`change` property: `use` হলে −points, বাকিগুলোয় +points।

### হিসাব (`services.py`)

- `earns_points(card, x, credits)`: `spend` (আর `points_on_qr` হলে `merchant`) → `int(amount × points_per / 100)` — প্রতিটা কেনাকাটায় আলাদা করে নিচে round, ব্যাংকের মতো। ডলারে কেনাকাটা তার টাকার অঙ্কে গোনা হয়। `refund` সমান পয়েন্ট ফেরত নেয় — **কিন্তু** পয়েন্ট দিয়ে নেওয়া বিল ক্রেডিট (`credits`-এ থাকা refund) নয়।
- `points_expiry(card, earned_on)`: পয়েন্ট ব্যবহারের শেষ দিন — যে মাসে পাওয়া, তার থেকে `points_expire_months` মাসের শেষ দিন (36: জানুয়ারি 2024-এ পাওয়া → শেষ দিন 31 ডিসেম্বর 2026; পরদিন চলে যায়)। খালি → `None`।
- `points_state(card, today)` → `PointsState`: ব্যাংকের মতো **lot** ধরে হাঁটে — শুরুর পয়েন্ট (`opening_date`-এ), প্রতিটা কেনাকাটার পয়েন্ট, বোনাস আর ধনাত্মক correction একেকটা lot (একই শেষ দিনের lot এক হয়ে যায়)। ব্যবহার, refund-এ ফেরত নেওয়া আর ঋণাত্মক correction **সবচেয়ে পুরোনো lot থেকে** কাটে; একই দিনে আগে পাওয়া, পরে খরচ। কোনো lot-এর শেষ দিন পার হলে বাকিটা `expired`-এ যায়। পয়েন্ট থাকার আগেই কাটলে ঘাটতি (`short`) থাকে, পরের পাওয়া পয়েন্ট আগে সেটা মেটায়।
  - ঘর: `balance` (lot-এর যোগফল − ঘাটতি), `earned` (সব সময়), `year` (এই বছর), `used`, `expired`, `lots` (`[শেষ দিন, পয়েন্ট]`, পুরোনো আগে), `moves`, `worth`।
  - `next_expiry` → (শেষ দিন, পয়েন্ট); `soon` → `POINTS_SOON_DAYS` (৯০) দিনের মধ্যে হলে `{date, points, days, worth}`।
  - মেয়াদ না থাকলে ফল আগের মতোই: `points_opening + earned + Σ change`।
  - সীমা: শুরুর পয়েন্ট কবে পাওয়া তা অ্যাপ জানে না — `opening_date`-এ পাওয়া ধরা হয়। ব্যাংকের সংখ্যা আলাদা হলে "Match the bank"।
- `points_states(user, today)`: পয়েন্ট গোনা সব কার্ড, চালু কার্ড আগে, বেশি পয়েন্ট আগে।

### পাতা ও URL

- কার্ড পাতায় `_points.html` প্যানেল (ডলার অংশের পরে, শুধু `points_per` থাকলে): এখনকার পয়েন্ট, টাকায় মূল্য, এই বছর কত, মেয়াদ থাকলে "last 36 months"; `soon` থাকলে callout "250 points go after 31 Jan 2027 — About ৳62…" (৩০ দিনের মধ্যে হলুদ, নইলে নীল) আর "Use points" সেই অঙ্ক বসিয়ে খোলে (`?points=250`); "Use points" / "Bonus points" / "Match the bank", শেষ ৫টি ঘটনা (বিল ক্রেডিট হলে তার আসল অঙ্ক — "৳100 off the bill"; মুছা যায়, Undo সহ), আর `expired` থাকলে "N points went unused so far."।
- কার্ড ড্যাশবোর্ডে সব কার্ডের পয়েন্টের তালিকা, যেটার পয়েন্ট শিগগির যাবে তাতে "250 go after 31 Jan 2027"।
- `/cards/<pk>/points/<kind>/` (`card_points`, kind = `use` | `bonus` | `fix`) → `points_form.html`, `PointsMoveForm`:
  - `use`: `?points=N` দিলে আগে থেকে বসানো (ব্যালান্সের বেশি নয়); `soon` থাকলে chip "Going on 31 Jan · 250" আর লেখা "The oldest points are used first…"। পয়েন্ট (ব্যালান্সের বেশি নয়), কীসে — `bill` (বিলে ক্রেডিট) বা `other` (ভাউচার, মাইলস…), মূল্য। `bill` + মূল্য হলে একই transaction-এ `refund` এন্ট্রি ("Reward points: 400 points") তৈরি হয়ে `credit`-এ বাঁধা থাকে — দেনা কমে।
  - `bonus`: ব্যাংকের দেওয়া বাড়তি পয়েন্ট।
  - `fix`: ব্যাংকে এখন কত পয়েন্ট দেখাচ্ছে (`bank`) → `points = bank − balance`; সমান হলে "nothing to correct"।
- `/cards/points/<move>/delete/` (`card_points_delete`): `credit` থাকলে **credit এন্ট্রিটাই** trash হয় — CASCADE-এ পয়েন্টের ঘটনাও যায়, এক Undo-তে দুটোই ফেরে। বার্তা: "Its ৳100 bill credit is taken off the card too."
- উল্টো দিক: কার্ডের রেকর্ড থেকে ওই refund মুছলে পয়েন্টের ঘটনাও যায় (পয়েন্ট ফেরত) — বার্তা "The 400 reward points it used are back."
- কেনার ফর্মে (`spend`, `merchant`, `refund`) লাইভ "Earns about 100 reward points" / "Takes back about 100 reward points" (`guide.usd.points` = প্রতি কার্ডে `per`, `qr`)।

## ২. ব্যাংকের স্টেটমেন্টের সাথে বিল মেলানো

মাসে একবার ব্যাংকের স্টেটমেন্ট (PDF / ইমেইল) এলে অ্যাপের বিলের সাথে মিলিয়ে দেখা। অঙ্কগুলো হাতে লেখা যায়, অথবা PDF দিলে অ্যাপ নিজে পড়ে ভরে দেয় আর না লেখা কেনাকাটা দেখায় — [ব্যাংকের স্টেটমেন্ট PDF পড়া](statement-pdf.md)।

### ডেটা

`BillCheck` (`card.bill_checks`): `bill_date` (কোন বিল), `total` (Total amount due), `min_due`, `due` (শেষ তারিখ), `usd` (ডলার অংশ; কার্ডে ডলার অংশ না থাকলে ফর্মে নেই), `created_at`। প্রতিটা যাচাই নতুন row; `services.last_checks(card)` প্রতিটা বিলের সর্বশেষটা দেয়।

### হিসাব

`services.check_bill(card, b, chk)` → `CheckRow(key, label, app, bank, diff)`-এর তালিকা: সবসময় `total`; লেখা থাকলে `min_due`, `due` (দিনের পার্থক্য), `usd`। ৳১-এর কম (ডলারে $০.০৫-এর কম) পার্থক্য = rounding, মিল ধরা হয়। `row.ok` = মিলেছে বা লেখা হয়নি।

### পাতা ও URL

- `/cards/<pk>/bills/<YYYY-MM-DD>/check/` (`card_bill_check`) → `bill_check.html`: বিলের সময়কাল (`covers`), অ্যাপের অঙ্ক পাশে রেখে ফর্ম — টাইপের সাথে সাথে লাইভ "matches" / "৳X more" (Alpine)। সংরক্ষণে `?done=1` দিয়ে ফলাফল:
  - সব মিললে সবুজ "Matches the bank"।
  - ব্যাংক **বেশি** দেখালে: "Record a bank charge of ৳X" (সাধারণত ফি / সুদ / ভ্যাট) আর "It was a purchase" — দুটোই পার্থক্যের অঙ্ক আর বিলের শেষ দিন বসিয়ে ফর্ম খোলে (entry add-এ `?amount=` ও `?date=YYYY-MM-DD`; তারিখ আজকের পরে হলে নেওয়া হয় না), সংরক্ষণের পর এই পাতায় ফেরে।
  - ব্যাংক **কম** দেখালে (`less`): না লেখা পরিশোধ / refund / cashback, বা দুবার লেখা — "Record a refund / cashback" আর "Tick the records one by one" ([ব্যাংকের সাথে মেলানো](match-with-the-bank.md); বেশি দেখালেও এই বোতাম আছে)।
  - ন্যূনতম পরিশোধ না মিললে ব্যাংকের % (`min_rate`) দেখিয়ে কার্ড এডিটে "Minimum payment" ঠিক করার পরামর্শ; শেষ তারিখ না মিললে "Pay-by day" বদলানোর পরামর্শ; ডলার অংশ না মিললে ডলারে কোনো এন্ট্রি বাদ পড়েছে বা টাকায় লেখা হয়েছে।
  - "Just match the bank (৳X)" (নিশ্চিত করতে বলে): POST `/cards/<pk>/bills/<day>/check/fix/` (`card_bill_check_fix`) — পার্থক্যটা `adjust` এন্ট্রি হিসেবে বিলের শেষ দিনে (আজকের পরে নয়), নোট "Matched to the bank's statement of 5 Dec 2026"। আগে কারণ খুঁজতে বলা হয় — correction কী ছিল তা বলে না।
- একই পাতায় নিচে "Subscriptions on this bill": এই বিলের নিয়মিত কেনাকাটায় স্টেটমেন্ট দেখে টিক (`CardEntry.on_statement`, POST `card_bill_subs`), না থাকলে মুছুন/থামান, আর এই কার্ডে কাটা কিন্তু সেট না করা সাবস্ক্রিপশন — বিস্তারিত [split-repeat-summary.md](split-repeat-summary.md)-এর "ব্যাংকের স্টেটমেন্টে টিক"।
- কার্ড পাতার বিল ট্যাবে প্রতিটা বিলে "Check against the bank's statement"; মেলানো হলে badge (সবুজ ✓ / হলুদ) আর "See the check"।
- `services.bill_to_check(st, today, checks=None, wait=0)`: সবচেয়ে নতুন বিল, যদি শূন্য না হয়, এখনো মেলানো না হয়, আর `wait` থেকে `CHECK_WITHIN_DAYS` (২০) দিন আগে তৈরি।
- কার্ড পাতায় callout (`to_check`, `wait=0`): "Got the bank's statement for 5 Dec? …" + "Check the bill"।
- **মনে করানো (সতর্কতা + ইমেইল):** বিলের `STATEMENT_WAIT_DAYS` (৩) দিন পর থেকে (স্টেটমেন্ট আসার সময় দিয়ে), চালু কার্ডে — "EBL Visa: check the 5 Dec bill against the bank's statement", বোতাম "Check the bill"। key = `stmt:<card>:<বিলের তারিখ>` — প্রতিটা বিলে একবারই ইমেইল; মেলালেই সরে যায়।

## ৩. ডলারে কেনার সময় "কোন কার্ডে?"

নতুন ডলার কেনাকাটার ফর্মে (`spend`, ডলারে, অঙ্ক লেখা হলে) `.fx-pick` বাক্স — শুধু পরামর্শ, limit guard আগের মতোই সার্ভারে:

- এই কার্ডে **জায়গা না থাকলে**: "These cards have room for it" — অন্য চালু ডলার কার্ড, যেখানে অঙ্ক + সেই কার্ডের ফি ধরে।
- এই কার্ডে **ধরলেও**: "A better card for this?" — শুধু যে কার্ডে ফি কম, বা ফি সমান কিন্তু পরিশোধে অন্তত ৭ দিন বেশি সময়।
- সাজানো: কম ফি আগে, তারপর বেশি দিন; সর্বোচ্চ ২টি। প্রতিটায় "$X free · fee 2% / no fee · N days to pay" আর "Use it" (ফর্মের কার্ড বদলায়)।
- ডেটা: entry JSON-এ (`guide.usd`) প্রতি ডলার কার্ডে `name`, `active`, `days` (আজ কিনলে `due_for(bill_for(...))` পর্যন্ত দিন), `fee`, `room`।

## ৪. নতুন কার্ডে একই ব্যাংকের নিয়ম

ব্যাংক সাধারণত সব কার্ডে একই সুদ, ফি, ডলার আর পয়েন্টের নিয়ম রাখে। নতুন কার্ডের ফর্মে (`card_create`; এডিটে নয়) ব্যাংক বেছে নিলে, আর সেই ব্যাংকের আরেকটা কার্ড থাকলে, ব্যাংকের ঘরের নিচে বাক্স: "Same bank as your EBL Visa" + "Fill them in N" (N = যতগুলো ঘর এখনকার থেকে আলাদা; ০ হলে বাক্স নেই)।

- কোন ঘর: `views.BANK_WIDE` — `interest_rate`, `min_due_rate`, `min_due_floor`, `late_fee`, `transfer_fee_rate`, `usd_convert`, `usd_rate`, `usd_fee_rate`, `points_per`, `points_value`, `points_expire_months`, `points_on_qr`। limit, তারিখ, annual fee, ডলার limit কপি হয় না (কার্ড ভেদে আলাদা)। `usd_convert` শুধু ডলার অংশ থাকলে, `points_on_qr` শুধু পয়েন্ট থাকলে।
- কোন কার্ড থেকে: `views._same_bank(user)` — প্রতিটা ব্যাংকের নতুনতম কার্ড, চালু কার্ড আগে। খালি ঘর বাদ।
- চাপলে (Alpine, `cards/form.html`): আলাদা ঘরগুলো বসে যায়, যে ভাঁজ করা অংশে বসল সেটা খুলে যায়, আর লেখা "Filled in from EBL Visa — look them over…"। কিছুই সংরক্ষণ হয় না যতক্ষণ না user "Add the card" চাপেন। ব্যাংক বদলালে বাক্স আবার আসে।
- কোনো ব্যাংকের তালিকা অ্যাপে লেখা নেই (ব্যাংকের নিয়ম বদলায়, ভুল ডিফল্ট বিভ্রান্ত করবে) — শুধু user-এর নিজের কার্ড থেকে।

## টেস্ট

[apps/cards/tests/test_points_and_checks.py](../../apps/cards/tests/test_points_and_checks.py), মেয়াদ / একই ব্যাংক / মনে করানো: [apps/cards/tests/test_expiry_bank_reminder.py](../../apps/cards/tests/test_expiry_bank_reminder.py)
