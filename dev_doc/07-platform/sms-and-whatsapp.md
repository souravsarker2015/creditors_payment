# SMS ও WhatsApp-এ মেসেজ

বানানো হয়েছে ২৫ ডিসেম্বর ২০২৬। কোড: [core/texting.py](../../apps/core/texting.py) (পাঠানো), [cards/merchant_text.py](../../apps/cards/merchant_text.py) (merchant-কে কী ও কখন)। admin পাতা: `/accounts/account/email-and-jobs/#texts`।

যেসব merchant ইমেইল দেখেন না, তাঁদের ফোনে মনে করানো যায়। **দুটোই শুরুতে বন্ধ।** admin key দিয়ে চালু না করা পর্যন্ত কিছু যায় না, merchant-এর ফর্মেও কিছু দেখায় না।

> **পরীক্ষার অবস্থা:** কোম্পানির ডক দেখে বানানো, আর নকল উত্তর দিয়ে পরীক্ষা করা। আসল অ্যাকাউন্টে কোনো মেসেজ পাঠিয়ে দেখা হয়নি। চালু করার আগে "Send a test" দিয়ে নিজের ফোনে দেখে নিন।

## Admin-এর সেটিং (`ServerSettings`)

| field | কী |
|---|---|
| `sms_on`, `wa_on` | চালু/বন্ধ (শুরুতে বন্ধ)। দরকারি কিছু বাকি থাকলে চালু হয় না (`texting.missing`) |
| `sms_gateway` | `alpha` = [Alpha SMS](https://alpha.net.bd/SMS/API/), `custom` = অন্য যেকোনো কোম্পানি |
| `sms_key`, `wa_token` | এনক্রিপ্ট করা (`mailer.lock`), আর কখনো দেখানো হয় না। ঘর খালি রেখে সেভ করলে আগেরটাই থাকে |
| `sms_sender` | অনুমোদিত নাম বা নম্বর (ঐচ্ছিক) |
| `sms_url`, `sms_way`, `sms_fields`, `sms_good` | শুধু `custom`: ঠিকানা; POST ফর্ম / POST JSON / GET; লাইনে লাইনে কী যাবে; ঠিকমতো গেলে উত্তরে কী থাকে |
| `wa_phone_id`, `wa_template`, `wa_lang`, `wa_version` | Meta-র WhatsApp Cloud API |
| `text_lang` | SMS-এর ভাষা: `bn` (৭০ অক্ষরে এক SMS) বা `en` (১৬০) |
| `text_month_max` | মাসে সর্বোচ্চ কত মেসেজ (১০০; ০ = সীমা নেই) |
| `text_month`, `text_count`, `text_log`, `text_balance` | এ মাসের গোনা, শেষ ২০টির ফল, Alpha SMS-এ বাকি টাকা |

`sms_fields`-এর উদাহরণ: `number={to}`। বসে: `{key}`, `{sender}`, `{to}` (8801…), `{local}` (01…), `{text}`।

## নিয়ম

- **একটাই দরজা:** `texting.send(via, phone, text, values)`। এটা চালু কি না, নম্বর, মাসের সীমা দেখে, গোনে, আর ফল `text_log`-এ রাখে (নম্বরের শুধু শেষ ৩ সংখ্যা)।
- **WhatsApp:** Meta অনুমোদিত template ছাড়া কথা শুরু করা যায় না। admin পাতায় লেখাটা (`texting.TEMPLATE`) কপি করে Meta-তে "Utility" template বানাতে হয়। চারটি ফাঁকা জায়গা: merchant-এর নাম, আপনার নাম, টাকা, তারিখ।
- **উত্তর না এলে পাঠানো ধরা হয়** (`Unsure`): দুবার পাঠানোর চেয়ে সেটাই ভালো।
- key কখনো log, ভুলের বার্তা বা redirect-এ যায় না (`_clean`, `_NoRedirect`)।
- সীমা `_claim()` এক লাইনের UPDATE-এ বাড়ায়, তাই দুটো worker একসাথে শেষটা নিতে পারে না।

## merchant-কে কখন

- `Merchant.text_via` = ফাঁকা / `sms` / `whatsapp`। মোবাইল নম্বর লাগে। ফর্মে শুধু চালু থাকা পথগুলো দেখায়।
- দিনগুলো ইমেইলের মতোই (`merchant_mail.step_for`): [মার্চেন্ট](../04-cards/merchants-and-mobile-banking.md)।
- প্রতিটি ধাপ একবার (`Merchant.text_sent`)। না গেলে এক ঘণ্টা পর আবার, সর্বোচ্চ ৩ বার।
- চালায় `email.run_merchants` → `run_texts` (worker, দিনে একবার), আর worker না থাকলে দিনের প্রথম পাতা।
- merchant-এর পাতায় মেসেজটা কেমন হবে, কয়টা SMS-এর দাম লাগবে, আর "Send it now" (POST `merchants/<id>/message/`, `card_merchant_text`)।
- শেষ মেসেজ না গেলে admin-এর ঘণ্টায় জানানো হয় (`text-failed:<দিন>`)।

## Test

[test_merchant_text.py](../../apps/cards/tests/test_merchant_text.py)। **`texting._http` সব test-এ নকল**, তাই কখনো আসল মেসেজ যায় না। নতুন test-এও তাই করুন।
