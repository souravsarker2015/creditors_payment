# সতর্কতা, তারিখ, Calendar, Annual fee মওকুফ

## সতর্কতা ([alerts.py](../../apps/cards/alerts.py))

| সতর্কতা | শর্ত | ইমেইল |
|---|---|---|
| limit পার | `over > 0` (সপ্তাহে একবার) | হ্যাঁ |
| নতুন বিল / ৭ / ৩ / ১ দিন / আজ | বিল `open`। বিল শেষ ৩ দিনে তৈরি হলে লেখার শেষে plan কীভাবে দেবে (`cover_line`: "Your pay plan covers it from your own money." বা ভাগগুলো) | হ্যাঁ |
| missed / partial | বিল | হ্যাঁ |
| লিমিটের সুস্থ সীমার বাইরে (সাধারণ ৩০%, প্রতিটি কার্ডে নিজের) | `CardState.use_nudge` — দেখুন [healthy-use.md](healthy-use.md)। key = `use:<card>:<বিলের দিন>:early/soon/last` | `early` না (শুধু ড্যাশবোর্ড); বিলের দিনের `card_use_days` (৫) দিনের মধ্যে `soon` আর আগের দিন `last` — warn, ইমেইলসহ। বোতাম: "Pay ৳X" |
| ডলার অংশ ≥৮০% ব্যবহার | `usd.used_pct >= 80` (key-তে সপ্তাহ নম্বর) | না; **পুরো ভরে গেলে** (`usd.free <= 0`) `warn` স্তরে, ইমেইলসহ। বোতাম: "Pay the dollar part" → `?currency=usd&usd=<owed>` |
| রূপান্তর করা ডলার পড়ে আছে | `services.idle_usd()`: convert কার্ডে খরচ না হওয়া ডলার, আর শেষ ডলার-কাজ (রূপান্তর বা ডলারে এন্ট্রি) `IDLE_USD_DAYS` (১৪) দিন বা আগে। key = `idle:<card>:<শেষ কাজের তারিখ>` | হ্যাঁ (info)। বোতাম: "Convert $X back" → `?direction=to_bdt&usd=X` |
| বছরের ডলার কোটা ≥৮০% / শেষ | `quota_state()`, কোটা দেওয়া থাকলে। key = `quota:<বছর>:near/full` | হ্যাঁ; শেষ হলে `warn` |
| annual fee কাছে (মওকুফের লক্ষ্য **নেই** এমন কার্ড) | এ মাস বা পরের মাস, প্রথম বছর ফ্রি হলে নয় (`services.fee_free`)। অঙ্ক VAT-সহ। লেখায় "ব্যাংকে ফোন করুন… লক্ষ্য দিলে অ্যাপ গুনে রাখবে" | হ্যাঁ |
| annual fee মওকুফ — আর কত বাকি | `waive_alert()`: লক্ষ্য পূরণ হয়নি, ফি-বিল admin-এর দিনগুলোর (`card_waive_days`, সাধারণ 60, 30, 14, 7, 3) কোনোটির মধ্যে। key = `waive:<card>:<ফি-বিল>:<দিন>` — প্রতিটি দিনে একবার | হ্যাঁ; ১৪ দিন থেকে `warn`, আগে info। "UCB: 9 more purchases by 5 Apr skips the ৳3,450 fee" — বোতাম "Record a purchase" |
| annual fee মওকুফ — পিছিয়ে | ওই দিনগুলোর আগে, বছরের ৬০ দিন (`PACE_AFTER`) পরে, `pace == "behind"`, admin-এর `card_waive_pace` চালু। key = `waivepace:<card>:<YYYY-MM>` | হ্যাঁ (info), **ড্যাশবোর্ডে নয়** (সেখানে কার্ডেই "Behind pace")। "UCB: a little behind on skipping the ৳3,450 fee" |
| annual fee মওকুফ — লক্ষ্য পূরণ | `w.done`। key = `waived:<card>:<ফি-বিল>` (বছরে একবার) | হ্যাঁ, নতুন স্তর **`good`** (সবুজ, ইমেইলে "Good news")। "UCB: target reached — no ৳3,450 annual fee this year" |
| বিল ব্যাংকের স্টেটমেন্টের সাথে মেলানো হয়নি | `bill_to_check(wait=3)`: সবচেয়ে নতুন বিল ৩–২০ দিন আগের, শূন্য নয়, চালু কার্ড। key = `stmt:<card>:<বিলের তারিখ>` | হ্যাঁ (info)। বোতাম: "Check the bill" |
| রিওয়ার্ড পয়েন্ট শিগগির যাবে | `points_state().soon`, ৩০ দিনের মধ্যে। key = `points:<card>:<শেষ দিন>:30` (৮–৩০ দিন, info) আর `:7` (শেষ সপ্তাহ, warn) | হ্যাঁ। বোতাম: "Use points" → `?points=N` |
| কার্ডের সুদ বাংলাদেশ ব্যাংকের সীমার বেশি | `rules.rate_over()`, admin-এর `card_rate_cap`। key = `rate:<card>:<হার>` (হার না বদলালে একবার) — [নিয়ম](card-rules.md) | হ্যাঁ, `info` স্তরে |
| ব্যাংক চার্জ ভুল হতে পারে | `watch.fee_flags()`: সময়মতো শোধের পরে লেট ফি/সুদ, মওকুফ হওয়ার কথা বা বেশি বার্ষিক ফি, একই চার্জ দুবার। key = `fee:<entry>` | হ্যাঁ (warn)। বোতাম: "Got it back" → refund `?fee=<entry>` |
| লিমিট বাড়াতে বলুন | `watch.limit_nudge()`: টানা ৬, ১২, ১৮… বিল সময়মতো, ব্যবহার ≥ কার্ডের সুস্থ সীমা (সাধারণ ৩০%), ৬ মাসে "I asked"/"Not now" চাপা হয়নি। key = `limit:<card>:<৬-এর গুণিতক>` | হ্যাঁ (info) |
| লিমিটের কথা ব্যাংক কী বলল? | `Card.limit_asked` আছে, প্রতি `card_dispute_days` দিনে একবার ([fees-limit-addons.md](fees-limit-addons.md))। key = `limitask:<card>:<দিন>:<n>` | হ্যাঁ (info) |
| অ্যাড-অন কার্ডের মাসিক সীমা | সীমার ≥৮০% / পার। key = `addon:<id>:<YYYY-MM>:near/over` | হ্যাঁ (near info, over warn) |
| অ্যাড-অন কার্ডের ধরন অনুযায়ী সীমা | `AddonCap`-এর ≥৮০% / পার। key = `addoncat:<cap>:<YYYY-MM>:near/over` | হ্যাঁ (near info, over warn) |
| পরিবারের মাসের হিসাব ও মনে করানো | মাসের ১–৭ তারিখ, যিনি টাকা ফেরত দেন (`pays_back`) তাঁর আগের মাসের টাকা বাকি থাকলে। key = `famstmt:<id>:<YYYY-MM>` | হ্যাঁ (info)। বোতাম: "Remind on WhatsApp" — বাইরের লিংক (`Alert.external`) |
| আপনার ধরন অনুযায়ী সীমা (সব কার্ড) | `CardCap`-এর ≥৮০% / পার। key = `cap:<id>:<YYYY-MM>:near/over`। ৮০%-এর নিচে কিন্তু এ মাসে বাকি নিয়মিত কেনাকাটা মিলে পার → `:coming` | হ্যাঁ (near/coming info, over warn) |
| নিয়মিত কেনাকাটা লেখা যায়নি | কার্ডে জায়গা ছিল না (`CardRepeat.missed_on`)। key = `repeat:<id>:<দিন>` — দেখুন [split-repeat-summary.md](split-repeat-summary.md) | হ্যাঁ (warn)। বোতাম: "Record it" → `record/spend/?repeat=<id>` |
| ফ্রি ট্রায়াল শেষ হচ্ছে | `CardRepeat.trial_until` আজ থেকে ৫ দিনের মধ্যে (`repeats.TRIAL_DAYS`)। key = `trial:<id>:<দিন>` | হ্যাঁ (warn)। বোতাম: "Keep or cancel" → নিয়মিত কেনাকাটার পাতা |
| বাতিল করার সময় | `CardRepeat.until` দেওয়া, পরের কাটার দিন (`repeats.cutoff`) ৭ দিনের মধ্যে (`STOP_DAYS`)। key = `stop:<id>:<দিন>` | হ্যাঁ (warn): "Cancel … with the provider in 6 days (…)" |
| এখনো ব্যবহার করছেন? | চালু নিয়মিত কেনাকাটা ৯১ দিন দেখা হয়নি (`repeats.to_check`)। key = `check:YYYY-qN` (কোয়ার্টারে একবার) | হ্যাঁ (info)। বোতাম: "Have a look" → `repeats/#rp-check` |
| দাম বদলেছে | শেষ কেনাকাটার দাম নিয়মিত কেনাকাটার দাম নয় (`repeats.new_price`), ৪০ দিনের মধ্যে (`PRICE_DAYS`)। key = `price:<id>:<entry id>` | হ্যাঁ (info): "Netflix costs more now: ৳1,200"। বোতাম: "Use the new price" → সেই সারি |
| নবায়ন আসছে | `every` ≥ ৬, পরের কাটা ১৪ দিনের মধ্যে (`repeats.renewals`)। key = `renew:<id>:<দিন>` | হ্যাঁ (info): "Claude Pro renews in 8 days (…): ৳24,000"। বোতাম: "How to cancel" (বাতিলের পাতা) বা "Have a look" |
| বিরতি শেষ হচ্ছে | নির্দিষ্ট সময়ের বিরতিতে (`repeats.on_hold`), ফেরার দিন ৫ দিনের মধ্যে (`BACK_DAYS`)। key = `back:<id>:<ফেরার দিন>` | হ্যাঁ (info): "Gym starts again in 3 days (Thu, 28 Jan)"। বোতাম: "Pause it longer" → সেই সারি |
| ইমেইল নেই এমন merchant-এর হিসাব | তাঁর statement-এর দিন, ফোন আছে, এ মাসে পাঠানো হয়নি। key = `wastmt:<merchant>:<YYYY-MM>` | শুধু পাতা ও ঘণ্টায়। বোতাম: "Send on WhatsApp", "I've sent it" |
| সদস্য আর ব্যবহার করেন না | লিংক থেকে "Not any more" (`PlanAnswer.uses` False), তিনি এখনো প্ল্যানে। key = `planno:<rep>:<addon>:<দিন>` | হ্যাঁ (info): "Rina doesn't use Netflix any more"। বোতাম: "Have a look" → `repeats/#rp-family` |
| কার্ডের মেয়াদ | ২ মাসের মধ্যে | হ্যাঁ |
| ইএমআইয়ে খরচ কম | `emi_step()`: শেষ তারিখের `emi_tell_days` দিন আগে, অন্তত `emi_tell_least` বাঁচলে। key = `emi:<card>:<বিলের দিন>` — [emi.md](emi.md) | হ্যাঁ (info)। বোতাম: "Compare" |
| ট্রায়াল শেষে প্রথম চার্জ | `trial_until` পেরিয়েছে (৪০ দিনের মধ্যে) আর তার পরে প্রথম কেনাকাটা লেখা হয়েছে। key = `paidnow:<id>:<ট্রায়ালের দিন>` (একবার) | হ্যাঁ (info): "ChatGPT Pro is paid now: $20"। বোতাম: "Keep or cancel" |
| স্টেটমেন্টে নেই | `repeats.unseen()`: মিলিয়ে দেখা শেষ দুই স্টেটমেন্টে টিক পড়েনি। key = `unseen:<id>:<নতুন বিলের দিন>` | হ্যাঁ (info): "Is Netflix still charged?"। বোতাম: "Have a look" |
| ব্যাংকে অভিযোগ মেটেনি | প্রতি `card_dispute_days` দিনে। key = `dispute:<entry>:<n>` — দেখুন [looking-after-a-card.md](looking-after-a-card.md) | হ্যাঁ (warn)। বোতাম: "Got it back" |
| রিফান্ড আসার দিন পেরিয়েছে | পরদিন, তারপর প্রতি `card_dispute_days` দিনে। key = `refund:<pk>:<n>` — দেখুন [refunds-to-come.md](refunds-to-come.md) | হ্যাঁ (warn)। বোতাম: "It came" |
| শেষ তারিখ ব্যাংক বন্ধের দিনে ছিল | পরের কর্মদিবস পর্যন্ত "still on time" (`…:grace`), [ব্যাংক বন্ধের দিন](card-rules.md) | হ্যাঁ |
| ব্যাংকের উত্তর দেওয়ার দিন শেষ | `central:…`: বাংলাদেশ ব্যাংকে চিঠি, `card_answer_days` পেরোলে | হ্যাঁ |
| কার্ডে বেশি আগাম টাকা | `ahead:…`: নিজের টাকা limit-এর `card_credit_cap`%-এর বেশি | হ্যাঁ |
| কার্ড অনেক দিন ব্যবহার হয়নি / বন্ধ হওয়ার কথা | `idle:…`, `close:…`: [কার্ড বন্ধ করা](closing-a-card.md) | হ্যাঁ |
| ব্লক করা কার্ডের নতুনটা এলো? | `Card.lost_on`, সপ্তাহে একবার। key = `lost:<card>:<দিন>:<সপ্তাহ>` | হ্যাঁ (warn)। বোতাম: "The new card came" |
| বন্ধ কার্ডের চিঠি আসেনি | বন্ধের ১৪ দিন পর থেকে প্রতি `card_dispute_days` দিনে, ৬ মাস। key = `closepaper:<card>:<n>` — [card-papers.md](card-papers.md) | হ্যাঁ (info)। বোতাম: "Ask for it" |
| নতুন কার্ডে PIN, SMS বা চালু করা বাকি | ৩য়–৩০তম দিন, সপ্তাহে একবার। key = `first:<card>:<সপ্তাহ>` — [first-month.md](first-month.md) | হ্যাঁ (info)। বোতাম: "See the steps" |
| সাবস্ক্রিপশনে নতুন নম্বর দিন | নতুন কার্ড আসার ১৪ দিনের মধ্যে। key = `newnum:<change>` | হ্যাঁ (info)। বোতাম: "See them" |
| merchant-এর কাছে টাকা লাগবে / দেরি | `needed_by`; ধাপ `merchant_step()` — ৭ দিন আগে, admin-এর `merchant_mail_days` (২, ১), সেদিন, দেরি। merchant-কেও ইমেইল যায় — [merchants-and-mobile-banking.md](merchants-and-mobile-banking.md) | হ্যাঁ |
| বছরের হিসাব-নিকাশ তৈরি | ১–১৫ জানুয়ারি, আগের বছরে এন্ট্রি থাকলে। key = `review:<বছর>` | হ্যাঁ (info), লেখার শুরুতে বছরের এক লাইন (`year_line`: "2026 on your cards: ৳2,13,198 paid off, 4 wins.")। বোতাম: "See the review" |
| সপ্তাহের বিলের টাকা কম | ওয়ালেট + merchant পাওনা < due | হ্যাঁ |
| পে প্ল্যানের ধাপের দিন এসেছে | `plan_steps()`: এ মাস ও পরের মাসের "অন্য কার্ড দিয়ে" ধাপ (`PlanMonth.glance`, `roll`), `start ≤ আজ ≤ on`। key = `plan:<কার্ড>:<যে কার্ডগুলোর বিল>:<on>` (দিন শুরু হলে একবার) আর শেষ দিনে `…:last` | হ্যাঁ (warn), **ড্যাশবোর্ডে নয়** (`dashboard=False` — Pay plan কার্ডেই দেখা যায়): "UCB: pay Rahim ৳1,85,988 by card, any day until 23 Dec"। বোতাম: এক বিলের ধাপ হলে "Done — they paid the bill" / "Paid with X" (ফর্ম ভরা), নাহলে "Open the pay plan" |
| পে প্ল্যানের ধাপের দিন পেরিয়ে গেছে | `plan_steps()`-এ `Glance.missed` (পরিকল্পিত দিন = due − LEAD পেরিয়ে, এখনও রেকর্ড নেই) — key `plan:missed:<যে কার্ডগুলোর বিল>:<due>` (রোজ নয়, একবার; late হলেও একই key) | হ্যাঁ (**critical**), ড্যাশবোর্ডে নয়: "Missed the day — today: UCB, pay Rahim ৳1,55,531 by card for the City Amex bill (due 25 Dec)"; লেখায় "It was planned for 23 Dec." আর merchant পথে "tell them it has to reach the bank by 25 Dec" |
| মাসের শেষ সপ্তাহে নিজের টাকা বাকি | `pace_step()` (`plan.Pace.behind`: শেষ ৭ দিন, এ মাসের বিলে নিজের টাকার অংশ বাকি; payday-র মনে করানো না থাকলে)। key `plan:pace:YYYY-MM` | হ্যাঁ (warn), ড্যাশবোর্ডেও: "December: ৳12,000 of your own money still to put in" — বোতাম "Pay ৳12,000" বা "Open the pay plan" |
| বেতনের দিন | `payday_step()` (`card_plan["payday"]` থাকলে): payday থেকে ৭ দিন, পরের payday-র আগে due বিলের নিজের-টাকার অংশ বাকি থাকলে। key `plan:payday:<তারিখ>` | হ্যাঁ (info), ড্যাশবোর্ডেও: "Payday: put ৳30,000 on City Amex" — বোতাম "Paid it" (ভরা pay ফর্ম) বা কয়েক কার্ডে "Open the pay plan" |
| merchant কি বিল দিয়েছেন? | `ask_steps()` (`plan.merchant_asks`): merchant-এর দেওয়া বিল সেই দিনেই লেখা, তারিখের পরের দিন থেকে ১০ দিন, উত্তর দেওয়া হয়নি। key `ask:<pk>` | হ্যাঁ (info), **ড্যাশবোর্ডে নয়** (সেখানে প্রশ্নের বাক্স আছে): "Did Rahim pay the City Amex bill?" — বোতাম "Answer" → `card_today#asks` |
| merchant কি টাকা ফেরত দিয়েছেন? | `ask_steps()`: `MerchantReturn` সেই দিনেই লেখা, পরের দিন থেকে ১০ দিন, উত্তর হয়নি। key `askback:<pk>` | হ্যাঁ (info), ড্যাশবোর্ডে নয়: "Did Rahim hand you the ৳2,10,000?" — বোতাম "Answer" |
| merchant বলেছেন টাকা দিয়েছেন, বা সময় চাইছেন | `claims.bells`, key `card:claim:<id>`; উত্তর দিলে পড়া হয়ে যায় ([merchant-own-page.md](merchant-own-page.md)) |
| বেতন বা অন্য আয় এসেছে | `income_step()` ([salary-to-plan.md](salary-to-plan.md)): এ মাসের আয়, উত্তর দেওয়া হয়নি, সামনে বিল আছে। key `income:<তারিখ>:<টাকা>` | হ্যাঁ (info), ড্যাশবোর্ডের তালিকায় নয় (সেখানে প্রশ্নটাই থাকে) — বোতাম "Answer" |
| merchant-কে দেওয়া টাকার পরে কিছুই লেখা নেই | `back_steps()` ([merchant-money-question.md](merchant-money-question.md))। key `back:<merchant>:<শেষ পেমেন্ট>` (+ আবার জিজ্ঞেসের দিন); লাগার শেষ সপ্তাহে merchant-এর নিজের সতর্কতাই বলে | হ্যাঁ (warn), ড্যাশবোর্ডের তালিকায় নয় (সেখানে প্রশ্নটাই থাকে): "Did Rahim give you the ৳1,40,000?" — বোতাম "Answer" |
| merchant বলা সময়ে টাকা দেননি | `promise.tell()`, দিনের ইমেইলে নয়, ঠিক সেই সময়ে — [merchant-give-back-time.md](merchant-give-back-time.md)। key = `card:promise:<merchant>:<সময়>:<কতবার>` | আলাদা ইমেইল |
| এ মাসের কার্ডের কেনাকাটা বেশি | `shop_step()` — [shopping-this-month.md](shopping-this-month.md)। key = `shop:<মাস>:<over/near>:<অঙ্ক>` | হ্যাঁ |
| ওয়ালেটে কম, কিন্তু প্ল্যানে সব বিল মেটে | `plan.cover()`: মাসের টাকা বলা আছে আর ওই দিন পর্যন্ত কোনো বিল অপূর্ণ নয়। key `cover:<তারিখ>`, তখন `short:` আসে না | হ্যাঁ (info): "Bills due by 25 Dec: ৳2,13,198 — your plan covers them", সাথে কোথা থেকে কত (`cover_text`); বোতাম "See the steps" |
| গত মাসের চার্জ মেলানো বাকি | `charge_steps()`: admin-এর `charge_check_day` থেকে ১০ দিন (`CHECK_DAYS`)। key `chargecheck:<YYYYMM>` | হ্যাঁ (info): "Did November's charges match?" — বোতাম "Check them" — [চার্জ মেলানো](charge-check.md) |
| ডিসেম্বরের শেষ সপ্তাহ | `year_end_step()` (plan_steps-এর ভেতরে): ২৪–৩১ Dec, বছরে কিছু থাকলে। key `yearend:<বছর>` | হ্যাঁ (info), ড্যাশবোর্ডেও: "Your 2026 on the cards" — বছরের লাইন + "2027 goal: …"; বোতাম "See your year" |
| Merchant-এর মাধ্যমে অন্য কার্ডের ধাপ কাল খুলবে | `plan_steps()`: `Glance.tells` আর আজ = `tell_from` (start − ১ দিন)। key `tell:<কার্ড>:<বিল>:<start>` | হ্যাঁ (info), ড্যাশবোর্ডে নয়: "Tomorrow: UCB → Rahim — tell them it's coming" — বোতাম "Send on WhatsApp" (তৈরি মেসেজসহ wa.me লিংক) |
| সব কার্ড শেষ করার পর আবার দেনা, নিজের টাকায় কুলায় না | `guard_step()` (plan_steps-এর ভেতরে; `plan.guard` + `needs_merchant`)। key `guard:<যেদিন শেষ হয়েছিল>` | হ্যাঁ (warn), ড্যাশবোর্ডে নয় (সেখানে "Keep them clear" কার্ড): "Card debt is building up again" — বোতাম "Open the pay plan"; অ্যাড-অন কার্ডে খরচ থাকলে শেষে "Of it: ৳15,000 on Mitu's add-on card." |

