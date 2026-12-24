# যাকাত হিসাব (Zakat)

## কোড

[models.py](../../apps/zakat/models.py) · [services.py](../../apps/zakat/services.py) · [views.py](../../apps/zakat/views.py) · [forms.py](../../apps/zakat/forms.py)

## ধ্রুবক

| নাম | মান |
|---|---|
| `GOLD_NISAB_G` | 87.48 গ্রাম (৭.৫ তোলা) |
| `SILVER_NISAB_G` | 612.36 গ্রাম (৫২.৫ তোলা) |
| `RATE` | 2.5% |

## `ZakatSettings` (ব্যবহারকারীপ্রতি একটি)

`basis` (silver ডিফল্ট / gold), সোনা-রূপার গ্রামপ্রতি দাম, নিজের সোনা-রূপার পরিমাণ, `other_assets`, `other_debts`, `farm_share` (%), `skip` (বাদ দেওয়া স্বয়ংক্রিয় লাইনের key), `zakat_on` (আপনার পরের যাকাতের দিন, ঐচ্ছিক; migration `zakat/0002_zakat_day`)।

## হিসাব

```
net   = own লাইনগুলো − owe লাইনগুলো   (skip করা বাদে)
nisab = basis অনুযায়ী গ্রাম × দাম
due   = net ≥ nisab (এবং nisab > 0) হলে net × 2.5%, নাহলে 0
```

### নিজের সম্পদ (own)

| key | উৎস |
|---|---|
| `wallets` | ওয়ালেটের ধনাত্মক ব্যালেন্স |
| `goals` | **ওয়ালেট না থাকলে** লক্ষ্যে জমা টাকা (দুটো একসাথে নয়, দ্বিগুণ গণনা এড়াতে) |
| `debtors` | সক্রিয় দেনাদারদের ধনাত্মক বাকি |
| `merchants` | কার্ড দিয়ে merchant-কে দেওয়া যে টাকা এখনো ফেরত আসেনি |
| `gold`, `silver`, `other_assets` | হাতে লেখা |
| `farm_cash`, `farm_receivable` | খামার, আপনার অংশ অনুযায়ী |

### দেনা (owe)

`creditors`, `shops`, `cards` (বিল + বাকি EMI), `household` (সদস্যদের পাওনা), `farm_payable`, `other_debts`।

## নিয়ম

- Inactive ব্যক্তি ও দোকান লাইনে ধরা হয় না; পাতায় আলাদা করে তাদের পরিমাণ দেখানো হয় (`inactive_open`)।
- খামারের লাইন আসে কেবল যদি ব্যবহারকারীর Business dashboard এবং `view_finance` অনুমতি থাকে।
- নিসাবের দাম ব্যবহারকারী হাতে দেন; কোনো অনলাইন দাম আনা হয় না।

## যাকাতের দিন (২৪ ডিসেম্বর ২০২৬)

- যাকাত চান্দ্র বছরে একবার, তাই পরের দিন = আগের দিন + **৩৫৪ দিন** (`services.YEAR`, `next_day`)।
- `services.reminder()` ঘণ্টায় জানায় (`Kind.DUE`, key `zakat:…`): admin-এর `zakat_days` (30, 7, 1) দিন আগে, সেই দিন, আর পেরিয়ে গেলে যতক্ষণ না দেওয়া চিহ্নিত হয়। অর্ধেক বছরের বেশি পেরোলে আর বলে না।
- পাতায় **"I've paid it"** (`action=paid`): দিনটি পরের বছরে সরে। আগে দিয়ে দিলেও অন্তত একবার ৩৫৪ দিন যোগ হয়।
- এটা কোনো খরচ লেখে না — শুধু দিনটা সরায়।
- চাঁদ দেখার ওপর এক-দুই দিন এদিক-ওদিক হতে পারে; দিনটা যেকোনো সময় বদলানো যায়।

## টেস্ট

যাকাতের দিনের test [notifications/tests/test_sources.py](../../apps/notifications/tests/test_sources.py)-এ।

[apps/zakat/tests/](../../apps/zakat/tests/)
