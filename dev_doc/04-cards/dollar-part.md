# ডলার অংশ (ডুয়াল কারেন্সি কার্ড)

বাংলাদেশের অনেক ক্রেডিট কার্ডে অনলাইনে বা বিদেশে কেনার জন্য একটি **ডলার অংশ** থাকে — নিজস্ব ডলার লিমিটসহ, কিন্তু একই কার্ড লিমিটের অংশ। প্রতিটি কার্ডের নিজস্ব রেট (৳ প্রতি $1)।

উদাহরণ: লিমিট ৳1,00,000, ডলার লিমিট $500, রেট ৳120। $30 খরচ করলে:

- ডলার অংশে দেনা $30, খালি $470
- কার্ডের দেনা ৳3,600 (30 × 120), খালি লিমিট ৳96,400

## ডেটা

| ঘর | মডেল | অর্থ |
|---|---|---|
| `usd_limit` | `Card` | ডলার লিমিট (ঐচ্ছিক) |
| `usd_rate` | `Card` | ৳ প্রতি $1 — থাকলেই কার্ডটি dual-currency (`Card.has_usd`) |
| `usd_opening` | `Card` | শুরুতে ডলারে দেনা; কার্ডের রেটে টাকায় শুরুর দেনার সাথে যোগ হয় (`usd_opening_taka`) |
| `usd`, `usd_rate` | `CardEntry` | এন্ট্রি ডলারে হলে ডলার ও সেদিনের রেট; তখন `amount = usd × usd_rate` (টাকায়) |

- `CardEntry.in_usd` — ডলারে লেখা কিনা। এমন রেকর্ডে নিজস্ব নীল রঙের **"$ USD" ব্যাজ** ([_usd_badge.html](../../apps/cards/templates/cards/_usd_badge.html), `.usd-badge`, `--usd` রং — টাকার সবুজ/হলুদ থেকে আলাদা, dark mode-এ হালকা নীল), যাতে এক নজরে চেনা যায়: records তালিকা ও ড্যাশবোর্ডের সাম্প্রতিক রেকর্ড (`_entry_row.html`), কার্ডের পাতার records, অ্যাড-অন স্টেটমেন্ট, bill check-এর subscription, repeats তালিকা ও ক্যালেন্ডার (`CardRepeat.usd` থাকলে)। ব্যাজের ওপর মাউস রাখলে "In dollars: $100 at ৳122 for $1"। রেকর্ডের নিজের পাতায় বড় ব্যাজ: "Paid in dollars · $100"। নতুন field নয়।
- `CardEntry.usd_debt` — ডলার অংশে + (spend, charge) বা − (pay, refund)।
- ডলারে লেখা যায়: `spend`, `charge`, `refund`, `pay`। Cash / merchant সবসময় টাকায়।
- Migration: `0005_dollar_part` (শুধু ঘর যোগ, RunPython নেই — backup upgrader লাগে না)।

## নিয়ম

1. **টাকার হিসাব একটাই।** ডলারের এন্ট্রিও `amount`-এ টাকায় থাকে, তাই বিল, status, limit guard, pay plan, check — সব আগের মতোই কাজ করে।
2. **প্রতিটি এন্ট্রি নিজের রেট রাখে।** কার্ডের রেট বদলালে আগের এন্ট্রি বদলায় না; নতুন এন্ট্রিতে নতুন রেট বসে (ফর্মে বদলানো যায়)।
3. **রেটের পার্থক্য (`fx`)।** ডলার শোধ (বা refund) হলে ওই ডলার যে গড় রেটে খরচ হয়েছিল সেই রেটে কার্ড থেকে কমে; বাকি টাকা `fx` ইভেন্ট হিসেবে যোগ হয় (`services.usd_walk`)। $30 @120 খরচ, $30 @122 শোধ → +৳60 পার্থক্য, দেনা ঠিক ০। রেট কমলে পার্থক্য − (লাভ)। `Costs.fx`-এ গোনা হয়। `fx` ইভেন্টের `entry` নেই, `ref`-এ সেই পেমেন্ট — তাই অন্য হিসাবে দুবার গোনা হয় না।
4. **যত ডলার দেনা তার বেশি শোধ** — বাড়তিটা সেদিনের রেটে credit (ডলার দেনা ঋণাত্মক)।
5. **Limit guard দুটো:**
   - টাকা: আগের মতো `over_limit()` (`amount` দিয়ে)।
   - ডলার: `forms.over_usd()` → `services.usd_room()` — `free_limit`-এর মতো `on` থেকে আজ পর্যন্ত প্রতিদিনের সর্বোচ্চ ডলার দেনা ধরে (`_peak(..., "usd")`)। শুধু `spend`-এ।
   - ডলারে থাকলে ত্রুটি দেখায় `usd` ঘরে (`EntryForm.money_field`)।
