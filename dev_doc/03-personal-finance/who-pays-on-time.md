# কে সময়মতো দেন ("Who pays on time")

২৯ ডিসেম্বর ২০২৬-এ বানানো। আবার ধার বা কার্ডের টাকা দেওয়ার আগে দেখার পাতা: দেনাদার, কার্ডের merchant আর পরিবারের add-on কার্ড পাশাপাশি।

## কোড

| ফাইল | কাজ |
|---|---|
| [overview/on_time.py](../../apps/overview/on_time.py) | সব হিসাব (`scores`, `score_of`, `of_merchant`) ও পাতা (`on_time_view`) |
| [overview/on_time.html](../../apps/overview/templates/overview/on_time.html) | পাতা |
| [partials/on_time_hint.html](../../templates/partials/on_time_hint.html) | এক লাইনের ইঙ্গিত, অন্য পাতায় |

URL: `/people/on-time/` (`people_on_time`), `?show=good|fair|poor|early`।

## কোনটা "একবার" ধরা হয় (গত ২ বছর, `YEARS`)

| কে | প্রতিটি বার | সময়মতো মানে |
|---|---|---|
| দেনাদার | যে যে দিন দেবেন বলেছেন (`contact.outcomes`) | ওই দিনের মধ্যে পুরো টাকা |
| | কিস্তির পরিকল্পনার যে যে দিন পার হয়েছে | ওই দিনের মধ্যে তত কিস্তির টাকা |
| | দুটোর কোনোটা না থাকলে `due_date`, একবার | ওই দিনের মধ্যে সব শোধ |
| merchant | প্রতিটি টাকা যার ফেরতের সময় বলেছেন ([রিপোর্ট কার্ডের](../04-cards/merchant-report-card.md) `settled`) | সেই দিনের মধ্যে ফেরত; আগে যে সময় মিস করেছেন (`back_missed`) প্রতিটি আলাদা মিস |
| পরিবার | যে মাসে কিছু খরচ করেছেন (`pays_back` চালু থাকলে) | মাস শেষের `ServerSettings.on_time_days` (শুরুতে ১০) দিনের মধ্যে ফেরত |

- সামনের দিন কোনো দিকেই ধরা হয় না। দিন আসার আগেই অন্য দিন দিলে সেটাও মিস নয় (`moved`)।
- **নাম:** ৯০%+ "Pays on time", ৬০%+ "Sometimes late", কম হলে "Often late" (সীমা `report_card.GOOD/FAIR`)। `LEAST` = ২ বারের কমে "Too early to say"।
- **"Usually gives it back in N days":** টাকা কত দিন থাকে, তার median (শেষ ১০ বার); সবচেয়ে পুরোনো টাকা আগে শোধ ধরা হয় (`stays`)। পরিবারের জন্য মাস শেষের কত দিন পরে।
- ক্রম: ভালো আগে, "Too early" শেষে।

## কোথায় দেখা যায়

- নিজের পাতা: ট্যাব, প্রতিজনের বিন্দু (শেষ ১০ বার) ও খুললে তারিখসহ তালিকা; উপরে "প্রায়ই দেরি করেন" এমনদের কাছে এখন কত টাকা।
- **দেওয়ার ঠিক আগে:** দেনাদারের পাতার ফর্মের উপরে, "I lent" → কাকে (`pick`), পরিবারের কার্ডের মাসের হিসাবে, আর কার্ডে **Cash through a merchant** ফর্মে merchant বাছলেই (`guide.merchants[..].past`)।
- ঢোকার পথ: কার্ড ও দেনাদার/পাওনাদার/দোকানের "All" বাক্স, একে একে মনে করানোর পাতা, খোঁজা, shortcut।

## সতর্কতা

- `score_of(..., "debtor", person)`-এ `person.left` বসানো থাকতে হবে।
- অ্যাপ শুধু লেখা তথ্য জানে: দেরিতে লিখলেও তারিখ ঠিক দিলে হিসাব ঠিক থাকে (লেনদেনের `date` ধরা হয়)।

## টেস্ট

[test_on_time.py](../../apps/overview/tests/test_on_time.py)
