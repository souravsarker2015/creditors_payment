# বাজার বা খরচ কার্ডে দিলে — একবার লিখলেই কার্ডেও ওঠে

সুপারশপে বাজার করে ক্রেডিট কার্ডে দাম দিলে আগে দুই জায়গায় লিখতে হতো: বাজারের খাতায় আর কার্ডে। এখন বাজার (বা খরচ) লেখার সময় **"Paid with" → "Card"** বেছে নিলেই কার্ডে নিজে থেকে একটি "Bought with the card" রেকর্ড তৈরি হয়।

## কোড

[paid_by_card.py](../../apps/cards/paid_by_card.py) · [models.py](../../apps/cards/models.py) (`CardEntry.bazar`, `CardEntry.expense`) · [household/forms.py](../../apps/household/forms.py) · [expense/forms.py](../../apps/expense/forms.py) · [cards/views.py](../../apps/cards/views.py) (`entry_link_view`) · [templates/partials/paid_by_card.html](../../templates/partials/paid_by_card.html)

## ডেটা মডেল

| ঘর | অর্থ |
|---|---|
| `CardEntry.bazar` | OneToOne → `household.Purchase` (`related_name="card_entry"`), CASCADE |
| `CardEntry.expense` | OneToOne → `expense.Expense` (`related_name="card_entry"`), CASCADE |

দুটোই ঐচ্ছিক। কোনো `Purchase`/`Expense`-এ আলাদা ঘর যোগ হয়নি — `purchase.card_entry` দিয়ে কার্ডের রেকর্ড পাওয়া যায়।

Migration: `cards/0020_paid_by_card` (শুধু AddField, RunPython নেই — backup upgrader লাগে না)। Backup, "My data" ও CSV নিজে থেকেই নতুন ঘর বহন করে (`backup_testing` / `personal_backup` মডেল পড়ে)।

## মূল নীতি

1. **যেখানে লিখেছেন, সেটাই আসল।** বাজার/খরচটি বদলালে কার্ডের রেকর্ড পিছু নেয় (`sync`): কার্ড, টাকা, তারিখ, note (বাজারের category + বিবরণ; খরচের note)। খরচ হলে তার category-ই কার্ডের "What for?" (তাই কার্ডের ধরন অনুযায়ী সীমায় গোনা হয়)। টাকা বা category বদলালে পুরোনো split মুছে যায়।
2. **একবারই খরচ।** `cards.services.money_out_querysets()` লিংক করা রেকর্ড বাদ দেয় — খরচ গোনা হয় বাজার/খরচ হিসেবে, কার্ডে কেনা হিসেবে আবার নয়। কার্ডের দেনা, বিল, লিমিট, পয়েন্ট, annual fee মওকুফ, স্টেটমেন্ট মেলানো — সবকিছুতে কার্ডের রেকর্ডটি স্বাভাবিকভাবেই গোনা হয়।
3. **ওয়ালেট নড়ে না।** কার্ড দিয়েছে, তাই `wallet` ফাঁকা হয়। খরচে সদস্য নেই। বাজারে (`member_with_card = True`) কার্ডের সাথেও ঐচ্ছিক "Who paid?" দেখায়: কার্ডটা সদস্যের হলে বা বিল তিনি দিলে তাঁকে বাছুন — তাঁর মোটে (`total_spent`) গোনা হয়, আর আপনি তাঁকে ফেরত দেবেন। ফাঁকা রাখলে (বিল আপনি দেন) কারও মোটে যায় না।
4. **লিমিট কখনো পার নয়।** কার্ডের নিজের ফর্মের মতোই `forms.over_limit()` যাচাই করে (edit হলে নিজের পুরোনো অঙ্ক বাদ দিয়ে)। ভবিষ্যতের তারিখে কার্ডে কেনা যায় না।
5. **একসাথে মোছে, একসাথে ফেরে।** বাজার/খরচ মুছলে কার্ডের রেকর্ডও যায় (CASCADE); Undo দুটোই ফেরায়।

## ফর্ম ("Paid with")

`PaidWithMixin` (paid_by_card.py) — `PurchaseForm` ও `ExpenseForm` ব্যবহার করে:

| পছন্দ | কখন থাকে | দেখায় |
|---|---|---|
| `me` — "I paid" | সবসময় | Wallet |
| `card` — "Card" | চালু কার্ড থাকলে (বা রেকর্ডটি আগেই কোনো কার্ডে) | "Which card?" — প্রতিটির পাশে কত খালি ("UCB Visa · ৳52,000 free") |
| `member` — "Family" | শুধু বাজারে | "Who paid?" (সদস্য, + দিয়ে নতুন) |

চিপ " · on UCB Visa" সাধারণত কার্ডের রেকর্ডের লিংক। যে সারি নিজেই লিংক (বাজারের ড্যাশবোর্ডের "Recent Purchases"), সেখানে `nolink=True` — সাধারণ চিপ, কারণ লিংকের ভেতরে লিংক থাকলে ব্রাউজার সারি ভেঙে দেয়।