6. `free_usd()` = min(ডলার লিমিটে খালি, টাকার খালি লিমিট ÷ কার্ডের রেট) — যেটা আগে শেষ হয়। টাকার লিমিট আটকালে `UsdState.squeezed`। (নিজে রূপান্তর করা কার্ডে আলাদা নিয়ম — নিচে দেখুন।)

## কোড

| কোথায় | কী |
|---|---|
| `services.usd_walk(card, entries, upto)` | (ডলার দেনা, টাকায় তার মূল্য, {entry pk: (পার্থক্য, আগের রেট)}) |
| `services.usd_state()` → `UsdState` | owed, booked, free, spent, `used_pct`, `free_taka`, `tone`, `squeezed` |
| `services.usd_room()`, `free_usd()` | ডলার limit |
| `Event.usd` | ইভেন্টে ডলারের পরিবর্তন; `Bill.usd` (বিলের দিনে ডলার দেনা), `Bill.usd_new` |
| `CardState.usd` | dual-currency কার্ডে `UsdState`, নাহলে `None` |
| `EntryForm` (`currency`, `usd`, `usd_rate`) | কোনো dual-currency কার্ড না থাকলে এই ঘরগুলো মুছে যায় — ফর্ম শুধু টাকার থাকে |
| `cards/_usd.html` | কার্ড পাতায় "ডলার অংশ" প্যানেল |
| `ui.usd` / `signed_usd` filter | `$1,234.50` |

## পাতা

- কার্ড ফর্ম: "Dollar part (dual-currency card)" ভাঁজ করা অংশ; dual-currency কার্ডে খোলা থাকে (`#usd_limit-group`)।
- এন্ট্রি ফর্ম: "টাকায় না ডলারে?" সুইচ — শুধু ডলার অংশওয়ালা কার্ড বাছলে দেখায়। ডলার × রেট সাথে সাথে টাকায় দেখায়; ডলার লিমিটে কত খালি থাকবে দেখায়। Pay-তে "The dollar part $30" chip।
- লিংক: `?currency=usd&usd=30` (প্যানেলের "Pay the $30", "Bought in dollars")।
- কার্ড পাতা: ডলার প্যানেল, কার্ডের ছবিতে "$470 free", বিলে "Of it, the dollar part", রেকর্ডে "$30 at ৳120", Details-এ ডলার অংশ (না থাকলে যোগ করার আহ্বান)।
- এন্ট্রি পাতা: ডলার, রেট, "What it did"-এ ডলার অংশ ও রেটের পার্থক্য।

## নিজে রূপান্তর করা কার্ড (BDT ⇄ USD)

বাংলাদেশের বেশিরভাগ কার্ডে (যেমন EBL) ডলারের নির্দিষ্ট লিমিট নেই: ব্যাংকের অ্যাপে লিমিটের একটা অংশ নিজেই ডলারে নেন (BDT → USD), আবার ফেরত আনেন (USD → BDT)। এই নিয়ম `Card.usd_convert` চালু থাকলে।

**যেকোনো কার্ডে, আগে কিছু সেট না করেই:** কার্ড পাতার actions-এ Refund-এর পাশে **"Currency conversion"** বোতাম (`cards/_convert_menu.html`) — চাপলে dropdown: **BDT → USD** (টাকার খালি লিমিট দেখায়) আর **USD → BDT** (খরচ না হওয়া ডলার দেখায়; ডলার না থাকলে নিষ্ক্রিয়, "No dollars here yet")। নিচে "$1 = ৳X on this card"।

