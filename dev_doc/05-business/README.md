# ব্যবসা (মাছের খামার) অংশ

URL: `/business/` — কোড: [apps/business/](../../apps/business/)

## ডক

| বিষয় | ডক |
|---|---|
| access, role, base model, unit, audit, export | [00-core-access-and-conventions.md](00-core-access-and-conventions.md) |
| Home ও দিনের সারসংক্ষেপ | [home-and-daily-summary.md](home-and-daily-summary.md) |
| পুকুর ও cycle | [ponds.md](ponds.md) |
| পূর্বাভাস, পানি, আবহাওয়া | [pond-insights.md](pond-insights.md) |
| প্রজাতি, বাজার, পার্টি | [master-data-species-markets-parties.md](master-data-species-markets-parties.md) |
| খাবার | [feed.md](feed.md) |
| বিক্রি | [sales.md](sales.md) |
| বাকি ও অগ্রিম | [credit-baki.md](credit-baki.md) |
| টাকা, আয়-ব্যয় | [finance.md](finance.md) |
| ঋণ | [loans.md](loans.md) |
| কর্মী | [staff.md](staff.md) |
| পার্টনার | [partners.md](partners.md) |
| যন্ত্র, supplies, কাগজ | [equipment-supplies-papers.md](equipment-supplies-papers.md) |
| ক্যালেন্ডার | [calendar.md](calendar.md) |
| রিপোর্ট ও মূল্য | [reports-and-worth.md](reports-and-worth.md) |

## সবখানে প্রযোজ্য নিয়ম

1. সব query `business=request.business`; view-তে `business_access_required`।
2. টাকার অঙ্ক `view_finance` ছাড়া দেখাবে না।
3. স্টক, ব্যালেন্স, বাকি, ঋণের schedule **সংরক্ষিত হয় না** — রেকর্ড থেকে হিসাব।
4. একটি টাকা একবারই লেখা হয়; `finance/services.py` সব জায়গা থেকে পড়ে।
5. ডিলিট soft; মোছা parent-এর সন্তান রেকর্ড হিসাবে বাদ দিতে `cycle__is_deleted=False`-এর মতো ফিল্টার দিন।
6. নতুন model যোগ করলে: export, backup/restore, audit এবং এই ডক।
