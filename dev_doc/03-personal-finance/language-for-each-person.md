# প্রতিজনের নিজের ভাষা ("Write to them in")

৩০ ডিসেম্বর ২০২৬-এ বানানো। কারও সাথে বাংলায়, কারও সাথে ইংরেজিতে লেনদেন। একবার বেছে দিলে তাঁর জন্য তৈরি সবকিছু সেই ভাষায়।

## কোড

[core/theirs.py](../../apps/core/theirs.py): `field()` (model-এর ঘর), `of(person)` ("bn", "en" বা ""), `on(person, lang)` (সেই ভাষায় কাজ করার context)।

ঘরের নাম `language`, শুরুতে ফাঁকা ("As usual")। আছে `Creditor`, `Debtor`, `Shop`, `Contributor`, `HouseholdMember` আর কার্ডের `Merchant`-এ (migration `*_language`, শুধু schema)।

## কোথায় চলে

| কী | কোথায় |
|---|---|
| WhatsApp/SMS-এর তৈরি মেসেজ: চাওয়া, দেরি, আপনি দেবেন, মাসের হিসাব | `nudges.owes_you`, `nudges.you_owe`, `month_end.accounts` |
| [রসিদ](payment-slip.md) ও তার মেসেজ | `slip.py` |
| বিবরণী আর তার Download মেনু | `{% file_lang person as fl %}`, `_render_statement(person=...)` |
| কার্ডের মার্চেন্ট: মনে করানো, ইমেইলের PDF, [নিজের পেজ](../04-cards/merchant-own-page.md) | `cards/views._ask_text`, `merchant_mail.py`, `claim_views.page_view` |

## নিয়ম

- **নিজের ভাষা আগে**, তারপর পাতায় বাছা ভাষা, তারপর অ্যাপের ভাষা। "Remind them" পাতায় উপরে English বাছা থাকলেও যাঁর বাংলা দেওয়া আছে তাঁর মেসেজ বাংলায়।
- একজনের পাতায় অন্য ভাষা বাছলে সেবারের জন্য সেটাই চলে। সেটা মনে রাখা হয় না, আর আপনার নিজের বাছা ভাষাও বদলায় না: লিংকে `&theirs=1` থাকে, `FileLanguageMiddleware` তাই `file_lang` মনে রাখে না।
- তালিকার ফাইল (সবাই একসাথে) আপনার নিজের বাছা ভাষাতেই।
- অ্যাপ যা নিজে নিজে পাঠায় তার ভাষা এতে বদলায় না, মার্চেন্টের ইমেইলের PDF ছাড়া।

**নতুন মেসেজ বা ফাইল লিখতে:** লেখা বানানোর অংশটা `with theirs.on(person, lang):`-এর ভেতরে রাখুন।

## টেস্ট

[test_theirs.py](../../apps/core/tests/test_theirs.py)
