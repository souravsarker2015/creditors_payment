# FinTrack — Developer documentation

এই ফোল্ডারে পুরো অ্যাপের developer ডক, বাংলায় (code identifier, URL ও ফাইলের নাম ইংরেজিতে)।

> **নিয়ম:** কোনো feature যোগ, বদল বা বাদ দিলে **একই কাজের অংশ হিসেবে** সংশ্লিষ্ট ডক হালনাগাদ করুন। নতুন feature-এ নতুন ফাইল এবং নিচের সূচিতে একটি লাইন; feature মুছলে তার ফাইল ও link মুছুন। ([CLAUDE.md](../CLAUDE.md))

নতুন হলে আগে পড়ুন: [overview](01-architecture/overview.md) → আপনার অংশের README।

যা ঠিক হয়েছে কিন্তু এখনো বানানো হয়নি: [ভবিষ্যতের কাজ (backlog)](backlog.md)

## 01 — Architecture

- [প্রকল্পের গঠন](01-architecture/overview.md)
- [Settings ও deployment](01-architecture/settings-and-deployment.md)
- [Front end ও অনুবাদ](01-architecture/frontend-and-i18n.md)
- [টেস্ট ও নিয়ম](01-architecture/testing-and-conventions.md)

## 02 — Account

- [সূচি](02-accounts/README.md)
- [Authentication ও নিরাপত্তা](02-accounts/authentication.md)
- [দুই ধাপের সাইন ইন](02-accounts/two-step-sign-in.md)
- [কুইক লক: দূরে থাকলে PIN](02-accounts/quick-lock.md)
- [বড় কাজের আগে PIN](02-accounts/pin-before-big-actions.md)
- [টাকার অঙ্ক লুকানো](02-accounts/hide-amounts.md)
- [নিরাপত্তার ইতিহাস](02-accounts/security-history.md)
- [ভরসার মানুষ](02-accounts/trusted-person.md)
- ["আমার কিছু হলে" কাগজ](02-accounts/if-something-happens.md)
- [মাসের নিরাপত্তার সারসংক্ষেপ](02-accounts/monthly-security-summary.md)
- [আঙুলের ছাপ বা মুখ দিয়ে সাইন ইন](02-accounts/passkeys.md)
- [নিরাপত্তার ইমেইল ও "This wasn't me"](02-accounts/security-alerts.md)
- [পছন্দ ও ব্যবহারকারী](02-accounts/preferences-and-users.md)

## 03 — ব্যক্তিগত ও ঘরের হিসাব

