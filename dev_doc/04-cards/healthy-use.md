# কার্ডের সুস্থ ব্যবহার (credit utilization)

ব্যাংক প্রতি মাসে **বিলের দিনে (statement day)** কার্ডে যত দেনা থাকে, সেটা জানায়। লিমিটের বড় অংশ দেনা থাকলে credit score খারাপ হতে পারে, আর পরে লোন বা বড় লিমিট পাওয়া কঠিন হয়। সাধারণ পরামর্শ: **৩০%-এর নিচে ভালো, ১০%-এর নিচে খুব ভালো।**

এই feature প্রতিটি কার্ডে কতটা ব্যবহার হচ্ছে দেখায়, আর সীমার বেশি হলে **বিলের দিনের আগে** কত টাকা দিলে আবার নিচে নামবে, তা মনে করায়।

> মূল কথা: শুধু শেষ তারিখের (pay-by day) মধ্যে দিলে চলে না। শেষ তারিখ আসে বিল তৈরির পরে, আর ব্যাংক বিলের দিনের অঙ্কটাই জানায়। তাই মনে করানো হয় বিলের দিনের আগে।

## কোথায় ঠিক হয় (পুরোপুরি dynamic)

| কী | কোথায় | মান |
|---|---|---|
| প্রতিটি কার্ডের নিজের সীমা | কার্ড এডিট → "Healthy use" অংশ → `Card.use_target` (১–১০০%) | ফাঁকা = সাইটের সাধারণ মান |
| সেই কার্ডে মনে করানো চালু/বন্ধ | একই অংশ → `Card.use_alerts` | চালু |
| সাইটের সাধারণ মান | admin: Email & background jobs → **Credit card use** (`#carduse`) → `ServerSettings.card_use_target` | ৩০ |
| বিলের দিনের কত দিন আগে মনে করানো | একই জায়গা → `ServerSettings.card_use_days` (১, ২, ৩, ৫, ৭, ১০, ১৪) | ৫ |

কার্ডের ফর্মে ঘরটা ফাঁকা থাকলে placeholder-এ সাধারণ মান দেখায়। লিমিট লেখা থাকলে নিচে একটা ছোট meter আর লাইন থাকে: "Healthy: owe up to ৳30,000 of the ৳1,00,000 limit on the bill day." টাইপ করার সাথে সাথে এটা বদলায়।

## হিসাব ([services.py](../../apps/cards/services.py))

`card_state()` এখন `CardState.target` (কার্ডের নিজের মান, নইলে `use_default()` = admin-এর মান) আর `day` রাখে। `states()` সাধারণ মান একবারই পড়ে, তারপর প্রতিটি কার্ডে দেয়।

| মান | অর্থ |
|---|---|
| `target_amount` | limit × target ÷ ১০০ — এর বেশি দেনা মানে সীমার বাইরে |
| `coming` | বিলের দিনের আগে আরও যে নিয়মিত কেনাকাটা কাটবে: `[repeats.Coming(rep, day, amount)]` (নিচে দেখুন) |
| `coming_sum`, `bill_day_used`, `bill_day_pct` | তাদের যোগফল; `used + coming_sum` = বিলের দিনে কত দেখাবে; তার % (সীমার বাইরে হলে উপরে গোল) |
| `coming_pushes` | এখন সীমার মধ্যে, কিন্তু আসন্ন নিয়মিত কেনাকাটা বিলটাকে সীমার বাইরে নেবে |
| `use_room` | সীমার মধ্যে থেকে আর কত ব্যবহার করা যায় — আসন্ন নিয়মিত কেনাকাটা বাদ দিয়ে (বাইরে হলে ০) |
| `to_healthy` | বিলের দিনের আগে কত দিলে সীমায় ফেরে — আসন্ন নিয়মিত কেনাকাটাসহ। পরের ৳১০০-এ উপরে গোল করা, তবে এখনকার দেনার বেশি নয় |
| `use_pct` | ব্যবহারের %। সীমার বাইরে হলে উপরে গোল, নইলে নিচে (৩০.৪% দেখায় "31%", যাতে "30%" ঠিক আছে মনে না হয়) |
| `healthy_after` | `to_healthy` দিলে বিলের দিনে কত % হবে (আসন্ন নিয়মিত কেনাকাটাসহ) |
| `use_level` | `great` (≤১০%, যখন সীমা ১০-এর বেশি) · `healthy` (≤ সীমা) · `high` · `very_high` (limit পার, বা `max(70, সীমা)`%-এর বেশি) |
| `use_tone` | great/healthy → good, high → warn, very_high → critical |
| `use_nudge` | মনে করানোর মতো কিনা: সীমার বাইরে, কার্ড চালু, মনে করানো চালু, limit পার নয় (তার নিজের কড়া সতর্কতা আছে)। তবে খোলা বিল পুরো দিলেই যদি সীমায় ফেরে, তাহলে না, কারণ বিলের নিজের মনে করানো সেটাই বলে আর তার শেষ তারিখ পরের বিলের দিনের আগে |
| `bill_in` | পরের বিলের দিন আর কত দিন পরে |

