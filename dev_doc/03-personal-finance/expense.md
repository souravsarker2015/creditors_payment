# খরচ (Expense)

## কোড

[models.py](../../apps/expense/models.py) · [views.py](../../apps/expense/views.py) · [forms.py](../../apps/expense/forms.py) · [importing.py](../../apps/expense/importing.py) · [urls.py](../../apps/expense/urls.py)

## ডেটা মডেল

- **ExpenseCategory:** `user`, `name`, `icon` (emoji), `color` (৬টি), `is_active`।
- **Expense:** `user`, `category` (ঐচ্ছিক; ফাঁকা = "General"), `amount`, `wallet`, `receipt`, `date`, `note`, `recurring_source`।
- **RecurringExpense:** [recurring-schedules.md](recurring-schedules.md)।
- **Warranty:** [রসিদ ও ওয়ারেন্টি](warranties.md)। খরচের ⋮ মেনু থেকে যোগ হয়।

## বিজনেস লজিক

- **যোগ করার পর:** চলতি মাসের খরচ হলে বাজেট সতর্কতা ([budgets.md](budgets.md)); ওয়ালেট ঋণাত্মক হলে সতর্কতা।
- **কপি** (`expenses/<pk>/copy/`): একই category, amount, wallet, note দিয়ে form খোলে, তারিখ আজ। রিসিট কপি হয় না। কার্ডে দেওয়া খরচ হলে একই কার্ড বাছা থাকে।
- **কার্ডে দিলে:** চালু কার্ড থাকলে ফর্মে "Paid with" (I paid · Card)। কার্ড বাছলে wallet ফাঁকা হয়, কার্ডে "Bought with the card" রেকর্ড ওঠে (`expense.card_entry`; category = কার্ডের "What for?"), খরচ গোনা হয় একবার, লিমিট যাচাই হয় — [../04-cards/paid-by-card.md](../04-cards/paid-by-card.md)। তালিকায় " · on UCB Visa" চিপ; CSV export-এর শেষে "Credit card" কলাম।
- **ক্যাটাগরির নাম** ব্যবহারকারীপ্রতি unique (case-insensitive)।
- **ক্যাটাগরি merge** (`categories/<pk>/merge/`): সব খরচ ও recurring অন্য ক্যাটাগরিতে (বা General-এ) যায়, তারপর ক্যাটাগরি মোছা হয়। বাজেট থাকলে: লক্ষ্য ক্যাটাগরির নিজের বাজেট না থাকলে বাজেটটি সরে যায়; থাকলে বা General হলে বাজেট মোছা হয়। ক্রেডিট কার্ডের দিকও সাথে সরে (`cards.services.move_category`): কার্ডের রেকর্ডের "What for?", তাদের split অংশ (একই রেকর্ডে দুটো অংশ এক ধরনে পড়লে এক অংশ, টাকা যোগ), নিয়মিত কেনাকাটা; আপনার ও অ্যাড-অন কার্ডধারীর ধরন অনুযায়ী সীমা — বাজেটের নিয়মেই (লক্ষ্যে আগে থেকে থাকলে সেটাই থাকে)। আগে এগুলো হারিয়ে যেত। পুরোটা এক transaction।
- ক্যাটাগরি inactive করলে শুধু picker থেকে লুকায়।

## পাতা

`expense/dashboard/`, `expense/expenses/` (লিস্ট), `add/`, `<pk>/edit|delete|copy/`, `import/`, `categories/...`, `recurring/...`।

### ফিল্টার

`category` (একাধিক) + `filter_mode`, `year`, `date_from`, `date_to`, `q` (নোট, ক্যাটাগরির নাম, অথবা হুবহু টাকার অঙ্ক), `wallet` (id বা `none`)।

ড্যাশবোর্ড: মোট, ক্যাটাগরিভিত্তিক ভাগ ও ranking, সাম্প্রতিক ১০, ১২ মাসের trend, আগামী recurring, বাজেটের অবস্থা (বাজার-বাজেট বাদে)।

## PDF ও Excel download ([report.py](../../apps/expense/report.py), ২৫ ডিসেম্বর ২০২৬)

খাতার পাতায় "Download" মেনু (`?export=pdf|xlsx`): পাতায় যে filter আছে সেটাই ফাইলে যায়। থাকে মোট, সবচেয়ে বড় তিন ক্যাটাগরি ও তাদের ভাগ, চাইলে সইয়ের জায়গা। Wallet, কার্ড বা নোটের কলাম শুধু তখন, যখন কোনো সারিতে তা আছে। এই Excel আবার import করা যায়।

## Excel / ব্যাংক statement import (`importing.py`)

Excel শিট (`.xlsx`) বা ব্যাংক/bKash-এর statement (Excel বা CSV) — `sheets.dict_reader` দুটোই পড়ে।

- কলাম চেনা হয় প্রচলিত নাম থেকে, বাংলাসহ: তারিখ (`date`, `transaction date`, `তারিখ` ...), পরিমাণ (`amount`, `debit`, `withdrawal`, `টাকা` ...), `credit`/`deposit`, category, wallet, note।
- `date` ও `amount` ধরনের কলাম বাধ্যতামূলক।
- তারিখের অনেক format ও বাংলা সংখ্যা চলে।
- টাকা: `৳`, `Tk`, `BDT`, কমা, `(1,250)` চলে; চিহ্ন বাদ দিয়ে (`abs`) নেওয়া হয়; শূন্য হলে অগ্রহণযোগ্য।
- **amount ফাঁকা কিন্তু credit আছে → টাকা ঢোকা, তাই skip।**
- অচেনা ক্যাটাগরি তৈরি হয়; অচেনা ওয়ালেট তৈরি হয় **না** (এন্ট্রি ওয়ালেট ছাড়া যায় এবং গণনা জানানো হয়)।
- **ডুপ্লিকেট:** `(date, amount, note, category)` আগে থাকলে বা একই ফাইলে আবার এলে skip — তাই একই ফাইল দুবার দিলে দ্বিগুণ হয় না। (একই দিনে হুবহু একই দুটি আসল খরচ থাকলে দ্বিতীয়টিও বাদ পড়বে।)
- সর্বোচ্চ ৫,০০০ সারি, এক transaction।

ক্যাটাগরির আলাদা Excel import আছে (`Name` কলাম)।

## টেস্ট

[apps/expense/tests/](../../apps/expense/tests/)