- কার্ডটি তখনও `usd_convert` না হলে রূপান্তর পাতা কার্ডটিকে **শুধু memory-তে** convert কার্ড ধরে হিসাব দেখায় (`first`), সাথে "The card's limit in two parts" ব্যাখ্যা। প্রথম রূপান্তর **সংরক্ষণ হলে** `usd_convert = True` হয়, আর কার্ডে রেট না থাকলে ওই রূপান্তরের রেটই কার্ডের `usd_rate` হয়। শুধু পাতা খোলায় কিছু বদলায় না।
- রেট আগে থেকে ভরা থাকে: কার্ডের রেট, না থাকলে user-এর শেষ রূপান্তরের রেট, না থাকলে অন্য কার্ডের রেট (`services.rate_hint()`)। কোথাও না থাকলে রেট ঘর ফাঁকা ("e.g. 120") ও বাধ্যতামূলক।
- নিজস্ব ডলার লিমিটওয়ালা কার্ড (`usd_limit`, `usd_convert` বন্ধ) প্রথম রূপান্তরে convert কার্ড হয়ে যায় — পাতায় আগেই লেখা থাকে: এখন থেকে শুধু রূপান্তর করা ডলার খরচ হবে, আর `usd_limit` = সর্বোচ্চ রূপান্তর।
- ব্যবহারে নেই (`is_active=False`) এমন কার্ডে প্রথম রূপান্তর হয় না — কার্ড পাতায় ফেরত পাঠায়।
- ডলার না থাকলে USD → BDT: "There are no dollars on … yet — convert taka to dollars first" (`convert_error`)।
- কার্ড ফর্মের "I convert part of the limit to dollars myself" চেকবক্স এখনও আছে (হাতে চালু/বন্ধ করতে)।

উদাহরণ: লিমিট ৳1,00,000, রেট ৳120। $50 রূপান্তর:

- টাকার অংশ: ৳1,00,000 − (50 × 120) = **৳94,000**
- ডলার অংশ: **$50** খরচ করা যাবে
- $30 ডলারে কিনলে: দেনা ৳3,600, ডলার অংশে খালি $20, **টাকার অংশ ৳94,000-ই থাকে** (খরচটা আগেই আলাদা রাখা টাকা থেকে)
- ডলার অংশে ডলার না থাকলে (বা কম থাকলে) ডলারে কেনা যায় না।

### ডেটা

| ঘর | মডেল | অর্থ |
|---|---|---|
| `usd_convert` | `Card` | নিজে রূপান্তর করা কার্ড। তখন `usd_limit` = ব্যাংক সর্বোচ্চ যত ডলার রূপান্তর করতে দেয় (ঐচ্ছিক cap) |
| `direction` | `UsdMove` | `to_usd` (টাকা → ডলার) / `to_bdt` (ডলার → টাকা) |
| `usd`, `rate`, `date`, `note` | `UsdMove` | কত ডলার, কোন রেটে (`to_bdt`-এ `rate` ফাঁকা), কবে |

- Migration: `0006_usd_convert` (শুধু ঘর ও টেবিল যোগ, RunPython নেই)। `UsdMove` কার্ডের মাধ্যমে user-এর — backup নিজে থেকেই নেয় (`test_backup_coverage`)।
- `UsdMove` দেনা বদলায় না, তাই `events()`/বিলে আসে না; শুধু limit-এর হিসাবে।

### নিয়ম

1. **টাকা → ডলার:** `held += usd × rate`, `have += usd`।
2. **ডলার → টাকা:** যে গড় রেটে ডলারগুলো এসেছিল সেই রেটে ফেরত (`held × back / have`) — তাই সব ফেরত আনলে কিছু বাকি থাকে না। `move_walk()` প্রতিটির `.taka` বসায়।
3. **টাকার অংশে যা জায়গা নেয়** (`_taka_used`) = দেনা + max(0, `held` − ডলার দেনার টাকার মূল্য `booked`)। অর্থাৎ রূপান্তর করা কিন্তু খরচ না হওয়া ডলারের টাকা "আলাদা রাখা" (`CardState.held`) — খালি নয়। ডলারে খরচ হলে দেনা ও `booked` দুটোই সমান বাড়ে, তাই টাকার অংশ নড়ে না (রেট আলাদা হলেও)।
4. **ডলার অংশে জায়গা** (`usd_room`) = `have` − ডলার দেনা, `on` থেকে আজ পর্যন্ত প্রতিদিনের সবচেয়ে কম। `free_usd` = এটাই (টাকার লিমিট দিয়ে কাটা হয় না — টাকা আগেই আলাদা)।
5. একই দিনে আগে `to_usd`, তারপর এন্ট্রি, শেষে `to_bdt` (`_points`)।
6. `Event.booked` — ডলার দেনা যে টাকার সমান তার পরিবর্তন (খরচে +amount, শোধে − যে রেটে খরচ হয়েছিল)।