প্রতিটি সতর্কতার একটি **key** আছে; একই key দুবার ইমেইল হয় না। `Alert.posts` দিলে সতর্কতার ভেতরেই কাজের বোতাম আসে (POST), যেমন বিরতি শেষের সতর্কতায় "1 more month" (`card_repeat_hold`)।

## অটো-ডেবিট (`Card.auto_pay`, ২৪ ডিসেম্বর ২০২৬)

ব্যাংককে বলে রাখলে শেষ দিনে ব্যাংক নিজেই অ্যাকাউন্ট থেকে বিল কেটে নেয়।

- **ঘর:** `auto_pay` ("" = Off, `min` = Minimum, `full` = Whole bill) আর `auto_pay_wallet` (FK `wallets.Wallet`, SET_NULL)। কার্ড ফর্মে ভাঁজ করা অংশ "Auto-debit" (`#auto_pay-group`), তিনটি বোতামের toggle (`field.seg_plain`)। চালু করলে অ্যাকাউন্ট বাছা লাগে ("Pick the account the bank takes it from."); বন্ধ করলে অ্যাকাউন্ট মুছে যায়। migration `cards/0027_card_auto_pay`।
- **কার্ডের Details:** "Auto-debit — Whole bill, from DBBL Savings", বন্ধ থাকলে "Off — you pay it yourself · Set up"।
- **সতর্কতা** (`alerts.auto_pay`, `auto_pay_text`):
  - কত কাটবে: `full` হলে বিলের বাকি, `min` হলে ন্যূনতম (বাকির চেয়ে বেশি নয়)। অ্যাকাউন্টে এখন কত: `wallets.services.balances`।
  - নতুন বিলের ও শেষ দিনের সতর্কতার লেখা: "The bank takes ৳X from <account> by itself on <day> (auto-debit)."; শুধু ন্যূনতম হলে "pay the other ৳Y yourself…"; কম থাকলে "<account> has ৳A: put ৳B more there…"।
  - টাকা কম থাকলে বিল হওয়ার পর থেকেই আলাদা সতর্কতা `bill:<card>:<date>:autopay-short` ("City Visa: keep ৳30,000 in DBBL Savings by …"), বাটন **"Move money to <account>"** → `wallet_transfer?to=<id>&amount=<ঘাটতি>` (transfer ফর্ম `to` ও `amount` ভরে খোলে)।
  - পুরো বিল আর টাকাও যথেষ্ট: শেষ দিনের সতর্কতা `info` — কিছু করার নেই।
  - শেষ দিন পার হয়ে বিল "missed" (বা পুরো বিলের অটো-ডেবিটে "partial") দেখালে: "If the bank took it from <account>, record that payment." আর বাটন **"Record the bank's payment"** → pay ফর্ম `?amount=…&wallet=<id>`।
