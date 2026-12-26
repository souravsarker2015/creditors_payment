# "Did Rahim give you the ৳1,40,000?"

২৬ ডিসেম্বর ২০২৬-এ বানানো। কোড: [open_money.py](../../apps/cards/open_money.py), `views.money_back_view` (`cards/merchants/<id>/back/`, শুধু POST), [_money_back.html](../../apps/cards/templates/cards/_money_back.html), `alerts.back_steps`।

## কেন

merchant-এর কাছে পাওনা টাকা pay plan আগে ব্যবহার করে, কারণ টাকাটা আপনার। কিন্তু অনেক সময় পরের দিনই নগদ ফেরত এসে বাসায় চলে যায়, আর কেউ লেখে না। তখন প্ল্যান এমন টাকার ওপর ভরসা করে যা আর নেই, আর বিলের শেষ দিনে টান পড়ে। তাই অ্যাপ নিজেই জিজ্ঞেস করে।

[pay-plan-and-check.md](pay-plan-and-check.md)-এর "Did Rahim pay it?" আলাদা প্রশ্ন: সেটা **লেখা আছে** এমন পেমেন্ট ঠিক দিনে হয়েছে কি না। এটা **কিছুই লেখা নেই** এমন টাকা নিয়ে।

## কখন, কোথায়

- কার্ডে দেওয়ার `ServerSettings.merchant_ask_days` (১) দিন পর থেকে; ০ দিলে কখনো নয়। কোন পেমেন্টের কত বাকি তা `services.merchant_open` বলে (পুরোনোটা আগে মেটে)।
- যিনি সাধারণত বেশি দিন নেন তাঁর বেলায় ততদিন অপেক্ষা করে ([merchant-turnaround.md](merchant-turnaround.md)), তবে বিল কাছে এলে আগেই।
- তিনি সময় বলে থাকলে সেই সময় থেকে ([merchant-give-back-time.md](merchant-give-back-time.md))। তখন bell-এ promise-এর সতর্কতাই যায়, এই প্রশ্নেরটা নয় (`Back.told`)।
- Dashboard, pay plan ও "Card step today"-র উপরে। bell ও ইমেইলে একবার (key `back:<merchant>:<শেষ পেমেন্টের দিন>`), "এখনো না"-র দিন শেষ হলে আরেকবার।
- সাথে দেখায় টাকাটা খরচ হয়ে গিয়ে থাকলে কী হবে (`with_effect`: ওই টাকা ছাড়া প্ল্যান আবার চালিয়ে): কোন কার্ড দিয়ে আরও কত যাবে, নিজের টাকা কত লাগবে, নাকি **দেওয়াই যাবে না**।

## উত্তর

| উত্তর | কী হয় |
|---|---|
| Yes, I got it → Given at home, or used | `MerchantReturn` তৈরি হয় `wallet = NULL` দিয়ে: পাওনা কমে, কোনো ওয়ালেট বাড়ে না, প্ল্যান আর ভরসা করে না |
| Yes, I got it → কোনো ওয়ালেট | ওয়ালেট বাড়ে; "Keep it for my card bills" টিক থাকলে `for_bills = True`, `for_card` ফাঁকা: যে বিল আগে আসে সেটাই পায়। (আগে একটা নির্দিষ্ট কার্ডের বিলে বাঁধা হতো; তাতে কাছের বিলে টান পড়তে পারত, অথচ merchant-এর কাছে থাকতে প্ল্যান টাকাটা কাছের বিলেই গুনেছিল।) |
| Not yet | `merchant_ask_again` (৩) দিন চুপ; merchant-কে পাঠানোর WhatsApp বার্তা আসে |
| They gave a time | দিন ও সময় লেখা হয় (`CardEntry.back_at`), সেই সময় পর্যন্ত চুপ; না এলে merchant ও আপনি জানেন |
| They keep it for the bill | বলা সময় মুছে যায়; লাগার `HOLD_DAYS = 3` দিন আগ পর্যন্ত চুপ |

চুপ থাকার হিসাব `card_plan["back_quiet"]` = `{merchant-এর নাম: [কবে আবার, শেষ কোন পেমেন্ট]}`। নাম রাখা হয়, id নয়, কারণ backup ফেরালে id বদলায়। উত্তরের পরের নতুন পেমেন্ট নিয়ে আলাদা করে জিজ্ঞেস করা হয়।

একটা অংশ পেলে সাথে সাথে "বাকিটা কবে?" জিজ্ঞেস করা হয়। merchant নিজের পেজে কিছু বলে থাকলে এই প্রশ্নের বদলে সেটাই দেখায় ([merchant-own-page.md](merchant-own-page.md))।

উত্তরের পরে এক লাইনে দেখায় প্ল্যানে কী বদলাল (`_impact`)।

## ফর্মেও একই পছন্দ (`forms.WhereField`, `USED`)

কার্ডে merchant-কে দেওয়ার ফর্মে "Gave me the money" আর merchant-এর ফেরতের ফর্মে এখন **"Given at home, or used already"** বাছা যায়। তখন ওয়ালেট লাগে না, আর "কোন বিলের জন্য" প্রশ্নটাও থাকে না। কিছুই না বাছলে আগের মতোই ভুল দেখায়।

## টেস্ট

[test_open_money.py](../../apps/cards/tests/test_open_money.py)
