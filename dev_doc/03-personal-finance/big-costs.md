# বছরের বড় খরচ ("Big costs of the year")

১ জানুয়ারি ২০২৭-এ বানানো। ঈদ, স্কুলের ফি, বীমা: প্রতি মাসে কত সরিয়ে রাখলে কোনোটাতেই টান পড়বে না।

কোড: [goals/big_costs.py](../../apps/goals/big_costs.py), template `goals/big_costs.html`, `big_cost_form.html`। CSS `bgc-*`।

## ডেটা

- **BigCost:** `user`, `name`, `amount`, `date` (পরের বার কবে), `every` (`year`, `moon` = ৩৫৪ দিন, `half`, খালি = একবারই), `category`, `note`, `is_active`।
- **BigCostPaid:** `cost`, `due`, `date`, `amount` (খালি = এবার নয়), `expense`।
- **জমানো টাকা:** একটা সাধারণ [সঞ্চয় লক্ষ্য](goals.md), `SavingsGoal.is_jar=True`, প্রতিজনের একটাই। target খরচ অনুযায়ী নিজে বদলায় (`follow`)। **টাকা নড়ে না:** ওয়ালেটের কতটা এসবের জন্য, শুধু সেটাই বলে।

বছরে বা ৩ মাসে একবার আসা [recurring](recurring-schedules.md) খরচও ধরা হয়, তবে সেগুলো নিজে থেকেই লেখা হয়।

## মাসে কত (`plan`)

- এই মাস থেকে শুরু করে প্রতি মাসে সমান করে রাখলে আগামী ৩৬৫ দিনের **প্রতিটা দিনেই** টাকা থাকবে, এমন সবচেয়ে কম পরিমাণ। ৫০-এর গুণিতকে উপরের দিকে।
- কাছের একটা বড় খরচ তাই এখন বেশি চাইতে পারে। সেটা মিটে গেলে মাসের পরিমাণ কমে, তারপর আবার: `_steps` ধাপে ধাপে হিসাব করে, আর "Month by month" তালিকা সেই ধাপই দেখায়।
- এ মাসে যা রাখা হয়ে গেছে তা বাদ যায় (`left`)। জমানো টাকা কাছের খরচ থেকে শুরু করে ভাগ হয় (`covered`)।

## "I paid it"

খরচ (`Expense`) লেখা হয়, চাইলে জমানো টাকা থেকে তোলা হয়, আর পরের দিন নিজে বসে। "Not this time…" দিলে খরচ লেখা হয় না, শুধু দিন এগোয়।

ঈদের দিন চাঁদের ক্যালেন্ডার থেকে হিসাব করা (`eid`), তাই এক-দুই দিন এদিক-ওদিক হতে পারে; পাতায় সে কথা লেখা আছে।

## পাতা ও জানানো

`/goals/big-costs/` (`big_costs`), `new/`, `put/` (জমানো), `<pk>/edit/`, `<pk>/paid/`, `<pk>/delete/`।

ঘণ্টা: `sources.big_costs` (`big:<pk>:<দিন>:soon|day|late`), `ServerSettings.big_cost_days` দিন আগে (শুরুতে ১৪, ০ = কখনো না), আর আগের দিন আবার। সামনের টাকার হিসাব, এই সপ্তাহ আর আয় ছাড়া মাসেও আসে।

migration: `goals/0005_samity_big_costs`, `accounts/0056_big_cost_days`।

## টেস্ট

[test_big_costs.py](../../apps/goals/tests/test_big_costs.py)