- [খাতার সাধারণ নিয়ম](03-personal-finance/00-shared-ledger-rules.md)
- [পাওনাদার (creditors)](03-personal-finance/creditors.md) — লিস্টে নিষ্ক্রিয় আলাদা রাখা/ধরা, নতুন ফিল্টার, cards/table, Excel/PDF download মোটসহ, বাংলায় নাম, rich-text নোট (মোটা/বাঁকা/দাগ, লেখার রং, হাইলাইট), সই করার জায়গা, বিবরণী PDF
- [দেনাদার (debtors)](03-personal-finance/debtors.md) — পাওনাদারের মতোই (বাংলায় নাম, rich-text নোট, বিবরণী PDF)
- [কবে ঋণমুক্ত হবেন](03-personal-finance/pay-back-plan.md) — মাসে একটা পরিমাণ: আগে কাকে, কত, কার হিসাব কবে শেষ, সুদ ও কার্ডসহ; দেরি হলে নতুন দিনের মেসেজ; টাকা এলে কাকে দেবেন; মাস শেষে কথামতো হলো কি না; দেনাদার না দিলে কী হবে
- [কবে ফেরত পাব](03-personal-finance/pay-me-back.md) — প্রতিটি দেনাদার এত দিন যেভাবে দিয়েছেন তা দেখে টাকা ফেরতের সম্ভাব্য দিন
- [বাড়তি টাকা এসেছে](03-personal-finance/extra-money.md) — বোনাস বা উপহার: হাতে কত রাখবেন, কাকে কত, সঞ্চয়ে কত, কত আগে ঋণমুক্ত
- [আয় ছাড়া একটা মাস](03-personal-finance/no-income.md) — টাকা কত দিন চলবে, কোনটা দিতেই হবে, কার কাছে সময় চাইবেন
- [ছেড়ে দেওয়া, মাফ পাওয়া, দোকানের ছাড়](03-personal-finance/let-it-go.md) — বাকি কমে, কিন্তু টাকা নড়ে না
- [বিল ভাগ করা](03-personal-finance/split-a-bill.md) — একটা বিল, প্রত্যেকের ভাগ নিজে থেকে তাঁর খাতায়, মেসেজ তৈরি
- [ট্যুর: অনেক বিল](03-personal-finance/trips.md) — কে কোন বিল দিয়েছেন, শেষে সবচেয়ে কম কয়টা লেনদেনে সব শোধ
- [ধার দেওয়া জিনিস](03-personal-finance/things-lent.md) — বই, ড্রিল, চার্জার কার কাছে, কবে থেকে, ফেরত চাওয়ার মেসেজ
- [টাকা কোথায় যাবে](03-personal-finance/pay-to.md) — তাঁদের বিকাশ বা ব্যাংক নম্বর এক চাপে কপি, আপনারটা টাকা চাওয়ার মেসেজে
- [সই করার ধারের কাগজ](03-personal-finance/loan-paper.md) — এক পাতার PDF, দুজন ও সাক্ষীর সই, সই করা কাগজের ছবি
- [একে একে মনে করানো](03-personal-finance/remind-round.md) — যাঁদের কাছে টাকা পাওনা (দেনাদার, merchant, পরিবারের কার্ড) এক পাতায়, WhatsApp/SMS মেসেজ তৈরি, আজ কাকে মনে করানো হলো; "৫ তারিখে দেব" এক চাপে রাখা (তাঁদের দেওয়া দিন, আর পাওনাদার/দোকানকে আপনার দেওয়া দিন); কবে মনে করালেন ও কবে টাকা এলো তার ইতিহাস
- [কে সময়মতো দেন](03-personal-finance/who-pays-on-time.md) — দেনাদার, merchant ও পরিবার পাশাপাশি: কতবার সময়মতো, টাকা সাধারণত কত দিন থাকে; দেওয়ার আগে ইঙ্গিত; আর আপনি নিজে কেমন দেন
- [টাকা থাকবে কি?](03-personal-finance/is-the-money-there.md) — ধার, শোধ বা দিন দেওয়ার আগে: সামনের দেনা মিটিয়েও টাকা থাকবে কি না
- [দোকানের বাকি](03-personal-finance/shops.md) — বাংলা নাম, রঙিন নোট, তালিকা PDF/Excel-এ
- [Contributors](03-personal-finance/contributors.md) — বাংলা নাম, রঙিন নোট, তালিকা PDF/Excel-এ
- [উপহারের খাতা](03-personal-finance/gift-book.md) — বিয়ে, জন্মদিন, ঈদে কী দিয়েছেন ও পেয়েছেন, ফিরতি কত দেবেন
- [Wallets](03-personal-finance/wallets.md) — ব্যালেন্সের নিয়ম, ট্রান্সফার, আর ব্যাংকের মতো বিবরণী PDF/Excel-এ
- [ব্যালান্স মিলিয়ে নেওয়া](03-personal-finance/check-your-balances.md) — সব ওয়ালেট ও কার্ড এক পাতায় আসলের সাথে মেলানো, পার্থক্য একবারে ঠিক, মাসে একবার মনে করানো; বারবার ভুল হলে সেটা আগে মেলাতে বলা
- [এই সপ্তাহ](03-personal-finance/this-week.md) — আজ আর পরের ৬ দিনে কী দেবেন, কার কাছে চাইবেন, কী মিলিয়ে দেখবেন, প্রতিটা এক চাপে
- [আপনার বছর](03-personal-finance/your-year.md) — পুরো বছর এক পাতায়, সেরা মাস, দেনা-পাওনা তখন আর এখন, আসল খরচ থেকে সামনের বছরের বাজেট
- [একটা লেনদেনের রসিদ](03-personal-finance/payment-slip.md) — কত দেওয়া হলো আর কত বাকি, কথায় অঙ্ক, PDF আর তৈরি WhatsApp/SMS বার্তা
- [ওয়ালেটের হিসাব একটা একটা করে মেলানো](03-personal-finance/match-a-wallet.md) — bKash বা ব্যাংকের তালিকার সাথে টিক দিয়ে গরমিল খোঁজা, কোন রেকর্ডে হতে পারে তার ইঙ্গিত; শেষ মেলা মনে রাখা, আগের মেলানোর তালিকা
- [মেসেজে নিজের কথা](03-personal-finance/your-own-words.md) — WhatsApp/SMS-এর তৈরি মেসেজ নিজের ভাষায়, বাংলা ও ইংরেজিতে
- [প্রতিজনের নিজের ভাষা](03-personal-finance/language-for-each-person.md) — কারও জন্য বাংলা, কারও জন্য ইংরেজি: মেসেজ, বিবরণী, রসিদ নিজে নিজে সেই ভাষায়
- [আয়](03-personal-finance/income.md)
- [খরচ ও বাজার](03-personal-finance/expense.md)
- [রসিদ ও ওয়ারেন্টি](03-personal-finance/warranties.md) — রসিদের ছবি, শেষ দিন, শেষ হওয়ার আগে জানানো
- [Recurring](03-personal-finance/recurring-schedules.md) — worker চালু থাকলে ঘণ্টায় সবার জন্য, নইলে পাতা খুললে
- [Budget](03-personal-finance/budgets.md)
- [Goal](03-personal-finance/goals.md)
- [সমিতি](03-personal-finance/samity.md) — প্রতিবার কত জমা, কার পালা, আপনার পালা কবে; আপনি চালালে কে দিয়েছে আর কে দেয়নি
- [বছরের বড় খরচ](03-personal-finance/big-costs.md) — ঈদ, স্কুলের ফি, বীমা: মাসে কত সরিয়ে রাখবেন
- [ঘরের সদস্য](03-personal-finance/household.md) — উপরের বার, দ্রুত ট্যাব, এক চাপে ফেরত দেওয়া, প্রতি সদস্যকে মাসের হিসাব WhatsApp-এ; তালিকা ও হিসাব PDF/Excel-এ
- [কিস্তির পরিকল্পনা](03-personal-finance/plans.md)
- [যাকাত](03-personal-finance/zakat.md) — বছরের যাকাতের দিন ও তার আগে মনে করানো; কত দেওয়া হলো, বছর ধরে তালিকা
- [Home, net worth](03-personal-finance/overview-home-networth.md)
- [Upcoming, রিপোর্ট, reminder](03-personal-finance/upcoming-report-reminders.md) — কোন খরচ বাড়ল-কমল