- **পেমেন্ট নিজে থেকে লেখা** (`auto_pay_write`, ডিফল্ট চালু): শেষ দিনের পরের দিন, অ্যাকাউন্টে যথেষ্ট টাকা থাকলে। নিয়ম [looking-after-a-card.md](looking-after-a-card.md)-এ। উপরের "Record the bank's payment" লাগে শুধু যখন এটা বন্ধ, বা টাকা কম ছিল।
- Test: [test_auto_pay.py](../../apps/cards/tests/test_auto_pay.py)।

## ইমেইল ([email.py](../../apps/cards/email.py))

- **ব্যাকগ্রাউন্ডের কাজ চালু থাকলে** (admin, [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)) নিচের দুই middleware সরে দাঁড়ায়। তখন Celery worker পাঠায়: কার্ডের সতর্কতা `card_alert_hour`-এর পরে (`email.run_daily`), আর ডলারের মনে করানো প্রতি মিনিটে (`usdfix.run_all`)। worker ৫ মিনিট সাড়া না দিলে আবার নিচের নিয়মে চলে।
- `CardAlertMiddleware`: দিনের প্রথম GET HTML পাতায় যাচাই; **response পাঠানোর পরে** ইমেইল যায়, তাই পাতা ধীর হয় না। HTMX/infinite-scroll request বাদ।
- নতুন key থাকলেই ইমেইল; আজকের সব সতর্কতা থাকে, নতুনগুলো চিহ্নিত।
- পাঠানো key ১২০ দিন মনে রাখা হয় (`UserProfile.card_alerts_sent`)।
- চালু/বন্ধ: `cards/email-warnings/`।
- `python manage.py send_card_alerts` — যাঁরা আজ অ্যাপ খোলেননি তাঁদের জন্য (আগে নিয়মিত কেনাকাটা লেখা হয়, মাসের প্রথম দিকে সারাংশও যায়); ডলারের বিল টাকায় দিলে কাস্টমার কেয়ারকে বলার মনে করানোও (`usdfix.send`)।
- **ডলারের বিল টাকায় দেওয়া** — আলাদা, ঘণ্টা-মিনিট ধরে: `usdfix.EmailMiddleware` যেকোনো পাতায় (দিনে একবার নয়), ৭/৩/১ দিন আগে আর শেষ দিনে ৬ ঘ/৩ ঘ/১ ঘ/৩০ মি/১৫ মি আগে, পেরোলে একবার; key `usdfix:<card>:<due>:<ধাপ>` — বিস্তারিত [dollar-part.md](dollar-part.md)।
- দিনের প্রথম পাতার পরে (`_after`): আগে `repeats.make_due` (আজ যা হওয়ার কথা তা লেখা), তারপর সতর্কতা (`card_alerts` চালু থাকলে), তারপর মাসের ১–১০ তারিখে আগের মাসের সারাংশ (`send_summary`, নিজের সুইচ `card_summary_email`, key `summary:YYYY-MM`, একবার) — দেখুন [split-repeat-summary.md](split-repeat-summary.md)।

