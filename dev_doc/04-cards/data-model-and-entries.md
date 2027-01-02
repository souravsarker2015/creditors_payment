# কার্ডের ডেটা মডেল ও এন্ট্রি

## মডেল

| মডেল | কাজ |
|---|---|
| `Card` | একটি কার্ড |
| `CardBank`, `CardNetwork` | ব্যবহারকারীর নিজের তালিকা (প্রথমবার Visa, Mastercard, Amex, UnionPay, JCB, Diners যোগ হয়)। `CardBank.hotline` — ব্যাংকের কাস্টমার কেয়ার নম্বর (নিচে দেখুন) |
| `CardEntry` | কার্ডে ঘটা একটি ঘটনা |
| `AddonCard` | পরিবারের কারও অ্যাড-অন কার্ড (একই লিমিট ও বিল) — দেখুন [fees-limit-addons.md](fees-limit-addons.md) |
| `AddonCap`, `AddonSettle` | অ্যাড-অন কার্ডধারীর ধরন অনুযায়ী মাসিক সীমা; মাসের খরচ ফেরত দেওয়া (ওয়ালেটে যায়) — দেখুন [fees-limit-addons.md](fees-limit-addons.md) |
| `CardCap` | আপনার নিজের ধরন অনুযায়ী মাসিক সীমা, সব কার্ড মিলিয়ে — দেখুন [fees-limit-addons.md](fees-limit-addons.md) |
| `CardSplit` | একটি কেনাকাটার অংশ (ধরন + টাকা), ভাগ করলে মূল অংশসহ সব — দেখুন [split-repeat-summary.md](split-repeat-summary.md) |
| `CardRepeat` | নিয়মিত কেনাকাটা (নেটফ্লিক্স, মোবাইল প্যাকেজ); `CardEntry.repeat` = কোনটি থেকে লেখা — দেখুন [split-repeat-summary.md](split-repeat-summary.md) |
| `CardChange` | কার্ডের ইতিহাস: limit বদল, ব্লক, নতুন কার্ড — দেখুন [looking-after-a-card.md](looking-after-a-card.md) |
| `LoungeVisit` | এয়ারপোর্ট লাউঞ্জে যাওয়া — দেখুন [looking-after-a-card.md](looking-after-a-card.md) |
| `EmiPlan` | কিস্তিতে রূপান্তর (`flat` = ফ্ল্যাট রেট, `new_buy` = গত বিলের পরে কেনা, `close_fee`); ব্যাংকের ইএমআইয়ের শর্ত `CardBank.emi_*`-এ — [emi.md](emi.md) |
| `CardOffer` | কার্ডের অফার — [best-card-and-offers.md](best-card-and-offers.md) |
| `RefundWait` | যে রিফান্ড বা ক্যাশব্যাক আসবে — [refunds-to-come.md](refunds-to-come.md) |
| `CardPaper` | কার্ডের কাগজ: ছবি বা কোথায় আছে — [card-papers.md](card-papers.md) |
| `PlanMonthSaid` | মাসের শুরুতে pay plan কী বলেছিল — [month-review.md](month-review.md) |
| `Merchant`, `MerchantReturn` | merchant (`language`: তাঁর [নিজের ভাষা](../03-personal-finance/language-for-each-person.md)) ও তার ফেরত দেওয়া টাকা (`for_bills`, `for_card`: কোন বিলের জন্য রাখা) |
| `MerchantClaim` | merchant নিজের পেজে যা বলেছেন (চাইলে ছবিসহ), আপনার উত্তরের অপেক্ষায় ([merchant-own-page.md](merchant-own-page.md)) |
| `ChargeCheck` | কোন মাসে, কোন পথে ব্যাংক বা ওয়ালেট আসলে কত কেটেছে — [charge-check.md](charge-check.md) |
| `MfsFees` | মোবাইল ব্যাংকিং ওয়ালেটের সাধারণ চার্জ ও দিনে/মাসে সর্বোচ্চ (Wallet-এর সাথে one-to-one) |
| `MfsLink` | কোন কার্ড কখন কোন ওয়ালেটে যোগ করা হলো (প্রথম ২৪ ঘণ্টার সীমার জন্য) — [moving-money-charges.md](moving-money-charges.md) |
| `MoveFee` | কোন ব্যাংকের (ও কোন ধরনের) কার্ড থেকে কোন ওয়ালেটে, আর ওয়ালেট থেকে বিল / ডেবিট কার্ড / ব্যাংকে পাঠানোর চার্জ — [moving-money-charges.md](moving-money-charges.md) |