`used` = দেনা (EMI-র বাকি সহ) + ডলারের জন্য আলাদা রাখা টাকা — limit-এর হিসাবে যা ধরা হয়।

অন্যান্য:

- `use_history(st, n=6)` → `UseHistory(bills, streak, target)`: শেষ ৬টি বিলের `closing ÷ limit` (`UseBill.pct`, `ok`), আর সবচেয়ে নতুন থেকে টানা কতগুলো সীমার মধ্যে (`streak`)।
- `use_total(states)` → `UseTotal`: চালু ও লিমিটওয়ালা সব কার্ড একসাথে। `pct`; `target` (প্রতিটি কার্ডের সীমা, তার লিমিট দিয়ে ভারিত); `tone`; `room`; `over` (সীমার বাইরের কার্ড); `to_healthy` (তাদের যোগফল)। সাজানো থাকে: বাইরেরগুলো আগে, তারপর বেশি ব্যবহৃত।
- `use_due(states, today, days)`: `use_nudge` আর বিলের দিন `days` দিনের মধ্যে — ঘণ্টার bell এটা ব্যবহার করে।

## কোথায় দেখায়

| জায়গা | কী |
|---|---|
| কার্ডের ছবি (`_card.html`) | meter-এ সীমার জায়গায় সাদা দাগ। সীমার বাইরে গেলে ভরাট অংশ হলুদ, খুব বেশি হলে লাল |
| কার্ডের পাতা → Overview → **How much of the limit you're using** (`_use_panel.html`, `#use`) | বড় % আর ব্যাজ (Excellent / Healthy / Above your 30% / Very high), "৳X of ৳Y used", "Healthy: up to ৳Z (30%)", মার্কসহ meter। সীমার বাইরে: "Pay ৳X before Mon, 5 Jan · in 4 days", কত % হবে, "Pay ৳X" আর "Pay the whole bill" বোতাম। ভেতরে: "You can use ৳X more…"। শেষ বিলগুলোর কলাম-চার্ট (সীমার দাগ কাটা, প্রতিটিতে % আর tooltip), "4 bills in a row under 30%"। "Why does this matter?" ভাঁজ করা ব্যাখ্যা। নিচে "Your level: 30% (the usual) · reminders on · Change" |
| কার্ড ড্যাশবোর্ড → hero | সব কার্ডের meter-এ সম্মিলিত সীমার দাগ, "healthy — under 25%" (কোনো কার্ড নিজের সীমার বাইরে থাকলে সঙ্গে "· 1 card over its level") বা মোটই বাইরে হলে "over the healthy 25%" (`#use` লিংক) |
| কার্ড ড্যাশবোর্ড → **Healthy card use** (`_use_cards.html`) | প্রতিটি কার্ডে ছোট meter, %, "Pay ৳X before 5 Jan" বা "৳X more and still under 30%"; উপরে "2 cards over" / "All healthy"; নিচে সব কার্ডের মোট |
| "Which card to use today?" | দাম লিখলে প্রতিটি কার্ডে লেখা থাকে "Then 34% used — over its healthy 30%" বা "…still healthy"। "Best" ব্যাজ আগে সেই কার্ড পায় যেটা সীমার মধ্যে থাকে, তারপর যেটায় শুধু জায়গা আছে। সারিতে "42% used — over its 30%" |
| "My cards" তালিকা | "Limit ৳X · 42% used (over your 30%)" — tone রঙে |
| কেনা / cash / merchant ফর্ম | কার্ড বাছার পর: "After this: 34% of the limit used — over your 30%. Pay ৳X before the bill day, 5 Jan, to bring it back under." (limit পার হলে এটা দেখায় না; তখন limit-এর সতর্কতা দেখায়) |
| বিল পরিশোধ ফর্ম | "After this payment: 18% … under your 30% for the bill of 5 Jan" বা "still over … ৳X more before 5 Jan brings it under."। সীমার বাইরে থাকলে অঙ্কের নিচে একটা দ্রুত বোতাম: **"Down to 30% ৳32,300"** — চাপলে ঠিক ততটা বসে যায় |
| AI সহকারী ([ai.py](../../apps/cards/ai.py) `facts`) | প্রতিটি কার্ডের লাইনের শেষে "· 47% used, over its healthy 30% — pay ৳32,300 before 23 Dec to get under" বা "· 13% used, healthy (under 20%)" — যাতে "৩০%-এর নিচে নামাতে কত দেব?" প্রশ্নের উত্তর অ্যাপের হিসাবেই হয় |

