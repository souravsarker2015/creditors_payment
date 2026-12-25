# বাংলাদেশ ব্যাংকের নিয়ম ও আপনার অধিকার

বানানো হয়েছে ২৫ ডিসেম্বর ২০২৬। কোড: [rules.py](../../apps/cards/rules.py), `views.rights_view`, `cards/rights.html`।

কার্ডের সুদ, চার্জ আর cash limit বাংলাদেশ ব্যাংকের মার্চ ২০২৬-এর নীতিমালার সাথে মেলানো হয়, আর নীতিমালাটা সহজ ভাষায় এক পাতায় থাকে।

> **উৎস নিয়ে সাবধান:** মূল circular পড়া যায়নি; নিয়মগুলো **খবরের কাগজের প্রতিবেদন** থেকে নেওয়া। তাই অ্যাপ বলে "ব্যাংককে জিজ্ঞেস করুন", কখনো বলে না "ব্যাংক আইন ভেঙেছে"। পাতার নিচেও এটা লেখা থাকে। circular হাতে পেলে সংখ্যা ও লেখা মিলিয়ে নিন।
>
> প্রতিবেদন: [bdnews24](https://bdnews24.com/business/f49856e7aa09), [Ittefaq](https://en.ittefaq.com.bd/15738/credit-card-loan-limit-raised-to-tk-40-lakh), [UNB](https://unb.com.bd/category/Business/bangladesh-bank-raises-credit-card-loan-limit-to-tk-40-lakh/181670)। অভিযোগের নম্বর ও ইমেইল: [Bangladesh Bank](https://www.bb.org.bd/en/index.php/about/contact)।

## Admin-এর দুটো সংখ্যা (`ServerSettings`, পাতার `#carduse`)

| field | শুরুতে | কী |
|---|---|---|
| `card_rate_cap` | ২৫ | বছরে সর্বোচ্চ সুদ (%) |
| `card_cash_cap` | ৫০ | limit-এর সর্বোচ্চ কত % cash তোলা যায় |

০ দিলে সেই যাচাই বন্ধ। migration `accounts/0025_card_rules`।

## কার্ডের নিজের শর্ত (`rules.checks`)

- **সুদ:** `Card.interest_rate` সীমার বেশি হলে সতর্ক। হার লেখা না থাকলে "Not filled in" (`ok=None`), ভুল ধরা হয় না।
- **Cash:** `cash_limit` ÷ `limit` সীমার বেশি হলে সতর্ক।
- সুদ বেশি হলে সতর্কতাও আসে: key `rate:<card>:<হার>`, স্তর `info`। হার না বদলালে একবারই।

এতে limit-এর যাচাই (`forms.over_limit`, `guard.py`) একটুও বদলায় না।

## লেখা চার্জে যা ধরা পড়ে (`watch.fee_flags`)

| `why` | কখন |
|---|---|
| `before_card` | চার্জের তারিখ `Card.opened_on`-এর আগে |
| `late_again` | একই না-দেওয়া বিলের জন্য দ্বিতীয় লেট ফি |
| `interest_high` | সুদ `most_interest()`-এর চেয়ে বেশি |

`most_interest()` ইচ্ছা করে উদার: ওই সময়ে সবচেয়ে বেশি যত দেনা ছিল তার ওপর, সর্বোচ্চ হারে, সবচেয়ে বেশি দিন ধরে গোনে। তার ওপর ২% (`SLACK`) আর ৳১ ছাড়। তাই শুধু পরিষ্কার বেশি হলেই ধরা পড়ে। বোঝা না গেলে `None`, তখন কিছু বলে না।

বোতাম ও "It's right" আগের মতোই: [ভুল ব্যাংক চার্জ](fees-limit-addons.md)।

## ব্যাংক কী বদলাল (`CardChange.TERMS`)

কার্ড edit করে সুদ, লেট ফি, বার্ষিক ফি, ন্যূনতমের % বা অঙ্ক, transfer ফি বা বিদেশি ফি বদলালে ইতিহাসে একটা লাইন হয়।

- রাখা হয় `note`-এ, এভাবে: `interest_rate:24>27;late_fee:500>800`। তাই দুই ভাষাতেই ঠিক দেখায়। `note` এখন ৩০০ অক্ষর (migration `cards/0031_card_rules`)।
- একই দিনে আবার বদলালে একটাই লাইন থাকে, সকালের মান থেকে। আগের মানে ফিরলে লাইন মুছে যায়।
- প্রথমবার ঘর ভরলে বা খালি করলে লাইন হয় না: সেটা ব্যাংকের বদল নয়।
- খরচ বাড়লে সেভের পরের বার্তায় বলে যে ব্যাংকের ৩০ দিন (`NOTICE_DAYS`) আগে জানানোর কথা।

## অধিকারের পাতা — GET `/cards/rights/` (`card_rights`)

উপরে আপনার কার্ডগুলো নিয়মের সাথে মেলানো, তারপর নিয়মগুলো (প্রতিটার সাথে অ্যাপে কী করবেন), শেষে তিন ধাপ: ব্যাংকে ফোন, চিঠি, তারপর বাংলাদেশ ব্যাংক (`CENTRAL_TEL` 16236, `CENTRAL_MAIL`)। ঢোকার পথ: কার্ডের পাতার নিচে, Guide, সতর্কতার বোতাম, কার্ডের ইতিহাস।

## চিঠিতে কারণ `rule`

লেট ফি আর সুদের চার্জে "It's over Bangladesh Bank's rules" বাছা যায়; অ্যাপ নিজে কিছু ধরে থাকলে চিঠি সেই কারণেই খোলে। দেখুন [ব্যাংকে চিঠি](looking-after-a-card.md)।

## Test

[test_rules.py](../../apps/cards/tests/test_rules.py)
