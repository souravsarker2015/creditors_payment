# Master data: প্রজাতি, বাজার, পার্টি

## সাধারণ `Master` পাতা ([core/crud.py](../../apps/business/core/crud.py))

একটি `Master(...)` বর্ণনা থেকে তালিকা (search, চলমান/মোছা ট্যাব), add, edit, soft delete, restore ও URL তৈরি হয়। গুরুত্বপূর্ণ option: `view_cap`, `edit_cap` (ডিফল্ট `manage_settings`), `base_filter`, `formset_class`, `delete_check`, `decorate`, `after_save`।

`BusinessForm`:

- সব dropdown বর্তমান খামারে সীমিত।
- `unique_name` — খামারের মধ্যে নাম (case-insensitive) অনন্য।
- পুরনো রেকর্ড যে মোছা account/পার্টি/পুকুর দেখায়, edit-এ সেটি dropdown-এ থাকে।
- ডিলিট soft; একই নাম থাকলে restore আটকায়।

"+ Add new" popup (`QUICK_ADD`) দিয়ে ফর্ম ছেড়ে না গিয়েই নতুন রেকর্ড।

## প্রজাতি — `/business/species/`

`Species`: নাম (ইংরেজি/বাংলা), বৈজ্ঞানিক নাম, `default_unit`, `market_size_g` (forecast-এর লক্ষ্য), `stock_per_decimal` (পোনা পরামর্শ ও অতিরিক্ত ঘনত্ব সতর্কতা)।

নতুন খামারে ১৮টি দেশি প্রজাতি seed হয় ([seed.py](../../apps/business/species/seed.py))।

## বাজার — `/business/markets/`

| মডেল | কাজ |
|---|---|
| `Market` | আড়ত/বাজার |
| `DeductionType` | কর্তনের ধরন (কমিশন, শ্রমিক, পরিবহন, খাজনা, বরফ…) |
| `MarketDeduction` | ওই বাজারের সাধারণ কর্তন — বিক্রির ফর্মে আগে থেকে বসে |
| `PriceCheck` | বাজারে দেখা দাম; `rate_kg` সেভে হিসাব হয় |

কর্তনের পদ্ধতি: `percent`, `per_unit` (unit আবশ্যক), `fixed`।

### মাছের দামের বোর্ড ([prices.py](../../apps/business/markets/prices.py))

উৎস: noted দাম + নিজের বিক্রির রেট (কর্তনের আগে), সবই প্রতি kg। দেখায়: সর্বশেষ, ৭ দিনের গড় বনাম আগের ৩০ দিন, ৩০ দিনের high/low, সেরা বাজার, ১২ সপ্তাহের trend।

## পার্টি (supplier ও buyer) — `/business/people/`

একটিই `Party` মডেল (`is_supplier`, `is_buyer`) — একই ব্যক্তি দুটোই হতে পারেন, আর বাকি খাতা এক জায়গায়।

- শুরুর বাকি: `opening_balance` + `opening_type` (`receivable`: তাঁরা দেবেন / `payable`: আমি দেব)। `opening_signed`: + পাবো, − দেব।
- buyer-এর ধরন: আড়তদার, পাইকার, খুচরা, অন্যান্য।
- বাকি থাকলে পার্টি **মোছা যায় না**।
- ভিউ খোলা সবার; যোগ/edit `enter_data`।

বাকির হিসাব: [credit-baki.md](credit-baki.md)।

## টেস্ট

[apps/business/markets/tests/](../../apps/business/markets/tests/)
