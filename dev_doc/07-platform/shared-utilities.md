# সবার ব্যবহারের অংশ (`apps/core`)

নতুন কিছু লেখার আগে দেখুন এখানে আছে কিনা।

| ফাইল | কাজ |
|---|---|
| [ledger_views.py](../../apps/core/ledger_views.py) | ব্যক্তিগত খাতাগুলোর list/detail/statement/Excel-এর সাধারণ অংশ: search, running balance, অনন্য নাম, `safe_next`, import (`ImportRows`) |
| [sheets.py](../../apps/core/sheets.py) | **সব download ও import-এর Excel** — `Writer` (CSV writer-এর মতোই `writerow`, সাথে `title`/`header`/`total`), `response()`, `dict_reader()` (Excel বা পুরোনো CSV, `csv.DictReader`-এর মতো), `text_from()`, `read_bytes()` (টেস্টের জন্য) |
| [exports.py](../../apps/core/exports.py) | মোট ও সারাংশসহ রিপোর্ট (পাওনাদার/দেনাদারের তালিকা, বিবরণী): Excel ও PDF, রঙিন নোট, সই করার জায়গা |
| [pdfbase.py](../../apps/core/pdfbase.py) | `PDF`: অ্যাপের সব PDF এই class দিয়ে আঁকতে হবে, সরাসরি `fpdf.FPDF` নয়। fpdf2 2.9-এ নতুন font-এর প্রথম লেখা বাংলা হলে পরের ইংরেজি পড়া যেত না; এটা সেই ভুল ঠেকায় ([test_pdf_fonts.py](../../apps/core/tests/test_pdf_fonts.py)) |
| [statements.py](../../apps/core/statements.py) | একজনের বিবরণী PDF/Excel ফাইল হিসেবে ("Brought forward" সহ) |
| [templates/partials/download_menu.html](../../templates/partials/download_menu.html) | সাধারণ "Download" মেনু: PDF, Excel, "With a place to sign…" (নাম/পদবি দিয়ে সই করার জায়গা)। মান: `url`, `pairs`, `label`, `sign_name`, `who`, `button`, `id`, `small`। কার্ডের বিল/রেকর্ড আর merchant statement এটা ব্যবহার করে |
| [colornote.py](../../apps/core/colornote.py) | নোটের অংশে অংশে মোটা/বাঁকা/দাগ, লেখার রং ও হাইলাইট — ছোট rich-text editor (নিচে দেখুন) |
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
| [receipts.py](../../apps/core/receipts.py) | রসিদ/ছবি; `?small=1` দিলে তালিকার জন্য ৩২০ px-এর ছোট ছবি (PDF, HEIC হলে ফাইলটাই) |
| [photo_shrink.html](../../templates/partials/photo_shrink.html) | `data-shrink`: পাঠানোর আগে ফোনেই ছবি ছোট করে, একসাথে কয়েকটাও (`multiple`)। `data-send`: বাছলেই ফর্ম নিজে জমা হয় |
| [masking.py](../../apps/core/masking.py) | ইমেইল ও notification-এ টাকার অঙ্কের জায়গায় ৳•••: `mask`, `hides`, `emails` ([টাকার অঙ্ক লুকানো](../02-accounts/hide-amounts.md)) |
| [once.py](../../apps/core/once.py) | এক পাতায় একই প্রশ্ন DB-কে একবারই করা (নিচে দেখুন) |
| [contact.py](../../apps/core/contact.py) | মানুষের সাথে টাকা নিয়ে কী কথা হলো: মনে করানো, "৫ তারিখে দেব", মাসের হিসাব পাঠানো। abstract মডেল ও ইতিহাস — [remind-round.md](../03-personal-finance/remind-round.md) |
| [promises.py](../../apps/core/promises.py) | কার দেওয়া দিন এখনো বহাল, চার ধরনের মানুষের জন্য এক প্রশ্নে |
| [ledgers.py](../../apps/core/ledgers.py) | পাওনাদার, দোকান, দেনাদার: সবাই ও কার কত বাকি, এক পাতায় একবার |
| [kept_sql.py](../../apps/core/kept_sql.py) | বড় যোগফলের প্রশ্নের **লেখা** ধরে রাখা (নিচে) |
| [round_js.html](../../templates/partials/round_js.html) | "Next: নাম" বোতাম: একে একে WhatsApp খোলা (মনে করানো ও গৃহস্থালির মাসের হিসাব) |
| [icons.py](../../apps/core/icons.py) | নাম দিয়ে icon। আঁকা আছে [icon_set.html](../../templates/partials/icon_set.html)-এ (খামারের নিজেরগুলো `business/partials/icon_set.html`); নতুন icon সেখানে একটি লাইন। ব্যবহার আগের মতোই `{% include "partials/icon.html" with name="plus" %}` |
| [fast_i18n.py](../../apps/core/fast_i18n.py), [ui.py](../../apps/core/templatetags/ui.py) | পাতা আঁকা দ্রুত করা (নিচে) |
| [nav.py](../../apps/core/nav.py) | নিরাপদ "Back" link |
| [delete_check.py](../../apps/core/delete_check.py) | ডিলিটের আগে কী কী জড়িত |
| [bad_input.py](../../apps/core/bad_input.py) | অর্থহীন URL মান → 404 |
| [site_health.py](../../apps/core/site_health.py) | public সাইটে DEBUG/public SECRET_KEY থাকলে superuser-কে সতর্কতা |
| [templatetags/](../../apps/core/templatetags/) | `ui` সব template-এ builtin |
| [django_messages.py](../../apps/core/django_messages.py) | Django-র বার্তার বাংলা msgid ধরে রাখা |

