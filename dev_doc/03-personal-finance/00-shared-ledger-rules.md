# Ledger অ্যাপগুলোর সাধারণ নিয়ম

পাওনাদার (creditors), দেনাদার (debtors), দোকান বাকি (shops), অবদানকারী (contributors), আয়, খরচ, বাজার (household) — এই অ্যাপগুলো অনেক কোড ভাগাভাগি করে। আলাদা অ্যাপের ডক পড়ার আগে এই পাতাটি পড়ুন।

## কোড কোথায়

| কাজ | ফাইল |
|---|---|
| pagination, Excel download, statement, running balance, সার্চ, ডুপ্লিকেট নাম, Excel import | [apps/core/ledger_views.py](../../apps/core/ledger_views.py) |
| Active / Inactive, মোট থেকে বাদ দেওয়া, ডিলিট | [apps/core/status.py](../../apps/core/status.py) |
| ব্যক্তিভিত্তিক ক্যাটাগরি (পাওনাদার, দেনাদার, দোকান, অবদানকারী) | [apps/core/people_categories.py](../../apps/core/people_categories.py) |
| "টাকা রেকর্ড করুন" শর্টকাট, অতিরিক্ত পেমেন্ট সতর্কতা | [apps/core/flow.py](../../apps/core/flow.py) |
| যোগ করার ফর্মে প্রথম টাকা, আর ভাঁজ করা "More" | [apps/core/first_entry.py](../../apps/core/first_entry.py), [person_form.html](../../templates/partials/person_form.html) |
| ড্যাশবোর্ডের পরিসংখ্যান (মাস তুলনা, ranking) | [apps/core/stats.py](../../apps/core/stats.py) |
| টাকার ঘরের validator | [apps/core/validators.py](../../apps/core/validators.py) |
| রিসিট ছবি | [apps/core/receipts.py](../../apps/core/receipts.py) |
| Excel download ও import | [apps/core/sheets.py](../../apps/core/sheets.py) |

## মূল নীতি

1. **সব ডেটা ব্যবহারকারীভিত্তিক।** প্রতিটি query `request.user` দিয়ে সীমিত। detail/edit/delete ভিউতে `get_object_or_404(..., user=request.user)` থাকে (ট্রানজ্যাকশনে `creditor__user=request.user`)। নতুন ভিউ লিখলে এটি অবশ্যই রাখতে হবে।
2. **ব্যালেন্স কোথাও সংরক্ষণ করা হয় না।** সব সময় ট্রানজ্যাকশন যোগ-বিয়োগ করে হিসাব হয়।
3. **টাকার পরিমাণ ০-এর বেশি।** `above_zero` validator মডেলেই বসানো (ন্যূনতম 0.01), তাই কোনো form এটি ভুলতে পারে না।
4. **অতিরিক্ত পেমেন্ট আটকানো হয় না।** ব্যালেন্স ঋণাত্মক হলে `warn_if_overpaid` শুধু সতর্কবার্তা দেয়, কারণ অগ্রিম দেওয়া বাস্তব ঘটনা।
5. **ওয়ালেটে টাকা কম পড়লেও সেভ হয়।** `warn_if_short` শুধু সতর্ক করে। বিস্তারিত: [wallets.md](wallets.md)।

## Running balance

`running_balances(transactions, out_type)` সব এন্ট্রি `(date, created_at, pk)` ক্রমে যোগ করে প্রতিটির পরের ব্যালেন্স বের করে। `out_type` হলো যে ধরনটি ব্যালেন্স বাড়ায় (BORROW, LEND, PURCHASE)।

বছর/মাস ফিল্টার করলেও `attach_running_balance` পুরো ইতিহাস থেকে ব্যালেন্স গোনে, তাই ফিল্টার করা পাতায়ও প্রতিটি সারির ব্যালেন্স সঠিক থাকে।

## Active / Inactive

দুই ধরনের আচরণ আছে:

| ধরন | কোন রেকর্ড | Inactive করলে |
|---|---|---|
| Ledger (ব্যালেন্স আছে) | পাওনাদার, দেনাদার, দোকান, অবদানকারী, পরিবারের সদস্য | লিস্ট থেকে লুকায় **এবং সব মোট হিসাব থেকে বাদ** |
| নাম মাত্র | ক্যাটাগরি, আয়ের উৎস | লিস্ট ও picker থেকে লুকায়, কোনো সংখ্যা বদলায় না |

