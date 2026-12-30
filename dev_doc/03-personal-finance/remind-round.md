# একে একে মনে করানো ("Remind them")

২৮ ডিসেম্বর ২০২৬-এ বানানো। যাঁদের কাছে আপনার টাকা, সবাই এক পাতায়, যাঁদের দেরি তাঁরা আগে, প্রত্যেকের মেসেজ তৈরি।

## কোড

| ফাইল | কাজ |
|---|---|
| [overview/remind.py](../../apps/overview/remind.py) | পাতা (`remind_view`), সারি (`Row`), "আজ মনে করানো হয়েছে" রাখা (`reminded_view`) |
| [core/nudges.py](../../apps/core/nudges.py) | মেসেজের লেখা, ভাষা, WhatsApp/SMS লিংক (`Message`); [নিজের কথা](your-own-words.md) থাকলে সেটা |
| [overview/remind.html](../../apps/overview/templates/overview/remind.html) | পাতা ও "Next" বোতাম |
| [core/contact.py](../../apps/core/contact.py) | কবে মনে করানো হলো, কবে দেবেন বললেন, কবে হিসাব পাঠানো হলো: রাখা ও দেখানো (নিচে) |
| [core/promises.py](../../apps/core/promises.py) | যে কথা এখনো বহাল: দেনাদার ও পরিবারের দেওয়া দিন, আর পাওনাদার ও দোকানকে **আপনার** দেওয়া দিন (`KINDS`); কবে, কত আশা করা যায় |
| [core/ledgers.py](../../apps/core/ledgers.py) | তিন খাতার সবাই, কার কত বাকি (`everyone`); এক পাতায় একবারই আনা হয় |
| [partials/promise_box.html](../../templates/partials/promise_box.html) | "কবে দেবেন?" বাক্স; `promise_btn.html` সেটা খোলে |
| [partials/contact_history.html](../../templates/partials/contact_history.html) | "Reminders and payments" কার্ড |
| [partials/remind_js.html](../../templates/partials/remind_js.html) | বোতাম চাপলে দিনটা রাখা; খামারের বাকির পাতাও এটাই ব্যবহার করে |

## URL

| URL | নাম | কাজ |
|---|---|---|
| `/people/remind/` | `people_remind` | পাতা। `?show=late\|soon\|said\|all`, `?say=bn\|en` |
| `/people/remind/<kind>/<pk>/` | `people_reminded` | POST: আজকের তারিখ রাখে; `off=1` দিলে মুছে। `kind`: `debtor`, `merchant`, `family`; `how`: `whatsapp` / `sms` |
| `/people/promise/<kind>/<pk>/` | `people_promise` | POST: কবে দেবেন। `kind`: `debtor`, `family` (তাঁরা দেবেন), `creditor`, `shop` (আপনি দেবেন)। `day` (এক চাপ), বা `pick` + `other` (অন্য দিন), `amount` (ফাঁকা = সবটা), `off=1` = এখন কোনো দিন নেই |
| `/people/contact/<kind>/<pk>/delete/` | `people_contact_delete` | POST: ইতিহাসের একটি লাইন মোছা |

## কারা থাকেন

| ধরন | কখন | দেরি মানে |
|---|---|---|
| দেনাদার | চালু, টাকা বাকি | `due_date` পার |
| কার্ডের merchant | ৳1 বা বেশি তাঁর কাছে (বন্ধ করা merchant-ও) | যে বিলের জন্য দরকার তার শেষ দিন পার, বা যে সময়ে দেবেন বলেছিলেন তা পার |
| পরিবারের add-on কার্ড | `pays_back` চালু, আগের মাসের টাকা বাকি | মাস শেষ হয়ে গেছে তাই সবসময়, তবে দিন বলে থাকলে সেই দিন পার |

- ট্যাব: Late · Due soon (৭ দিন) · They gave a day · Everyone who owes you। যে ট্যাবে প্রথম কেউ আছে সেটাই খোলে।
- ক্রম: আজ যাঁকে মনে করানো হয়নি আগে, তারপর দেরি, তারপর কাছের দিন, দিন ছাড়া শেষে; সমান হলে বেশি টাকা আগে।
- কিস্তির পরিকল্পনা থাকলে শুধু এবারের কিস্তি (ও দেরি হওয়া কিস্তি) চাওয়া হয় (`nudges.part_due`), পাশে মোটও লেখা থাকে।
- Merchant-এর সারিতে বলা থাকে: উনি "দিয়েছি" বলেছেন কি না (আগে উত্তর দিন), কবে দেবেন বলেছেন, আর অ্যাপ নিজে গত ৩ দিনে মনে করিয়েছে কি না।
- খামারের হিসাব দেখার অধিকার থাকলে নিচে খামারের বাকির নিজের পাতার (`business:dues_remind`) লিংক।

