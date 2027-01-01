# বিল ভাগ করা ("Split a bill")

১ জানুয়ারি ২০২৭-এ বানানো। রেস্টুরেন্ট বা ভ্রমণের একটা বিল একবার লিখলে প্রত্যেকের ভাগ নিজে থেকেই তাঁর খাতায় যায়, আর প্রত্যেকের জন্য মেসেজ তৈরি থাকে।

কোড: [debtors/split.py](../../apps/debtors/split.py), template `debtors/split_list.html`, `split_form.html` (Alpine `splitBill`), `split_detail.html`। CSS `spb-*`।

## ডেটা

- **SplitBill:** `user`, `title`, `date`, `total`, `mine` (আপনার ভাগ), `people`, `payer` (খালি = আপনি), `paid_by` (Creditor), `expense`, `borrowed`, `receipt`, `note`।
- **SplitShare:** `bill`, `debtor`, `name`, `amount`, `entry` (`debtors.Transaction`)।

এ দুটো শুধু রেকর্ডগুলোকে এক সুতোয় বাঁধে। আসল রেকর্ড সাধারণ খরচ আর ধারই, তাই সব পাতা নিজে থেকেই ধরে।

## নিয়ম

| কে দিয়েছেন | কী লেখা হয় |
|---|---|
| আপনি | আপনার ভাগ `Expense`, বাকি প্রত্যেকের ভাগ `LEND`, সব একই ওয়ালেট থেকে |
| একজন বন্ধু | আপনার ভাগ ওয়ালেট ছাড়া `Expense`, আর তাঁর কাছে ওয়ালেট ছাড়া `BORROW` |

- নাম মিললে (ছোট-বড় হাতের অক্ষর যা-ই হোক) সেই মানুষই; না মিললে নতুন দেনাদার বা পাওনাদার। নিষ্ক্রিয় থাকলে আবার সক্রিয় হয়।
- আপনার ভাগ সবসময় `total − বাকিদের ভাগ`। "I was part of it" তুলে দিলে পুরোটা বাকিদের মধ্যে ভাগ হতে হবে।
- সমান ভাগে বিল পূর্ণ টাকার হলে প্রত্যেকের ভাগও পূর্ণ টাকার; ভাঙতি আপনার ভাগে পড়ে।
- বন্ধু দিলে পুরো বিল না জানলেও চলে: শুধু নিজের ভাগ লিখলেই হয়।
- বিল বদলালে রেকর্ডগুলো **বদলায়**, নতুন করে হয় না। আলাদা করে মুছে ফেলা রেকর্ড আর ফেরে না। কে দিয়েছেন তা পরে বদলানো যায় না।
- বিল মুছলে তার সব রেকর্ডও যায়, Undo সব ফেরায় (`delete_with_undo(also=…)`, [trash-undo.md](../07-platform/trash-undo.md))।

মেসেজ: `message()`, [নিজের কথায়](your-own-words.md) বদলানো যায় (kind `split`)। দেনাদারের পাতা থেকে "Split a bill with them" (`?with=<pk>`), আগের বিল থেকে "Same people again" (`?like=<pk>`)।

URL: `/debtors/split/` (`split_list`), `new/`, `<pk>/`, `<pk>/edit/`, `<pk>/delete/`। migration: `debtors/0017_paper_split_bill`।

## টেস্ট

[test_split.py](../../apps/debtors/tests/test_split.py)