### Guard

| কী | কোথায় | নিয়ম |
|---|---|---|
| ডলারে কেনা | `forms.over_usd()` | ডলার অংশে যথেষ্ট ডলার; না থাকলে "Convert $X more to dollars first" |
| ডলারে কেনা, টাকার দিক | `over_limit(..., extra=…)` | সংরক্ষণ-না-হওয়া এন্ট্রি ধরে আসলে টাকার অংশ কত বাড়ে (শুধু রেটের পার্থক্য/বাড়তি) |
| টাকায় কেনা | `over_limit()` → `free_limit()` | আলাদা রাখা টাকা ব্যবহার করা যায় না |
| টাকা → ডলার | `services.convert_error()` | টাকার অংশে জায়গা; ব্যাংকের cap (`usd_limit`) |
| ডলার → টাকা | `convert_error()` | শুধু খরচ না হওয়া ডলার |
| এডিট | `convert_error(skip=…)` | পুরনো ও নতুন তারিখের আগেরটা থেকে: খরচ হওয়া ডলারের নিচে নামানো বা টাকার অংশ ছাড়ানো যায় না |
| মুছা | `services.unconvert_error()` | খরচ হওয়া ডলারের রূপান্তর, বা যার টাকা ব্যবহার হয়ে গেছে এমন ফেরত — মুছা যায় না |

`_points(card, on, exclude, today, extra, skip_move, extra_move)` — limit-এর সব হিসাবের একটাই timeline: `(owed, usd, booked, have, held)`। `free_limit`, `usd_room`, `_peak` এখান থেকেই।

### পাতা ও URL

| URL | name | কী |
|---|---|---|
| `/cards/<pk>/dollars/convert/` | `card_usd_move` | রূপান্তর ফর্ম ("Currency conversion"), যেকোনো কার্ডে; `?direction=to_usd` / `to_bdt`, `?usd=30`, `?next=` |
| `/cards/dollars/<move>/edit/` | `card_usd_move_edit` | এডিট (একই ফর্ম) |
| `/cards/dollars/<move>/delete/` | `card_usd_move_delete` | POST, Recently deleted-এ যায় |

- **রূপান্তর পাতা** (`cards/usd_move_form.html`): উপরে "Taka limit" ⇄ "Dollar limit" — টাইপ করার সাথে সাথে "পরে কত" দেখায়; দিক বদলের seg (BDT → USD / USD → BDT); ডলার না থাকলে USD → BDT বাছলেই সতর্কতা; chip ($20/$50/$100, "As much as fits", "All unspent"); কম পড়লে সাথে সাথে সতর্কতা।
- **কার্ড পাতা** (`_usd.html`): দুই লিমিট পাশাপাশি ("Taka limit" খালি, "Dollar limit" খরচ না হওয়া), ডলার অংশের meter, cap থাকলে "You can convert $X more", ডলার না থাকলে "No dollars here yet", শেষ ৬টি রূপান্তর (এডিট লিংকসহ)। Actions-এ Refund-এর পাশে "Currency conversion" dropdown (সব কার্ডে)। ডলার অংশ নেই এমন কার্ডের Details tab-এ: "Convert BDT → USD" বা "Or set a fixed dollar limit"।
- **কেনার ফর্ম:** ডলার কম/না থাকলে "Convert $X to dollars" বোতাম — কম পড়া ডলার নিয়ে রূপান্তর পাতায় যায় (`data-keeps-input`, তাই "Leave without saving?" আসে না), সংরক্ষণের পর টাইপ করা ডলারসহ কেনার ফর্মে ফেরে।
- **সতর্কতা:** ডলার অংশ ৮০% খরচ হলে লেখা "Convert more taka to dollars … or pay the dollar part"।

## বিদেশি কেনাকাটার ফি (`Card.usd_fee_rate`)

অনেক ব্যাংক ডলারে প্রতিটি কেনাকাটায় একটা % ফি নেয় (foreign / cross-border fee, সাথে ভ্যাট)। কার্ড ফর্মের ডলার অংশে "Fee on dollar purchases" (%) দিলে:

- **কেনার ফর্ম** (`spend`, ডলারে, শুধু নতুন এন্ট্রি): "Add the bank's fee 2%" checkbox (`EntryForm.add_fee`, আগে থেকেই টিক) — টাইপ করার সাথে সাথে ফি ($ ও ৳) আর মোট দেখায়। এডিটে checkbox নেই — ফি নিজের আলাদা এন্ট্রি, সেটাই এডিট/মুছুন।
- **সংরক্ষণে** (`EntryForm.save`): কেনাকাটার সাথে একটা `charge` এন্ট্রি, `charge_type = foreign`, ডলারে (`usd = usd × %`, একই রেট, একই তারিখ), নোট "2% on $30 · <নোট>"। বার্তা: "The bank's 2% fee, $0.60, is recorded with it"।
- **লিমিটের চেক কেনাকাটা + ফি একসাথে:** `over_usd(card, usd + fee)` আর `over_limit(... + fee_taka, extra=...)` — $20 খালি থাকলে $20 কেনা যায় না (+$0.40 ফি), ভুলে "(With the bank's fee of $0.40.)"। convert কার্ডে ফি-ও রূপান্তর করা ডলার থেকে যায়।
- টাকায় কেনাকাটায় ফি নেই। খরচের হিসাবে (`Costs.foreign`) "Foreign purchase fees" লাইন।
- `_usd.html`-এ: "The bank adds 2% to each dollar purchase"।

## রূপান্তর করা ডলার পড়ে থাকলে

`services.idle_usd(card, today)`: convert কার্ডে খরচ না হওয়া ডলার আছে, আর শেষ ডলার-কাজ (রূপান্তর বা ডলারে কোনো এন্ট্রি) `IDLE_USD_DAYS` = ১৪ দিন বা আগে → `{usd, taka, since, days}`। তখন:

- কার্ড পাতার ডলার অংশে নীল callout: "$50 has sat unspent for 20 days — it keeps ৳6,000 of the limit tied up" + "Convert $50 back to taka" বোতাম।
- ড্যাশবোর্ড সতর্কতা (ইমেইলসহ, একবার — key-তে শেষ কাজের তারিখ)।

## বছরের ডলার কোটা

বাংলাদেশে বছরে বিদেশে/অনলাইনে ডলার খরচ পাসপোর্টে এনডোর্স করা কোটার মধ্যে — সব কার্ড মিলিয়ে। পরিমাণ অ্যাপ নিজে ধরে নেয় না, user দেয়।

- **মডেল** `UsdQuota` (user-এর সাথে OneToOne): `usd` (বছরে ডলার), `note`। Migration `0007_usd_fee_and_quota` (শুধু schema)।
- **হিসাব** `services.quota_state(user, today, exclude=None)` → `QuotaState(year, limit, spent, cards)`: এই ক্যালেন্ডার বছরে (১ জানুয়ারি – আজ) সব কার্ডে ডলারে `spend` + `charge` − `refund`। টাকার এন্ট্রি, ডলার পরিশোধ, রূপান্তর গোনা হয় না। `left`, `over`, `used_pct`, `tone` (≥৮০% warn, শেষ critical)।
- **কোটা পার হলে আটকায় না** — সিদ্ধান্ত ব্যাংকের; অ্যাপ শুধু জানায়: কেনার ফর্মে "Yearly dollar quota: $X left · after this $Y" / "This goes $Z over…", সংরক্ষণের পর ≥৮০% হলে বার্তা, ড্যাশবোর্ড সতর্কতা।
- **পাতা:** `/cards/dollars/quota/` (`card_usd_quota`) — দেওয়া / বদলানো / "Take the quota off" (POST `remove`)। `?next=` মানে।
- **প্যানেল** `cards/_quota.html`: কার্ড ড্যাশবোর্ডে (কোটা দেওয়া থাকলে, বা ব্যবহৃত কোনো কার্ডে ডলার অংশ থাকলে) — বাকি, মোট খরচ, meter, কোন কার্ডে কত। কোটা না থাকলে "Set the yearly quota"। কার্ড পাতার ডলার অংশে "Yearly dollar quota: $X left in 2026"।

## টেস্ট

[apps/cards/tests/test_dollar.py](../../apps/cards/tests/test_dollar.py), নিজে রূপান্তর: [apps/cards/tests/test_convert.py](../../apps/cards/tests/test_convert.py), ফি / পড়ে থাকা ডলার / কোটা: [apps/cards/tests/test_dollar_extras.py](../../apps/cards/tests/test_dollar_extras.py)