- ড্যাশবোর্ডে `counted()` inactive রেকর্ড বাদ দেয়। `?inactive=1` ("Count inactive too") দিলে গোনা হয়। বাদ পড়া রেকর্ডের সংখ্যা ও টাকা মোটের নিচে লেখা থাকে, যাতে কোনো ব্যালেন্স চোখের আড়ালে না যায়।
- লিস্ট পাতায় `apply_status_filter` — `?status=active|inactive|all` (ডিফল্ট active)।
- Form-এর dropdown-এ `active_or_current()` ব্যবহার হয়, যাতে পুরনো এন্ট্রি edit করার সময় inactive রেকর্ডটি হারিয়ে না যায়।

## ডিলিট ও ফিরিয়ে আনা

সব ডিলিট `delete_with_undo` দিয়ে যায় — রেকর্ড এবং তার সাথে cascade হওয়া সবকিছু ৩০ দিন "Recently deleted"-এ থাকে। বিস্তারিত: [trash-undo.md](../07-platform/trash-undo.md)।

## ব্যক্তিভিত্তিক ক্যাটাগরি

`PersonCategory` একটি abstract মডেল। প্রতিটি অ্যাপের নিজের টেবিল (`CreditorCategory`, `DebtorCategory`, `ShopCategory`, `ContributorCategory`) ও নিজের starter তালিকা আছে।

- **starter যোগ হয় একবারই:** ব্যবহারকারীর কোনো ক্যাটাগরি **এবং** কোনো ব্যক্তি না থাকলে (`ensure_starters`)। কেউ তালিকা ছেঁটে ফেললে তা আর ফিরে আসে না।
- প্রতিটি starter-এর একটি স্থায়ী `code` থাকে (`FAMILY`, `OTHER` ...)। পুরনো লিংক `?category=FAMILY`, পুরনো CSV ও পুরনো ব্যাকআপ এই code দিয়ে কাজ করে।
- নাম না বদলানো starter পাঠকের ভাষায় দেখায় (`label`)। বদলালে যা লেখা হয়েছে তাই দেখায়।
- একই নাম যেকোনো ভাষায় দুবার যোগ করা যায় না (`same_name`)।
- **ব্যবহৃত ক্যাটাগরি ডিলিট করা যায় না** — হয় hide (`is_active=False`) করুন, নয় লোকজনকে সরান।
- ক্যাটাগরি না দিলে নতুন রেকর্ড "Other"-এ যায় (মডেলের `save()`-এ)।

## ডুপ্লিকেট নাম

`UniqueNameMixin` একই ব্যবহারকারীর একই নামের দ্বিতীয় রেকর্ড আটকায় (বড়-ছোট হাতের অক্ষর ও অতিরিক্ত ফাঁকা উপেক্ষা করে), কারণ একজনের দুটি রেকর্ড ব্যালেন্সকে দুই ভাগ করে ফেলে। Quick-add popup `allow_same_name=True` দিয়ে এটি বন্ধ রাখে এবং বিদ্যমান রেকর্ডটিই বেছে নেয়।

## নিজের ক্রম ও ফাইলের চেহারা

তিন খাতাতেই একই: `serial` আর `FileLook`: [Excel ও PDF নিজের মতো সাজানো](../07-platform/file-looks.md)।

## Excel export / import

