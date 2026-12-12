# পাওনাদার (Creditors) — যাদের কাছে আপনার দেনা

আগে পড়ুন: [ledger-এর সাধারণ নিয়ম](00-shared-ledger-rules.md)

## কোড

[models.py](../../apps/creditors/models.py) · [views.py](../../apps/creditors/views.py) · [forms.py](../../apps/creditors/forms.py) · [urls.py](../../apps/creditors/urls.py)

## ডেটা মডেল

**Creditor**

| ঘর | অর্থ |
|---|---|
| `user` | মালিক |
| `name`, `phone`, `note` | পরিচয় |
| `category` | `CreditorCategory` (SET_NULL) |
| `due_date` | পরবর্তী পরিশোধের তারিখ (ঐচ্ছিক) |
| `interest_type` | ফাঁকা (সুদ নেই), `FIXED`, `MONTHLY`, `QUARTERLY`, `SEMI_ANNUAL`, `YEARLY` |
| `interest_basis` | `PERCENTAGE` বা `FIXED` (কিস্তিভিত্তিক ধরনের জন্য) |
| `interest_rate` | প্রতি মেয়াদে % |
| `interest_fixed_amount` | নির্দিষ্ট টাকা |
| `interest_from` | কবে থেকে সুদ গোনা হবে; ফাঁকা মানে প্রথম এন্ট্রি থেকে |
| `is_active` | সরিয়ে রাখা |

**Transaction:** `creditor`, `transaction_type` (`BORROW` / `REPAY`), `amount`, `wallet`, `receipt`, `date`, `note`, `created_at`।

## হিসাব

- `remaining = মোট BORROW − মোট REPAY`
- `is_overdue`: ব্যালেন্স > 0 এবং `due_date < আজ`
- `is_due_soon`: ব্যালেন্স > 0 এবং ৭ দিনের (`DUE_SOON_DAYS`) মধ্যে

## সুদের লজিক

সুদ হলো **চলমান আনুমানিক হিসাব** (`accrued_interest`)। এটি নিজে থেকে ledger-এ যোগ হয় না এবং অ্যাপের অন্য কোথাও `remaining`-এর সাথে মেশে না।

- সুদের ধরন না থাকলে বা ব্যালেন্স ≤ 0 হলে সুদ 0।
- **FIXED (একবারের):** `interest_fixed_amount` যেমন আছে তাই।
- **মেয়াদি ধরন:** দিনভিত্তিক। মেয়াদের দিন ধরা হয়: মাস 30, ত্রৈমাসিক 91, ষান্মাসিক 182, বছর 365।
  - `_owed_spans()` — `interest_from` (না থাকলে প্রথম এন্ট্রি) থেকে আজ পর্যন্ত "কত টাকা বাকি ছিল, কত দিন" এই টুকরাগুলো বানায়।
  - Percentage: `Σ (বাকি × rate/100 × দিন / মেয়াদ)`
  - Fixed amount: `fixed × (যেসব দিন বাকি > 0 ছিল) / মেয়াদ`
  - ফলে আংশিক পরিশোধ করলে **তার পর থেকে** সুদ কমে, আগে জমা হওয়া সুদ মুছে যায় না।
- ফলাফল ২ দশমিকে `ROUND_HALF_UP`।

### সুদ পোস্ট করা

`post_accrued_interest()` (URL: `creditors/<pk>/post-interest/`, শুধু POST):

1. সার্ভারে পরিমাণ নতুন করে গোনা হয় (form থেকে কোনো অঙ্ক নেওয়া হয় না)।
2. সেই পরিমাণের একটি `BORROW` এন্ট্রি তৈরি হয় ("Accrued interest (posted)")।
3. `interest_from = আজ`।
4. `FIXED` হলে `interest_type` ও `interest_fixed_amount` মুছে ফেলা হয়, যাতে একই চার্জ দুবার পোস্ট না হয়।

### সুদের শর্ত বদলানো (`CreditorForm`)

