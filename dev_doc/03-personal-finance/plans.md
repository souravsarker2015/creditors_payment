# কিস্তির পরিকল্পনা (Installment Plans)

## কোড

[models.py](../../apps/plans/models.py) · [services.py](../../apps/plans/services.py) · [views.py](../../apps/plans/views.py) · [signals.py](../../apps/plans/signals.py) · [templatetags/plans.py](../../apps/plans/templatetags/plans.py)

## ধারণা

"প্রতি মাসে ৳২,০০০ করে শোধ হবে" ধরনের **চুক্তিটুকুই** plan রাখে। আলাদা কোনো পেমেন্ট টেবিল নেই; পাওনাদার/দেনাদার/দোকানের সাধারণ পরিশোধ এন্ট্রি থেকেই হিসাব হয়।

`InstallmentPlan`: `user`, `creditor` / `debtor` / `shop` (**ঠিক একটি**, database check constraint; প্রতিটির সাথে one-to-one), `amount` (≥ 1), `frequency` (weekly/biweekly/monthly), `start_date`, `note`।

## হিসাব (`status()`)

- `remaining` = ledger-এ এখন বাকি।
- `paid` = `start_date`-এর এক মেয়াদ আগে থেকে হওয়া পরিশোধ (আগেভাগে দেওয়া প্রথম কিস্তিও গোনা হয়)।
- `total = paid + remaining`; কিস্তি সংখ্যা `ceil(total / amount)` (১ থেকে ৬০০)।
- `paid_count = paid // amount`
- `due_so_far` = আজ পর্যন্ত তারিখ পার হওয়া কিস্তি × amount (total-এর বেশি নয়)
- `behind = due_so_far − paid`; `missed = ceil(behind / amount)`
- `next_amount` = চলতি কিস্তির বাকি অংশ বা সব বকেয়া (যেটি বড়), remaining-এর বেশি নয়।
- মাসিক কিস্তি মাসের শেষ দিনে clamp হয়।

## `due_date` sync

`sync_due_date()` ledger-এর `due_date`-কে পরের কিস্তির তারিখে রাখে (শোধ হয়ে গেলে ফাঁকা)। ফলে পুরনো overdue ব্যাজ, reminder ও Home-এর তালিকা নিজেই plan অনুসরণ করে।

[signals.py](../../apps/plans/signals.py): তিন ledger-এর Transaction-এর `post_save`/`post_delete`-এ sync হয়। `raw=True` (ব্যাকআপ load) হলে কিছু করে না।

সতর্কতা: `bulk_create` বা `queryset.update()` signal চালায় না; সে পথে এন্ট্রি করলে `sync_due_date` নিজে ডাকতে হবে।

## Form

`amount` দিন, অথবা amount ফাঁকা রেখে কিস্তির সংখ্যা দিন — তখন `amount = ceil(remaining / n)`। বাকি না থাকলে ভাগ করা যায় না। `start_date` ২০০০ সালের আগে নয়। নতুন plan-এ ডিফল্ট শুরু এক মাস পরে।

## URL

`plans/` এর নিচে `kind` (creditor/debtor/shop) ও `pk` দিয়ে form ও delete। Plan মুছলে `due_date` যেমন ছিল তেমনই থাকে।