## কীভাবে চলে

- উপরের বড় বোতাম **Next: নাম** WhatsApp খোলে, ফিরে এলে পরের জনের নাম দেখায়। একই বোতাম চেপে সবাইকে শেষ করা যায়।
- **অ্যাপ নিজে কিছু পাঠায় না।** WhatsApp বা SMS আপনার ফোনেই মেসেজসহ খোলে।
- খুললেই `reminded_on` = আজ (`Debtor`, `Merchant`, `AddonCard`; migration `debtors/0012`, `cards/0047`)। না পাঠালে **I didn't send it**।
- একই দিন রাখা হয় দেনাদারের তালিকা ও পাতা, আর merchant-এর তালিকা ও পাতা থেকে মনে করালেও। ৭ দিন পর্যন্ত "reminded N days ago" দেখায়।
- ফোন নম্বর না থাকলে WhatsApp জিজ্ঞেস করে কাকে; পাশে "Add a phone number", সেভ করলে এই পাতায় ফেরে।

## "৫ তারিখে দেব" (২৮ ডিসেম্বর ২০২৬)

দেনাদার দিন বললে **They gave a day** → আজ, কাল, এক সপ্তাহ, বা সামনের ১, ৫, ১০, ১৫… তারিখের একটা চাপুন; সেভ হয়ে গেল। অন্য দিন বা কম টাকাও লেখা যায়। বোতাম আছে এই পাতায়, দেনাদারের পাতায়, আর তালিকার ⋮ মেনুতে।

- **দিন না আসা পর্যন্ত** তিনি "Late"-এ থাকেন না, "They gave a day" ট্যাবে থাকেন। Home, Upcoming, তালিকা আর ওয়ালেট কবে ফুরাবে সেই হিসাব `due_date`-এর বদলে এই দিন ধরে (`promises.expected`)। `due_date` নিজে বদলায় না।
- **দিন এলে** ঘণ্টা ও সকালের ইমেইল জানায় (Upcoming-এর kind `said`); তার আগে নয়। **দিন পেরোলে** তিনি আবার Late, আর মেসেজে লেখা থাকে কোন দিন বলেছিলেন।
- **টাকা এলে** (কথা লেখার **পরে** লেখা `RECEIVE`) কথার অঙ্ক থেকে বাদ যায়; পুরোটা এলে কথা রাখা হলো, আর জিজ্ঞেস করা হয় না।
- সবসময় শেষ কথাটাই বহাল। **They have no day now**: আজ লেখা কথা মুছে যায় (ভুল চাপ); পুরোনো কথা ইতিহাসে থাকে, দিন ছাড়া একটি লাইন লিখে বোঝানো হয় যে আর বহাল নেই (`contact.no_day`)।
- **পরিবারের কেউ দিন বললে** (২৯ ডিসেম্বর ২০২৬) একই বোতাম: তাঁর মাসের হিসাবে, কার্ড Overview ও কার্ডের পাতার "Owes ৳…" বাক্সে, আর এই পাতায়। সেদিন পর্যন্ত মাসের শুরুর "statement পাঠান" সতর্কতা (`famstmt:`) আসে না, মেসেজ ওই দিনের কথা বলে (`watch.Owing.said`), আর Upcoming-এ টাকাটা ওই দিনে আসে।
- Merchant-এর দিন ও সময় আগে থেকেই আলাদা জায়গায় লেখা হয়; তাঁর সারির বোতাম সেখানেই নেয় — [merchant-give-back-time.md](../04-cards/merchant-give-back-time.md)।

## আপনি যাঁকে দিন দিলেন ("I gave a day", ২৯ ডিসেম্বর ২০২৬)

পাওনাদার বা দোকানকে "১০ তারিখে দেব" বললে একই বাক্সে এক চাপে রাখা যায়: তাঁর পাতায় ও তালিকার ⋮ মেনুতে। কোডও একই, শুধু `Kind.mine = True`, আর লেখা আলাদা।