## Search (`/search/`)

[search.py](../../apps/core/search.py) — ব্যক্তি, কার্ডের merchant, পুকুর, এন্ট্রি, পাতা (কার্ডের পাতা আসে [cards/nav.py](../../apps/cards/nav.py) থেকে, পাওনাদার/দেনাদার/দোকানের [ledger_nav.py](../../apps/core/ledger_nav.py), খামারের [business/core/nav.py](../../apps/business/core/nav.py) ও Productivity-র [productivity/nav.py](../../apps/productivity/nav.py) থেকে); বাংলা সংখ্যা ইংরেজিতে মেলে; প্রতি গ্রুপে ৬টি, অন্তত ২ অক্ষর। প্রতিটি উৎস কেবল যাঁর অনুমতি আছে তাঁর জন্য চলে (খামারের টাকা `view_finance`)। নতুন বড় feature এখানে যোগ করুন।

## এক পাতায় একবারই জিজ্ঞাসা (`once.py`, ২৮ ডিসেম্বর ২০২৬)

কার্ডের Overview একই ওয়ালেট-ব্যালেন্স আর `ServerSettings` অনেকবার আনত। এখন `once(key, ask)` প্রথমবার DB-তে যায়, একই পাতায় পরে আগের উত্তর দেয়।

- চলে শুধু পাতা **পড়ার** সময় (GET/HEAD; `OnceMiddleware`)। job, টেস্ট বা ফর্ম সেভে প্রতিবারই নতুন করে আনে।
- ওই request-এ DB-তে **যেকোনো লেখা হলেই সব উত্তর মুছে যায়** (`connection.execute_wrapper`), তাই অঙ্ক কখনো পুরোনো হয় না। পাতা থেকে পাতায় কিছুই থাকে না।
- `key`-তে user-এর id রাখুন, নাহলে একজনের উত্তর আরেকজন পাবেন। যা বদলানো যায় (dict, list) তার copy ফেরত দিন।
- `rows_of(obj, name, ask)`: একটি কার্ডের নিজের সারি (entry, EMI, ডলার বদল, পয়েন্ট, add-on) একবার পড়া। প্রতিবার নতুন list, ভেতরের সারি একই; তাই **সারির ঘর বদলাবেন না**। উত্তর থাকে ঠিক ওই object-এর জন্য, একই কার্ড আবার পড়লে তার নিজের সারি।
- এখন ব্যবহার করে: `ServerSettings.current()`, `wallets/services.balances()` ও কার্ডের `_entries`, `_paid_for`, `_moves`, EMI, add-on, পয়েন্ট।
- একই দিনে আরও দুটি কারণে পাতা দ্রুত হয়েছে: Overview-এ বেতনের প্রশ্নের জন্য পুরো `plan.prepare` আর দুবার হয় না, আর icon আসে dictionary থেকে (আগে প্রতিটি icon ১৪৬টি `elif` পার হতো)। পরীক্ষার ডেটায় প্রতিটি পাতা ১০–৫৫% দ্রুত, HTML হুবহু এক।
- একই ভাবে এক পাতায় একবার (২৮ ডিসেম্বর ২০২৬): কার্ডের অবস্থা (`cards.services.states`), খামারের বাকির খাতা (`credit.services.build`), অ্যাকাউন্টের ব্যালেন্স (`finance.services.balances`), খাবারের মজুদ (`feed.services.stock`), `has_dashboard`। **পাওয়া সারির ঘর বদলাবেন না**, একই পাতার অন্যরাও সেটাই পায়।
- লম্বা নোটের শব্দসংখ্যা ও ভাগ (`productivity/reading.py`) লেখার ছাপ ধরে রাখা হয়, লেখাটা নয়।
- ২৯ ডিসেম্বর ২০২৬ থেকে আরও: তিন খাতার সবাই (`ledgers.everyone`), দেওয়া দিন (`promises.open_all`), `wallets.services.holding`, কার্ডের `saved_plan` (pay plan-এর রাখা তথ্য), `card_money`, `merchant_asks`।
- **২৯ ডিসেম্বর ২০২৬-এ যোগ:** `SecuritySettings`, বাড়ির সদস্য, নিজের ওয়ালেট আর লক্ষ্যের গতি পাতায় একবারই আনা হয়; "Your year" ও মাসের রিপোর্ট অনেকগুলো যোগফল এক union প্রশ্নে আনে (`overview/report.Ledger.both`, `by_month`)। খামারের চলতি পুকুরগুলো সব রেকর্ডসহ একবার আনে `ponds/forecast.running_cycles` (Home-এর "পুকুর এক নজরে", মাছ বিক্রির সময় আর মাছ মরার সতর্কতা সবাই সেটাই নেয়), ওষুধের অপেক্ষার দিন সব পুকুরের জন্য এক প্রশ্নে (`ponds/services.withdrawals`)। পুকুর বাড়লে খামারের Home-এর প্রশ্ন বাড়ে না: `test_shared.GlanceTests` সেটা পাহারা দেয়।
- টেস্ট: [test_once.py](../../apps/core/tests/test_once.py)।

