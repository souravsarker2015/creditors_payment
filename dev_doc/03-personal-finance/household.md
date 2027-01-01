# পরিবারের বাজার (Household)

## কোড

[models.py](../../apps/household/models.py) · [views.py](../../apps/household/views.py) · [forms.py](../../apps/household/forms.py) · [urls.py](../../apps/household/urls.py)

**উপরের বার** (২৮ ডিসেম্বর ২০২৬): Overview · Add bazar · Purchases · Members · By month · Categories, পাশে "All" (রোজকার টাকার সব পাতা); নিজের মতো সাজানো যায় — [page-bar.md](../07-platform/page-bar.md)। নতুন পাতা হলে [money_nav.py](../../apps/core/money_nav.py)-তে একটি লাইন।

## ডেটা মডেল

| মডেল | ঘর |
|---|---|
| `HouseholdCategory` | `user`, `name`, `is_active` |
| `HouseholdMember` | `user`, `name`, `color` (৮টি), `phone`, `note`, `is_active`, `language` ([নিজের ভাষা](language-for-each-person.md)) |
| `Purchase` | `user`, `buyer` (ঐচ্ছিক সদস্য), `category`, `amount`, `date`, `wallet`, `receipt`, `description` |
| `Settlement` | `member`, `amount`, `wallet`, `date`, `note` |
| `MemberContact` | `person` (সদস্য), কোন মাসের হিসাব (`day` = মাসের ১ তারিখ), কবে, কীভাবে পাঠানো হলো |

[টাকা কোথায় পাঠাবেন](pay-to.md): `pay_to` ঘরে তাঁর বিকাশ বা ব্যাংক নম্বর, পাতায় কপি করার বোতামসহ (১ জানুয়ারি ২০২৭)।

## মূল বিজনেস লজিক

```
সদস্যের পাওনা = তাঁর করা Purchase-এর যোগ − তাঁকে দেওয়া Settlement-এর যোগ
```

`buyer` ঘরটিই ঠিক করে দেয় ঘটনাটি কী:

| | `buyer` ফাঁকা (আমি কিনেছি) | `buyer` আছে (সদস্য নিজের টাকায় কিনেছে) |
|---|---|---|
| ওয়ালেট | কমে | **নড়ে না** (`PurchaseForm.clean` wallet মুছে দেয়) |
| দেনা | নেই | আমি সদস্যের কাছে দেনা |
| "খরচ" হিসেবে গোনা | কেনার দিন | যেদিন ফেরত দিই (Settlement) |

এতে একই টাকা দুবার গোনা হয় না।

ফর্মে "Paid with": **I paid** (Wallet দেখায়) · **Card** (চালু কার্ড থাকলে; "Which card?") · **Family** ("Who paid?")। কার্ড বাছলে wallet ফাঁকা হয়; "Who paid?" তখনও দেখায়, ঐচ্ছিক — কার্ডটা সদস্যের হলে বা বিল তিনি দিলে তাঁকে বাছুন, তাহলে তাঁর মোট ও পাওনায় গোনা হয় (ফাঁকা = বিল আপনি দেন), আর কার্ডে নিজে থেকে "Bought with the card" রেকর্ড ওঠে (`purchase.card_entry`) — খরচ হিসেবে গোনা হয় বাজারেই, একবার; লিমিট যাচাই হয়। বিস্তারিত: [../04-cards/paid-by-card.md](../04-cards/paid-by-card.md)। তালিকায় " · on UCB Visa" চিপ; CSV-তে "Credit card" কলাম।

- মোট "owed" হিসাবে প্রতি সদস্যের শুধু **ধনাত্মক** ব্যালেন্স যোগ হয়; বেশি ফেরত পাওয়া সদস্য অন্যের দেনা কমায় না।
- বেশি ফেরত দিলে সতর্কতা (`warn_if_overpaid`); তালিকা ও সদস্যের পাতায় "You gave back ৳… too much" লেখা থাকে, ঋণাত্মক অঙ্ক নয় (`overpaid`)।
- সদস্যের রং না দিলে অব্যবহৃত বা সবচেয়ে কম ব্যবহৃত রং দেওয়া হয় (`next_member_color`)।
- তালিকায় `with_balances()` এক query-তে সব সদস্যের হিসাব আনে (N+1 এড়াতে)।
- বাজার যোগ করলে বাজার-বাজেটের সতর্কতা।

## পাতা (`household/` এর নিচে)

| URL | কাজ |
|---|---|
| `""` | ড্যাশবোর্ড: মোট, ফেরত দেওয়া, সদস্যদের পাওনা, এ মাস, ১২ মাসের trend |
| `purchases/` | মাসভিত্তিক লিস্ট (প্রতি পাতায় ৯), PDF/Excel |
| `purchases/all/` | সব কেনা এক তালিকায়, প্রতি পাতায় ২০; ফিল্টার `q`, `category` (`none` সহ), `paid` (`me` বা সদস্য id), তারিখ, sort; PDF/Excel |
| `purchases/now/` | চলতি মাসের পাতায় পাঠায়, ফর্ম খোলা (`household_now`, "Add bazar")। `?paid=<সদস্য id>` দিলে "Who paid?" আগে থেকে বাছা |
| `purchases/<year>/<month>/` | মাসের বিস্তারিত + নতুন কেনা (বছর ১৯০০–২২০০, নাহলে 404) |
| `messages/` | প্রতি সদস্যের মাসের হিসাব, পাঠানোর জন্য তৈরি (নিচে)। `?month=YYYY-MM`, `?list=every`, `?say=bn\|en` |
| `messages/<year>/<month>/<pk>/` | POST: পাঠানো হয়েছে (`how`); `off=1` দিলে মুছে |
| `members/...` | সদস্য, বিবরণী, settlement, Excel import |
| `categories/...` | ক্যাটাগরি, Excel import |

