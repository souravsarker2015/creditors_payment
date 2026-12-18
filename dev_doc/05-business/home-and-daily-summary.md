# খামারের Home ও দিনের সারসংক্ষেপ

কোড: [core/views.py](../../apps/business/core/views.py), [core/summary.py](../../apps/business/core/summary.py)

## Home (`/business/`)

"আজকের কাজ" তালিকা বিভিন্ন app থেকে `Task(kind, tone, title, detail, url, action)` আকারে জড়ো হয়:

| উৎস | কাজ |
|---|---|
| পুকুর (`farm_tasks`) | পানির সমস্যা, বেশি মাছ মরা, আজ খাবার দেওয়া হয়নি, ধরার তারিখ, sample ওজন, ওষুধের অপেক্ষাকাল, lease শেষ |
| growth | বিক্রির মতো বড় হয়েছে / বাড়ছে না |
| advance | অগ্রিম নেওয়া মাছ ৭ দিনের মধ্যে / দেরি |
| equipment | নষ্ট, service বাকি |
| supplies | ফুরিয়েছে / কম |
| staff | গত মাসের বেতন লেখা হয়নি (`view_finance`) |
| papers | লাইসেন্স মেয়াদ (`manage_settings`) |
| calendar | আজকের ও বাকি event |

সাথে টাকা, বাকি, ঋণের কার্ড (`view_finance` থাকলে), শুরু করার ধাপ এবং WhatsApp-এ পাঠানোর লিংক (টাকা কেবল অনুমতি থাকলে)।

**নতুন ধরনের কাজ যোগ করতে:** `_xxx_tasks()` লিখে `home_view`-এর যোগফলে দিন; `apps.is_installed` ও capability যাচাই করুন।

## দিনের সারসংক্ষেপ

আজ কী রেকর্ড হলো: পুকুরভিত্তিক খাবার, মৃত্যু, পানির সমস্যা, ওজন, মাছ ধরা, যত্ন; বিক্রি, টাকা আসা/যাওয়া, খরচ; কে কত রেকর্ড করেছেন (AuditLog থেকে); রাতের আবহাওয়া ঝুঁকি।

- পাতা সব সদস্য দেখেন; টাকা কেবল `view_finance`।
- ইমেইল: `Membership.daily_summary` চালু ও ইমেইল থাকলে।
- পাঠানোর সময় রাত ৮টা। admin বদলাতে পারেন (`ServerSettings.summary_hour`, `summary.summary_hour()`; ডিফল্ট `SUMMARY_HOUR`)। ব্যাকগ্রাউন্ডের কাজ চালু থাকলে catch-up না, worker পাঠায় (`summary.run_due`)। `send_farm_summaries` command, অথবা server-এ scheduler না থাকলে ৮টার পর প্রথম কেউ Home খুললে (catch-up)। দিনে একবারই (`summary_sent_on`)।
- ইমেইল প্রাপকের ভাষায়।
- ইমেইল বা আবহাওয়ার ত্রুটি কখনো পাতা আটকাবে না।

## Demo data

`python manage.py seed_business`
