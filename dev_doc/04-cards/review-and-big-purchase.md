# বছরের কার্ড হিসাব-নিকাশ ও বড় কেনাকাটায় কোন কার্ড

দুটো ফিচার। কোনো নতুন মডেল বা migration নেই — সবকিছু আগের ডেটা থেকে হিসাব হয়।

## ১. কার্ডের হিসাব-নিকাশ (Card review)

URL: `/cards/review/?year=2026` (`card_review`) → `cards/review.html`। কোড: [review.py](../../apps/cards/review.py)।

এক ক্যালেন্ডার বছর (চলতি বছর হলে আজ পর্যন্ত)। প্রতিটা কার্ডে কত খরচ হলো (ফি আর সুদ), পয়েন্টে কী ফেরত দিল, বিল কীভাবে শোধ হলো, আর সাদা ভাষায় রাখার মতো কিনা ও কীভাবে খরচ কমবে।

**জানুয়ারিতে** ঠিকানায় বছর না থাকলে আগের বছর খোলে, যদি তাতে কিছু থাকে (`review.first_shown`)। Family, Ways, merchant-দের report card ও "The year on one page"-এও তাই।

**শেষ ১৮০ দিনে ব্যবহার করা কার্ড** (`LATELY`, `CardYear.lately`) বছরের শুরুতে "Not used yet" দেখায়; বন্ধ করার পরামর্শ দেয় না, `Review.idle`-এও পড়ে না।

### হিসাব (`review.review(user, year, today)` → `Review`)

প্রতিটা কার্ডের জন্য `CardYear`:

| ঘর | কোথা থেকে |
|---|---|
| `spent`, `buys` | বছরের `spend` এন্ট্রি, বাদ `refund` (পয়েন্টে নেওয়া বিল ক্রেডিট বাদে); ০-এর নিচে নয় |
| `cash` | `cash` (bKash/Nagad) + `merchant` (merchant-এর মাধ্যমে নগদ) |
| `costs` | `services.costs(state.events, ১ জানু, শেষ দিন)` — সুদ, দেরির ফি, বার্ষিক ফি, ভ্যাট, বিদেশি ফি, EMI-র সুদ ও ফি, merchant-এর কাটা, bKash ফি, ডলার রেটের পার্থক্য |
| `points` | বছরের এন্ট্রির `earns_points` |
| `back` | `points × points_value` (মূল্য বসানো না থাকলে ০) |
| `points_gone` | `points_state().gone` — যে lot-এর শেষ দিন এই বছরে পড়েছে |
| `on_time`, `not_on_time` | যে বিলের শেষ তারিখ এই বছরে: `paid` = সময়মতো; `late`/`partial`/`missed` = নয় (খোলা, এখনো তারিখ আসেনি এমন বিল গোনা হয় না) |
| `waiver` | চলতি বছর আর চালু কার্ড হলে `services.waiver()` |
| `family` | কেনার মধ্যে প্রতিটি অ্যাড-অন কার্ডধারীর অংশ (নাম → কেনা − ফেরত) — পাতায় "Of what was spent: Rina ৳X" |
| `use`, `target` | সুস্থ ব্যবহার: বছরের প্রতিটি বিল (বিলের দিন এই বছরে) লিমিটের কত % দেখিয়েছে (`services.UseBill`; আজকের লিমিট ও কার্ডের আজকের সীমা দিয়ে), আর কার্ডের সীমা। লিমিট না থাকলে ফাঁকা |
| `flagged` | এই বছরের ভুল হতে পারে এমন ব্যাংক চার্জ (`watch.fee_flags`) — দেখুন [fees-limit-addons.md](fees-limit-addons.md) |

- `net = back − cost`।
- `verdict` → (key, কথা, tone):
  - `idle`: "Not used"।
  - `late`: "Bills not paid on time" (warn) — সময়মতো শোধ না হওয়া বিল আছে আর ফেরত ≥ খরচ। কারণ: সুদ লেখা না হলে খরচে আসে না, তাই এমন কার্ডকে "ভালো" বলা যাবে না।
  - `free`: "Cost you nothing"।
  - `pays`: "Gave back more than it cost"।
  - `costs`: "Cost you ৳X" — সুদ বা দেরির ফি থাকলে critical, নইলে warn।