## টাকায় দেওয়া ডলারের বিল — কাস্টমার কেয়ারকে বলা ([usdfix.py](../../apps/cards/usdfix.py))

ডুয়াল কারেন্সি কার্ডের বিলের দুই অংশ — টাকা আর ডলার। পুরো বিল টাকায় দিলে ব্যাংক ডলারের জন্য দেওয়া টাকাটা টাকার দিকে credit হিসেবে রাখে, আর ডলার অংশ অপরিশোধিতই দেখায় — যতক্ষণ না কাস্টমার কেয়ারে ফোন করে "BDT payment-টা USD part-এ adjust করে দিন" বলা হয়। ভুলে গেলে ডলার অংশে লেট ফি, সুদ।

**কিছু সংরক্ষণ হয় না, নতুন field নেই** — রেকর্ড থেকে প্রতিবার হিসাব হয় (`usdfix.fix_for(state, today)` → `UsdFix` বা `None`):

1. **বিলে আছে** (সর্বশেষ বিল `b`, `b.usd` > $0.01): বিলের শেষ দিন (`cutoff`) পর্যন্ত ডলার যে টাকার সমান (`booked`), বিলের পরে ডলারে শোধ (`usd < 0` ইভেন্ট) বাদে বাকি ডলার `left`; বিলের পরে **টাকায়** দেওয়া পেমেন্ট `paid`। টাকার অংশের বাড়তি = `paid − (b.closing − booked)`। এটা ≥ ৳১ আর `left` > 0 হলে — সরাতে হবে `min(বাড়তি, left × গড় রেট)`। শেষ তারিখ = `b.due`।
   - বিল তৈরির **আগে** টাকায় দেওয়া হলেও ধরা পড়ে (`b.closing − booked` তখন ঋণাত্মক)।
   - শুধু টাকার অংশ দিলে (ডলার একদমই দেননি) — এটা নয়; বিলে বাকি দেখায়, আগের সতর্কতাই যথেষ্ট।
   - ডলারে শোধ করলে কিছু লাগে না।
2. **এখনো বিলে নেই** (বিলের পরে ডলারে কেনা, আর টাকায় আগেই দেওয়া): এখনকার দেনা < ডলারের `booked` হলে — শেষ তারিখ পরের বিলের `next_due`, পাতায় "on the next bill, pay by …"।
3. কোন পেমেন্ট থেকে সরানো হবে (`source`): শেষ ৭৫ দিনের (`SOURCE_DAYS`) টাকার PAY রেকর্ড, নতুনটা আগে — যেটায় পুরো অঙ্ক ধরে, নাহলে সবচেয়ে বড়টা।

### পাতা ([_usd_fix.html](../../apps/cards/templates/cards/_usd_fix.html))

ড্যাশবোর্ড, "Card step today" আর কার্ডের পাতায় (`#usd-fix`) নীল কার্ড (৩ দিনের মধ্যে হলুদ, শেষ ১ দিন ও দেরি হলে লাল, ফোন আইকন দোলে):

- শিরোনাম: "Call City Bank: move **৳3,600** to the dollar part" (ব্যাংক না থাকলে "Call your bank…"), নিচে কার্ড ••1234 ও শেষ তারিখ।
- ডানে সময়: "9 days left"; **শেষ দিনে live countdown** ("4 h 12 min left", প্রতি ২০ সেকেন্ডে Alpine); পেরোলে "Late"।
- ছবির মতো: "Your taka payment of 10 Dec **৳3,600**" → "The dollar part **$30**"।
- তিন ধাপ: কার্ডের পেছনের নম্বরে ফোন · কী বলবেন — তৈরি বাক্য ("Hello, I paid my card bill in taka. Please adjust ৳3,600 of my payment of 10 Dec to the USD part ($30) of my card ending 1234.", বাংলায় বাংলা) + "Copy" · সরানো হলে টিক।
- **টিক বক্স**: "Customer care moved it — the dollar part is paid" (চেকবক্সের মতো বোতাম, `data-confirm` — "Yes, it's moved")।
- "The bank moved a different amount?" — ডলার আর টাকা (ব্যাংকের SMS থেকে); রেট আলাদা হলে "Dollar rate difference" (`fx`) দেখায়।
- নিচে ইমেইলে মনে করানোর সময়সূচি: 7 days · 3 days · 1 day · last day: 6 h · 3 h · 1 h · 30 min · 15 min (পেরোনোগুলো রঙিন), "They go out when you open the app."
- দেরি হলে: "…Call today — and ask them to take off any late fee, since you paid on time in taka."
- কার্ডের পাতায় "The bill of … is paid in full"-এর নিচে: "…but the bank still counts $30 in dollars as unpaid — call them" (`#usd-fix`-এ যায়)।
- টাকায় পেমেন্ট সংরক্ষণের পরে (`_after_save`) সতর্কতা: "$30 of City Amex's bill is in dollars. Call City Bank's customer care and ask them to move ৳3,600 of your payment to the dollar part…"।