**অনেকগুলোর জন্য একবারে** (`share_out(objs, name, field, ask)`, ২৯ ডিসেম্বর ২০২৬): প্রতি কার্ডে আলাদা প্রশ্নের বদলে সবার রেকর্ড এক প্রশ্নে এনে `rows_of`-এ ভাগ করে রাখে। শুধু একটা পাতার ভেতরে কাজ করে; কোড যেমন ছিল তেমনই `rows_of` ডাকে। কার্ডের পাতাগুলো (`services._read_together`) এতে অনেক কম প্রশ্ন করে: ৮টি কার্ডে `/cards/` ১২৩ → ৭৭, `/cards/plan/` ৭৯ → ৪৫, `/cards/today/` ১১৪ → ৭৬।

### প্রশ্নের লেখা ধরে রাখা (`kept_sql.py`, ২৯ ডিসেম্বর ২০২৬)

সব ওয়ালেটের যোগফল আর Home-এর মাসগুলোর হিসাব এক ডজন টেবিলের একটি প্রশ্ন। DB উত্তর দেয় ১–২ ms-এ, কিন্তু Django-র সেই SQL লিখতে লাগে তার বিশ গুণ। একই মানুষের জন্য লেখাটা প্রতিবার একই, তাই `rows(key, build)` লেখাটা process-এ রেখে দেয় (সর্বোচ্চ ২৫৬টি)। **উত্তর কখনো রাখা হয় না**, প্রতিবার DB থেকে আসে।