### `Card`-এর গুরুত্বপূর্ণ ঘর

| ঘর | অর্থ |
|---|---|
| `limit`, `cash_limit` | ক্রেডিট ও cash সীমা (cash ≤ credit) |
| `statement_day`, `due_day` | বিল ও পরিশোধের দিন (১–৩১) |
| `bill_covers` | `before`: বিল দিনের আগের দিন পর্যন্ত (ডিফল্ট); `day`: বিল দিনসহ |
| `transfer_fee_rate` | bKash/Nagad-এ পাঠানোর সাধারণ fee % — যে ওয়ালেটে `MoveFee` নেই সেখানে |
| `interest_rate` | বার্ষিক সুদ % |
| `min_due_rate`, `min_due_floor` | ন্যূনতম পরিশোধ (ডিফল্ট ৫%, অন্তত ৳৫০০) |
| `late_fee`, `annual_fee`, `annual_fee_month` | ফি |
| `waive_count`, `waive_spend` | annual fee মওকুফের লক্ষ্য |
| `fee_vat`, `opened_on`, `first_year_free`, `waive_window` | ফি-তে VAT, কার্ড পাওয়ার দিন, প্রথম বছর ফ্রি, ব্যাংক কোন ১২ মাস গোনে — [alerts-dates-waiver.md](alerts-dates-waiver.md) |
| `lost_on` | ব্যাংকে ব্লক করা (হারানো/চুরি), নতুন কার্ড না আসা পর্যন্ত — [looking-after-a-card.md](looking-after-a-card.md) |
| `auto_pay_write`, `auto_pay_done` | অটো-ডেবিটের পেমেন্ট নিজে থেকে লেখা; শেষ যে বিলের কাজ হয়েছে — [looking-after-a-card.md](looking-after-a-card.md) |
| `Merchant.cut_from` | কখন থেকে লেখা cut-টা তাঁর এখনকার cut — [lower-cut.md](lower-cut.md) |
| `Merchant.cut_next`, `cut_next_from` | যে cut-এর কথা দিয়েছেন, আর কোন দিন থেকে (দুটোই, বা কোনোটাই না) — [lower-cut.md](lower-cut.md) |
| `Merchant.hold_most` | তাঁর কাছে একসাথে সর্বোচ্চ কত (ফাঁকা = admin-এর সাধারণটা, 0 = সীমা নেই) — [merchant-limit.md](merchant-limit.md) |
| `Merchant.email`, `mail_on`, `mail_sent` | merchant-কে ইমেইলে মনে করানো — [merchants-and-mobile-banking.md](merchants-and-mobile-banking.md) |
| `waive_rule` (`any`/`all`, DB default `all`, নতুন কার্ডের ফর্মে `any`), `waive_min` | দুটো লক্ষ্যের যেকোনো একটি না দুটোই; সবচেয়ে ছোট কেনাকাটা যা গোনা হয় — দেখুন [alerts-dates-waiver.md](alerts-dates-waiver.md) |
| `opening_balance`, `opening_date` | শুরুর দেনা |
| `usd_limit`, `usd_rate`, `usd_opening`, `usd_convert`, `usd_fee_rate` | ডলার অংশ — দেখুন [dollar-part.md](dollar-part.md) |
| `points_per`, `points_value`, `points_opening`, `points_on_qr`, `points_expire_months` | রিওয়ার্ড পয়েন্ট — দেখুন [points-and-statement-check.md](points-and-statement-check.md) |
| `limit_nudged` | শেষ কবে লিমিট বাড়ানোর পরামর্শে "I asked"/"Not now" — দেখুন [fees-limit-addons.md](fees-limit-addons.md) |
| `limit_asked`, `limit_asked_for` | ব্যাংককে লিমিট বাড়াতে কবে বলা হয়েছে, কত; উত্তর এলে খালি হয় — [fees-limit-addons.md](fees-limit-addons.md) |

`CardEntry.offer`, `offer_no`: কেনাকাটাটা কোন অফারে, বা কোনোটায় নয়; দেনা বদলায় না ([best-card-and-offers.md](best-card-and-offers.md))।

`CardEntry.usd`, `CardEntry.usd_rate`: এন্ট্রি ডলারে হলে (`spend`, `charge`, `refund`, `pay`); তখন `amount = usd × usd_rate`।