### টিক দিলে (`usdfix.apply(fix, usd=None, taka=None)`)

| URL | name | কী |
|---|---|---|
| `/cards/<pk>/dollars/moved/` | `card_usd_fix` | POST; ঐচ্ছিক `usd`, `taka`, `next` |
| `/cards/entry/<pk>/back-in-taka/` | `card_usd_unfix` | POST; ডলারের পেমেন্ট আবার টাকায় |

- টাকার পেমেন্ট রেকর্ডটা **দুই ভাগ** হয়: একই দিন, একই wallet/route/merchant — একটা টাকায় (বাকিটা, ফি এর সাথেই), একটা ডলারে (`usd`, `usd_rate`, `on_statement` বন্ধ, ফি ০)। পুরো পেমেন্টই ডলারের জন্য হলে রেকর্ডটাই ডলারে বদলায় (ভাগ হয় না)।
- টাকার অঙ্ক = ডলারগুলো যে টাকায় খরচ হয়েছিল ঠিক সেটা (`usd_walk`-এর `booked`, পেমেন্টের দিন পর্যন্ত) — তাই **রেটের পার্থক্য ০**। ব্যাংক অন্য অঙ্ক বললে সেটাই।
- মোট দেনা, মোট পেমেন্ট, wallet — টাকায় কিছু বদলায় না; শুধু ডলার দেনা কমে। কিছু ডলার বাকি থাকলে বার্তা: "$20 more is still to move — tick it off again…"।
- **ফিরিয়ে আনা**: ডলারে যেকোনো পেমেন্টের রেকর্ডের পাতায় "Paid in taka, really?" (`data-confirm`) → `usdfix.unapply()`: একই দিন/route/wallet-এর টাকার পেমেন্ট থাকলে তাতে যোগ হয়ে এটা মুছে যায়, নাহলে রেকর্ডটাই টাকায় ফেরে।

### ব্যাংকের SMS থেকে দুই অঙ্ক (২৫ ডিসেম্বর ২০২৬)

"Got the bank's SMS, or a different amount?" অংশে SMS paste করলে POST `/cards/<pk>/dollars/moved/sms/` (`card_usd_fix_sms`, JSON) `sms.read_move` দিয়ে ডলার ও টাকা দুটো ঘরেই বসায়। SMS-এ একটাই থাকলে অন্যটা কার্ডের রেটে হিসাব হয় আর তা বলে দেয়। SMS অন্য কার্ডের হলে, বা বাকির চেয়ে বেশি ডলার হলে সাবধান করে। কিছু সেভ হয় না; টিক আপনিই দেন।

### ইমেইলে মনে করানো (সার্ভার টাইমার ছাড়া)

`STEPS`: শেষ দিনের (due) রাত ১২টা = `deadline`। ধাপ: ৭, ৩, ১ দিন আগে (সেই দিনের শুরু থেকে), তারপর শেষ দিনে রাত ১২টার ৬ ঘণ্টা, ৩ ঘণ্টা, ১ ঘণ্টা, ৩০ মিনিট, ১৫ মিনিট আগে; পেরোলে একবার `late`। `UsdFix.step(now)` = এখন যে ধাপ চলছে।