## তারিখের পাতা (`cards/dates/`)

`coming_dates()`: দেরি, due, merchant টাকা, পরিশোধিত, বিল তৈরি, সেরা ব্যবহার-দিন, annual fee, মেয়াদ শেষ।

## Calendar (`cards/calendar.ics`)

আগামী ১২টি pay-by date, ৩ দিন আগে ও ওই দিন সকালে reminder। event-এর UID স্থায়ী (`card-<pk>-<date>`), তাই আবার import করলে দ্বিগুণ হয় না।

পে প্ল্যানের ধাপও আসে (`_ics_plan`): এ মাস ও পরের মাসের "অন্য কার্ড দিয়ে" ধাপ — ইভেন্ট `start`(আজকের আগে হলে আজ) থেকে `on` পর্যন্ত, সকাল ৯টায় প্রথম দিনে ও শেষ দিনে মনে করানো। UID = `plan-<কার্ড>-<বিলের কার্ডগুলো>-<on>`। ফাইল নামানোর দিনের প্ল্যান — বিবরণে লেখা থাকে যে সর্বশেষটা অ্যাপে। `payday` থাকলে পরের বেতনের দিনও একটা ইভেন্ট (`plan-payday-<তারিখ>`, সকাল ৯টায়) — ওই দিনের "Payday: put …" লেখাসহ।