## 04 — ক্রেডিট কার্ড

- [সূচি](04-cards/README.md)
- [মডেল ও এন্ট্রি](04-cards/data-model-and-entries.md) — "আগের মতোই?" এক ট্যাপে আবার
- [কার্ডের পাতা: দ্রুত কাজ, এরপর কোন বিল, কার্ডের টাকা এখন কোথায়](04-cards/dashboard-where-money.md) — পাতা আসে দুই ভাগে; দেরি হওয়া বিল একবারই, ফলসহ
- [ব্যাংকের SMS থেকে নতুন রেকর্ড](04-cards/record-from-sms.md) — একটা বা এক সপ্তাহের সব একসাথে
- [ব্যাংকের স্টেটমেন্ট PDF পড়া](04-cards/statement-pdf.md)
- [বাংলাদেশ ব্যাংকের নিয়ম ও আপনার অধিকার](04-cards/card-rules.md) — মূল circular-এর সাথে মেলানো: সুদ, নগদ, আগাম টাকা, ব্যাংক বন্ধের দিন, নিয়মের বাইরের চার্জ
- [কার্ড একেবারে বন্ধ করা, আর ব্যবহার না হওয়া কার্ড](04-cards/closing-a-card.md)
- [বিল চক্র ও limit](04-cards/billing-and-limits.md) — কোনো বদল, মোছা বা Undo-তেও limit পার নয়
- [EMI, ফ্ল্যাট রেট, "মার্চেন্ট নাকি ইএমআই?", কিস্তিতে কেনা, আগে শোধ, শেষ তারিখের আগে জানানো](04-cards/emi.md)
- [Merchant ও মোবাইল ব্যাংকিং](04-cards/merchants-and-mobile-banking.md) — একই দিনে কয়েকবার দিলে একবারে লেখাও
- [টাকা সরানোর চার্জ: কোন ব্যাংক, কোন ওয়ালেট কত কাটে](04-cards/moving-money-charges.md)
- [চার্জ কি মিলেছে? মাসে একবার মেলানো](04-cards/charge-check.md)
- [কোন দিনে কোন কার্ড, আর কার্ডের অফার](04-cards/best-card-and-offers.md) — ব্যাংকের মেসেজ paste করলে অফারের ফর্ম ভরে যায়
- [কোন পথে কত খরচ হলো: merchant, ওয়ালেট, কার্ড থেকে কার্ড](04-cards/ways-compared.md)
- [Pay plan ও check](04-cards/pay-plan-and-check.md) — এ মাসে ও পরের মাসে কোন কার্ডে কত, কবে; "Mark as done"; আরও আগে মুক্তির স্লাইডার; কোনো মাসে আলাদা টাকা; আপনার অগ্রগতি (% শোধ, অভিনন্দন); বেতনের দিন ও মনে করানো; দিন পেরোলে আজকের নিরাপদ পথ; মাসিক ইমেইলে প্ল্যান; এ মাসের গতি; সাফল্যের তালিকা; দেরি করা merchant-কে আগে বলা; "Card step today" (হোম স্ক্রিন শর্টকাট, "Thinking of buying?"); "Did Rahim pay it?" (বিল ও ফেরত টাকা); "Who pays on time"; আপনার বছর ও পরের বছরের লক্ষ্য; কার্ড শেষ হলে সঞ্চয়ের লক্ষ্য ও অগ্রগতি (পূর্ণ হলে কী এরপর); WhatsApp-এ মনে করানো; merchant-এর note; আবার দেনা জমলে সতর্কতা (অ্যাড-অন কার্ডের অংশ, এক চাপে মাসিক সীমা); merchant-কে আগের দিন জানানো (পাঠানো মনে রাখা); সঞ্চয়ের মাইলফলক; নতুন বিল ও plan-এর ভাগ (সেখানেই স্টেটমেন্ট মেলানো)
- [বেতন এলে: কত টাকা কার্ডের জন্য](04-cards/salary-to-plan.md)
- [মাস শেষে: প্ল্যান কী বলেছিল, আপনি কী করেছেন, শোধের কত কাছে এলেন](04-cards/month-review.md)
- [কার্ডে রোজকার কেনাকাটা প্ল্যানে ধরা](04-cards/everyday-shopping.md)
- [merchant টাকাটা দিয়েছেন কি না](04-cards/merchant-money-question.md)
- [merchant কবে, কয়টায় টাকা ফেরত দেবেন; না দিলে ইমেইল ও সতর্কতা](04-cards/merchant-give-back-time.md)
- [merchant সাধারণত কত দিনে ফেরত দেন](04-cards/merchant-turnaround.md)
- [merchant-এর নিজের পেজ: "টাকা দিয়েছি", "আরও সময় লাগবে"](04-cards/merchant-own-page.md)
- [merchant-দের রিপোর্ট কার্ড](04-cards/merchant-report-card.md)
- [কোন বিলে কোন merchant](04-cards/merchant-choice.md) — merchant না পারলে বা দেরি করলে এক চাপে পরের ভালো জন
- [merchant-এর কাছে কম cut চাওয়া](04-cards/lower-cut.md)
- [একজন merchant-এর কাছে সর্বোচ্চ কত টাকা](04-cards/merchant-limit.md)
- [প্র্যাকটিস: একজন merchant বন্ধ করে দিলে](04-cards/practice-mode.md)
- [এক পেজে কার্ডের পুরো বছর](04-cards/year-on-one-page.md)
- [যে রিফান্ড আসবে](04-cards/refunds-to-come.md)
- [পুরো বিল দিতে না পারলে](04-cards/pay-less.md)
- [এই বিল আগেরটার চেয়ে বেশি কেন](04-cards/why-this-bill.md)
- [বেড়াতে যাওয়ার আগে](04-cards/before-you-travel.md)
- [ব্যাংক নতুন কার্ড নিতে বলছে](04-cards/new-card-on-offer.md)
- [নতুন কার্ডের প্রথম মাস](04-cards/first-month.md)
- [দেনা অন্য ব্যাংকে সরানো](04-cards/move-a-balance.md)
- [CIB রিপোর্ট](04-cards/cib-report.md)
- [কার্ডের কাগজপত্র](04-cards/card-papers.md)
- [ট্যাক্স রিটার্নের জন্য কার্ডের হিসাব](04-cards/tax-year.md)
- [Pay plan আগে থেকে তৈরি রাখা](04-cards/plan-kept-ready.md)
- [এ মাসের কার্ডের কেনাকাটা](04-cards/shopping-this-month.md)
- [Pay plan প্রথমবার ধাপে ধাপে](04-cards/plan-walk.md)
- [সতর্কতা, তারিখ, fee মওকুফ ও তার মনে করানো](04-cards/alerts-dates-waiver.md) — অটো-ডেবিট, ফি-তে VAT, প্রথম বছর ফ্রি, ক্যালেন্ডার বছর ধরে গোনা
- [ডলার অংশ (dual-currency, যেকোনো কার্ডে "Currency conversion": BDT ⇄ USD, ডলার ফি, বছরের ডলার কোটা)](04-cards/dollar-part.md) — ডলারের রেকর্ডে নীল "$ USD" ব্যাজ; বিল টাকায় দিলে কাস্টমার কেয়ারকে বলা (টিক বক্স, সময় ধরে ইমেইল); রেকর্ডে শুধু ডলার
- ["আমার কার্ড" তালিকা](04-cards/card-list.md)
- [কার্ডের পাতাগুলো খুঁজে পাওয়া (উপরের বার, "All" বাক্স, merchant-এর তালিকা, খোঁজা)](04-cards/finding-things.md)
- [রিওয়ার্ড পয়েন্ট (মেয়াদসহ), স্টেটমেন্ট মেলানো ও মনে করানো, বিলের সাবস্ক্রিপশনে টিক, ডলারের জন্য কোন কার্ড, একই ব্যাংকের নিয়ম](04-cards/points-and-statement-check.md)
- [ব্যাংকের সাথে মেলানো](04-cards/match-with-the-bank.md) — একটা একটা করে টিক দিয়ে গরমিল খোঁজা, কোন রেকর্ডে গরমিল হতে পারে তার ইঙ্গিত
- [বছরের কার্ড হিসাব-নিকাশ ও বড় কেনাকাটায় কোন কার্ড](04-cards/review-and-big-purchase.md)
- [ভুল ব্যাংক চার্জ, লিমিট বাড়ানো, পরিবারের অ্যাড-অন কার্ড (ধরন অনুযায়ী সীমা, মাসের ও বছরের হিসাব, হিসাব মেটানো — এক চাপে কয়েক মাস ও অগ্রিম, WhatsApp-এ মনে করানো), নোট থেকে ধরন, নিজের মাসিক সীমা ও খরচের প্রবণতা](04-cards/fees-limit-addons.md)
- [বাজার বা খরচ কার্ডে দিলে — একবার লিখলেই কার্ডেও ওঠে ("Paid with → Card", একবারই খরচ, লিমিট যাচাই, আগে দুবার লেখা থাকলে লিংক)](04-cards/paid-by-card.md)
- [AI সহকারী — কার্ড নিয়ে নিজের ভাষায় প্রশ্ন (Groq/Claude/OpenAI admin বাছেন, হিসাব অ্যাপের, টোকেন কম)](04-cards/ai-helper.md)
- [কার্ডের সুস্থ ব্যবহার — লিমিটের কত % দেনা (প্রতিটি কার্ডে নিজের সীমা, সাধারণ ৩০%), বিলের দিনের আগে কত দিতে হবে (আসন্ন নিয়মিত কেনাকাটাসহ), ইমেইল ও bell-এ মনে করানো, শেষ বিলগুলোর চার্ট, pay plan-এর বিল-দিন, বছরের প্রবণতা, ব্যাংকে এক ট্যাপে কল](04-cards/healthy-use.md)
- [কার্ডের দেখাশোনা — ব্যাংকে অভিযোগ, হারানো কার্ড ও নতুন নম্বর, limit-এর ইতিহাস, অটো-ডেবিট নিজে থেকে লেখা, ব্যাংকে তৈরি চিঠি, ব্যাংকের SMS মেলানো](04-cards/looking-after-a-card.md)
- [এক কেনাকাটা কয়েক ধরনে ভাগ, নিয়মিত কেনাকাটা (নেটফ্লিক্স, মোবাইল প্যাকেজ, একাধিক অ্যাকাউন্টের Claude/ChatGPT/Gemini, বার্ষিক প্ল্যান, ফ্রি ট্রায়াল, থামানোর তারিখ, ফ্যামিলি প্ল্যান — সমান বা শতাংশে, এ বছরের দাম, বাতিলের লিংক, কার সাবস্ক্রিপশনে কত, সাবস্ক্রিপশনের ক্যালেন্ডার ও ফোনের ক্যালেন্ডারে, সদস্যদের "এখনো ব্যবহার করি?" লিংক, পরিশোধের বেশি সময়ের দিন, নবায়ন ও দাম বদলের সতর্কতা, কিছুদিনের বিরতি, সব ফ্রি ট্রায়াল এক জায়গায়, ড্যাশবোর্ডের সাবস্ক্রিপশন টাইল), সংক্ষেপে মাস ও মাসিক ইমেইল](04-cards/split-repeat-summary.md)

