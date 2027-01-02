# ক্রেডিট কার্ড মডিউল

URL: `/cards/`

কার্ডে কত দেনা, প্রতিটি বিল, bKash/Nagad-এ তোলা টাকা, merchant-এর মাধ্যমে cash, বিল পরিশোধ, EMI ও প্রতিটি fee।

## ডক

1. [data-model-and-entries.md](data-model-and-entries.md) — মডেল ও এন্ট্রির ধরন, আগের মতো এক ট্যাপে আবার লেখা
2. [billing-and-limits.md](billing-and-limits.md) — বিল চক্র, status, limit guard; প্রতিটি বিল ও সব রেকর্ড PDF/Excel-এ (সই করার জায়গাসহ)
3. [emi.md](emi.md) — কিস্তি, ফ্ল্যাট রেট, "মার্চেন্ট নাকি ইএমআই?" তুলনা, কিস্তিতে কেনা, আগে শোধ, শেষ তারিখের আগে জানানো
4. [merchants-and-mobile-banking.md](merchants-and-mobile-banking.md) — merchant, bKash/Nagad; merchant-কে ইমেইলে মনে করানো (টাকা লাগার ২/১ দিন আগে, সেদিন, দেরি হলে — admin ঠিক করেন), কার কাছে কত, কবে লাগবে; merchant-এর statement PDF/Excel, ইমেইলে statement পাঠানো, প্রতিটি মনে-করানোয় PDF সংযুক্ত; মাসিক statement admin-এর দিনে বা প্রতি merchant-এর নিজের দিনে (বা কখনো না); SMS বা WhatsApp-এ মনে করানো (admin চালু করলে); একই দিনের কয়েকটা পেমেন্ট একবারে লেখা, আলাদা রেকর্ডে
5. [pay-plan-and-check.md](pay-plan-and-check.md) — পরিশোধ পরিকল্পনা ও "নেওয়ার আগে যাচাই"; "এই মাসে ও পরের মাসে কী করবেন" (কোন কার্ডে কত, কবে, "Mark as done", দিন এলে ইমেইল ও ফোনের ক্যালেন্ডারে মনে করানো), "আরও আগে মুক্তি" স্লাইডার ও চার্ট, কোনো মাসে কম/বেশি/শূন্য, টাকা বদলালে কী বদলাল, limit কখনো পার না করা তারিখের সীমা, এ মাসে আগেই দেওয়া নিজের টাকা, ১০০০ সেটআপের যাচাই; আপনার অগ্রগতি (% শোধ, ২৫/৫০/৭৫% ও কার্ড শেষ হলে অভিনন্দন), বেতনের দিন (তার আগে টাকা ধরা হয় না, সেদিন মনে করানো), দিন পেরোলে আজকের নিরাপদ পথ, মাসিক ইমেইলে প্ল্যান, এ মাসের গতি (শেষ সপ্তাহে মনে করানো), সাফল্যের তালিকা, দেরি করা merchant-কে আগে বলা, "Card step today" পাতা (সেখানে "Thinking of buying?"), "Did Rahim pay it?" ও টাকা ফেরতের প্রশ্ন, "Who pays on time" (check পাতা), আপনার বছর (Card review-তে, ডিসেম্বরে পরের বছরের লক্ষ্য), কার্ড শেষ হলে মাসিক টাকা সঞ্চয়ের লক্ষ্যে ও সঞ্চয়ের অগ্রগতি (পূর্ণ হলে অভিনন্দন, লক্ষ্য বাড়ানো বা নতুন), "Not yet"-এর পর WhatsApp-এ মনে করানো, merchant-এর note, আবার দেনা জমলে সতর্কতা (কোন অ্যাড-অন কার্ডে কত), merchant-কে আগের দিন WhatsApp-এ জানানো (পাঠানো মনে রাখা — "Told Rahim on 19 Dec"), সঞ্চয়ের ২৫/৫০/৭৫% অভিনন্দন, নতুন বিল এলে plan কীভাবে দেবে (সেখানেই স্টেটমেন্টের মোট লিখে মেলানো), অ্যাড-অন কার্ডে এক চাপে মাসিক সীমা, সস্তা হলে বিকাশ/নগদ হয়ে বিল (দুই চার্জসহ), ওয়ালেটে পড়ে থাকা কার্ডের টাকা আগে
6. [alerts-dates-waiver.md](alerts-dates-waiver.md) — সতর্কতা, ইমেইল, calendar, annual fee মওকুফ (যেকোনো একটি/দুটোই লক্ষ্য, ন্যূনতম কেনাকাটা, নিয়মিত কেনাকাটাও গোনা, গতি, ৬০/৩০/১৪… দিনের মনে করানো ও সুখবর); পে প্ল্যানের ধাপের দিন এলে ইমেইল ও ক্যালেন্ডারে মনে করানো; অটো-ডেবিট (ব্যাংক নিজে বিল কাটে: অ্যাকাউন্টে কত রাখতে হবে, কম হলে "Move money", পরে পেমেন্ট নিজে থেকে লেখা); ফি-তে VAT, প্রথম বছর ফ্রি, জানুয়ারি–ডিসেম্বর গোনা
7. [dollar-part.md](dollar-part.md) — ডলার অংশ (dual-currency কার্ড): ডলার লিমিট, কার্ডভিত্তিক রেট, রেটের পার্থক্য, যেকোনো কার্ডে "Currency conversion" (BDT → USD / USD → BDT), টাকার লিমিট আর ডলার লিমিট আলাদা, ডলার কেনাকাটার ফি, পড়ে থাকা ডলারের মনে করানো, বছরের ডলার কোটা; ডলারের রেকর্ডে নীল "$ USD" ব্যাজ; বিল টাকায় দিলে কাস্টমার কেয়ারকে ডলার অংশে সরাতে বলা (টিক বক্স, ৭/৩/১ দিন ও শেষ দিনে ৬ ঘ – ১৫ মি আগে ইমেইল); রেকর্ড পাতায় শুধু ডলার
8. [card-list.md](card-list.md) — "আমার কার্ড" পাতা (`/cards/all/`): বন্ধ কার্ডসহ সব কার্ড, খোঁজা, সাজানো; cash limit-এর live হিসাব
9. [points-and-statement-check.md](points-and-statement-check.md) — রিওয়ার্ড পয়েন্ট (প্রতি কার্ডে নিয়ম, ব্যবহার → বিলে ক্রেডিট), ব্যাংকের মাসিক স্টেটমেন্টের সাথে বিল মেলানো, ডলারে কেনার সময় "কোন কার্ডে?" পরামর্শ; পয়েন্টের মেয়াদ ও যাওয়ার আগে সতর্কতা; নতুন কার্ডে একই ব্যাংকের নিয়ম এক চাপে; স্টেটমেন্ট মেলানোর মনে করানো; বিলের সাবস্ক্রিপশনে স্টেটমেন্ট দেখে টিক
   - [match-with-the-bank.md](match-with-the-bank.md) — ব্যাংকের তালিকার সাথে একটা একটা করে মিলিয়ে গরমিল খোঁজা
