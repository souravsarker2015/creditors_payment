# উপরের বার ও "All" বাক্স (নিজের মতো সাজানো যায়)

(২৭ ডিসেম্বর ২০২৬) কার্ড, পাওনাদার, দেনাদার আর দোকান বাকি — চার এলাকার পাতার উপরে একই রকম বার, পাশে "All": সেই এলাকার সব পাতা এক বাক্সে। বারে কোন পাতা থাকবে তা প্রত্যেকে নিজে বাছেন।

## কোড

| ফাইল | কাজ |
|---|---|
| [core/page_bar.py](../../apps/core/page_bar.py) | `Area` ও `Page`, কোন পাতায় কোন বার (`area_of`), বাছার পাতা (`page_bar_view`) |
| [cards/nav.py](../../apps/cards/nav.py) | কার্ডের পাতা (`GROUPS`) ও তার `AREA` |
| [core/ledger_nav.py](../../apps/core/ledger_nav.py) | পাওনাদার, দেনাদার, দোকান বাকির পাতা (`AREAS`) |
| [templatetags/page_bar.py](../../apps/core/templatetags/page_bar.py), [partials/page_bar.html](../../templates/partials/page_bar.html) | বার ও বাক্স; [base.html](../../templates/base.html) বসায় |
| [core/page_bar.html](../../templates/core/page_bar.html) | "Your bar": বাছার পাতা |

URL: `/core/bar/<area>/` · নাম `page_bar` · area: `cards`, `creditors`, `debtors`, `shops`।

## নিয়ম

- **পাতার নাম (key):** url নাম, দরকারে `:arg` ও `?query` — `card_entry_new:pay`, `pick:lend`, `creditor_list?due=late`। বাছাই এই নামেই থাকে, তাই ঠিকানা বদলালেও ঠিক থাকে। মুছে যাওয়া পাতা নিজে থেকে বাদ পড়ে।
- **বারে সর্বোচ্চ `MOST = 7`টি;** ফোনে প্রথম `ON_PHONE = 4`টি, সাথে "All"।
- **ঠিক একটি রঙিন:** আগে নিজের পাতা, না থাকলে যে পাতা এটিকে ঢাকে (`covers`), তা-ও না থাকলে "All"।
- `usual` = কেউ না বাছলে যে বার। সেটিই বাছলে কিছু রাখা হয় না, তাই পরে `usual` বদলালে তাঁরাও নতুনটি পান।
- রাখা হয় `UserProfile.page_bars`-এ (JSON, এলাকা → নামের তালিকা; migration `accounts/0043_page_bars`)। Backup-এ যায়। `clean()` অচেনা বা দুবার দেওয়া নাম ফেলে দেয়।
- `forms` = যে পাতায় বার থাকে না (কার্ডের ফর্ম, এক সময়ে এক কাজ)।
- তিন খাতার বাক্স একটাই ("Borrowing & lending"): আগে নিজের এলাকার পাতা, তারপর বাকি দুটির, শেষে "All of them together"।

## "Your bar" পাতা

"All" → নিচে **"Choose what's in the bar"**। উপরে এখনকার বার ক্রমানুসারে (উপরে-নিচে সরানো, বাদ দেওয়া), নিচে সব পাতা + বোতামসহ। বার ভরা থাকলে + চাপলে শেষের যেটি এইমাত্র যোগ করা নয় সেটির জায়গায় বসে, আর কী বদলাল তা লেখায় বলে। ফোনে নতুনটি প্রথম চারের মধ্যে বসে, নাহলে ফোনে দেখাই যেত না। "Save" সবসময় নিচে দেখা যায়; "usual" বোতামে আগের বার ফেরে।

## নতুন পাতা বানালে

কার্ডের হলে `cards/nav.py`-র `GROUPS`-এ, খাতার হলে `core/ledger_nav.py`-র ঠিক দলে একটি লাইন। তাতেই "All" বাক্সে, বাছার পাতায় ও [খোঁজায়](shared-utilities.md) আসে। লেখা `N_()` দিয়ে, বাংলা `django.po`-তে।

## সতর্কতা

- CSS: বার `cnav-`, বাছার পাতা `pb-` ([app.css](../../static/css/app.css))।
- খাতার Overview পাতার হেডারে যেসব বোতাম বারেই আছে সেগুলো নেই; শুধু "Add …" আছে।
- ছোট ট্যাবলেট, মেনুসহ ছোট পর্দা ও সরু পাতায় (`page-narrow`) বারের ফাঁক কম, যাতে এক সারিতে থাকে। লম্বা নাম বাছলে দুই সারি হতে পারে।
- `page_url()` আগে পুরো নাম দেখে, তারপর `:arg`: খামার ও কাজের পাতার নামেই ":" থাকে (`business:feed_plan`), খোঁজাও এই ফাংশন ব্যবহার করে।

## টেস্ট

[test_page_bar.py](../../apps/core/tests/test_page_bar.py), কার্ডের জন্য [test_nav.py](../../apps/cards/tests/test_nav.py)।
