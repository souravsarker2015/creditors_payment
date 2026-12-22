# সবার ব্যবহারের অংশ (`apps/core`)

নতুন কিছু লেখার আগে দেখুন এখানে আছে কিনা।

| ফাইল | কাজ |
|---|---|
| [ledger_views.py](../../apps/core/ledger_views.py) | ব্যক্তিগত খাতাগুলোর list/detail/statement/Excel-এর সাধারণ অংশ: search, running balance, অনন্য নাম, `safe_next`, import (`ImportRows`) |
| [sheets.py](../../apps/core/sheets.py) | **সব download ও import-এর Excel** — `Writer` (CSV writer-এর মতোই `writerow`, সাথে `title`/`header`/`total`), `response()`, `dict_reader()` (Excel বা পুরোনো CSV, `csv.DictReader`-এর মতো), `text_from()`, `read_bytes()` (টেস্টের জন্য) |
| [exports.py](../../apps/core/exports.py) | মোট ও সারাংশসহ রিপোর্ট (পাওনাদার/দেনাদারের তালিকা, বিবরণী): Excel ও PDF, রঙিন নোট, সই করার জায়গা |
| [statements.py](../../apps/core/statements.py) | একজনের বিবরণী PDF/Excel ফাইল হিসেবে ("Brought forward" সহ) |
| [colornote.py](../../apps/core/colornote.py) | অংশে অংশে রঙিন নোট (নিচে দেখুন) |
| [status.py](../../apps/core/status.py) | Active/Inactive, total থেকে বাদ, delete |
| [people_categories.py](../../apps/core/people_categories.py) | creditor/debtor-এর নিজস্ব category তালিকা |
| [schedule_forms.py](../../apps/core/schedule_forms.py) | পুনরাবৃত্ত schedule-এর শুরু/শেষ তারিখ |
| [flow.py](../../apps/core/flow.py) | "Record money" প্রবাহ, বেশি পরিশোধ সতর্কতা, `once_an_hour` |
| [quick_create.py](../../apps/core/quick_create.py) | dropdown-এর পাশে "+" popup |
| [stats.py](../../apps/core/stats.py) | dashboard-এর মাসিক ধারা, তুলনা, ranked list |
| [forecast.py](../../apps/core/forecast.py) | আসন্ন টাকা ও কবে ফুরাবে |
| [validators.py](../../apps/core/validators.py) | `above_zero` |
| [dates.py](../../apps/core/dates.py) | নিরাপদ তারিখ parse (URL থেকে আসা মান) |
| [csvsafe.py](../../apps/core/csvsafe.py) | Excel formula injection থেকে বাঁচানো CSV writer — এখন শুধু backup zip-এর ভেতরের CSV-র জন্য |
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

## Excel download ও import (`sheets.py`)

২২ ডিসেম্বর ২০২৬ থেকে অ্যাপের কোথাও CSV download নেই — সবই Excel (`.xlsx`)। ব্যতিক্রম: backup zip-এর ভেতরের শিটগুলো (`my_data.py`, `business/core/export.py`) CSV-ই থাকে, restore-এর জন্য।

- **Download:** পুরোনো `_csv_response(filename, header, rows)` এখন `sheets.response` ডাকে — নামের `.csv` হয়ে যায় `.xlsx`। হাতে লেখা জায়গায় `w = sheets.Writer(title)`, তারপর `w.writerow(...)`, শেষে `return w.response("name.xlsx")`।
  - শিটের চেহারা: header গাঢ় সবুজে সাদা লেখা, জমানো (freeze) ও autofilter; সংখ্যা আসল সংখ্যা (যোগ হয়), তারিখ আসল তারিখ; `"01711…"` এর মতো 0 দিয়ে শুরু লেখা text-ই থাকে (ফোন নম্বর); কলামের চওড়া লেখার মাপে; একটা বাদে একটা সারি হালকা রং; landscape A4।
  - কয়েক অংশের রিপোর্টে `w.title(...)` (বড় লেখা), `w.header(...)` (প্রতি অংশের কলামের নাম), `w.total(...)` (মোটা মোটের সারি)। শুধু `writerow` দিলে প্রথম সারি header, আর ফাঁকা সারির পরের সারি নতুন অংশের header।
  - লেখা কখনো সূত্র হয় না (`data_type = "s"`)।
- **Import:** `sheets.dict_reader(file)` — `.xlsx` (প্রথম শিট, প্রথম ভরা সারি = কলামের নাম) বা পুরোনো `.csv`; ফল `csv.DictReader`-এর মতো (`.fieldnames`, প্রতিটি সারি dict, সব মান text; তারিখ `YYYY-MM-DD`, পূর্ণসংখ্যা দশমিক ছাড়া)। পড়া না গেলে `sheets.Unreadable`। text পড়া importer-এর জন্য (কাজের তালিকা, prep প্রশ্ন) `sheets.text_from(data)`।
- `export=xlsx` ও পুরোনো `export=csv` দুটোই একই Excel দেয় (পুরোনো bookmark ভাঙে না)।

## রঙিন নোট (colornote)

[colornote.py](../../apps/core/colornote.py) · editor: [core/widgets/color_note.html](../../apps/core/templates/core/widgets/color_note.html) + [js/colornote.js](../../static/js/colornote.js)

- নোট সাধারণ `TextField`-এই থাকে, রঙিন অংশ ছোট চিহ্নে: `Lent for the shop. [[red]]Late twice[[/]]`। রং: `red`, `amber`, `green`, `blue`, `purple` (`COLORS`, প্রতিটির RGB Excel/PDF-এর জন্য)।
- ফর্মে `colornote.widget()` — উপরে রঙের বোতাম; শব্দ বাছাই করে রং চাপলে সেই অংশ রঙিন, "A" চাপলে রং উঠে যায়। paste করলে শুধু লেখা আসে।
- পাতায় `{{ note|colornote }}` (নিরাপদ HTML, `cn cn-red` ক্লাস, dark mode-এও পড়া যায়), শুধু লেখা চাইলে `|plainnote`।
- Excel-এ rich text, PDF-এ রঙিন লেখা ([exports.py](../../apps/core/exports.py), `Col(kind="note")`)।
- এখন ব্যবহার: পাওনাদার ও দেনাদারের নোট।

## নিয়ম

- নতুন download মানেই Excel: `sheets.Writer` বা (মোট/সারাংশ থাকলে) `exports.Report`। CSV শুধু backup zip-এর ভেতরে, সেখানে সবসময় `csvsafe.safe_writer`।
- redirect-এ user-এর দেওয়া URL সরাসরি নয় — `safe_next` / `back_to`।
