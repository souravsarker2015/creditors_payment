# অ্যাপ বন্ধ থাকলেও ফোনে notification (Web Push)

বানানো হয়েছে ২৫ ডিসেম্বর ২০২৬। কোড: [push.py](../../apps/notifications/push.py), [bell.js](../../static/js/bell.js), [pwa.py](../../apps/core/pwa.py)-র service worker। package: `pywebpush` (`requirements/base.txt`)।

ঘণ্টায় যা আসে, FinTrack পুরো বন্ধ থাকলেও ফোন বা কম্পিউটারে তা দেখায়। **শুধু worker চালু থাকলে** (`push.offered`); নাহলে পাতায় এর অংশটাই আসে না।

## যেভাবে চলে

1. Notifications পাতায় মানুষ নিজের ডিভাইসে চালু করেন। ব্রাউজার একটা ঠিকানা আর দুটো চাবি দেয় → `PushDevice`।
2. worker প্রতি মিনিটে (`jobs._due_jobs` → "phone notifications" → `push.run_due`) নতুন, না-পড়া notification খোঁজে।
3. প্রতিটা লেখা সেই ডিভাইসের চাবিতে encrypt করে Google/Mozilla/Apple/Microsoft-এর push সার্ভিসে দেওয়া হয়। সার্ভিস লেখা পড়তে পারে না।

iPhone-এ আগে অ্যাপটা Home Screen-এ যোগ করতে হয় (Apple-এর নিয়ম)।

## কী যায়

- শেষ ২৪ ঘণ্টার (`FRESH`) না-পড়া, আর ডিভাইস যোগ করার **পরের** notification।
- শুরুতে শুধু `warn` ও `critical`; চাইলে সব (`UserProfile.push_everything`)।
- lock screen-এ বিষয় লুকানো যায় (`push_details` বন্ধ): তখন শুধু "Something in FinTrack needs you"।
- টাকার অঙ্কের জায়গায় ৳••• দেখানো যায় (`hide_amounts_out`, [টাকার অঙ্ক লুকানো](../02-accounts/hide-amounts.md))।
- একসাথে ৩টার (`ONE_BY_ONE`) বেশি হলে একটাই যায়।
- **রাতে চুপ থাকার সময়** কিছু যায় না, সময় শেষ হলে যায়। admin চাইলে `critical` রাতেও যায় (`push_quiet_critical`)।
- **ডলারের শেষ ঘণ্টা** (১ ঘ, ৩০ মি, ১৫ মি): ইমেইলের সাথে সাথেই, ঘণ্টার জন্য অপেক্ষা না করে ([ডলার অংশ](../04-cards/dollar-part.md))।

পাঠানোর আগে `pushed_at` দাবি করা হয়, তাই একই খবর দুবার যায় না।

## ডেটা

| কোথায় | কী |
|---|---|
| `PushDevice` | `user`, `endpoint`, `p256dh`, `auth`, `name` ("Chrome on Android"), `last_ok_at`, `failing_since`, `sign_in_device` (কোন device-এর সাইন ইন)। জনপ্রতি সর্বোচ্চ ১০টা, বেশি হলে পুরোনোটা যায় |
| `Notification.pushed_at` | worker দেখে নিয়েছে (পাঠানো হোক বা না হোক) |
| `ServerSettings` | `push_on` (চালু), `push_quiet_critical`, `push_key` (encrypt করা), `push_public` |
| `UserProfile` | `push_everything`, `push_details`, `hide_amounts_out` |

migration: `notifications/0003_push`, `accounts/0023_push`। ডিভাইসের ঠিকানা এই সাইটের চাবি ছাড়া অচল, তাই "My data"-তে যায় না; পুরো সিস্টেমের backup-এ যায়।

## URL

| URL | কাজ |
|---|---|
| POST `/notifications/push/` (`notifications_push`) | এই ডিভাইস চালু; `off=1` দিলে বন্ধ |
| POST `/notifications/push/test/` | নিজের ডিভাইসে পরীক্ষা পাঠায়, worker দিয়ে |
| POST `/notifications/push/<pk>/remove/` | তালিকা থেকে একটা ডিভাইস বাদ |

## নিরাপত্তা

- ঠিকানা ব্রাউজার থেকে আসে, তাই শুধু `SERVICES`-এর host আর `https` মানা হয়; নাহলে সার্ভারকে দিয়ে অন্য কোথাও request পাঠানো যেত।
- এক ফোনে দুজন sign in করলে ডিভাইস শেষের জনের। sign out করলে ব্রাউজার subscription তুলে নেয়। অন্য device থেকে sign out করালে server নিজে তার `PushDevice` মোছে (`signins._quiet`)।
- log-এ শুধু সার্ভিসের নাম যায়, ঠিকানা বা লেখা নয়।
- push সার্ভিসকে জানানো হয় শুধু সাইটের ঠিকানা, কোনো ইমেইল নয়।

## ভুল হলে

- 404 বা 410 (অ্যাপ মোছা, অনুমতি তোলা): ডিভাইস মুছে যায়। অন্য ভুল ১৪ দিন চললেও।
- `SECRET_KEY` বদলালে নতুন চাবি হয়। ডিভাইসে অ্যাপ একবার খুললেই `bell.js` নিজে আবার যোগ করে।

## Test

[test_push.py](../../apps/notifications/tests/test_push.py)। test কখনো আসল সার্ভিসে যায় না (`push._post` বদলে দেওয়া)।
