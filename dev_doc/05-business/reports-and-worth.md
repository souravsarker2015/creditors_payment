# Dashboard, রিপোর্ট ও খামারের মূল্য

URL: `/business/insights/` — কোড: [apps/business/reports/](../../apps/business/reports/)

নিজের কোনো টেবিল নেই; অন্য app থেকে পড়ে।

## পাতা

| URL | অনুমতি |
|---|---|
| `""` dashboard | `view_reports` |
| `reports/`, `reports/<kind>/` (Excel সহ, `?export=xlsx`) | `view_reports` |
| `worth/` | `view_finance` |

রিপোর্ট: pond, cycle, species, market, feed, fingerling (hatchery অনুযায়ী বেঁচে থাকা ও বৃদ্ধি), dues (বাকি), money (আয়-ব্যয়)। সময়: এ মাস, গত মাস, অর্থবছর ইত্যাদি।

Dashboard: শিরোনাম (বিক্রি, খরচ, লাভ, kg), ৬ মাসের ধারা, প্রজাতি/বাজার/buyer অনুযায়ী বিক্রি, খরচের ভাগ। লাভ-ক্ষতি `finance.statement` থেকে।

**Performance:** অনেক cycle-এ `prefetch_related` ও `cache` dict ব্যবহার করুন (`cycle_rows` দেখুন)।

## খামারের মূল্য ([worth.py](../../apps/business/reports/worth.py))

```
net = যা আছে − যা দেনা
```

**আছে:** account-এর টাকা, পুকুরের মাছ (এ পর্যন্ত খরচে; সাম্প্রতিক দরে মূল্য পাশে দেখানো), গুদামের feed ও supplies (কেনা দামে), যন্ত্র (কেনা দামে), বাকি পাওনা।

**দেনা:** supplier-এর বাকি, ব্যবহৃত অথচ অপরিশোধিত lease, ঋণ, অন্যান্য দেনা; ঋণাত্মক account।

সতর্ক মূল্যায়ন: কিছুই হাতে লেখা হয় না।

## দিনের text রিপোর্ট

`daily_text()` — Home থেকে WhatsApp-এ পাঠানোর জন্য; টাকা কেবল অনুমতি থাকলে।