- প্রশ্ন যা যা দিয়ে বদলায় (মানুষ, ওয়ালেটের তালিকা, আজকের দিন) সব `key`-তে দিন।
- কলামে তারিখ রাখবেন না; যোগফল `num()` দিয়ে পড়ুন (SQLite float দেয়)।
- ব্যবহার করে: `wallets.services._balances`, `overview.report.Ledger.months`। টেস্ট: [test_home_totals.py](../../apps/overview/tests/test_home_totals.py)।
- ফল (পরীক্ষার ডেটা): Home ১২৬ → ৬৪টি প্রশ্ন, সময় ০.২৫ → ০.১৫ সেকেন্ড; কার্ডের Overview ১২৩ → ৮৪, বাকি ট্যাব ১০৩ → ৭২। সব অঙ্ক আগের কোডের সাথে মিলিয়ে দেখা, হুবহু এক।

### পাতা আঁকা (২৯ ডিসেম্বর ২০২৬)

DB-র কাজ কমার পর সময় যেত template আঁকায়, আর তার বড় অংশ সব পাতায় একই। চারটি জিনিস একবারই হয়:

| কী | কীভাবে |
|---|---|
| `{% translate "বাঁধা লেখা" %}` | ভাষাপ্রতি একবার খোঁজা হয় (`fast_i18n`, `TEMPLATES → libraries`)। চলক, বা পাতা থেকে আসা filter/context থাকলে আগের মতোই প্রতিবার |
| `{% include "partials/icon.html" with name="plus" %}` | নাম বাঁধা থাকলে template পড়ার সময়ই icon বসে যায় (`ui.py`-এর `include`) |
| `{% kept "tpl.html" ক=খ %}` | সবার জন্য একই অংশ (ক্যালকুলেটর, ক্যালেন্ডার, দ্রুত নোট…): ভাষা ও দেওয়া মানপ্রতি একবার |
| `{% again "tpl.html" %}` | এক পাতায় বারবার আসা অংশ (মেনু): পাতাপ্রতি একবার |

- **`kept`-এ শুধু হাতে দেওয়া মান পৌঁছায়**, `request` বা `user` নয়। কারো নিজের কিছু সেখানে রাখবেন না: তা অন্যের পাতায় চলে যাবে। `{% csrf_token %}`-ও নয়।
- মান অল্প কয় রকম হলে তবেই `kept`; ৬০টির বেশি হলে সব মুছে আবার শুরু।
- `DEBUG`-এ `kept` প্রতিবার আঁকা হয়, তাই লেখার সময় বদল সাথে সাথে দেখা যায়।
- উপরের বারের ঠিকানাগুলোও মনে থাকে (`page_bar.page_url`)।
- মিলিয়ে দেখা: ৬০টি পাতার HTML আগের সাথে হুবহু এক। প্রতি পাতায় ৩৫–৫৫ ms কম (Home ২৬৭ → ২২২, পাওনাদার ১৪৫ → ১০২, Upcoming ১৬৪ → ১১৮)।
- টেস্ট: [test_kept_parts.py](../../apps/core/tests/test_kept_parts.py)।

`{% blocktranslate %}`-এর লেখা আর অনুবাদও একবারই জোড়া হয় (`fast_i18n.KeptBlockNode`); পাতায় শুধু মানগুলো বসে।

## চালুর পর নিজে তৈরি হওয়া (`warmup.py`, ২৮ ডিসেম্বর ২০২৬)

