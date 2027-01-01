# Recently deleted ও Undo

কোড: [apps/trash/](../../apps/trash/) — URL: `/trash/`

ব্যক্তিগত অংশ, কার্ড ও productivity-র task ইত্যাদির জন্য। **ব্যবসা অংশ এটি ব্যবহার করে না** (তার নিজস্ব soft delete)।

## ব্যবহার

```python
from apps.trash.undo import delete_with_undo
delete_with_undo(request, obj, _("Expense of ৳500 deleted."))
delete_with_undo(request, bill, _("…"), also=[entry, expense])    # এগুলোও একসাথে যায়, একসাথে ফেরে
```

## কীভাবে কাজ করে

- `trash()` Django `Collector` দিয়ে cascade-এ যা যা যাবে সব JSON-এ রাখে (সময় microsecond পর্যন্ত), আর `SET_NULL` হতে চলা সংযোগ (`relinks`) মনে রাখে; তারপর আসল delete।
- `restore()` পুরনো id-তে ফেরায়, এক transaction-এ; SQLite-এর জন্য **আগে একটি write**, তারপর পড়া।
  - id দখল হয়ে থাকলে `CannotRestore`।
  - ইতিমধ্যে মুছে যাওয়া ঐচ্ছিক সংযোগ ফাঁকা করে ফেরায়।
  - constraint যাচাই, relink, তারপর প্রতিটি object-এর `after_restore()` hook (থাকলে)।
- **`GUARDS`**: ফেরানোর সময় অন্য app নিজের নিয়ম দেখতে পারে। তালিকার প্রতিটি function objects পায়, আর একটা context manager (বা `None`) দেয়; ফেরানোর কাজ তার ভিতরে হয়। না বলতে হলে `CannotRestore(text, reason)` — `reason` ব্যবহারকারীকে দেখানো হয়, জিনিসটা Recently deleted-এই থাকে। এখন ব্যবহার করে কার্ড: ফেরালে limit পার হলে ফেরে না ([limit guard](../04-cards/billing-and-limits.md))।
- মোছার পর পাতা নিচের দিকে খুললে message-টা toast হয়ে আসে, তার **Undo বোতামটাও** সঙ্গে আসে (`FT.toast(message, tone, act)`, `base.html`)।
- ৩০ দিন পর (`KEEP_DAYS`) স্থায়ীভাবে মোছে; তখনই `receipt`/`file` ফাইল ডিলিট হয়।

## নিজের model-এ

- সরাসরি `obj.delete()` করবেন না — `delete_with_undo` ব্যবহার করুন।
- ফাইল-ঘরের নাম `receipt`/`file` ছাড়া অন্য হলে `FILE_FIELDS`-এ যোগ করুন।
- restore-এর পর কিছু পুনরায় যাচাই লাগলে `after_restore()` লিখুন।