## বিলের দিনের আগে আসা নিয়মিত কেনাকাটা

নেটফ্লিক্স, মোবাইল প্যাকেজের মতো নিয়মিত কেনাকাটা (`CardRepeat`) যদি পরের বিল বন্ধ হওয়ার আগে কাটে, তাহলে সেটাও বিলের দিনের অঙ্কে থাকবে। তাই "কত দিতে হবে"-র হিসাবে এগুলো ধরা হয়।

- [repeats.py](../../apps/cards/repeats.py) → `before_bill(card, today, end, reps=None)` → `[Coming]`। `end` = `cutoff(card, next_bill)`, মানে পরের বিলের শেষ দিন।
- ধরা হয় না: যেটা আগেই লেখা হয়ে গেছে (`last_made` ≥ সেই দিন), missed (`missed_on`), বন্ধ (`is_active` false), থামানোর তারিখের পরেরটা (`until`), বিরতির মধ্যেরটা (`last_made` বিরতির পরে সরানো থাকে)। ডলারের হলে কার্ডের রেট ও ব্যাংকের ফি দিয়ে টাকায় (`taka()`)।
- `CardState.coming` lazy: প্রথমবার চাইলে পড়ে। `states()` সব কার্ডের repeats একটা query-তে পড়ে `st.reps`-এ দিয়ে রাখে।
- কার্ডের পাতা (`_use_panel.html`): meter-এ ডোরাকাটা অংশ (`_use_meter.html` → `soon`, `.use-soon`) — আসন্নগুলো বিলের দিনে কতটা যোগ করবে। নিচে তালিকা: "Repeating purchases still to come before the bill of 24 Dec" — নাম, দিন, অঙ্ক — আর "With these ৳1,999, the bill shows about 31% — over your 30%" বা "— still healthy"। এখন সীমায় থেকেও আসন্নগুলোর জন্য বাইরে গেলে to-do বলে "It's under your 30% now, but the repeating purchases above would take the bill over it."
- ড্যাশবোর্ডের Healthy card use সারিতে একই ডোরাকাটা meter, আর "repeating purchases take it over 30%"।
- কেনা ও পরিশোধ ফর্ম: `guide.health[card].coming`। JS `useCalc` বিলের দিনের হিসাবে `over` ঠিক করে; এখন সীমায় থেকে শুধু আসন্নগুলোর জন্য বাইরে গেলে আলাদা লাইন: "After this: 29% of the limit used — with ৳1,999 of repeating purchases still to come, the bill of 24 Dec would be over your 30%. Pay ৳1,300 before then."
- মনে করানো (`use_words` → `bd`, `coming`; `coming_words()`, `coming_line()`): "It's under 30% now, but with Netflix ৳1,200 on 22 Dec still to come, the bill would show about 31%." early সতর্কতার শিরোনাম তখন "City Amex's next bill will be over your 30%"। Bell-এর লেখাতেও একই বাক্য যোগ হয়।
- AI facts: "(repeating purchases still to come before that bill: Netflix ৳1,200 on 22 Dec — the bill would show about 31%)"।

## Pay plan-এ বিল-দিন

