# উপহারের খাতা ("Gift book")

১ জানুয়ারি ২০২৭-এ বানানো। বিয়ে, জন্মদিন, আকিকা, ঈদে কী দিয়েছেন আর কী পেয়েছেন, যাতে জানেন ফিরতি কত দেবেন।

কোড: [contributors/gifts.py](../../apps/contributors/gifts.py), template `contributors/gift_book|person|event|form.html`, `_gift_rows.html`, CSS `gft-*`।

## ডেটা

- **GiftPerson:** `user`, `name` (একজনের একটাই), `phone`, `note`। মানুষ বা পরিবার, দেনাদার-পাওনাদারের সাথে বাঁধা নয়।
- **Gift:** `person`, `way` (`GAVE`/`GOT`), `occasion`, `event` ("আমাদের বিয়ে"), `date`, `kind` (`MONEY`/`THING`), `amount`, `thing`, `photo`, `note`, `expense`, `contribution`। Migration `contributors/0012`।

## নিয়ম

- যার দাম লেখা আছে শুধু তা-ই যোগফলে; দাম ছাড়া জিনিস আলাদা গোনা হয়।
- নতুন উপহার লেখার সময় নাম দিলেই দেখায় তিনি গতবার কত দিয়েছিলেন, "Give the same" চাপলে সেই অঙ্ক বসে।
- নিজের অনুষ্ঠানে ২০০ খাম: "Save, and another" নাম আর অঙ্ক ছাড়া সব রেখে দেয়। একই `event` নামের সব উপহার এক পাতায়, মোটসহ, Excel ও PDF-এ।
- **"Write it in my books too":** দিলে `Expense`, টাকা পেলে `Contribution` (একই নামের অবদানকারী, না থাকলে নতুন)। দুটো বাঁধা: উপহার বদলালে রেকর্ড বদলায়, মুছলে যায়, Undo দুটোই ফেরায়। পাওয়া **জিনিস** টাকা নয়, তাই খাতায় যায় না।

URL: `/contributors/gifts/` (`gift_book`), `new/`, `occasion/?name=` (`gift_event`), `<pk>/edit|delete/`, `people/<pk>/` (`gift_person`), `people/<pk>/edit|delete/`। `gift_event` অফলাইনে রাখা হয় না।

টেস্ট: [test_gifts.py](../../apps/contributors/tests/test_gifts.py)