নিয়মিত কেনাকাটাও আসে (`_ics_repeats`): আগামী ১২ মাসের প্রতিটি কাটা (কোন বিলে, কবে পরিশোধ), ফ্রি ট্রায়াল শেষের আগের দিন আর থামানো প্ল্যান আবার কাটার আগের দিন মনে করানো (বাতিলের লিংকসহ)। বছরে/৬ মাসে একবারেরটার কাটায় ১৪ দিন আগে মনে করানো। `?only=bills` → শুধু বিল। বিস্তারিত [split-repeat-summary.md](split-repeat-summary.md)-এর "ফোনের ক্যালেন্ডারে"।

## Annual fee মওকুফ (`waiver()`)

বাংলাদেশের বেশির ভাগ ব্যাংক বছরে নির্দিষ্ট সংখ্যক কেনাকাটা (যেমন City ১৮টি, কেউ ১২টি) বা নির্দিষ্ট খরচ হলে পরের annual fee নেয় না। প্রতিটি কার্ডে আলাদা লক্ষ্য দেওয়া যায়।

শর্ত: `annual_fee`, `annual_fee_month` এবং `waive_count` বা `waive_spend`।

| ঘর | মানে |
|---|---|
| `waive_count` | বছরে কতটি কেনাকাটা |
| `waive_spend` | বছরে কত টাকা খরচ |
| `waive_rule` | দুটোই দিলে: `any` = যেকোনো একটি হলেই চলবে ("18 purchases or ৳3 lakh"), `all` = দুটোই লাগবে। DB-র default `all` (আগের কার্ড ও পুরোনো backup আগের মানেই থাকে); **নতুন কার্ডের ফর্ম শুরু হয় `any` দিয়ে**। পুরোনো পাতা ঘরটা না পাঠালে কার্ডেরটাই থাকে |
| `waive_min` | ঐচ্ছিক — এর চেয়ে ছোট কেনাকাটা গোনা হয় না (কিছু ব্যাংক ৳৫০০-এর নিচে গোনে না) |