- শর্ত (`INTEREST_TERMS`) বদলালে নতুন শর্ত **আজ থেকে** গোনা হয়, যদি না ব্যবহারকারী অন্য তারিখ বেছে নেন।
- পুরনো শর্তে সুদ জমা থাকলে checkbox `post_old_interest` দেখায় (ডিফল্ট টিক)। টিক থাকলে আগে পুরনো শর্তের সুদ পোস্ট হয়।
- Validation: ভবিষ্যৎ তারিখ চলবে না। পুরনো সুদ পোস্ট করার সাথে অতীতের `interest_from` দিলে ত্রুটি (নাহলে একই দিনগুলোর সুদ দুবার ধরা হতো)।
- FIXED → amount লাগবে; মেয়াদি + FIXED basis → amount লাগবে; মেয়াদি + PERCENTAGE → rate লাগবে; অপ্রাসঙ্গিক ঘরগুলো `None` করে দেওয়া হয়।

## পাতা ও URL

| URL | কাজ |
|---|---|
| `creditors/overview/` | ড্যাশবোর্ড |
| `creditors/` | লিস্ট |
| `creditors/add/`, `<pk>/edit/` | যোগ / সম্পাদনা |
| `creditors/<pk>/` | বিস্তারিত + নতুন এন্ট্রি |
| `creditors/<pk>/statement/` | প্রিন্ট/PDF বিবরণী |
| `creditors/<pk>/toggle-active/`, `delete/` | সরিয়ে রাখা / মোছা |
| `creditors/import/`, `import/template/` | CSV |
| `creditors/categories/` | ক্যাটাগরি |
| `transactions/<pk>/edit/`, `delete/` | এন্ট্রি |

### ড্যাশবোর্ড

- ফিল্টার: `category` (একাধিক), `filter_type=include|exclude`, `inactive=1`।
- দেখায়: মোট ধার / পরিশোধ / বাকি, ব্যক্তিভিত্তিক চার্ট, overdue ও due-soon তালিকা, সাম্প্রতিক ১০টি এন্ট্রি, গত ১২ মাসের trend, এবং `ledger_extras` (এ মাস বনাম গত মাস, ranking, পরিশোধের %)।

### লিস্ট

- সার্চ (`q`): নাম, নোট, ফোন।
- `payment_status=ALL|PAID|UNPAID`, `status`, `sort` (ডিফল্ট `open`: যাদের বাকি আছে তারা আগে)।
- প্রতি পাতায় ৯টি। `?export=csv` ফিল্টার করা পুরো তালিকা দেয়।

### বিস্তারিত

- সর্বকালের মোট কখনো period-ফিল্টার হয় না; `year`/`month` শুধু তালিকা ও "এই সময়ের" অঙ্ক বদলায়।
- POST-এ `TransactionForm`; সেভের পর অতিরিক্ত পরিশোধ সতর্কতা, `REPAY` হলে ওয়ালেট সতর্কতা।
- একই ব্যক্তি দেনাদারেও থাকলে `both_ways` বক্স দেখায় — [set-off](overview-home-networth.md)।
- `?export=csv` এ "Balance after" কলাম থাকে।

## CSV import

কলাম: `Name, Phone, Category, Note, Opening Balance, Date, Due date`। Opening balance থাকলে একটি `BORROW` এন্ট্রি "Opening balance (imported)" হয়; তারিখ ভবিষ্যতের হলে আজ ধরা হয়। অচেনা ক্যাটাগরি নাম নতুন ক্যাটাগরি হয়।

## ওয়ালেটে প্রভাব

`BORROW` → ওয়ালেটে টাকা আসে; `REPAY` → ওয়ালেট থেকে যায়।

## ডেভেলপার সতর্কতা

- সুদকে `remaining`-এ যোগ করবেন না; অন্য সব রিপোর্ট ধরে নেয় শুধু পোস্ট হওয়া সুদই দেনা।
- সুদের কোনো ঘর যোগ করলে `INTEREST_TERMS` ও `CreditorForm.clean()` দুটোই আপডেট করুন।
- টেস্ট: [apps/creditors/tests/](../../apps/creditors/tests/)