- সাজানো: `costs` আগে, তারপর `late`, `idle`, `pays`, `free`; একই ধরনে বেশি খরচ আগে।
- কোন কার্ড আসে: সেই বছরে কোনো ঘটনা বা বিল আছে, অথবা চলতি বছরে চালু কার্ড। বন্ধ, কাজ নেই এমন কার্ড বাদ।
- `Review`-এ মোট `spent`, `cash`, `cost`, `interest`, `back`, `net`; `best` (একাধিক ব্যবহৃত কার্ড থাকলে সবচেয়ে ভালো `net`); `worst` (সবচেয়ে কম `net`, যদি ০-এর নিচে আর একাধিক কার্ড থাকে); `idle`।
- সুস্থ ব্যবহার: `CardYear.use_avg` (বিলগুলোর গড় %), `use_ok` (সীমার মধ্যে কয়টা), `use_tone`, `use_months` (জানু–ডিসে, প্রতি মাসের বিল বা `None`), `use_scale` / `use_line` (strip-এর উচ্চতা: সবচেয়ে বড় বিল ও সীমার দ্বিগুণের ১০% ওপরে)। `Review.use_cards` (বিল আছে এমন কার্ড, কম গড় আগে), `use_bills`, `use_ok`, `use_avg`, `use_tone`, `use_best` (একাধিক থাকলে সবচেয়ে কম রাখা কার্ড)।
- `years(user, today)`: প্রথম এন্ট্রির বছর থেকে চলতি বছর, নতুনটা আগে। তালিকার বাইরের বা ভুল `?year=` → চলতি বছর।

### টিপস (`_tips`) — যেটা থাকলে

এই ক্রমে:

0. ভুল হতে পারে এমন ব্যাংক চার্জ (`flagged`) → কার্ডের পাতা (সবার আগে)।
1. সুদ → পরিশোধ পরিকল্পনার লিংক।
2. দেরির ফি → ইমেইল সতর্কতার লিংক।
3. বার্ষিক ফি কাটা হয়েছে:
   - লক্ষ্য দেওয়া থাকলে ও পূরণ না হলে → নিচে লক্ষ্যের বার;
   - লক্ষ্য না থাকলে → "ব্যাংকে ফোন করে ফেরত চান" + কার্ড এডিটের annual fee অংশ।
4. নগদ তোলার ফি ও merchant-এর কাটা।
5. ডলার কেনার ফি।
6. চলে যাওয়া পয়েন্ট।
7. সময়মতো শোধ না হওয়া বিল।
8. ব্যবহার না হওয়া কার্ড:
   - বার্ষিক ফি থাকলে → মওকুফ চাওয়া বা কার্ড বন্ধ;
   - না থাকলে → "রাখতে খরচ নেই"।
9. খরচ হয়েছে কিন্তু পয়েন্টের নিয়ম বসানো নেই → কার্ড এডিটের points অংশ।
10. বিলের গড় ব্যবহার কার্ডের সীমার বেশি → "Its bills averaged 45% of the limit — over your 30%. Paying some before each bill day…" + কার্ডের পাতা `#use`। নইলে ৩+ বিল সবগুলো সীমার মধ্যে → "Every bill stayed under your 30% of the limit — just what lenders like to see."।
11. সব বিল সময়মতো, সুদ নেই → "Well done!"।

### পাতা

- উপরে hero অংশ। tone: লাল (সুদ থাকলে), হলুদ (খরচ বেশি বা সময়মতো শোধ না হওয়া বিল থাকলে), নইলে সবুজ। এতে থাকে:
  - মোট খরচ বা নিট ফেরত;
  - খরচ, নগদ, সুদ, পয়েন্টে ফেরত;
  - `Review.not_on_time` থাকলে সতর্কতা: "N bills weren't paid in full by their date — interest may be coming on them."।
- hero-র পরে "2026: paying the cards off" (`#journey`, `plan.year_journey`) — বছরের শুরু ও শেষের দেনা, নিজের টাকা, merchant-দের cut, ফি, চার্জ, মাসে মাসে বার, সাফল্য। বিস্তারিত: [pay-plan-and-check.md](pay-plan-and-check.md)-এর "আপনার বছর"।
- "Best card this year" / "Cost you the most" / "Not used" chip — কার্ডে নিয়ে যায় (`#rv-<pk>`)।
- **"Healthy card use this year"** (`#rv-use`, [_review_use.html](../../apps/cards/templates/cards/_review_use.html), লিমিটওয়ালা কার্ডের বিল থাকলে): গোল ring-এ কত % বিল সুস্থ, "11 of your 12 bills stayed under their level", গড় আর সবচেয়ে কম রাখা কার্ড। প্রতিটি কার্ডে জানু–ডিসের ১২ ঘরের ছোট কলাম-strip (সবুজ = সীমার মধ্যে, হলুদ = বাইরে, ধূসর = বিল নেই; সীমার ড্যাশ দাগ; hover/focus-এ "Bill of 5 Mar: ৳X — 50% of the limit"), ডানে "avg 24%" আর "5/6 under 30%"। নিচে রঙের চাবি। ফোনে strip নিচের সারিতে যায়।
- প্রতিটা কার্ডে:
  - রঙের বিন্দু, verdict badge;
  - চারটা অঙ্ক;
  - "X of Y bills paid in full on time"-এর meter;
  - "N of M bills under 30% of the limit · avg 24%" আর সীমার দাগসহ meter (`use` থাকলে);
  - "What it cost, line by line" (`_costs.html`, ভাঁজ করা);
  - annual fee লক্ষ্য (`_waiver.html`);
  - টিপস।