## 05 — ব্যবসা (খামার)

- [সূচি](05-business/README.md)
- [Access ও সাধারণ নিয়ম](05-business/00-core-access-and-conventions.md)
- [Home ও দিনের সারসংক্ষেপ](05-business/home-and-daily-summary.md)
- [পুকুর ও cycle](05-business/ponds.md)
- [পুকুরের বিশ্লেষণ](05-business/pond-insights.md)
- [প্রজাতি, বাজার, পার্টি](05-business/master-data-species-markets-parties.md)
- [খাবার](05-business/feed.md)
- [বিক্রি](05-business/sales.md)
- [বাকি ও অগ্রিম](05-business/credit-baki.md)
- [টাকা ও হিসাব](05-business/finance.md)
- [ঋণ](05-business/loans.md)
- [কর্মী](05-business/staff.md)
- [পার্টনার](05-business/partners.md)
- [যন্ত্র, supplies, কাগজ](05-business/equipment-supplies-papers.md)
- [ক্যালেন্ডার](05-business/calendar.md)
- [রিপোর্ট ও মূল্য](05-business/reports-and-worth.md)

## 06 — Productivity

- [সূচি](06-productivity/README.md)
- [Task, project, sprint](06-productivity/tasks.md)
- [Time, focus, report, invoice](06-productivity/time-focus-reports.md)
- [পরিকল্পনা, habit, journal, email](06-productivity/planning-habits-journal.md)
- [Note ও Reader](06-productivity/notes-and-reader.md) — note, history, Reader, হাইলাইট ও কলম, হাইলাইটে নিজের ভাবনা, My highlights পাতা, হাইলাইট আবার পড়া ও শোনা
- [Diagram](06-productivity/diagrams.md)
- [পড়াশোনা ও interview](06-productivity/study.md) — flashcard, exam note, পরীক্ষার দিন গোনা পরিকল্পনা, interview প্রস্তুতি
- [Roadmap ও চাকরি](06-productivity/roadmaps-and-jobs.md)
- [API, webhook, import/export](06-productivity/developer-and-data.md)