10. [review-and-big-purchase.md](review-and-big-purchase.md) — বছরের কার্ড হিসাব-নিকাশ (খরচ বনাম পয়েন্টে ফেরত, কোন কার্ড রাখার মতো, টিপস, দেনা শোধের বছর, জানুয়ারির সতর্কতা); বড় কেনাকাটায় দাম দিয়ে কোন কার্ড, বিলের দিন পর্যন্ত অপেক্ষার পরামর্শ
11. [fees-limit-addons.md](fees-limit-addons.md) — ভুল হতে পারে এমন ব্যাংক চার্জ (সময়মতো শোধের পরেও লেট ফি/সুদ, মওকুফ হওয়ার কথা এমন বার্ষিক ফি, দুবার চার্জ) ও "Got it back"; টানা ৬ বিল সময়মতো হলে লিমিট বাড়াতে বলার পরামর্শ; পরিবারের অ্যাড-অন কার্ড ("Who used it?", মাসিক সীমা, ধরন অনুযায়ী সীমা, মাসের হিসাব WhatsApp-এ পাঠানো ও হিসাব মেটানো — এক চাপে কয়েক মাস ও ফ্যামিলি প্ল্যানের অগ্রিম, বছরের হিসাব); নোট থেকে "What for?"; WhatsApp-এ মনে করানো; নিজের ধরন অনুযায়ী মাসিক সীমা ও খরচের প্রবণতা; লিমিট বাড়লে নতুন ব্যবহারের হার; অ্যাড-অন কার্ডের নিজের বার্ষিক ফি ও তার মওকুফ; লিমিট বাড়াতে বলা: ভালো সময় কি না, কত চাইবেন, চিঠি, ব্যাংক কী বলল
12. [split-repeat-summary.md](split-repeat-summary.md) — এক কেনাকাটা কয়েক ধরনে ভাগ (`CardSplit`, টাকা ফেরতও একইভাবে); নিয়মিত কেনাকাটা (নেটফ্লিক্স, মোবাইল প্যাকেজ, Claude/ChatGPT/Gemini একাধিক অ্যাকাউন্টে — নির্দিষ্ট দিনে আপনার হয়ে লেখা, আসার আগেই সীমায় গোনা, জায়গা না থাকলে missed, থামানো/পরেরটা বাদ/মোছা সতর্কতাসহ, দাম বদলালে জানানো, সাবস্ক্রিপশনের মতো কেনাকাটার প্রস্তাব, AI presets, ডলার সীমা ও বার্ষিক কোটা, অন্য কার্ডে সরানো; বছরে/৩/৬ মাসে একবার, ফ্রি ট্রায়াল, থামানোর তারিখ, সার্ভিসের সব অ্যাকাউন্ট একসাথে থামানো, ফ্যামিলি প্ল্যান ভাগ — সমান বা শতাংশে, বছরে একবারে বাঁচানো, "এখনো ব্যবহার করছেন?" ও বাতিলের লিংক, ডলারের ফি, এ বছরের দাম, কার সাবস্ক্রিপশনে কত, সাবস্ক্রিপশনের ক্যালেন্ডার ও ফোনের ক্যালেন্ডারে, পরিবারের সদস্য লিংকে জানান এখনো ব্যবহার করেন কিনা, বিল বন্ধের পরে কাটার দিন — পরিশোধের বেশি সময়, নবায়ন ও দাম বদলের সতর্কতা, কিছুদিনের বিরতি — নিজে থেকে আবার চালু, সব ফ্রি ট্রায়াল এক জায়গায়, বিলে স্টেটমেন্ট দেখে টিক, ড্যাশবোর্ডে "Subscriptions" টাইল); সংক্ষেপে মাস (পাতা, মাসে একবার ইমেইল — নিজের সুইচ, "এখনই ইমেইল")
13. [paid-by-card.md](paid-by-card.md) — বাজার বা খরচ কার্ডে দিলে: সেখানে "Paid with → Card" বাছলে কার্ডে নিজে থেকে ওঠে (একবারই খরচ, লিমিট যাচাই, একসাথে বদলায় ও মোছে); আগে দুবার লেখা থাকলে "Same purchase — link"
14. [ai-helper.md](ai-helper.md) — AI সহকারী: Pay plan-এ নিজের ভাষায় প্রশ্ন; যেকোনো সেবা (Groq, Claude, OpenAI…) admin বাছেন; হিসাব অ্যাপের, AI শুধু বোঝায়; একই প্রশ্নে নতুন টোকেন লাগে না
15. [healthy-use.md](healthy-use.md) — কার্ডের সুস্থ ব্যবহার (credit utilization): প্রতিটি কার্ডের নিজের সীমা (সাধারণ ৩০%, admin বদলাতে পারেন), সীমার দাগসহ meter, বিলের দিনের আগে কত দিলে সীমায় ফেরে, শেষ বিলগুলোর চার্ট ও টানা কতগুলো ভালো, ইমেইল/bell-এ মনে করানো, কেনা ও পরিশোধের ফর্মে "After this: 34%", কোন কার্ডে কিনবেন তাতে সীমা মানা; বিলের দিনের আগে আসা নিয়মিত কেনাকাটাও হিসাবে; pay plan-এ "Your bill days ahead" ও "Keep my cards healthy" switch; বছরের হিসাব-নিকাশে প্রবণতা; ব্যাংকের কাস্টমার কেয়ার নম্বরে এক ট্যাপে কল
16. [looking-after-a-card.md](looking-after-a-card.md) — কার্ডের দেখাশোনা: ব্যাংকে অভিযোগ (নম্বরসহ, না মিটলে মনে করানো, "Got it back"), কার্ড হারালে ব্লক ও নতুন কার্ডের নম্বর (কোন সাবস্ক্রিপশনে নতুন নম্বর লাগবে), বাংলাদেশ ব্যাংকে চিঠি, limit বদলের ইতিহাস, অটো-ডেবিটের পেমেন্ট নিজে থেকে লেখা; ব্যাংকে তৈরি অভিযোগের চিঠি (বাংলা/ইংরেজি, PDF), ব্যাংকের SMS paste করে পেমেন্ট মেলানো; এয়ারপোর্ট লাউঞ্জ কতবার বাকি; কার্ড হারালে ধাপে ধাপে কী করবেন (ইন্টারনেট ছাড়াও)
17. [dashboard-where-money.md](dashboard-where-money.md) — পাঁচ ট্যাবের কার্ডের পাতা: দ্রুত কাজ, এরপর কোন বিল (কত দিন বাকি, দেওয়ার মতো টাকা আছে কি না), কার্ডগুলো, "কার্ডের টাকা এখন কোথায়", প্রতিটি কার্ডের আলাদা রং
18. [record-from-sms.md](record-from-sms.md) — ব্যাংকের SMS paste করলে রেকর্ডের ফর্ম নিজে ভরে: কোন কার্ড, কত, কবে, কোন দোকান বা মার্চেন্ট; এক সপ্তাহের অনেক SMS একসাথে টিক দিয়ে; ডলারের অংশে টাকা সরানোর SMS
19. [statement-pdf.md](statement-pdf.md) — ব্যাংকের স্টেটমেন্ট PDF: অঙ্ক নিজে ভরে, না লেখা কেনাকাটা দেখায়; ব্যাংকের সাজানো একবার দেখিয়ে দিলে শিখে নেয়
20. [card-rules.md](card-rules.md) — বাংলাদেশ ব্যাংকের নিয়ম (মূল circular-এর সাথে মেলানো): সুদ, নগদ ও আগাম টাকার সীমা (admin বদলাতে পারেন), ব্যাংক বন্ধের দিন, নিয়মের বাইরের চার্জ, ব্যাংক কী বদলাল তার ইতিহাস, আপনার অধিকারের পাতা
21. [closing-a-card.md](closing-a-card.md) — কার্ড একেবারে বন্ধ করা (ধাপ, চিঠি, কর্মদিবস গোনা), আর অনেক দিন ব্যবহার না হওয়া কার্ড; বন্ধ করলে pay plan, লিমিট ও পয়েন্টে কী বদলাবে
22. [moving-money-charges.md](moving-money-charges.md) — কার্ড → bKash/Nagad/Rocket/Upay-এ প্রতিটি ব্যাংকের চার্জ, সেখান থেকে কার্ডের বিল/ডেবিট কার্ড/ব্যাংকে প্রতিটির চার্জ; সর্বোচ্চ, মাসে ফ্রি, ভ্যাট, অফার; Visa/Mastercard/Amex ভেদে আলাদা চার্জ; টাকায় তুলনা, পুরো চক্র, "মনে রাখুন", দিনে/মাসে সীমা; অফার শেষের আগে জানানো; সদ্য যোগ করা কার্ডের ৳৫০০ সীমা
23. [charge-check.md](charge-check.md) — মাসে একবার: ব্যাংক ও ওয়ালেট আসলে যত কেটেছে তা রেকর্ড আর সেভ করা চার্জের সাথে মেলানো, ঠিক করা, কারণ জানতে চাওয়ার মেসেজ
24. [ways-compared.md](ways-compared.md) — বছরে merchant, ওয়ালেট, কার্ড থেকে কার্ড আর নগদ: প্রতি ৳১০০-তে কত খরচ, কত বাঁচল
25. [best-card-and-offers.md](best-card-and-offers.md) — মাসের কোন দিনে কোন কার্ডে সবচেয়ে বেশি সময় (ক্যালেন্ডার), দোকানে কার্ডের অফার মনে করানো; অফারের কতটা ব্যবহার হলো, কত বাকি
26. [salary-to-plan.md](salary-to-plan.md) — বেতন এলে কত টাকা কার্ডের জন্য, জিজ্ঞেস করে প্ল্যানে বসানো
27. [month-review.md](month-review.md) — মাস শেষে প্ল্যান কী বলেছিল, কী করেছেন, পার্থক্যে কত গেল বা বাঁচল
28. [everyday-shopping.md](everyday-shopping.md) — কার্ডে রোজকার কেনাকাটা প্ল্যানে ধরা, দেনা শেষের আসল দিন
29. [merchant-money-question.md](merchant-money-question.md) — merchant টাকাটা দিয়েছেন কি না জিজ্ঞেস, না দিলে বা খরচ হলে প্ল্যানে কী হয়
30. [merchant-give-back-time.md](merchant-give-back-time.md) — merchant কবে, কয়টায় টাকা ফেরত দেবেন লেখা; সময়ে না এলে তাঁকে ইমেইল, আপনাকে সতর্কতা ও ইমেইল
31. [merchant-turnaround.md](merchant-turnaround.md) — merchant সাধারণত কত দিনে ফেরত দেন তা শেখা, আর প্ল্যানে তা মানা
32. [shopping-this-month.md](shopping-this-month.md) — এ মাসের কার্ডের কেনাকাটা সাধারণের চেয়ে বেশি হলে জানানো
33. [plan-walk.md](plan-walk.md) — pay plan প্রথমবার নিজের অঙ্ক দিয়ে ধাপে ধাপে দেখা
34. [merchant-own-page.md](merchant-own-page.md) — merchant-এর নিজের পেজ: "টাকা দিয়েছি" বা "আরও সময় লাগবে", আপনি এক চাপে মেনে নেন; একটা অংশ এলে বাকিটা কবে
35. [merchant-report-card.md](merchant-report-card.md) — কে কথা রাখেন, কে কত খরচ করান, বছর ধরে
36. [merchant-choice.md](merchant-choice.md) — কোন বিলে কোন merchant: সস্তা, সময়মতো, আর কথা রাখেন এমন; "Why Rahim?"
37. [lower-cut.md](lower-cut.md) — merchant-এর কাছে কম cut চাওয়া: কত বাঁচত, তৈরি মেসেজ, রাজি হলে নতুন cut (আজ বা সামনের কোনো দিন থেকে), তারপরও বেশি নিলে জানানো
38. [plan-kept-ready.md](plan-kept-ready.md) — pay plan আগে থেকে তৈরি রাখা, যাতে পাতা সঙ্গে সঙ্গে খোলে
39. [merchant-limit.md](merchant-limit.md) — একজন merchant-এর কাছে একসাথে সর্বোচ্চ কত টাকা: সীমা, সতর্কতা, অন্য কে পারবেন
40. [practice-mode.md](practice-mode.md) — প্র্যাকটিস: একজন merchant বন্ধ করে দিলে plan কেমন হতো, কিছু না বদলে
41. [year-on-one-page.md](year-on-one-page.md) — এক পেজে পুরো বছর: cut, ফি, সুদ, ভালো ও দামি merchant, কী বদলাবেন
42. [finding-things.md](finding-things.md) — কার্ডের সব পাতা খুঁজে পাওয়া: উপরের বার (নিজের মতো সাজানো যায়), "All" বাক্স, পাশের মেনু ও খোঁজা; **নতুন কার্ড-পাতা বানালে `nav.py`-তে যোগ করুন**
43. [refunds-to-come.md](refunds-to-come.md) — দোকানের ফেরত বা ক্যাশব্যাক আসার অপেক্ষা: কে, কত, কবের মধ্যে; দেরি হলে জানানো, চাওয়ার মেসেজ তৈরি
44. [pay-less.md](pay-less.md) — পুরো বিল দিতে না পারলে: কিছুটা দিলে কত খরচ, বাকিটা শোধের উপায়গুলো পাশাপাশি
45. [why-this-bill.md](why-this-bill.md) — বিলটা আগেরটার চেয়ে বেশি বা কম কেন
46. [before-you-travel.md](before-you-travel.md) — বেড়াতে যাওয়ার আগে: বাইরে থাকতে কোন বিল, কোন কার্ড নেবেন, কী কী করে যাবেন
47. [new-card-on-offer.md](new-card-on-offer.md) — ব্যাংক নতুন কার্ড নিতে বলছে: আপনার কেনাকাটায় লাভ হবে কি না, কোন দিনে বিল চাইবেন, সই করার আগে কী জানবেন
48. [move-a-balance.md](move-a-balance.md) — আরেক ব্যাংক দেনা নিতে চায়: ফি ও সুদ merchant, EMI ও রেখে দেওয়ার পাশে, কত ফি পর্যন্ত লাভ, এক চাপে লেখা
49. [cib-report.md](cib-report.md) — CIB রিপোর্ট কীভাবে দেখবেন, কী থাকার কথা, ভুল হলে চিঠি
50. [card-papers.md](card-papers.md) — চুক্তি, ফি-র তালিকা, বন্ধের চিঠির ছবি; চিঠি না এলে মনে করানো
51. [first-month.md](first-month.md) — নতুন কার্ডের প্রথম মাসের ধাপ, প্রতিটির দিনসহ
52. [tax-year.md](tax-year.md) — ট্যাক্স রিটার্নের জন্য ৩০ জুনের দেনা ও বছরের কেনাকাটা