**দ্রুত ট্যাব (২৮ ডিসেম্বর ২০২৬)**

- সদস্য: In use · You owe (`?show=owe`) · Paid up (`?show=paid`) · Inactive · All, প্রতিটিতে কতজন; খালি ট্যাব নেই। সাজানোর ক্রম মনে থাকে, শুরুতে যাঁর কাছে বেশি দেনা তিনি আগে।
- যাঁর কাছে দেনা তাঁর কার্ডে **Give back** (`?give=1#record`: পুরো অঙ্ক বসানো ফর্ম, কম দিলে বদলান) ও WhatsApp **Message**। Overview-র "Members you owe" থেকেও একই ফর্ম।
- সদস্যের পাতায় **They bought something**: তাঁর নামে বাজার লেখা।
- সব কেনাকাটায় All · This month · Last month · This year; অন্য ফিল্টার বজায় থাকে।

## মাসের হিসাব সবাইকে (`messages/`, ২৮ ডিসেম্বর ২০২৬)

কোড: [month_end.py](../../apps/household/month_end.py)। প্রতি সদস্যের একটি মেসেজ: আগের বাকি, এ মাসে কী কিনেছেন (বড় ৪টি ধরন), আপনি কত ফেরত দিয়েছেন, কত বাকি। WhatsApp বা SMS মেসেজসহ খোলে, **পাঠান আপনি নিজে**; Copy-ও আছে। কথাগুলো [নিজের মতো](your-own-words.md) লেখা যায় (`account`)।

```
মাস শেষে বাকি = আগের বাকি + এ মাসে কেনা − এ মাসে ফেরত
```

- মাসের পরে ফেরত দিলে মেসেজের শেষে "After that I gave ৳… more", তাই পুরোনো মাসের হিসাব বদলায় না।
- "Every purchase" বাছলে প্রতিটি কেনা আলাদা লাইনে (`?list=every`); ৪০টির (`MOST`) বেশি হলে ধরন অনুযায়ীই থাকে, কারণ WhatsApp-এর লিংকে আঁটে না।
- মাসের ১–৭ তারিখে শুরুতে গত মাস খোলে, পরে চলতি মাস (`usual_month`)। চলতি মাসে লেখা থাকে "so far"।
- বাংলা/English বাছা যায়; অন্য মেসেজের মতোই মনে থাকে।
- কে কোন মাসেরটা পেয়েছেন মনে থাকে, যাঁরা পাননি তাঁরা আগে; উপরের **Next** একে একে নিয়ে যায়। সদস্যের পাতায় "Accounts you sent"।
- নিষ্ক্রিয় সদস্য আসেন শুধু সেই মাসে কিছু থাকলে।
- **ঘণ্টা:** মাসের প্রথম `ServerSettings.household_send_days` দিন (শুরুতে ৭, ০ = কখনো না) গত মাসের হিসাব না পাঠানো থাকলে একবার জানায় (`sources.household`, key `household:`)।
- ঢোকার পথ: Overview, সদস্যের তালিকা ও পাতা, "All" বাক্স, খোঁজা, shortcut।

Edit/delete-এর পর `next` প্যারামিটারে (একই সাইটের হলে) ফেরত যায়।

## ফাইল: PDF ও Excel (২৯ ডিসেম্বর ২০২৬)

কোড: [household/report.py](../../apps/household/report.py), `core/exports.Report` দিয়ে (অন্য তালিকার মতোই)। পাঁচটি: সব কেনাকাটা, মাস অনুযায়ী, সদস্যরা, এক সদস্যের হিসাব, ক্যাটাগরি।

- পাতায় "Download" মেনু; ঠিকানায় `?export=pdf` বা `?export=xlsx`। **যে ফিল্টার চালু, ফাইলেও তা-ই**, আর ফাইলের উপরে লেখা থাকে কোন ফিল্টার।
- উপরে সারাংশ (মোট, কে কত দিলেন, বড় খাত), নিচে মোট।
- খালি কলাম আসে না: ওয়ালেট, কার্ড বা বিবরণ কোনো সারিতে না থাকলে বাদ।
- সদস্যের হিসাবে প্রতি সারির পর কত বাকি থাকল লেখা হয়, শুধু পুরো হিসাব নামালে। সময় বেছে নিলে আগের বাকিটা তালিকায় নেই, তাই কলামটাও নেই।
- backup zip-এর CSV আগের মতোই আছে।
- টেস্ট: [test_files.py](../../apps/household/tests/test_files.py)।

## Inactive / ডিলিট

Inactive সদস্যের পাওনা মোট থেকে বাদ যায় (Home-এ আলাদা করে উল্লেখ থাকে)। সদস্য ডিলিট করলে তাঁর Settlement-ও যায়; তাঁর Purchase থেকে যায়, `buyer` ফাঁকা হয়।

## টেস্ট

[apps/household/tests/](../../apps/household/tests/)