- খরচের ফর্মে কোনো কার্ড না থাকলে প্রশ্নটাই আসে না (ফর্ম আগের মতো)।
- নতুন রেকর্ডে "I paid" বাছা থাকে; তবে "Which card?"-এ আগেরবার যে কার্ড বাছা হয়েছিল সেটি তৈরি থাকে।
- খরচ "Copy" করলে একই কার্ড বাছা থাকে।
- পুরোনো পাতা থেকে `paid_with` ছাড়া এলে: `buyer` থাকলে সদস্য, নাহলে "I paid" (offline-এ জমে থাকা ফর্মও তাই চলে)।
- দেখানো/লুকানো: `partials/field.html` এখন `field.seg` (segmented radio, `x-model`) ও `field.show_when` (`x-show`) বোঝে; ফর্মের `form.alpine` (`{"paid": ...}`) `<form x-data>`-এ বসে (`form_page.html`, বাজারের মাসের পাতা)।
- ভুল: "Pick the card you paid with.", "Pick who paid.", লিমিটের বার্তা, "A card purchase can't be in the future…"।

সেভের পর বার্তা: "It's on UCB Visa too. ৳47,500 is free on it now." — কার্ড থেকে সরালে "It's off the card now."

## কার্ডের দিক থেকে

- রেকর্ডের পাতায়: "Written down in your bazar log / expenses" কলআউট, "Open it"; **Edit** বাজার/খরচের edit পাতায় যায় (`?next=` দিয়ে ফেরত)।
- **Delete** করলে বাজার/খরচটি মোছে (কার্ডের রেকর্ড তার সাথে) — নিশ্চিতকরণের লেখায় সেটা বলা থাকে; Undo দুটোই ফেরায়।
- "Record again" ও "Repeat every month" লিংক করা রেকর্ডে নেই।
- তালিকায় (কার্ডের পাতা, সব রেকর্ড, ড্যাশবোর্ড) ছোট "Bazar" / "Expense" ট্যাগ।
- কার্ডের "Bought with the card" ফর্মে (নতুন হলে) টিপ: বাজার বা দৈনন্দিন খরচ সেখানে লিখে "Paid with"-এ "Card" বাছুন।

## বাজার/খরচের দিক থেকে

- তালিকায় " · on UCB Visa" চিপ (`partials/paid_by_card.html`) — চাপলে কার্ডের রেকর্ড; `select_related("card_entry__card")` দিয়ে query বাড়ে না।
- Home-এর "সম্প্রতি লেখা": "Bazar, on UCB Visa" / "Spent, on UCB Visa"।
- Excel export-এ "Credit card" কলাম (বাজার: Wallet-এর পরে; খরচ: শেষে — import শুধু চেনা কলাম পড়ে)।

## আগে দুবার লেখা থাকলে ("Written down twice?")

এই feature-এর আগে একই কেনাকাটা কার্ডে আর বাজার/খরচে দুবার লেখা থাকতে পারে।

- **`twins(entry)`:** লিংক ছাড়া কার্ডে কেনার রেকর্ডের পাতায়, একই অঙ্কের ও ±৩ দিনের (`TWIN_DAYS`) বাজার (`buyer` ফাঁকা) বা খরচ — যেগুলো কার্ডে নেই, অথবা এইমাত্র এই কার্ডেই নতুন রেকর্ড বানিয়েছে — সর্বোচ্চ ৩টি দেখায়। ডলারের রেকর্ডে নয়।
- **"Same purchase — link"** (`POST cards/entry/<pk>/link/`, `record=bazar:<id>` বা `expense:<id>`) → `link()`: বাজার/খরচটির নিজের বানানো কার্ড-রেকর্ড (থাকলে) মোছে, wallet ফাঁকা করে (বার্তায় বলে "It no longer comes out of Cash"), পুরোনো কার্ড-রেকর্ডটিকে লিংক করে (তার স্টেটমেন্টের টিক থাকে)। প্রস্তাবিত তালিকায় না থাকলে বা অন্য কারও রেকর্ড হলে ফেরত (৪০৪ / "can't be linked any more")।
- **নতুন লেখার সাথে সাথে:** কার্ডে একই অঙ্কের, ±৩ দিনের, লিংক ছাড়া, নিয়মিত-নয় এমন কেনা আগে থেকে থাকলে (`older_twin`) সতর্কবার্তা আর **"Show me"** বাটন (বার্তার `extra_tags="go:<url>"`, `ui.go_url` ফিল্টার, `base.html`) — সেই রেকর্ডের পাতায় লিংক করার বাটন থাকে।
- নিজে থেকে কখনো লিংক হয় না: একই অঙ্কের দুটি আলাদা কেনা হলে ভুলে জুড়ে গেলে কার্ডের দেনা কম দেখাত।

## যা এখনো নেই

- পরিবারের কেউ অ্যাড-অন কার্ডে বাজার করলে "Who used it?" — এখন লিংক করা রেকর্ড সবসময় আপনার (`holder` ফাঁকা)।
- ডলারে কেনা খরচ (কার্ডের "Bought with the card"-এ ডলারে লিখুন)।
- দোকানের বাকি শোধ বা নিয়মিত খরচ (recurring expense) কার্ডে।

## টেস্ট

[apps/cards/tests/test_paid_by_card.py](../../apps/cards/tests/test_paid_by_card.py)
