# বড় কাজের আগে PIN

খোলা ফোন হাতে পেলেও কেউ যেন কার্ড মুছতে, backup ফেরাতে বা সব ডেটা নামাতে না পারে। [কুইক লক](quick-lock.md)-এর একই PIN; "Ask for the PIN before big actions"-এ টিক থাকলে (`QuickLock.big`, শুরুতে চালু) **সব ডিভাইসে**, কম্পিউটারেও। যাঁর কুইক লক নেই তাঁর কাছে চায় না।

কোড: [bigstep.py](../../apps/accounts/bigstep.py) (তালিকা ও নিয়ম), [pin.js](../../static/js/pin.js), [partials/pin.html](../../templates/partials/pin.html), `views_lock.pin_view`। টেস্ট: `apps/accounts/tests/test_big_steps.py`।

## কোন কাজগুলো

একটাই তালিকা, `bigstep.BIG`: কার্ড, মার্চেন্ট, ওয়ালেট মোছা; Recently deleted খালি করা; "My data" নামানো ও ফেরানো; পুরো backup নামানো, ফেরানো, মোছা; Productivity ও খামারের export; user যোগ বা বদল।

**নতুন বড় কাজ যোগ করতে** `BIG`-এ একটি লাইন দিন (URL-এর নাম, কেন, method)। server আর পাতা দুটোই এখান থেকে নেয়।

## নিয়ম

- **সিদ্ধান্ত server-এর** (`QuickLockMiddleware.process_view`)। JavaScript শুধু পাঠানোর আগে পাতার উপরেই PIN চায়, তাই form-এ যা লেখা বা বাছা হয়েছে তা থাকে।
- script না থাকলে server `/accounts/pin/` পাতায় পাঠায়, তারপর কাজটি আরেকবার করতে হয়।
- "Delete this?" প্রশ্নটি আগে, PIN পরে।
- ঠিক PIN চলে `SecuritySettings.pin_minutes` মিনিট (শুরুতে ৫; ০ = প্রতিবার)।
- ভুল PIN কুইক লকের সঙ্গে একসঙ্গে গোনা হয়; `limit_pin` বার হলে ডিভাইস সাইন আউট।
- আঙুলের ছাপ চালু থাকলে PIN-এর বদলে চলে ([passkey](passkeys.md), `purpose=big`)।
- XHR/htmx পায় ৪২৮। নেটওয়ার্ক ছাড়া রাখা entry পায় `why: fix`, আর তার receipt মোছে, তাই পরে আবার পাঠানো যায়।