`CardEntry.category`: কিসের জন্য — ব্যবহারকারীর নিজের `expense.ExpenseCategory` (শুধু লেবেল; কোনো খরচ যোগ করে না; খরচের ক্যাটাগরি merge করলে কার্ডের দিকও সরে — `services.move_category`), `spend` ও `refund`-এ আর তাদের বিদেশি ফিতে। `CardEntry.holder`: কে কার্ড ব্যবহার করেছেন (অ্যাড-অন কার্ড; খালি = আপনি) — `spend`, `merchant`, `refund` আর তাদের বিদেশি ফি। `CardEntry.repeat`: কোন নিয়মিত কেনাকাটা থেকে লেখা ([split-repeat-summary.md](split-repeat-summary.md))। `CardEntry.fee_checked`: সন্দেহের ব্যাংক চার্জ "ঠিক আছে" বা ফেরত পাওয়া। দুটোই [fees-limit-addons.md](fees-limit-addons.md)-এ।

`CardEntry.bazar`, `CardEntry.expense` (OneToOne, CASCADE): বাজার বা খরচ লেখার সময় "Paid with → Card" বাছলে তৈরি হওয়া রেকর্ড — সেখানেই বদলায় ও মোছে, আর খরচ হিসেবে একবারই গোনা হয় ([paid-by-card.md](paid-by-card.md))।

`CardEntry.taken_at`, `back_at`, `back_look`, `back_told`, `back_soon`, `back_missed`: merchant কয়টায় টাকা নিলেন, কবে ফেরত দেবেন, আর মনে করানোর হিসাব; দেনা বা বিল বদলায় না ([merchant-give-back-time.md](merchant-give-back-time.md))।

`CardEntry.disputed_on`, `dispute_ref`, `dispute_closed`, `dispute_result`: ব্যাংককে জানানো ভুল চার্জ; দেনা বা বিল বদলায় না ([looking-after-a-card.md](looking-after-a-card.md))।

