# মাছ বিক্রি

URL: `/business/sales/` — কোড: [apps/business/sales/](../../apps/business/sales/)

## ডেটা মডেল

| মডেল | কাজ |
|---|---|
| `FishSale` | এক বিক্রি/মেমো: বাজার, buyer, cycle, harvest, `takes_fish`, `received_now`, account, মেমোর ছবি |
| `FishSaleLine` | প্রজাতি, পরিমাণ, unit, রেট |
| `SaleDeduction` | কর্তন (percent / per_unit / fixed) |

## হিসাব (`FishSale.recalc`)

```
line.amount = quantity × rate
gross       = Σ line
প্রতি কর্তন: percent → gross × %;  per_unit → হার × বিক্রি (একই ধরনের unit);  fixed → হার
net         = gross − Σ কর্তন
due         = max(net − received_now, 0)
```

হিসাব মডেলে থাকায় ফর্ম, admin, টেস্ট সব একই ফল দেয়।

## নিয়ম

- `due > 0` হলে **buyer আবশ্যক** (বাকি কার কাছে তা জানতে)।
- **মাছ দুবার বাদ যাবে না:** harvest-এর বিক্রি হলে বা cycle না থাকলে `takes_fish = False`। পুকুরে অবিক্রীত harvest থাকলে ফর্ম সতর্ক করে।
- ওষুধের অপেক্ষাকাল চলা পুকুরে সতর্কতা।
- cycle তালিকা: চলমান + গত ১২০ দিনে শেষ।

## ফর্মের সুবিধা

শেষ বাজার ও buyer আগে থেকে; একটিই চলমান পুকুর হলে সেটি; বাজারের সাধারণ কর্তন; প্রতিটি মাছের শেষ রেট ([services.py](../../apps/business/sales/services.py)) — unit বদলালে রূপান্তর; break-even দাম (`view_finance`)।

অগ্রিম (dadon) থেকে "বিক্রি": নাম, পুকুর, চুক্তির দাম বসে; `received_now = 0`।

## মেমো

বিস্তারিত পাতা থেকে WhatsApp-এ মেমো পাঠানো যায়।
