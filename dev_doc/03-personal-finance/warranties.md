# রসিদ ও ওয়ারেন্টি ("Receipts and warranties")

৩১ ডিসেম্বর ২০২৬-এ বানানো। যা কিনেছেন তার রসিদের ছবি, ওয়ারেন্টির শেষ দিন আর কাকে ফোন করবেন; শেষ হওয়ার আগে ঘণ্টায় জানায়।

কোড: [expense/warranties.py](../../apps/expense/warranties.py), [warranty_list.html](../../apps/expense/templates/expense/warranty_list.html), [warranty_form.html](../../apps/expense/templates/expense/warranty_form.html)। CSS `wr-*`।

## ডেটা: `expense.Warranty`

`user`, `name`, `bought_on`, `until`, `receipt`, `file` (ওয়ারেন্টি কার্ড), `shop_name`, `phone`, `price`, `serial_no`, `note`, আর ঐচ্ছিক `expense` ও `entry` (`cards.CardEntry`; মুছলে `SET_NULL`)।

**এটা নিজে খরচ নয়।** `price` কোনো হিসাবে যোগ হয় না; খরচ আলাদা রেকর্ড।

## পাতা

| URL | নাম |
|---|---|
| `/expense/warranties/` | `warranty_list` |
| `/expense/warranties/add/` | `warranty_create` (`?expense=<pk>` বা `?entry=<pk>`) |
| `/expense/warranties/<pk>/edit/`, `…/delete/` | `warranty_edit`, `warranty_delete` |

- তালিকা তিন ভাগে: শিগগির শেষ, এখনো চলছে, শেষ। প্রতিটায় কতটা সময় গেছে তার দাগ, ফোনের বোতাম, রসিদ। ৬টির বেশি হলে খোঁজার ঘর।
- যোগ করতে মেয়াদ বাছা যায় (৩ মাস … ১০ বছর), বা শেষ দিন নিজে দেওয়া যায়।
- খরচের ⋮ মেনু আর কার্ডের কেনাকাটার পাতা থেকে "It has a warranty": নাম, তারিখ, দাম আগে থেকে ভরা; খরচের রসিদের ছবি **কপি** হয়ে আসে, তাই খরচ মুছলেও ছবি থাকে।
- ছবি অন্য রসিদের মতোই ব্যক্তিগত: শুধু নিজে দেখা যায় (`receipt_view`, kind `warranty` ও `warranty-card`)।
- মুছলে "সম্প্রতি মুছে ফেলা" থেকে ফেরানো যায়, ছবিসহ।

## জানানো

`warranties.bell` (`warranty:<pk>:<until>:soon|last`): শেষ হওয়ার `ServerSettings.warranty_days` দিন আগে (শুরুতে ৩০, ০ = কখনো না), আর ৩ দিন আগে আবার (`LAST_WORD`)।

Backup, My data আর CSV-তে আছে। migration: `expense/0011_warranties`, `accounts/0055_warranties`।

## টেস্ট

[test_warranties.py](../../apps/expense/tests/test_warranties.py)
