# বেতন এলে: এর কত টাকা কার্ডের জন্য?

২৫ ডিসেম্বর ২০২৬-এ বানানো। কোড: [salary.py](../../apps/cards/salary.py), `plan_views.income_answer_view`, [_salary_ask.html](../../apps/cards/templates/cards/_salary_ask.html)।

আয় লেখা হলে (নিজে লিখলে, বা নিয়মিত আয় নিজে থেকে উঠলে) অ্যাপ জিজ্ঞেস করে, এ মাসে তার কত টাকা কার্ড শোধে যাবে। উত্তরটা সোজা pay plan-এ বসে।

## কখন জিজ্ঞেস করে (`waiting`)

- এ মাসের আয়, শেষ `ASK_DAYS = 10` দিনের। গত মাসের আয় ধরা হয় না, কারণ সেটা গত মাসের প্ল্যানের টাকা।
- মোট অন্তত ৳১,০০০ (`LEAST`), আর মাসে কার্ডে যা দেন তার অন্তত এক-তৃতীয়াংশ (`MONTHLY_PART`)।
- চালু কার্ড আছে, আর সেই আয়ের উত্তর এখনো দেওয়া হয়নি।

## কোথায় দেখায়

আয়ের উৎসের পাতা, কার্ডের dashboard, pay plan (`#income`), "Card step today"। সতর্কতা ও ইমেইলে একবার (`alerts.income_step`)। worker নিয়মিত আয় লিখলে তার notification-ও এখানে আনে (`core.jobs.keep_records` → `for_cards`)।

## পছন্দ (`Ask.choices`)

| ধরন | মানে |
|---|---|
| `usual` | প্রতি মাসের মতো |
| `now` | মাসের টাকা সেভ করা না থাকলে: প্ল্যানে এখন যা আছে |
| `all` | পরের বেতন পর্যন্ত কোনো বিলে অন্য কার্ড বা merchant লাগবে না, এমন সবচেয়ে কম টাকা (৳১০০-র ঘরে) |

প্রতিটির নিচে cut ও চার্জ, আর কার্ড কবে দেনামুক্ত। সবই `plan.simulate`-এর হিসাব। নিজের অঙ্কও লেখা যায়।

## উত্তর (POST `cards/plan/income/`, `card_plan_income`)

| `action` | কাজ |
|---|---|
| `save` | `amount` = এ মাসে আরও যা দেবেন; আগে দেওয়া টাকা যোগ হয়ে মাসের override হয়। `usual` টিক দিলে প্রতি মাসের অঙ্ক; `payday` দিলে বেতনের দিন |
| `skip` | প্ল্যান যেমন আছে থাকে |
| `never` | ওই উৎস নিয়ে আর জিজ্ঞেস করে না |
| `again` | আবার জিজ্ঞেস করে (pay plan-এর একদম নিচের তালিকা থেকে) |

উত্তর থাকে `UserProfile.card_plan["income"]`-এ: `done` (৬০ দিন) ও `never`। পাতায় যে আয় দেখানো হয়েছিল শুধু সেগুলোই "উত্তর দেওয়া" ধরা হয়।

Test: [test_salary.py](../../apps/cards/tests/test_salary.py), আর worker-এর notification [test_email_and_jobs.py](../../apps/core/tests/test_email_and_jobs.py)-এ।