Web অ্যাপ নতুন করে চালু হলে (update, বা gunicorn নতুন worker নিলে) প্রথম পাতা খুলতে কয়েক সেকেন্ড লাগত: ঠিকানা আর টেমপ্লেট তখন পড়া হতো। [warmup.py](../../apps/core/warmup.py) পেছনের একটা thread-এ সেগুলো আগেই পড়ে রাখে। শুধু ফাইল পড়ে, database বা কারও তথ্য নয়। চালু করে [wsgi.py](../../config/wsgi.py), `DEBUG` বন্ধ থাকলে। নতুন কোনো পাতা বেশি খোলা হলে `PAGES`-এ নামটা যোগ করুন। টেস্ট: [test_warmup.py](../../apps/core/tests/test_warmup.py)।

**`next` নিয়ে সতর্কতা:** মেনুর ছোট ফর্মগুলো template-এর `next`-কে ফেরার ঠিকানা ধরে। Context-এ অন্য কিছু `next` নামে দেবেন না: কার্ডের Overview-এ একটি কার্ডের পুরো ডেটা প্রতিটি ফর্মে ছাপা হচ্ছিল (পাতা ছিল ১ MB, এখন তার অর্ধেকেরও কম), আর ফর্ম ঠিক জায়গায় ফিরত না। `ReturnAddressTests` এটা দেখে।

**`<dialog>`-এর ভেতরের তারিখ:** ঘরে `data-native` দিন। নাহলে flatpickr বসে, আর তার ক্যালেন্ডার dialog-এর পেছনে খোলে।

## রসিদ ও ফাইলের নিরাপত্তা

- `/media/` public করা হয় না; `receipts/<kind>/<pk>/` অনুমতি যাচাই করে দেয়।
- সর্বোচ্চ ৮ MB; jpg, jpeg, png, webp, heic, pdf; random নামে রাখা।

## Excel download ও import (`sheets.py`)

২২ ডিসেম্বর ২০২৬ থেকে অ্যাপের কোথাও CSV download নেই — সবই Excel (`.xlsx`)। ব্যতিক্রম: backup zip-এর ভেতরের শিটগুলো (`my_data.py`, `business/core/export.py`) CSV-ই থাকে, restore-এর জন্য।

- **Download:** পুরোনো `_csv_response(filename, header, rows)` এখন `sheets.response` ডাকে — নামের `.csv` হয়ে যায় `.xlsx`। হাতে লেখা জায়গায় `w = sheets.Writer(title)`, তারপর `w.writerow(...)`, শেষে `return w.response("name.xlsx")`।
  - শিটের চেহারা: header গাঢ় সবুজে সাদা লেখা, জমানো (freeze) ও autofilter; সংখ্যা আসল সংখ্যা (যোগ হয়), তারিখ আসল তারিখ; `"01711…"` এর মতো 0 দিয়ে শুরু লেখা text-ই থাকে (ফোন নম্বর); কলামের চওড়া লেখার মাপে; একটা বাদে একটা সারি হালকা রং; landscape A4।
  - কয়েক অংশের রিপোর্টে `w.title(...)` (বড় লেখা), `w.header(...)` (প্রতি অংশের কলামের নাম), `w.total(...)` (মোটা মোটের সারি)। শুধু `writerow` দিলে প্রথম সারি header, আর ফাঁকা সারির পরের সারি নতুন অংশের header।
  - লেখা কখনো সূত্র হয় না (`data_type = "s"`)।
- **Import:** `sheets.dict_reader(file)` — `.xlsx` (প্রথম শিট, প্রথম ভরা সারি = কলামের নাম; উপরে শুধু শিরোনাম থাকলে তা বাদ দিয়ে, যেমন `exports.Report`-এর ফাইলে) বা পুরোনো `.csv`; ফল `csv.DictReader`-এর মতো (`.fieldnames`, প্রতিটি সারি dict, সব মান text; তারিখ `YYYY-MM-DD`, পূর্ণসংখ্যা দশমিক ছাড়া)। পড়া না গেলে `sheets.Unreadable`। text পড়া importer-এর জন্য (কাজের তালিকা, prep প্রশ্ন) `sheets.text_from(data)`।
- `exports.wanted(request)` বলে কোন ফাইল চাওয়া হয়েছে (pdf / xlsx / কিছুই না), `exports.query_pairs(request)` পাতার filter-গুলো Download মেনুর লিংকে দেয়।
- `export=xlsx` ও পুরোনো `export=csv` দুটোই একই Excel দেয় (পুরোনো bookmark ভাঙে না)।