`UsdQuota` (`user.usd_quota`, OneToOne): বছরের ডলার কোটা (পাসপোর্টে এনডোর্স করা), সব কার্ড মিলিয়ে — [dollar-part.md](dollar-part.md#বছরের-ডলার-কোটা)।

`UsdMove` (`card.usd_moves`): নিজে রূপান্তর করা কার্ডে টাকা ⇄ ডলার রূপান্তর — দেনা বদলায় না, শুধু লিমিটের দুই অংশ ([dollar-part.md](dollar-part.md#নিজে-রূপান্তর-করা-কার্ড-bdt--usd))।

`PointsMove` (`card.points_moves`): পয়েন্ট ব্যবহার / বোনাস / ব্যাংকের সাথে মেলানো; বিলে ক্রেডিট হলে `credit` → সেই `refund` এন্ট্রি (CASCADE: refund মুছলে এটাও যায়)। `BillCheck` (`card.bill_checks`): একটা বিলের সাথে ব্যাংকের স্টেটমেন্টের অঙ্ক — [points-and-statement-check.md](points-and-statement-check.md)।

## এন্ট্রির ধরন (`EntryKind`) ও দেনায় প্রভাব

| kind | অর্থ | কার্ডের দেনা | ওয়ালেট |
|---|---|---|---|
| `cash` | ওয়ালেটে টাকা তোলা | + (amount + fee) | + amount |
| `merchant` | merchant-এর মাধ্যমে cash | + amount (merchant-এর cut কার্ডে যোগ হয় না) | — |
| `spend` | কেনাকাটা | + amount | — |
| `charge` | ব্যাংক চার্জ (`interest`, `late`, `annual`, `vat`, `foreign` = বিদেশি কেনাকাটার ফি, `other`) | + amount | — |
| `pay` | বিল পরিশোধ | − amount | − (amount + fee) |
| `refund` | ফেরত/cashback | − amount | — |
| `adjust` | সংশোধন (চিহ্নসহ) | ± amount | — |

`CardEntry.debt` property এই নিয়মটি ধরে রাখে।

## বিল পরিশোধের পথ (`PayRoute`)

| route | অর্থ | fee কোথায় |
|---|---|---|
| `direct` | ব্যাংক বা নগদ থেকে | নেই |
| `mfs_bill` | bKash/Nagad bill pay | ওয়ালেট থেকে |
| `mfs_bank` | মোবাইল ব্যাংকিং → ব্যাংক অ্যাকাউন্ট → কার্ড | ওয়ালেট থেকে |
| `mfs_debit` | মোবাইল ব্যাংকিং → ডেবিট কার্ড → কার্ড | ওয়ালেট থেকে |
| `card` | অন্য ক্রেডিট কার্ড থেকে | **অন্য কার্ডে** amount + fee যোগ হয় |
| `merchant` | merchant দিয়ে দিল | নেই; merchant-এর পাওনা কমে |

ওয়ালেট mobile না হলে route স্বয়ংক্রিয়ভাবে `direct`।

## Form যাচাই (`EntryForm`)

- amount > 0; ভবিষ্যৎ তারিখ নয়।
- fee ফাঁকা থাকলে `amount × fee_rate / 100`।
- কার্ড নিজের বিল নিজে দিতে পারে না।
- merchant-এর cut amount-এর বেশি নয়।
- `cash`, `merchant`, `spend` এবং অন্য কার্ডে বিল — সবখানে limit যাচাই।
- ডলারে (`currency=usd`): `amount` হিসাব হয় `usd × usd_rate` থেকে (রেট ফাঁকা থাকলে কার্ডের রেট); ডলারে `spend` হলে ডলার লিমিটও যাচাই (`over_usd`)।
- Merchant এন্ট্রিতে "তারপর কী হলো" (`then`): পরে / কার্ড বিল দিল / টাকা ফেরত দিল — একবারেই দ্বিতীয় রেকর্ড তৈরি হয়, merchant যত দেনা তার বেশি নেওয়া যায় না।
- Merchant এন্ট্রিতে ফেরতের দিন ও সময় (`back_day`, `back_time`, `_back_clean`): টাকা নেওয়ার আগের, পেরিয়ে যাওয়া বা এক বছরের বেশি দূরের সময় মানা হয় না।

## "ব্যাংকের সাথে মেলান" (`<pk>/correct/`)

আসল দেনা লিখলে পার্থক্য `adjust` এন্ট্রি হয়।

## ডিলিট

- কার্ড: সব এন্ট্রি ও EMI-সহ Recently deleted।
- Merchant: তার ফেরত-রেকর্ড যায়; কার্ডের পেমেন্ট থাকে।
- মোবাইল ব্যাংকিং ওয়ালেট: কার্ড রেকর্ড থাকে, ওয়ালেট ফাঁকা হয়।
- Bank/network: কোনো কার্ডে ব্যবহৃত হলে মোছা যায় না, hide করুন।

## রেকর্ড পাতা (`cards/records/`)

সব কার্ডের সব এন্ট্রি; ফিল্টার card, kind, wallet, তারিখ, শব্দ, টাকা/ডলার (`?cur=usd|bdt` — chip "All · ৳ Taka · $ Dollars", ডলারে এ মাসের মোট; দেখুন [dollar-part.md](dollar-part.md)); প্রতি পাতায় ৪০; মোট তোলা / কেনা / পরিশোধ / খরচ। কোনো কার্ড বাছলে সে কার্ড দিয়ে অন্য কার্ডের যে বিল দেওয়া হয়েছে তা "তোলা টাকা" হিসেবে গোনা হয়।

`?category=<id>` ফিল্টারে সেই ধরনের অংশ থাকা ভাগ করা কেনাকাটাও আসে (মোটে পুরো কেনাকাটার টাকা); ফিল্টারের ধরনের তালিকায় অংশের ধরনও। ভাগ করা কেনাকাটার সারিতে অংশগুলোর ধরন, নিয়মিত কেনাকাটা থেকে লেখা হলে "every month" ট্যাগ — দেখুন [split-repeat-summary.md](split-repeat-summary.md)।

## ব্যাংকের অভিযোগের ইমেইল (`CardBank.email`)

EmailField, ফাঁকা হতে পারে, migration `cards/0029_bank_email` (শুধু AddField)। `/cards/lists/`-এ ব্যাংকের পাশে যোগ/বদলানো হয়; ভুল ঠিকানা হলে কিছু বদলায় না। [অভিযোগের চিঠি](looking-after-a-card.md) এই ঠিকানায় খোলে।

## ব্যাংকের কাস্টমার কেয়ার নম্বর (`CardBank.hotline`)

অ্যাপ অনেক জায়গায় "ব্যাংকে কল করুন" বলে। নম্বরটা একবার রাখলে সেখানে এক ট্যাপের "Call UCB" (`tel:`) বোতাম দেখায়।

- ঘর: `CardBank.hotline` (CharField ৩০, ফাঁকা হতে পারে), migration `cards/0023_bank_hotline` (শুধু AddField)। `CardBank.tel` = `tel:`-এর জন্য শুধু অঙ্ক, শুরুর `+` থাকলে রাখে; বাংলা অঙ্ক (১৬২৩৬) ইংরেজিতে বদলায়।
- রাখা/বদলানো: **Banks & card types** পাতা (`cards/lists/`, `views.lists_view`)। ব্যাংক যোগ করার সময় পাশে ঐচ্ছিক নম্বরের ঘর; প্রতিটি ব্যাংকের সারিতে "16419 · Call" chip, না থাকলে "+ Add the customer care number" (চাপলে নাম ও নম্বরের ফর্ম খোলে)। Edit ফর্মে নাম আর নম্বর একসাথে (`action=rename`, `hotline`)। শুধু ব্যাংকের তালিকায় `hotline` পড়া হয়, card type-এ নয়।
- `#bank-<pk>` দিয়ে খুললে সেই ব্যাংকের ফর্ম খোলা অবস্থায় আসে ও নম্বরের ঘরে focus যায়। `?next=` থাকলে (নিরাপদ, `_next`/`back_to`) save-এর পর সেখানে ফেরে; নইলে `cards/lists/#bank-<pk>`।
- বার্তা: "Saved UCB's number: 16419. “Call now” buttons use it." / "Removed UCB's number." / কিছু না বদলালে "Nothing changed."
- বোতাম: [_call_bank.html](../../apps/cards/templates/cards/_call_bank.html) (`c` = কার্ড; ঐচ্ছিক `tone`, `here`)। নম্বর থাকলে "Call UCB 16419"; ব্যাংক আছে কিন্তু নম্বর নেই — "Save UCB's customer care number — then call with one tap" (lists পাতায়, ফিরে আসার `next`সহ); ব্যাংকই বাছা নেই — কার্ড এডিটে যাওয়ার লিংক।
- যেখানে দেখায়: ডলার বিল ঠিক করার "Call your bank" কার্ড (`_usd_fix.html`, ধাপ ১); লিমিট বাড়ানোর পরামর্শ (`_limit_nudge.html`; নম্বর না থাকলে নিচে রাখার লিংক); ভুল চার্জের সতর্কতা (`_fee_flags.html`, নম্বর থাকলে); কার্ডের পাতার header-এ "Call UCB" (ফোনে শুধু আইকন, `aria-label` সহ); কার্ডের Details-এ "Customer care" সারি (নম্বর ও "Change", না থাকলে রাখার লিংক)।
- Backup / CSV: নতুন ঘর বিদ্যমান মডেলে, তাই backup coverage test নিজেই ধরে; পুরনো backup-এ ফাঁকা বসে।

## আগের মতোই? — এক ট্যাপে আবার (৩১ ডিসেম্বর ২০২৬)

কোড: [again.py](../../apps/cards/again.py)। মার্চেন্ট, কেনাকাটা ও কার্ড থেকে bKash/Nagad-এর ফর্মের ওপরে সর্বোচ্চ ৪টা কার্ড: গত ৬০ দিনে যা বারবার লিখেছেন (বেশিবার আগে, সমান হলে নতুনটা আগে)। চাপ দিলে `?copy=<id>` দিয়ে ফর্ম ভরে, তারিখ আজকের। **কিছু সেভ হয় না**, সেভের সময় লিমিট আগের মতোই দেখা হয়।

- একই ধরা হয়: কার্ড, মার্চেন্ট/ওয়ালেট, পথ, ধরন, টাকা (কেনাকাটায় নোটও)। নোট বা ধরন ছাড়া কেনাকাটা দেখায় না।
- বাদ: নিজে থেকে লেখা (repeat), বাজার/খরচের সাথে বাঁধা রেকর্ড, বন্ধ বা হারানো কার্ড, বন্ধ মার্চেন্ট/ওয়ালেট।
- ফর্ম অন্য কোথাও থেকে ভরে এলে (প্ল্যান, SMS, Check) দেখায় না। এক কার্ডের ফর্মে শুধু সেই কার্ডের।
- `?copy=` করা রেকর্ডে শতাংশ না থাকলে মার্চেন্টের এখনকার cut বসে।

Test: [test_again.py](../../apps/cards/tests/test_again.py)