- **অ্যাপ খুললেই চেক** (`usdfix.EmailMiddleware`, settings-এ `CardAlertMiddleware`-এর পরে): যেকোনো GET HTML পাতায় (HTMX বাদ) — `card_alerts` চালু আর ইমেইল থাকলে। খরচ কম: cache-এ `usdfix-next:<user>` = পরের ধাপের সময় (কিছু না থাকলে রাত ১২টা); তার আগে কোনো হিসাবই হয় না। দুই ট্যাব একসাথে — `usdfix-lock:<user>` (৯০ সেকেন্ড)। হিসাব ও ইমেইল **response পাঠানোর পরে**।
- **ব্যাকগ্রাউন্ডের কাজ চালু থাকলে** পাতা খুলে চেক বন্ধ থাকে, আর Celery worker প্রতি মিনিটে `usdfix.run_all()` চালায়। তাই ১৫ মিনিটের মনে করানোও অ্যাপ না খুললেও ঠিক সময়ে যায়। worker থামলে আবার পাতা খুললেই চেক হয়। দেখুন [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)।
- **শেষ ঘণ্টায় ফোনেও (২৫ ডিসেম্বর ২০২৬):** ১ ঘণ্টা, ৩০ মিনিট ও ১৫ মিনিটের ধাপ (`LAST_HOUR`) ইমেইলের সাথে ফোনের notification-এও যায়, অ্যাপ বন্ধ থাকলেও। শুধু যে ডিভাইসে চালু করা আছে: [Web Push](../07-platform/phone-push.md)।
- কোনো `CardEntry` সংরক্ষণ/মুছলে (`apps.py`-র signal) `usdfix-next` মুছে যায় — নতুন পেমেন্টের পরের পাতাতেই আবার দেখা হয়।
- প্রতিটি ধাপ একবারই (`card_alerts_sent`-এ key `usdfix:<card pk>:<due YYYYMMDD>:<ধাপ>`)। অ্যাপ না খোলায় যে ধাপগুলো ফসকে গেছে, সেগুলো পরে আলাদা করে যায় না — শুধু এখনকারটা (আগেরগুলোও sent ধরা হয়)।
- ইমেইল (`cards/email/usd_fix.html` / `.txt`): বিষয় "7 days left: call the bank to move ৳3,600 to City Amex's dollar part" / "2 h 55 min left: …" / "Late: City Amex's dollar part still shows unpaid — call the bank today"; ভেতরে কী বলবেন, "Done? Tick it off" (কার্ডের পাতার `#usd-fix`)।
- **ভবিষ্যতে VPS + Celery**: `python manage.py send_card_alerts` এখন এটাও চালায় (`usdfix.send` — কার্ড আর ইমেইল আছে, alert চালু এমন সবার জন্য)। Celery beat / cron দিয়ে প্রতি ৫ মিনিটে চালালে অ্যাপ না খুললেও ঠিক সময়ে যাবে; একই ধাপ দুবার যায় না।

### টেস্ট

[test_usd_fix.py](../../apps/cards/tests/test_usd_fix.py) — খোঁজা (পুরো বিল টাকায়, শুধু টাকার অংশ, আংশিক, ডলারে শোধ, বিলের আগে, বিলে নেই, ডলার ছাড়া কার্ড), ধাপ ও সময়ের লেখা, ইমেইল (প্রতিটি একবার, ফসকানো ধাপ পরে নয়, late, টিকের পরে নয়, alert বন্ধ), অ্যাপ খুললে পাঠানো ও পরের ধাপ পর্যন্ত না দেখা, নতুন পেমেন্টে আবার দেখা, scheduled command, টিক (ভাগ, পুরোটা ডলারে, অন্য রেট, আংশিক), "Paid in taka, really?", অন্যের কার্ড, তিন পাতায় দেখানো, শেষ দিনের countdown, দেরি, পেমেন্টের পরের সতর্কতা।

## রেকর্ড পাতায় শুধু ডলার

`cards/records/?cur=usd` (শুধু ডলারে লেখা) / `?cur=bdt` (শুধু টাকায়)। কোনো ডলারের রেকর্ড থাকলে filter-এর নিচে chip: "All · ৳ Taka · $ Dollars" (নীল "$")। ডলারে থাকলে নীল প্যানেল: "Bought in December $100" (এ মাসে ডলারে কেনা + চার্জ, কার্ড বাছা থাকলে সেই কার্ডের), "Bought (these records)", "Paid back in dollars"। Filter ফর্ম `cur` ধরে রাখে (hidden)।

## ব্যাংকে এক ট্যাপে কল

"Call your bank: move ৳X to the dollar part" কার্ডের প্রথম ধাপে, ব্যাংকের নম্বর (`CardBank.hotline`) রাখা থাকলে "Call customer care: [Call UCB 16419]" বোতাম দেখায়; না থাকলে আগের লেখার নিচে নম্বর রাখার লিংক। দেখুন [ডেটা মডেল](data-model-and-entries.md) → "ব্যাংকের কাস্টমার কেয়ার নম্বর"।
