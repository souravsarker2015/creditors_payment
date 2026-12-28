# বাকির খাতা ও অগ্রিম (দাদন)

URL: `/business/baki/` — কোড: [apps/business/credit/](../../apps/business/credit/)

## নীতি: খাতা সংরক্ষিত নয়

একমাত্র মডেল `PartyPayment` (টাকা লেনদেন)। পার্টির খাতা প্রতিবার অন্য রেকর্ড থেকে তৈরি হয় ([services.py](../../apps/business/credit/services.py)):

| উৎস | দিলাম (`gave`) | পেলাম (`got`) |
|---|---|---|
| শুরুর বাকি (receivable / payable) | বাকি | বাকি |
| মাছ বিক্রি | `net` | `received_now` |
| feed কেনা | `paid_now` | `total` |
| পোনা / supplies কেনা | `paid_now` | `cost` |
| payment in | — | amount + discount |
| payment out | amount + discount | — |

`balance = Σ gave − Σ got` — ধনাত্মক: তাঁরা দেবেন; ঋণাত্মক: আমি দেব।

## কোন বিল খোলা আছে

1. বিলের নিজের আংশিক পেমেন্ট ও তার সাথে যুক্ত পেমেন্ট আগে।
2. বাকি টাকা **সবচেয়ে পুরনো** বিল থেকে।

খোলা বিল থেকে ageing: ০–৩০, ৩১–৬০, ৬১–৯০, ৯০+ দিন, এবং প্রতিটি বিক্রি/কেনার বর্তমান due (`open_dues`)।

## `PartyPayment`

`direction` (in/out), `amount`, `discount` ("ছেড়ে দিলাম" — লাভ-ক্ষতিতে যায়), account, ঐচ্ছিক বিল (`sale`/`feed_purchase`/`stocking`, ওই পার্টিরই হতে হবে), অগ্রিমের ঘরগুলো। ভবিষ্যৎ তারিখ নয়।

## অগ্রিম (দাদন)

`is_advance=True`, ঐচ্ছিক পুকুর, চুক্তির দাম, কত kg, কবের মধ্যে (অগ্রিমের আগে নয়)।

- তাঁদের কাছে বিক্রি করলে অগ্রিম শোধ হয় — সবচেয়ে পুরনোটি আগে।
- `kg_left = খোলা টাকা ÷ চুক্তির দাম`।
- সময় কাছে/পার হলে Home-এ কাজ দেখায়।

## তাগাদা

- বাকির তালিকা ও reminder পাতা: সবচেয়ে পুরনো আগে; প্রত্যেকের SMS, WhatsApp, Call।
- SMS ফোনের নিজের app খোলে (কোনো SMS সার্ভিস/খরচ নেই); বার্তা ছোট রাখা।
- নম্বর রূপান্তর: `01XXXXXXXXX` → `8801XXXXXXXXX`।
- `reminded_on` আজকের তারিখ বসে, যাতে দিনে দুবার না যায়।
- `follow_up_on` + নোট: প্রতিশ্রুত তারিখ (Home ও আসন্ন টাকায় আসে)।
- **They gave a day** (২৯ ডিসেম্বর ২০২৬): reminder পাতায় এক চাপে দিন রাখা (`party_promise`, একই [বাক্স](../03-personal-finance/remind-round.md), অঙ্ক ছাড়া)। দিন না আসা পর্যন্ত তিনি তালিকার নিচে, "nothing to do until then"-এর তলায়; দিন পেরোলে আবার উপরে, লাল লেখায়।

## অনুমতি

দেখা `view_finance`; পেমেন্ট/অগ্রিম `enter_data`; মোছা/ফেরত `delete`।