২২ ডিসেম্বর ২০২৬ থেকে সব download ও import Excel (`.xlsx`) — বিস্তারিত [shared-utilities](../07-platform/shared-utilities.md#excel-download-ও-import-sheetspy)।

- Export: `_csv_response` এখন একটি সাজানো Excel শিট পাঠায় (নাম `.csv` → `.xlsx`): সংখ্যা আসল সংখ্যা, ফোন নম্বর text, লেখা কখনো সূত্র হয় না। `?export=xlsx` (পুরোনো `?export=csv`-ও একই ফাইল দেয়)।
- Import (`ImportRows`): `.xlsx` (পুরোনো `.csv`-ও চলে, `sheets.dict_reader`); কলামের নাম case-insensitive, আর **বাংলা কলামের নামও চলে** (`sheets.header_map` — বাংলায় নামানো নমুনা শিটের "নাম", "ফোন" ইংরেজির মতোই পড়া হয়); `name` কলাম বাধ্যতামূলক; টাকায় `,` ও `৳` বাদ যায়; তারিখ `2025-01-31` বা `31/01/2025`। ভুল মান থাকলেও ব্যক্তি যোগ হয়, ভুল অংশটি বাদ যায় এবং সারি নম্বরসহ জানানো হয়। ডুপ্লিকেট ও ফাঁকা নাম skip হয়।

## "টাকা রেকর্ড করুন" শর্টকাট

Home → ব্যক্তি বাছাই → detail পাতা `?record=<TYPE>&amount=<n>` দিয়ে খোলে, form আগে থেকে পূরণ থাকে (`record_initial`)। নতুন ব্যক্তি যোগ করলেও `record_next` একই প্যারামিটার বহন করে।

## ছেড়ে দেওয়া টাকা (৩১ ডিসেম্বর ২০২৬)

শোধের এন্ট্রিতে `let_go=True` হলে ব্যালান্স কমে কিন্তু টাকা নড়ে না: [ছেড়ে দেওয়া, মাফ পাওয়া, দোকানের ছাড়](let-it-go.md)। শোধের টাকা যোগ করা নতুন হিসাবে `let_go=False` দিন।

## বেশি দেওয়া টাকা (১ জানুয়ারি ২০২৭)

ব্যালান্স শূন্যের নিচে গেলে "You still owe −৳600" না লিখে কথায় বলা হয়: [core/overpaid.py](../../apps/core/overpaid.py)-র `over(kind, remaining)` নাম, পূর্ণ অঙ্ক, ব্যাখ্যা আর এক চাপে "ফেরত পেয়েছি / ফেরত দিয়েছি" দেয় (`?record=…&amount=…&note=…`, ফর্ম ভরা অবস্থায় খোলে)। দোকানে সেটা "আগাম দেওয়া"। হিসাব বদলায় না: বেশি দেওয়া টাকা মোট থেকে বাদই থাকে, তালিকা ও সারসংক্ষেপে সেটা লেখা থাকে, নইলে কার্ডগুলোর যোগফল মেলে না। যার সাথে কিছুই লেখা হয়নি তাকে "Paid Completely" বলা হয় না, "Nothing written yet"।

- কত শতাংশ শোধ হয়েছে তা নিচের দিকে গোনা (`paid_pct`): কিছু বাকি থাকলে কখনো ১০০% নয়।
- আজকের পরের তারিখে এন্ট্রি লিখলে সেভ হয়, তবে বলে দেয় (`flow.warn_if_not_yet`)।

টেস্ট: [test_overpaid.py](../../apps/core/tests/test_overpaid.py)

## যোগ করার সময়ই টাকা (৩১ ডিসেম্বর ২০২৬)

পাওনাদার, দেনাদার ও দোকান যোগের ফর্মে "How much did you borrow?" (দেনাদারে lend, দোকানে "owe there now"): ঐচ্ছিক। লিখলে মানুষটার সাথে প্রথম এন্ট্রিও (`BORROW` / `LEND` / `PURCHASE`) জমা হয়, আর সরাসরি তাঁর পাতা খোলে। কোড: `FirstEntryMixin` (`first_amount`, `first_date`, `first_wallet`; শুধু যোগ করার সময়, সম্পাদনায় নেই)।

- তারিখ না দিলে আজ। ওয়ালেট শুরুতে ফাঁকা: অ্যাপের আগের পুরোনো ধারে কোনো ওয়ালেট নড়ে না। দোকানে ওয়ালেট নেই।
- সামনে থাকে নাম, টাকা, শেষ তারিখ, ফোন, ক্যাটাগরি (`FRONT`); সুদ, বাংলায় নাম, ভাষা, নোট, ক্রমিক নম্বর "More"-এর ভেতরে। সেখানে ভুল বা কিছু পূরণ থাকলে নিজে খোলা থাকে।
- `?record=REPAY` দিয়ে এলে প্রথম টাকার পরে শোধের ফর্মও খোলে।
- এন্ট্রি সম্পাদনাও একই `*_form.html` ব্যবহার করে: `form.front` না থাকলে সাধারণ `form_page.html` দেখায়।

## এন্ট্রির পরের কথা ও পুরোনো শেষ তারিখ (`flow.said_saved`, `flow.fresh_start`)

- এন্ট্রি জমা হলে বলে কী হলো আর কত বাকি থাকল: "৳400 paid back to Karim. You still owe ৳600."
- সব মিটে যাওয়ার পর আবার ধার (বা বাকি) নিলে পুরোনো পার হওয়া `due_date` তুলে দেওয়া হয়, নইলে প্রথম মিনিট থেকেই "দেরি" দেখাত। কিস্তির পরিকল্পনা থাকলে নয়; আগের কিছু বাকি থাকলে বা তারিখ সামনে থাকলেও নয়।