## রঙিন নোট (colornote) — ছোট rich-text editor

[colornote.py](../../apps/core/colornote.py) · editor: [core/widgets/color_note.html](../../apps/core/templates/core/widgets/color_note.html) + [js/colornote.js](../../static/js/colornote.js)

- নোট সাধারণ `TextField`-এই থাকে, সাজানো অংশ ছোট চিহ্নে: `[[ধরন]]লেখা[[/]]`। ধরনের ভেতরে এই ক্রমে:
  - `b` (মোটা), `i` (বাঁকা), `u` (নিচে দাগ) — যেকোনোটা, একবার করে;
  - লেখার রং: `red`, `amber`, `green`, `blue`, `purple`, `gray` (`COLORS`);
  - হাইলাইট (পেছনের রং): `on yellow|green|blue|pink|orange|purple` (`BACKS`, হালকা রং — যেকোনো লেখার রং পড়া যায়)।
  - উদাহরণ: `[[red]]late[[/]]`, `[[on yellow]]ask first[[/]]`, `[[b u red on yellow]]all of it[[/]]`। পুরোনো `[[red]]…` নোট আগের মতোই চলে।
  - অচেনা চিহ্ন (`[[pink]]…` — pink শুধু হাইলাইট) যেমন লেখা তেমনই থাকে; তার পরের আসল চিহ্নটা হারায় না।
- `parse()` → `Part(fg, bg, text, b, i, u)`; `plain()` শুধু লেখা; `main_back()` — যে হাইলাইটে সবচেয়ে বেশি লেখা (Excel-এর জন্য)।
- ফর্মে `colornote.widget()` — Word/Google Docs-এর মতো toolbar: Undo · Redo | **B** · *I* · U | লেখার রং (বোতামে শেষ ব্যবহার করা রং, ▾-এ সব রং ও "Automatic") · হাইলাইট (একইভাবে, "No highlight") | Clear formatting।
  - শব্দ বাছাই করে বোতাম চাপলে সেই অংশে লাগে, বাছাই থেকে যায় — পরপর কয়েকটা দেওয়া যায়; আবার চাপলে উঠে যায়। বাছাই করা অংশের ধরন বোতামে চাপা দেখায়।
  - কিছু বাছাই না করে (শুধু cursor) চাপলে পরের লেখা সেই ধরনে হয় (একটা space-এর পরেও থাকে)।
  - কীবোর্ড: Ctrl/⌘+B, I, U, Z, Shift+Z / Y। browser-এর নিজের bold/undo (`beforeinput`) editor-এর নিজেরটায় যায়, কারণ প্রতিবার box নতুন করে আঁকা হয়। paste করলে শুধু লেখা আসে।
- **তালিকা ও লিংক (৩০ ডিসেম্বর ২০২৬)** আলাদা চিহ্ন ছাড়াই, সাধারণ লেখা হিসেবে থাকে। তাই PDF, Excel, WhatsApp আর খোঁজায় যেমন আছে তেমনই চলে।
  - লাইনের শুরুতে `• ` বা `1. ` থাকলে সেটা তালিকার লাইন (`ITEM`)। বোতামে বাছাই করা লাইনগুলো তালিকা হয়, আবার চাপলে ওঠে। Enter চাপলে তালিকা চলতে থাকে (নম্বর হলে পরের নম্বর), ফাঁকা লাইনে Enter চাপলে শেষ। লাইনের শুরুতে `- ` লিখলে নিজে `• ` হয়।
  - `https://…` পাতায় চাপা যায় (`LINK`, নতুন tab-এ, `noopener noreferrer nofollow`)। শুধু http/https। PDF আর Excel-এ শুধু লেখা।
  - একই কাজে ঠিক হয়েছে: ফাঁকা লাইন সেভ হলে দুটো হয়ে যেত (`walk`, `read`)।