- সময়কাল (`services.waive_days`), কার্ডের `waive_window` অনুযায়ী:
  - `fee` (ডিফল্ট, "The 12 months before the fee bill"): গত বছরের fee বিলের পরদিন থেকে পরের fee বিলের cutoff পর্যন্ত।
  - `year` ("January to December"): fee বিলের আগের পুরো ক্যালেন্ডার বছর; fee ডিসেম্বরের বিলে হলে সেই বছরই, ওই বিলের cutoff পর্যন্ত।
- `services.fee_bill()` = আজকের কেনাকাটা কোন fee বিলের জন্য গোনা হচ্ছে; `waiver_for(card, bill, today)` = নির্দিষ্ট একটি fee বিলের হিসাব (pay plan এটা দিয়ে দেখে কোন ফি আসবে না)।
- গোনা হয় শুধু `spend` ও `merchant` এন্ট্রি (`WAIVER_KINDS`), আজ পর্যন্ত, `waive_min` থাকলে তার সমান বা বেশি। গোনা একটাই জায়গায়: `services._counts()` (watch-এর `waiver_at` ও এটাই ব্যবহার করে)।
- **নিয়মিত কেনাকাটাও গোনা হয়:** `w.coming` = `repeats.before_bill(card, today, end, n=60)` — শেষ দিনের আগে যা কাটবে (`waive_min`-এর নিচেরগুলো বাদ)। `self_left` = বাকি − আসছে; "That's about N a month" এই `self_left` দিয়ে। আসছেগুলোই লক্ষ্য পূরণ করলে `will_do` (সুর good, সতর্কতা নেই)।
- **গতি (`pace`):** `time_pct` = বছরের কত ভাগ গেছে; `pct` (+ `coming_pct`) তার চেয়ে ১০ বেশি → `ahead`, ১০ কম → `behind`, নাহলে `on`; আর `done` / `will`। `behind` বা ৬০ দিনের কম বাকি → `warn`।
- বার: `pct` — `all`-এ সবচেয়ে পিছিয়ে থাকা অংশ, `any`-তে সবচেয়ে এগিয়ে থাকা অংশ।
- মাসে কতটি করলে হবে তা দেখায়।