## 07 — Platform

- [সূচি](07-platform/README.md)
- [Backup ও restore](07-platform/backup-restore.md) — My data-তে নিজের পাসওয়ার্ড
- [ব্যাকআপ কি সত্যিই ঠিক আছে](07-platform/backup-trial.md) — সপ্তাহে একবার খালি জায়গায় restore করে মেলানো
- [Recently deleted](07-platform/trash-undo.md)
- [Offline, PWA, freshness](07-platform/offline-pwa-freshness.md)
- [উপরের বার ও "All" বাক্স](07-platform/page-bar.md) — কার্ড, পাওনাদার, দেনাদার, দোকান, গৃহস্থালি, খরচ, আয়, ওয়ালেট, বাজেট ও সঞ্চয়, অবদানকারী, খামার, Productivity; নিজের বার বাছা; নতুন পাতা কোথায় লিখতে হয়
- [সাধারণ utility](07-platform/shared-utilities.md) — Excel download/import (`sheets.py`), রিপোর্ট (`exports.py`), rich-text নোট (`colornote.py` — লেখার রং, হাইলাইট, মোটা/বাঁকা/দাগ, তালিকা, লিংক)
- [Excel ও PDF নিজের মতো সাজানো, সিরিয়াল নম্বর](07-platform/file-looks.md) — ওপরে-নিচে নিজের লেখা, কলাম, কাগজ, রং, সই; ফাইল বাংলায় বা ইংরেজিতে, দুই ভাষার আলাদা সাজ; পাওনাদার, দেনাদার, দোকান, ওয়ালেট, কার্ড, মার্চেন্ট, অবদানকারী ও সদস্যের নিজের ক্রম
- [প্রতি মাসে আপনার ফাইল](07-platform/files-every-month.md) — মাসের ১ তারিখের ইমেইলের সাথে নিজের বাছা PDF ও Excel
- [উপরের বারের ক্যালেন্ডার](07-platform/nav-calendar.md)
- [উপরের বারের Calculator](07-platform/calculator.md) — সাধারণ ও সায়েন্টিফিক (sin/cos/tan, log, √, xʸ, n!, π, Deg/Rad, Ans); ঋণের EMI ও বছর ধরে হিসাব, কত ঋণ নেওয়া যায়, আগে শোধ, ফ্ল্যাট রেট → আসল রেট, FDR/সঞ্চয়পত্র, DPS, লক্ষ্যের সঞ্চয়, কার্ডে শুধু ন্যূনতম, কার্ডে নগদ তোলার খরচ
- [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](07-platform/email-and-background-jobs.md) — admin SMTP দেন (না দিলে .env), সময় ধরা ইমেইল পাতা খুললে নাকি Celery beat + worker দিয়ে, worker থামলে আবার পাতা থেকে; সাম্প্রতিক ইমেইল, শেষ দেখা, Check now; worker ঘণ্টায় নিয়মিত আয়, খরচ, কার্ড কেনাকাটা আর auto-save লেখে (তখন পাতা এগুলো করে না), notification দেখে, দিনে একবার পুরোনো জিনিস গোছায়; রাতে চুপ থাকা (quiet hours); সাপ্তাহিক backup ইমেইলে; কয়েক ঘণ্টা পরপর (৩/৬/১২/২৪ বা যেকোনো ঘণ্টা) backup নির্দিষ্ট ঠিকানায়, শুধু কিছু বদলালে; বাইরের health check (healthchecks.io-তে কাজ ব্যর্থ হলে সঙ্গে সঙ্গে `/fail`); ইমেইলের backup পাসওয়ার্ডে তালা দেওয়া; সকালের সারাংশ ইমেইল; মাসের শুরুতে গত মাসের টাকার হিসাব ইমেইলে; অটো-ডেবিট লেখা; "Your progress" ইমেইলও worker থেকে
- [Notification (ঘণ্টা)](07-platform/notifications.md) — দেওয়া-পাওয়ার টাকা, কার্ডের বিল, বাজেট, টাকা কম পড়া, অ্যাপ যা আপনার হয়ে লিখেছে, লক্ষ্য পূরণ ও পিছিয়ে থাকা, যাকাতের দিন, খামার, দেরি হওয়া কাজ, interview ও পরীক্ষা, admin-এর সতর্কতা; worker ঘণ্টায় দেখে, না থাকলে পাতা; panel ও পুরো পাতা, কী পাবেন বাছা, ডিভাইসে pop-up; যেদিন অ্যাপ খোলেননি সেদিন সকালে জরুরিগুলোর ইমেইল
- [অ্যাপ বন্ধ থাকলেও ফোনে notification](07-platform/phone-push.md)
- [SMS ও WhatsApp-এ মেসেজ](07-platform/sms-and-whatsapp.md) — শুরুতে বন্ধ, admin চালু করেন
- [Google Drive-এ backup-এর দ্বিতীয় কপি](07-platform/google-drive-backup.md)
- [ফোনের অন্য অ্যাপ থেকে Share](07-platform/share-from-phone.md) — ব্যাংকের SMS, স্টেটমেন্ট PDF, লিংক
- [অপব্যবহার ঠেকানোর সীমা](07-platform/rate-limits.md) — ভুল পাসওয়ার্ড, দুই-ধাপের কোড, নতুন অ্যাকাউন্ট, রিসেট, মিনিটে পাতা, না-থাকা পাতা চাওয়া robot বন্ধ করা, বাটনের ইমেইল — সব সংখ্যা admin-এর; কী আটকানো হলো, "Let in now"; সপ্তাহে বারবার বন্ধ হওয়া ঠিকানা চিরতরে বা ৩০ দিনের জন্য আটকানোর প্রস্তাব (403)
- [সার্ভারের অবস্থা ও status API](07-platform/server-status-api.md) — admin পাতায় মেমরি/ডিস্ক/ডেটাবেস/Redis; চালু করলে `/api/status/` (token, IP তালিকা, প্রশ্নের সীমা) আর `/api/health/` uptime monitor-এর জন্য
- [সার্ভারের দরজা (SSH)](07-platform/server-door.md) — কয়েকবার ভুল চেষ্টার পর অচেনা ঠিকানা আটকানো, admin পাতায় কতগুলো আটকানো হলো
- [নিজের VPS-এ চালানো](07-platform/vps-setup.md) — Oracle-এর ফ্রি VM-এ gunicorn + nginx + PostgreSQL + Celery, দুটি firewall, SQLite থেকে অ্যাপের Backup/Restore দিয়ে সরানো, `deploy/update.sh`