- পাতায় `{{ note|colornote }}` (নিরাপদ HTML, `cn cn-b cn-red cn-on-yellow` ক্লাস; dark mode-এ হাইলাইট স্বচ্ছ রঙে), শুধু লেখা চাইলে `|plainnote`।
- **PDF** ([exports.py](../../apps/core/exports.py), `Col(kind="note")`): প্রতিটি অংশ তার রং, মোটা/বাঁকা/দাগ (Noto Sans-এর italic ও bold-italic ফন্ট `apps/core/fonts/`-এ) আর হাইলাইটসহ — লাইন ভাঙলেও, বাংলাতেও।
  - কীভাবে: `ReportPDF._parse_chars` প্রতিটি অংশকে fpdf2-র শুরুর ধরন (`_initial_emphasis`) ও ঠিক ফন্ট দেয়; হাইলাইট করা অংশের graphics state-এ fill রং রাখা হয় (যাতে পাশের সাধারণ লেখার সাথে মিশে না যায়), আর `_render_styled_text_line` লেখার আগে তার পেছনে রং আঁকে।
- **Excel**: rich text — প্রতিটি অংশের রং, মোটা, বাঁকা, দাগ ঠিক থাকে, প্রতিটি অংশে ফন্টের নাম দেওয়া (নইলে কিছু app-এ অন্য ফন্ট দেখায়)।
  - Excel-এ একটি cell-এর শুধু কিছু শব্দে হাইলাইট দেওয়া যায় না (Excel নিজেও পারে না)। তাই cell-টা নেয় সবচেয়ে বেশি লেখার হাইলাইট (`main_back`), আর অন্য হাইলাইটের শব্দ মোটা হয় যাতে আলাদা বোঝা যায়।
- এখন ব্যবহার: পাওনাদার ও দেনাদারের নোট।

## নিয়ম

- নতুন download মানেই Excel: `sheets.Writer` বা (মোট/সারাংশ থাকলে) `exports.Report`। CSV শুধু backup zip-এর ভেতরে, সেখানে সবসময় `csvsafe.safe_writer`।
- redirect-এ user-এর দেওয়া URL সরাসরি নয় — `safe_next` / `back_to`।

## সব পাতা ফোনে ও কম্পিউটারে ধরা (২৫ ডিসেম্বর ২০২৬)

মাপা হয় ৩২০, ৩৬০, ৪১২, ৭৬৮ ও ১২৮০ px-এ, বাংলা ও ইংরেজি দুটোতেই (বাংলা লেখা প্রায়ই লম্বা)। অনেক ফোন ৩৬০ px, তাই শুধু ৩৯০-এ দেখা যথেষ্ট নয়।

- উপরের বার: ছোট ফোনে বাড়তি বোতামগুলো (`.bar-extra`) "আরও" মেনুতে (`.bar-more`) যায় — [base.html](../../templates/base.html)। ৪৮০px-এর কমে চোখের বোতাম ([টাকার অঙ্ক লুকানো](../02-accounts/hide-amounts.md)) আর ৪০০px-এর কমে লোগোর নাম দেখায় না।
- grid-এর কলাম `minmax(0, 1fr)` বা `minmax(min(…, 100%), 1fr)`; flex-এর ভেতরে লেখা থাকলে `min-width: 0` আর `overflow-wrap: anywhere` (ইমেইল, IP ঠিকানা, লম্বা নাম)।
- `.badge` ভাঙে না; লম্বা লেখা হতে পারলে সেখানে `white-space: normal` দিন।
- `.page-actions`-এ চার বা বেশি বোতাম হলে সারি ভাঙে; `.seg-block`-এর লেখা দুই লাইনে যেতে পারে।
- আঁকার কিছু না থাকলে চার্টের বাক্স লুকায় (`charts.js` `nothingToDraw`)।
- খোলা রাখা template tag (`{% translate "…` কিন্তু `%}` নেই) Django ধরে না, পাতায় ছাপা হয়ে যায়: [test_templates_closed.py](../../apps/core/tests/test_templates_closed.py) সেটা ধরে।
