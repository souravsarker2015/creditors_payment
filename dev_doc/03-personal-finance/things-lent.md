# ধার দেওয়া জিনিস ("Things lent")

১ জানুয়ারি ২০২৭-এ বানানো। বই, ড্রিল বা চার্জার কার কাছে, কবে থেকে, আর ফেরত চাওয়ার একটা সুন্দর মেসেজ। দুই দিকেই: আপনার জিনিস তাঁর কাছে, বা তাঁর জিনিস আপনার কাছে। **এটা টাকা নয়, তাই কোনো মোট হিসাবে ধরা হয় না।**

কোড: [debtors/things.py](../../apps/debtors/things.py), template `debtors/thing_list|form.html`, CSS `thg-*`।

- **LentThing:** `user`, `way` (`LENT`/`BORROWED`), `thing`, `name`, `phone`, `since`, `due`, `back_on` (ফেরত আসার দিন), `worth`, `photo`, `note`। Migration `debtors/0018`।
- নামটা দেনাদার বা পাওনাদারের সাথে মিললে তাঁদের পাতাতেও দেখা যায় (`with_person`), আর তাঁর ফোন, বাংলা নাম ও [ভাষা](language-for-each-person.md) মেসেজে লাগে।
- "I got it back" চাপলে `back_on` বসে, একই বোতামে আবার ফেরানো যায়।
- **Bell (`thing:`):** ফেরতের দিন থাকলে সেদিন (আপনার ফেরত দেওয়ার হলে আগের দিন), আর দেরি হলে আবার। দিন না থাকলে প্রতি `ServerSettings.lent_days` দিনে (৩০; ০ = কখনো না)। [এই সপ্তাহ](this-week.md) পাতাতেও আসে।
- মেসেজ: kind `thing`, [নিজের কথায়](your-own-words.md) বদলানো যায়।

URL: `/debtors/things/` (`thing_list`), `new/`, `<pk>/edit|back|delete/`।

টেস্ট: [test_things.py](../../apps/debtors/tests/test_things.py)
