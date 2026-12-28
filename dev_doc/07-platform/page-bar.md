# উপরের বার ও "All" বাক্স (নিজের মতো সাজানো যায়)

(২৭ ডিসেম্বর ২০২৬; খামার ও Productivity ২৮ ডিসেম্বর) কার্ড, পাওনাদার, দেনাদার, দোকান বাকি, গৃহস্থালি, খরচ, আয়, ওয়ালেট, বাজেট ও সঞ্চয়, অবদানকারী, খামার আর Productivity — বারো এলাকার পাতার উপরে একই রকম বার, পাশে "All": সেই এলাকার সব পাতা এক বাক্সে। বারে কোন পাতা থাকবে তা প্রত্যেকে নিজে বাছেন।

## কোড

| ফাইল | কাজ |
|---|---|
| [core/page_bar.py](../../apps/core/page_bar.py) | `Area` ও `Page`, কোন পাতায় কোন বার (`area_of`), বাছার পাতা (`page_bar_view`) |
| [cards/nav.py](../../apps/cards/nav.py) | কার্ডের পাতা (`GROUPS`) ও তার `AREA` |
| [core/ledger_nav.py](../../apps/core/ledger_nav.py) | পাওনাদার, দেনাদার, দোকান বাকির পাতা (`AREAS`) |
| [core/money_nav.py](../../apps/core/money_nav.py) | গৃহস্থালি, খরচ, আয়, ওয়ালেট, বাজেট ও সঞ্চয় (যাকাতসহ), অবদানকারীর পাতা (`AREAS`); সবার এক বাক্স "Everyday money" |
| [business/core/nav.py](../../apps/business/core/nav.py) | খামারের পাতা, প্রতিটির দরকারি capability সহ |
| [productivity/nav.py](../../apps/productivity/nav.py) | Productivity-র পাতা |
| [templatetags/page_bar.py](../../apps/core/templatetags/page_bar.py), [partials/page_bar.html](../../templates/partials/page_bar.html) | বার ও বাক্স; [base.html](../../templates/base.html) বসায় |
| [core/page_bar.html](../../templates/core/page_bar.html) | "Your bar": বাছার পাতা |

বাছার পাতার URL:

- `/core/bar/<area>/` · নাম `page_bar` · area: `cards`, `creditors`, `debtors`, `shops`, `household`, `expense`, `income`, `wallets`, `saving`, `contributors`
- খামার: `/business/bar/` · `business:page_bar` (`farm`)
- Productivity: `/work/bar/` · `work:page_bar` (`work`)

খামার ও Productivity নিজের ঠিকানায়, যাতে তাদের নিজের মেনু ও ঢোকার নিয়ম খাটে (`Area.choose`)। এক এলাকা অন্যের ঠিকানায় খুললে 404।

## নিয়ম

- **পাতার নাম (key):** url নাম, দরকারে `:arg` ও `?query` — `card_entry_new:pay`, `pick:lend`, `creditor_list?due=late`। বাছাই এই নামেই থাকে, তাই ঠিকানা বদলালেও ঠিক থাকে। মুছে যাওয়া পাতা নিজে থেকে বাদ পড়ে।
- **বারে সর্বোচ্চ `MOST = 7`টি;** ফোনে প্রথম `ON_PHONE = 4`টি, সাথে "All"।
- **ঠিক একটি রঙিন:** আগে নিজের পাতা, না থাকলে যে পাতা এটিকে ঢাকে (`covers`), তা-ও না থাকলে "All"।
- `usual` = কেউ না বাছলে যে বার। সেটিই বাছলে কিছু রাখা হয় না, তাই পরে `usual` বদলালে তাঁরাও নতুনটি পান।
- রাখা হয় `UserProfile.page_bars`-এ (JSON, এলাকা → নামের তালিকা; migration `accounts/0043_page_bars`)। Backup-এ যায়। `clean()` অচেনা বা দুবার দেওয়া নাম ফেলে দেয়।
- `forms` = যে পাতায় বার থাকে না (কার্ড ও খামারের ফর্ম, এক সময়ে এক কাজ)। Productivity-তে উল্টো: `pages`-এ লেখা পাতাতেই শুধু বার। লেখা, আঁকা, পড়া, ফোকাস ও পরীক্ষার পাতায় নেই।
- **খামারে role অনুযায়ী:** সারির ৬ নম্বর ঘর = view যে capability চায়। যাঁর সেটা নেই তিনি পাতাটি বারে, বাক্সে বা বাছার পাতায় দেখেন না; আগে বেছে রাখা থাকলেও বাদ পড়ে (`ways_in`, `may`)। কোনো খামার না থাকলে বারই নেই।
- খামারের `usual`-এ ৭টির বেশি আছে: যেগুলো role-এ খোলা যায় না তার জায়গায় পরেরগুলো আসে।
- ফোকাস (`data-zen`) ও পড়ার (`data-reader`) সময় বার লুকানো।
- তিন খাতার বাক্স একটাই ("Borrowing & lending"): আগে নিজের এলাকার পাতা, তারপর বাকি দুটির, শেষে "All of them together"।

## "Your bar" পাতা

"All" → নিচে **"Choose what's in the bar"**। উপরে এখনকার বার ক্রমানুসারে (উপরে-নিচে সরানো, বাদ দেওয়া), নিচে সব পাতা + বোতামসহ। বার ভরা থাকলে + চাপলে শেষের যেটি এইমাত্র যোগ করা নয় সেটির জায়গায় বসে, আর কী বদলাল তা লেখায় বলে। ফোনে নতুনটি প্রথম চারের মধ্যে বসে, নাহলে ফোনে দেখাই যেত না। "Save" সবসময় নিচে দেখা যায়; "usual" বোতামে আগের বার ফেরে।

## নতুন পাতা বানালে

কার্ডের হলে `cards/nav.py`-র `GROUPS`-এ, খাতার হলে `core/ledger_nav.py`-র, রোজকার টাকার হলে `core/money_nav.py`-র, খামারের হলে `business/core/nav.py`-র (capability সহ), Productivity-র হলে `productivity/nav.py`-র ঠিক দলে একটি লাইন। তাতেই "All" বাক্সে, বাছার পাতায় ও [খোঁজায়](shared-utilities.md) আসে। লেখা `N_()` দিয়ে, বাংলা `django.po`-তে।

## সতর্কতা

- CSS: বার `cnav-`, বাছার পাতা `pb-` ([app.css](../../static/css/app.css))।
- খাতার Overview পাতার হেডারে যেসব বোতাম বারেই আছে সেগুলো নেই; শুধু "Add …" আছে।
- ছোট ট্যাবলেট, মেনুসহ ছোট পর্দা ও সরু পাতায় (`page-narrow`) বারের ফাঁক কম, যাতে এক সারিতে থাকে। লম্বা নাম বাছলে দুই সারি হতে পারে।
- `page_url()` আগে পুরো নাম দেখে, তারপর `:arg`: খামার ও কাজের পাতার নামেই ":" থাকে (`business:feed_plan`), খোঁজাও এই ফাংশন ব্যবহার করে।

## টেস্ট

[test_page_bar.py](../../apps/core/tests/test_page_bar.py), কার্ডের জন্য [test_nav.py](../../apps/cards/tests/test_nav.py), খামার ও Productivity-র জন্য [test_page_bar_farm_work.py](../../apps/core/tests/test_page_bar_farm_work.py): প্রতিটি role-এর বাক্সের সব পাতা সত্যিই খোলে, আর যা খোলে তা লুকানো থাকে না।
