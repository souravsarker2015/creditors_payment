# ছেড়ে দেওয়া, মাফ পাওয়া, দোকানের ছাড় ("Let it go")

৩১ ডিসেম্বর ২০২৬-এ বানানো। যে টাকা আর দেওয়া-নেওয়া হবে না তা বাকি থেকে বাদ দেওয়া, "শোধ হয়েছে" না বলে।

কোড: [core/let_go.py](../../apps/core/let_go.py), কার্ড [partials/let_go.html](../../templates/partials/let_go.html), URL `/people/let-go/<kind>/<pk>/` (`people_let_go`, শুধু POST; `kind`: `creditor`, `debtor`, `shop`)। CSS `lg-card`।

| কার পাতায় | কার্ডের কথা | এন্ট্রির নাম |
|---|---|---|
| পাওনাদার | Did they let you off some of it? | They let you off |
| দেনাদার | Won't they pay it all back? | You let it go |
| দোকান | Did the shop give a discount? | Discount |

## নিয়ম

- এটা একটা সাধারণ শোধের এন্ট্রি (`REPAY` / `RECEIVE` / `PAYMENT`), শুধু `let_go=True`। তাই সব ব্যালান্স নিজে থেকেই কমে, আলাদা কোথাও কিছু ধরতে হয় না। নাম বদলায় `get_transaction_type_display`।
- **টাকা নড়েনি**, তাই ওয়ালেট নেই, আর [রসিদও](payment-slip.md) নেই (`slip` 404)।
- বাকির বেশি লেখা যায় না। সম্পাদনার ফর্মে ধরন আর ওয়ালেট থাকে না (`trim`)।
- মোছা ও ফিরিয়ে আনা অন্য এন্ট্রির মতো।

## যেখানে গোনা হয় না

"টাকা দেওয়া/পাওয়া" গোনে এমন সব জায়গায় `let_go=False` লাগে: `pay_back.paid_now`, `pay_back_months`, `extra_money`, `week`, Money report, overview-এর "এই মাসে শোধ" আর ১২ মাসের ছবি, দেনাদার সাধারণত কেমন দেন (`promises`)। overview-এর ১২ মাসের নিচে আলাদা সারিতে দেখায় (`let_12`), যাতে "ঋণ কত বদলাল" মেলে।

**নতুন কোনো হিসাব শোধের টাকা যোগ করলে `let_go=False` দিতে হবে; ব্যালান্সের হিসাবে দেওয়া যাবে না।**

মানুষটার পাতায় মোট শোধের নিচে লেখা থাকে কতটা ছেড়ে দেওয়া বা মাফ (`let_go_sum`)।

migration: `creditors/0019`, `debtors/0016`, `shops/0014` (শুধু একটা ঘর যোগ)।

## টেস্ট

[test_let_go.py](../../apps/core/tests/test_let_go.py)