### ফি-র আসল অঙ্ক ও প্রথম বছর (২৪ ডিসেম্বর ২০২৬)

- **VAT:** `fee_vat` (%, সাধারণত ১৫; ফাঁকা = ফি-তে VAT ধরা আছে)। `Card.annual_due` = VAT-সহ যা বিলে আসবে। pay plan, তারিখের পাতা, সতর্কতা, "৳X skipped" আর AI সহকারী সবাই এটা ব্যবহার করে। একই ব্যাংকের অন্য কার্ডের নিয়ম কপি করলে এটাও আসে (`BANK_WIDE`)।
- **প্রথম বছর ফ্রি:** `opened_on` (কার্ড কবে পেয়েছেন) আর `first_year_free`। টিক দিলে তারিখ লাগে। `services.fee_free(card, day)`: কার্ড খোলার মাস থেকে ১২ মাসের কম হলে সেই ফি আসবে না — প্ল্যান, তারিখ, সতর্কতা, মওকুফের গোনা সব জায়গায়।
- ফ্রি বছরেও ব্যাংক ফি কাটলে `watch.fee_flags` ধরে (`annual_free`): "an annual fee of ৳X in its free first year"।

### দেখতে কেমন (`_waiver.html`)

- মাথায়: কার্ড, "৳3,450 fee · 5 Apr bill", গতির badge (Target reached / On its way by itself / Ahead of pace / On pace / Behind pace)।
- লক্ষ্য ৩৬টি কেনাকাটা পর্যন্ত হলে **প্রতিটির একটি বিন্দু** (`w.dots`: ভরা = হয়েছে, ডোরাকাটা = নিয়মিত কেনাকাটা আসছে, ফাঁকা = বাকি); বড় লক্ষ্য বা শুধু খরচের লক্ষ্যে বার — ডোরাকাটা অংশ আসছেগুলোর, আর একটি দাগ "সমান গতিতে আজ যেখানে থাকার কথা"।
- পূরণ হলে সবুজ বাক্স: "No annual fee this year — You've saved ৳X — plus its VAT."
- নিচে "Record a purchase" বোতাম আর কী গোনা হয় (`waive_min` থাকলে "Each of at least ৳500.")।
- কার্ডের পাতায় section `#waiver` (সতর্কতার লিংক এখানে আসে)। ড্যাশবোর্ডের "Skip the annual fee" মাথায় মোট: "৳4,600 skipped" ও "৳9,200 still to win" (`services.waive_totals`)।
- কেনাকাটা লিখলে বার্তা (`views._waiver_note`): কত বাকি / "That reaches the bank's target…"; `waive_min`-এর চেয়ে ছোট হলে "This one doesn't count towards skipping the annual fee…"।
- AI সহায়ক (`ai._waive_line`) প্রতিটি কার্ডের লক্ষ্য, গতি আর আসছে নিয়মিত কেনাকাটা জানে; "এটা কিনলে?" প্রশ্নে বলে কেনাকাটাটা লক্ষ্যে গোনা হবে কি না।

### মনে করানো (`alerts.waive_alert`)

- একই `Alert` তিন জায়গায়: ড্যাশবোর্ড, দৈনিক ইমেইল, আর ঘণ্টা (`notifications.services._card_waive`, key = `card-waive:` + alert key; পুরোনোটা নতুন আসলে বা লক্ষ্য পূরণ হলে নিজে পড়া হয়ে যায় — `CHECK_PREFIXES`)।
- admin (`/accounts/account/email-and-jobs/#carduse`, "Skipping the annual fee"): `card_waive_days` — কমা দিয়ে দিন (১–৩৬৫, সর্বোচ্চ ১০টি; `accounts.models.day_list` / `validate_days`), ফাঁকা = শুধু সুখবর; `card_waive_pace` — পিছিয়ে থাকলে মাসে একবার।