- বছর বদলানোর seg (সর্বোচ্চ ৪টি বছর)।
- কোথা থেকে আসা যায়:
  - ড্যাশবোর্ডের "What the cards cost you"-এর নিচে "Card review" লিংক;
  - গাইড ("Which of my cards are worth keeping?");
  - জানুয়ারির সতর্কতা।

### জানুয়ারির সতর্কতা

১–১৫ জানুয়ারি, যদি আগের বছরের ১ ডিসেম্বর বা তার আগের কোনো এন্ট্রি থাকে:
- লেখা: "Your 2026 card review is ready" (info, ইমেইলসহ)। বর্ণনার শুরুতে বছরের এক লাইন (`alerts.year_line`), যেমন "2026 on your cards: ৳2,13,198 paid off, ৳3,198 to merchants, 4 wins." (দেনা না কমলে নিজের টাকা বা "more owed than in January")।
- key: `review:<আগের বছর>` — বছরে একবার।
- বোতাম: "See the review"।

## ২. বড় কেনাকাটায় কোন কার্ড

### `services.wait_tip(card, today)`

যে বিলে আজকের কেনাকাটা যায়, তার শেষ দিনের (`cutoff`) পরদিন কিনলে সেটা পরের বিলে যায় — শোধে প্রায় এক মাস বেশি। সেই দিন `WAIT_DAYS` (৭) দিনের মধ্যে হলে ফেরত দেয় `{on, due, days, more}`:

| ঘর | অর্থ |
|---|---|
| `on` | কোন দিন কিনবেন |
| `due` | তখন শোধের শেষ দিন |
| `days` | কত দিন অপেক্ষা |
| `more` | শোধে কত দিন বেশি |

`bill_covers` মানে: `before` কার্ডে বিল দিনেই কেনা যায়, `day` কার্ডে বিল দিনের পরদিন থেকে।

### `UseToday`

- নতুন ঘর `wait` (উপরের মতো)।
- `js()`: পাতার জন্য `{id, name, days, due, free, late, wait}`।
- **`late` এখন আরও সঠিক**: আগে শুধু সবচেয়ে নতুন খোলা বিল overdue হলে `late` হতো। এখন শেষ তারিখ পার হওয়া সর্বশেষ বিল (`days < 0`, শূন্য নয়) পুরো শোধ না হলেও `late`। কারণ নতুন বিল খোলা থাকলেও পুরোনো বকেয়া থাকলে ব্যাংক সুদ নেয়, নতুন কেনাকাটাতেও।

### ড্যাশবোর্ড: "Which card to use today?"

`buyPick` Alpine, ডেটা `buy_js`। ১টা কার্ড হলেও দেখায়, শিরোনাম তখন "Using your card today"।

- "Planning a big purchase? Type its price:" ঘরে দাম লিখলে:
  - যে কার্ডে জায়গা নেই সেটা ঝাপসা হয়, লেখা "No room for it — ৳X free";
  - জায়গা আছে আর `late` নয় এমন প্রথম কার্ড (সবচেয়ে বেশি দিন) পায় "Best for this" badge;
  - কোনোটাতেই না ধরলে: নগদে কিছুটা বা দুই কার্ডে ভাগ — লিমিট না পেরিয়ে;
  - ৳২০,০০০ বা বেশি হলে: 0% EMI চাওয়ার পরামর্শ + "Record an EMI"।
- প্রতিটা কার্ডে `wait` থাকলে (আর `late` না হলে): "Can it wait 3 days? Buy on 6 Jan and pay by 25 Feb — 30 more days."

### কেনার ফর্ম

নতুন `spend`, টাকায়, তারিখ আজ। ডেটা `guide.buy` (প্রতি কার্ডে `js()`) আর `guide.today`। তারিখের ঘর Alpine পড়ে।

- "Pay it back by 25 Jan — 42 days from today."
- কার্ড `late` হলে লাল সতর্কতা: কেনার দিন থেকেই সুদ লাগতে পারে।
- `wait` থাকলে: "Not paid yet? Buy on … and pay by … — N more days."
- "More time to pay on" (`.fx-pick`), সর্বোচ্চ ২টি কার্ড।
  - কোন কার্ড আসে: জায়গা আছে, `late` নয়।
  - কখন দেখায়:
    - এখনকার কার্ডে না ধরলে (বা `late` হলে) — "pay by … · N days to pay";
    - নইলে শুধু যে কার্ড অন্তত ৭ দিন বেশি দেয় — "pay by … · N more days"।
  - "Use it" চাপলে কার্ড বদলায়।
- ৳২০,০০০ বা বেশি হলে EMI-র পরামর্শ।
- শুধু পরামর্শ — limit guard আগের মতোই সার্ভারে।

## টেস্ট

[apps/cards/tests/test_review_and_big_purchase.py](../../apps/cards/tests/test_review_and_big_purchase.py)

পুরো বছরের খরচ, merchant আর কী বদলাবেন, সব একসাথে: [year-on-one-page.md](year-on-one-page.md)। জানুয়ারির সতর্কতা ওই পাতায় নেয়।