## কোড

| ফাইল | দায়িত্ব |
|---|---|
| [models.py](../../apps/cards/models.py) | ডেটা |
| [services.py](../../apps/cards/services.py) | সব হিসাব: বিল, EMI, limit, merchant, রুট |
| [forms.py](../../apps/cards/forms.py) | যাচাই (limit guard এখানে) |
| [plan.py](../../apps/cards/plan.py) | pay plan simulation |
| [check.py](../../apps/cards/check.py) | merchant-এ দেওয়ার আগে যাচাই |
| [charge_check.py](../../apps/cards/charge_check.py), [ways.py](../../apps/cards/ways.py) | চার্জ মেলানো; কোন পথে কত খরচ |
| [fee_sms.py](../../apps/cards/fee_sms.py) | ওয়ালেটের SMS থেকে চার্জ মেলানো |
| [best_day.py](../../apps/cards/best_day.py), [offers.py](../../apps/cards/offers.py), [use_views.py](../../apps/cards/use_views.py) | কোন দিনে কোন কার্ড; কার্ডের অফার |
| [held.py](../../apps/cards/held.py) | বিলের জন্য রাখা কার্ডের টাকা |
| [usual.py](../../apps/cards/usual.py), [open_money.py](../../apps/cards/open_money.py) | রোজকার কেনাকাটা; merchant-এর কাছে থাকা টাকার প্রশ্ন |
| [promise.py](../../apps/cards/promise.py), [turnaround.py](../../apps/cards/turnaround.py) | merchant-এর বলা ফেরতের সময় ও ইমেইল; সাধারণত কত দিন লাগে |
| [claims.py](../../apps/cards/claims.py), [claim_views.py](../../apps/cards/claim_views.py) | merchant-এর নিজের পেজ, তাঁর কথা ও আপনার উত্তর |
| [report_card.py](../../apps/cards/report_card.py) | merchant-দের রিপোর্ট কার্ড |
| [lower_cut.py](../../apps/cards/lower_cut.py), [risk.py](../../apps/cards/risk.py) | কম cut চাওয়া ও দেওয়া কথা; একজনের কাছে সর্বোচ্চ কত |
| [practice.py](../../apps/cards/practice.py), [year_end.py](../../apps/cards/year_end.py) | প্র্যাকটিস; এক পেজে পুরো বছর |
| [shop_limit.py](../../apps/cards/shop_limit.py), [plan_tour.py](../../apps/cards/plan_tour.py) | এ মাসের কেনাকাটা; প্ল্যানের প্রথম দেখা |
| [review.py](../../apps/cards/review.py) | বছরের কার্ড হিসাব-নিকাশ |
| [watch.py](../../apps/cards/watch.py) | ভুল ব্যাংক চার্জ, লিমিট বাড়ানোর পরামর্শ, অ্যাড-অন কার্ডের হিসাব, ধরন অনুযায়ী যোগফল (`cat_sums`, ভাগসহ) |
| [repeats.py](../../apps/cards/repeats.py) | নিয়মিত কেনাকাটা: দিন, আপনার হয়ে লেখা, এ মাসে বাকি |
| [care.py](../../apps/cards/care.py) | অভিযোগ, হারানো ও নতুন কার্ড, limit-এর ইতিহাস, অটো-ডেবিট লেখা |
| [care_views.py](../../apps/cards/care_views.py), [limit_ask.py](../../apps/cards/limit_ask.py), [new_card.py](../../apps/cards/new_card.py) | হারানো কার্ডের ধাপ, লিমিট বাড়াতে বলা, নতুন কার্ডের হিসাব |
| [without.py](../../apps/cards/without.py) | কার্ডটা বন্ধ করলে কী বদলাবে |
| [bank_views.py](../../apps/cards/bank_views.py), [balance_move.py](../../apps/cards/balance_move.py), [cib.py](../../apps/cards/cib.py), [papers.py](../../apps/cards/papers.py), [first_month.py](../../apps/cards/first_month.py), [tax_year.py](../../apps/cards/tax_year.py) | দেনা সরানো, CIB, কাগজপত্র, প্রথম মাস, ট্যাক্সের হিসাব |
| [guard.py](../../apps/cards/guard.py) | কোনো বদলেই (কমানো, মোছা, সরানো, Undo) কার্ড limit পার নয় |
| [rules.py](../../apps/cards/rules.py) | বাংলাদেশ ব্যাংকের সীমা, কার্ডের শর্ত বদলের ইতিহাস |
| [bankdays.py](../../apps/cards/bankdays.py) | ব্যাংক বন্ধের দিন, কর্মদিবস গোনা |
| [closing.py](../../apps/cards/closing.py) | কার্ড বন্ধ করা, ব্যবহার না হওয়া কার্ড |
| [merchant_text.py](../../apps/cards/merchant_text.py) | merchant-কে SMS/WhatsApp |
| [money.py](../../apps/cards/money.py) | কার্ডের টাকা এখন কোথায় |
| [letter.py](../../apps/cards/letter.py), [sms.py](../../apps/cards/sms.py) | ব্যাংকে অভিযোগের চিঠি; ব্যাংকের SMS পড়া |
| [from_sms.py](../../apps/cards/from_sms.py) | SMS থেকে নতুন রেকর্ড: কোন কার্ড, মার্চেন্ট, আগে লেখা আছে কি না |
| [many.py](../../apps/cards/many.py) | একসাথে অনেক রেকর্ড: টিকের তালিকা, সেভ |
| [bank_pdf.py](../../apps/cards/bank_pdf.py) | ব্যাংকের স্টেটমেন্ট PDF পড়া ও মেলানো |
| [summary.py](../../apps/cards/summary.py) | সংক্ষেপে মাস |
| [alerts.py](../../apps/cards/alerts.py), [email.py](../../apps/cards/email.py) | সতর্কতা |
| [paid_by_card.py](../../apps/cards/paid_by_card.py) | বাজার/খরচ কার্ডে: "Paid with", কার্ডের রেকর্ড পিছু নেওয়া, দুবার লেখা খোঁজা ও লিংক |
| [ai.py](../../apps/cards/ai.py) | AI সহকারী: তথ্যের তালিকা (`facts`), tools (`try_purchase`, `try_own_money`, `month_steps`), প্রশ্নে অঙ্ক থাকলে আগেই যাচাই, `ask` |
| [statements.py](../../apps/cards/statements.py) | PDF/Excel: বিল (`card_report`), সব রেকর্ড (`card_history_report`), merchant statement (`merchant_report`, `merchant_pdf`) |
| [usdfix.py](../../apps/cards/usdfix.py) | ডলারের বিল টাকায় দিলে: খোঁজা, টিক (পেমেন্ট ভাগ), সময় ধরে ইমেইল |
| [views.py](../../apps/cards/views.py) | পাতা |

## মূল নীতি

1. কার্ডে দেনা **কখনো হাতে লেখা হয় না** (শুরুর balance ছাড়া); এন্ট্রি থেকে হিসাব হয়।
2. **কোনো কার্ড limit পার করতে পারবে না।** এই যাচাই শিথিল করবেন না। নতুন দেনায় `forms.over_limit`, আগের রেকর্ড বদলাতে `guard`।
3. কার্ডের পুরো নম্বর কখনো রাখা হয় না — ঐচ্ছিকভাবে শেষ ৪ সংখ্যা।
4. Merchant চক্র (কার্ড → merchant → টাকা ফেরত / বিল পরিশোধ) সচল রাখতে হবে; merchant-এর কাছে পাওনা Home ও যাকাতে receivable।

## টেস্ট

[apps/cards/tests/](../../apps/cards/tests/)
