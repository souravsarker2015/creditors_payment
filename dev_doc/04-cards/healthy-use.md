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
| `use_room` | সীমার মধ্যে থেকে আর কত ব্যবহার করা যায় (বাইরে হলে ০) |
| `to_healthy` | বিলের দিনের আগে কত দিলে সীমায় ফেরে। পরের ৳১০০-এ উপরে গোল করা, তবে দেনার বেশি নয় |
| `use_pct` | ব্যবহারের %। সীমার বাইরে হলে উপরে গোল, নইলে নিচে (৩০.৪% দেখায় "31%", যাতে "30%" ঠিক আছে মনে না হয়) |
| `healthy_after` | `to_healthy` দিলে কত % হবে |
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

## Backup

নতুন ঘর পুরনো মডেলেই (`Card`, `ServerSettings`), শুধু AddField migration (`cards/0022_healthy_use`, `accounts/0016_healthy_use`), RunPython নেই। তাই backup upgrader লাগে না। পুরনো backup-এ এগুলো না থাকলে default বসে।

## টেস্ট

[tests/test_healthy_use.py](../../apps/cards/tests/test_healthy_use.py)
