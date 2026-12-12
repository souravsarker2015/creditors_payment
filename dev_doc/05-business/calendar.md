# খামারের ক্যালেন্ডার ও বাংলা পঞ্জিকা

URL: `/business/calendar/` — কোড: [apps/business/calendar/](../../apps/business/calendar/)

## নীতি

কিছু কপি হয় না: ক্যালেন্ডার রেকর্ডগুলোই পড়ে ([services.py](../../apps/business/calendar/services.py) `collect()`)।

| ফিল্টার | কী আসে |
|---|---|
| `mine` | `CalendarEvent` (নিজের কাজ/to-do) |
| `pond` | পোনা, সরানো, ধরা, মৃত্যু, ওজন, পানি, treatment, অপেক্ষাকাল শেষ, service, বিক্রির আনুমানিক তারিখ, cycle, lease |
| `sale`, `feed` | বিক্রি, feed কেনা (অঙ্ক কেবল `view_finance`) |
| `due` | ঋণের কিস্তি, নিয়মিত বিল, বাকির follow-up (**কেবল `view_finance`**) |
| `holiday` | স্থির জাতীয় দিবস ও বাংলা উৎসব (ঈদ, পূজা ব্যবহারকারী নিজে যোগ করেন) |

## Event

ধরন: কাজ, to-do, টাকা, উৎসব, ব্যক্তিগত। Repeat: সাপ্তাহিক, মাসিক/বার্ষিক (**ইংরেজি বা বাংলা তারিখে**)।

- শেষ তারিখ শুরুর আগে নয়; repeat event একদিনের।
- ছোট মাসে শেষ দিনে বসে।
- অসমাপ্ত to-do গত ৩০ দিনের হলে Home-এ থাকে।

## বাংলা পঞ্জিকা ([bangla.py](../../apps/business/calendar/bangla.py))

বাংলাদেশের ২০১৯ সংশোধিত বর্ষপঞ্জি: বৈশাখ–আশ্বিন ৩১; কার্তিক–মাঘ ও চৈত্র ৩০; ফাল্গুন ২৯ (ইংরেজি leap year-এ ৩০)। ১ বৈশাখ = ১৪ এপ্রিল; `YEAR_OFFSET = 593`। `to_bangla`, `from_bangla`, `bn_digits` — অন্য জায়গায় বাংলা তারিখ লাগলে এগুলোই ব্যবহার করুন।

Browser-এ একই নিয়ম `window.FTBangla` ([navcal.js](../../static/js/navcal.js), প্রতিটা পাতায় লোড) — [calendar.js](../../static/js/calendar.js)-র তারিখ রূপান্তরক এবং [উপরের বারের ক্যালেন্ডার](../07-platform/nav-calendar.md) দুটোই এটা ব্যবহার করে। নিয়ম বদলালে Python ও JS দুটোই বদলান। ছুটির তালিকা (`NATIONAL_DAYS`, `BANGLA_FESTIVALS`) উপরের বারের ক্যালেন্ডারেও কপি করা আছে।
