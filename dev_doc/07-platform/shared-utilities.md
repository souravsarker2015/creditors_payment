# সবার ব্যবহারের অংশ (`apps/core`)

নতুন কিছু লেখার আগে দেখুন এখানে আছে কিনা।

| ফাইল | কাজ |
|---|---|
| [ledger_views.py](../../apps/core/ledger_views.py) | ব্যক্তিগত খাতাগুলোর list/detail/statement/CSV-এর সাধারণ অংশ: search, running balance, অনন্য নাম, `safe_next`, import |
| [status.py](../../apps/core/status.py) | Active/Inactive, total থেকে বাদ, delete |
| [people_categories.py](../../apps/core/people_categories.py) | creditor/debtor-এর নিজস্ব category তালিকা |
| [schedule_forms.py](../../apps/core/schedule_forms.py) | পুনরাবৃত্ত schedule-এর শুরু/শেষ তারিখ |
| [flow.py](../../apps/core/flow.py) | "Record money" প্রবাহ, বেশি পরিশোধ সতর্কতা, `once_an_hour` |
| [quick_create.py](../../apps/core/quick_create.py) | dropdown-এর পাশে "+" popup |
| [stats.py](../../apps/core/stats.py) | dashboard-এর মাসিক ধারা, তুলনা, ranked list |
| [forecast.py](../../apps/core/forecast.py) | আসন্ন টাকা ও কবে ফুরাবে |
| [validators.py](../../apps/core/validators.py) | `above_zero` |
| [dates.py](../../apps/core/dates.py) | নিরাপদ তারিখ parse (URL থেকে আসা মান) |
| [csvsafe.py](../../apps/core/csvsafe.py) | Excel formula injection থেকে বাঁচানো CSV writer |
| [receipts.py](../../apps/core/receipts.py) | রসিদ/ছবি |
| [nav.py](../../apps/core/nav.py) | নিরাপদ "Back" link |
| [delete_check.py](../../apps/core/delete_check.py) | ডিলিটের আগে কী কী জড়িত |
| [bad_input.py](../../apps/core/bad_input.py) | অর্থহীন URL মান → 404 |
| [site_health.py](../../apps/core/site_health.py) | public সাইটে DEBUG/public SECRET_KEY থাকলে superuser-কে সতর্কতা |
| [templatetags/](../../apps/core/templatetags/) | `ui` সব template-এ builtin |
| [django_messages.py](../../apps/core/django_messages.py) | Django-র বার্তার বাংলা msgid ধরে রাখা |

## Search (`/search/`)

[search.py](../../apps/core/search.py) — ব্যক্তি, পুকুর, এন্ট্রি, পাতা; বাংলা সংখ্যা ইংরেজিতে মেলে; প্রতি গ্রুপে ৬টি, অন্তত ২ অক্ষর। প্রতিটি উৎস কেবল যাঁর অনুমতি আছে তাঁর জন্য চলে (খামারের টাকা `view_finance`)। নতুন বড় feature এখানে যোগ করুন।

## রসিদ ও ফাইলের নিরাপত্তা

- `/media/` public করা হয় না; `receipts/<kind>/<pk>/` অনুমতি যাচাই করে দেয়।
- সর্বোচ্চ ৮ MB; jpg, jpeg, png, webp, heic, pdf; random নামে রাখা।

## নিয়ম

- CSV export-এ সবসময় `csvsafe.safe_writer`।
- redirect-এ user-এর দেওয়া URL সরাসরি নয় — `safe_next` / `back_to`।