- সেই দিন পর্যন্ত দেরি ধরা হয় না: তালিকা, Overview, Home, Upcoming (kind `mine`, "You said you'd pay")।
- **মনে করানো:** দিনের `ServerSettings.promise_eve_days` দিন আগে (শুরুতে ১; ০ = শুধু ওই দিন), ওই দিন, আর না দিলে পরেও। আগের দিনের খবরের key-র শেষে `:eve`, তাই ওই দিন আবার জানায়।
- দিন বাছার সময় প্রতিটি দিনের নিচে লেখা থাকে টাকা থাকবে কি না — [is-the-money-there.md](is-the-money-there.md)।
- মেসেজও একই দিন বলে (`nudges.you_owe(promise=…)`): সামনে হলে "I'll pay you ৳… on …", ওই দিন "as I said", পার হলে "I'm late, sorry"।
- ইতিহাস কার্ডের নাম "What you paid and promised": কবে দিলেন, কোন কথা রাখলেন, "You kept your word k of n times"।
- মডেল `CreditorContact` (`creditors/0016`), `ShopContact` (`shops/0011`)।

## ইতিহাস: "Reminders and payments"

দেনাদার, merchant, পরিবারের কার্ডের মাসের হিসাব ও গৃহস্থালির সদস্যের পাতায়। মনে করানো আর টাকা আসা এক তালিকায়, নতুনটা আগে; ৫টা দেখায়, বাকিটা "Show all"। উপরে, জানা থাকলে:

| লাইন | হিসাব |
|---|---|
| Reminded on N days since they last paid | শেষ টাকার পরে কত দিন মনে করানো হয়েছে |
| Usually pays N days after a reminder | প্রতিবার টাকার আগে প্রথম মনে করানো থেকে কত দিন, তার median; অন্তত দুবার হলে |
| Kept their word k of n times | দিন পেরোনো (বা রাখা) কথার মধ্যে কতটা সময়মতো পুরো এসেছে |

- **মডেল:** abstract `core.contact.Contact` (`what`, `how`, `date`, `day`, `amount`)। প্রতিটি অ্যাপের নিজের টেবিল: `DebtorContact`, `MerchantContact`, `AddonContact`, `MemberContact`, `CreditorContact`, `ShopContact`, সবগুলোয় `person` (`related_name="contacts"`)। তাই backup, trash ও মোছা মানুষটার সাথেই চলে।
- একই দিনে একই পথে কয়েকবার খুললেও একটি লাইন। `reminded_on` আছে তালিকার জন্য; লাইন মুছলে আবার গোনা হয় (`recount`)।
- অ্যাপ কেবল জানে আপনি WhatsApp/SMS **খুলেছেন**। না পাঠালে "I didn't send it", বা লাইনের পাশে মোছা।
- Merchant-এর তালিকায় অ্যাপ নিজে যা পাঠিয়েছে (ইমেইল, SMS, statement) তা-ও থাকে, আলাদা লেখায়।
- ২৮ ডিসেম্বর ২০২৬-এর আগের মনে করানোর শুধু শেষ দিনটা জানা।

## মেসেজের ভাষা

পাতার উপরে বাংলা / English। যা বাছেন session-এ থাকে (`message_language`), পাওনাদার, দেনাদার, দোকান ও গৃহস্থালির মেসেজেও সেটাই। না বাছলে অ্যাপের ভাষা। যাঁর [নিজের ভাষা](language-for-each-person.md) দেওয়া আছে তাঁর মেসেজ সব সময় সেটাতেই। বাংলা মেসেজে `name_bn` থাকলে সেটি বসে।

যাঁর কাছে **আপনি** ঋণী তাঁর মেসেজ আলাদা (`nudges.you_owe`): দেরি হলে দুঃখিত, দিন থাকলে সেই দিনের মধ্যে দেবেন, না থাকলে শিগগিরই।

## ঢোকার পথ

Home-এর "Needs Attention", দেনাদার Overview ও তালিকা, merchant তালিকা (দুজন বা বেশি হলে), কার্ড ও দেনাদারের "All" বাক্স, খোঁজা, shortcut।

## সতর্কতা

- `reminded_on` বদলালে pay plan নতুন করে হিসাব হয় না: `ready.UNASKED`-এ বাদ দেওয়া। Plan যদি কখনো এই ঘর পড়ে, সেখান থেকে তুলে নিতে হবে।
- Merchant-এর লেখা `cards/views._nudge` থেকেই আসে, তাই দুই জায়গায় একই। দরকারের দিন পার হলে "আজই পাঠিয়ে দেবেন" লেখে।

## টেস্ট

[test_remind.py](../../apps/overview/tests/test_remind.py), কথা ও ইতিহাস [test_promises.py](../../apps/overview/tests/test_promises.py), আপনার দেওয়া দিন [test_own_promises.py](../../apps/overview/tests/test_own_promises.py), পরিবারের দিন [test_family_days.py](../../apps/overview/tests/test_family_days.py), বোতামের জন্য [test_party_list.py](../../apps/core/tests/test_party_list.py)।