বিস্তারিত: [Pay plan](pay-plan-and-check.md) → "বিল-দিনে সুস্থ রাখা"। সংক্ষেপে: plan-এর প্রতিটি আসন্ন বিল বলে তার বিলের দিনে লিমিটের কত % দেখাবে। চালু করলে নিজের টাকার একটা অংশ বিলের দিনের আগে যায়, আর অন্য কার্ড আগে তাদের সীমা পর্যন্ত ব্যবহার হয়।

## বছরের হিসাব-নিকাশে প্রবণতা

বিস্তারিত: [Card review](review-and-big-purchase.md) → "সুস্থ ব্যবহার"। প্রতিটি কার্ডের বছরের প্রতিটি বিল লিমিটের কত %, গড়, কয়টা সীমার মধ্যে।

## মনে করানো

[alerts.py](../../apps/cards/alerts.py) → `use_alert()`। শর্ত `st.use_nudge`।

| কখন | key | স্তর | ইমেইল |
|---|---|---|---|
| বিলের দিন `card_use_days`-এর বেশি দূরে | `use:<card>:<বিলের দিন>:early` | info | না (শুধু ড্যাশবোর্ড) |
| `card_use_days` দিনের মধ্যে | `use:<card>:<বিলের দিন>:soon` | warn | হ্যাঁ |
| আগের দিন বা সেদিন | `use:<card>:<বিলের দিন>:last` | warn | হ্যাঁ |

অর্থাৎ প্রতি বিলে সর্বোচ্চ ২টি ইমেইল যায়। শিরোনাম: "UCB: pay ৳12,400 before Mon, 5 Jan to keep the bill under 30%"। বোতাম "Pay ৳12,400" → `record/pay/?amount=…`। লিংক → কার্ডের পাতা `#use`।

আগের "≥৭০% used" info সতর্কতা (`used:<card>`) বাদ গেছে। এটা তার জায়গা নিয়েছে।

Bell ([notifications/services.py](../../apps/notifications/services.py) → `_card_use`): `use_due()`-এর কার্ডগুলো, ধরন `card`, স্তর warn, key `card-use:<card>:<বিলের দিন>`। `card-use:` আছে `CHECK_PREFIXES`-এ, তাই টাকা দিয়ে সীমায় ফিরলে না-পড়া notification নিজে থেকেই পড়া হয়ে যায়।

## লিমিট বাড়ানোর পরামর্শ

`watch.limit_nudge()` আগে স্থির ৩০% দেখত। এখন দেখে কার্ডের নিজের সীমা (`st.target`): সর্বোচ্চ ব্যবহার তার নিচে থাকলে বড় লিমিট দরকার নেই।

## Admin পাতা

`accounts/views.server_settings_view` → action `carduse`, ফর্ম `CardUseSettingsForm` (`CARD_USE_FIELDS`)। ফাঁকা পাঠালে আগের মান থাকে (`_keep_saved`)।

## লিমিট বাড়ানোর পরামর্শ ও অন্যান্য জায়গায় ব্যাংকে কল

ব্যাংকের কাস্টমার কেয়ার নম্বর (`CardBank.hotline`) রাখা থাকলে লিমিট বাড়ানোর কার্ডে "Call UCB" বোতাম দেখায়। বিস্তারিত: [ডেটা মডেল](data-model-and-entries.md) → "ব্যাংকের কাস্টমার কেয়ার নম্বর"।

## Backup

নতুন ঘর পুরনো মডেলেই (`Card`, `ServerSettings`, `CardBank`), শুধু AddField migration (`cards/0022_healthy_use`, `accounts/0016_healthy_use`, `cards/0023_bank_hotline`), RunPython নেই। তাই backup upgrader লাগে না। পুরনো backup-এ এগুলো না থাকলে default বসে। Plan-এর "healthy" পছন্দ `UserProfile.card_plan` JSON-এর ভেতরে, তাই সেটাও backup-এ যায়।

## টেস্ট

- [tests/test_healthy_use.py](../../apps/cards/tests/test_healthy_use.py)
- [tests/test_healthy_more.py](../../apps/cards/tests/test_healthy_more.py) — আসন্ন নিয়মিত কেনাকাটা, plan-এর বিল-দিন ও switch, বছরের প্রবণতা, ব্যাংকের নম্বর, বাংলা পাতা
