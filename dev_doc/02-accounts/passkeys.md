# আঙুলের ছাপ বা মুখ দিয়ে সাইন ইন (passkey)

ফোন বা কম্পিউটারের নিজের আঙুলের ছাপ, মুখ বা screen lock দিয়ে এক ছোঁয়ায় সাইন ইন। পাসওয়ার্ড আর কোড, দুটোর কাজই একসঙ্গে করে; নকল ওয়েবসাইট এটি চুরি করতে পারে না।

কোড: [passkeys.py](../../apps/accounts/passkeys.py) (নিয়ম, `fido2` library), [views_passkey.py](../../apps/accounts/views_passkey.py), [passkey.js](../../static/js/passkey.js)। টেস্ট: `apps/accounts/tests/test_passkeys.py` (software দিয়ে বানানো আঙুলের ছাপের যন্ত্র, আসল key ও signature)।

## domain নাম লাগবেই

Browser এটি শুধু **https + domain নামে** (বা `localhost`-এ) দেয়, IP ঠিকানায় নয়। তাই নাম না থাকলে কোথাও বোতাম দেখায় না; Account পাতা কারণটা বলে, আর admin-কে "Site address"-এ পাঠায়।

নাম বসানো (বিস্তারিত: [VPS-এ চালানো](../07-platform/vps-setup.md)):

1. একটি নাম নিন (কেনা, বা বিনামূল্যের `yourname.duckdns.org`)।
2. তার A record-এ server-এর IP দিন। Account → Email & background jobs → Site address-এ মিলিয়ে দেখুন ([site_name.py](../../apps/core/site_name.py))।
3. server-এ: `bash deploy/domain.sh নাম`।

**নাম ভেবে নিন:** passkey যে নামে বানানো, শুধু সেখানেই চলে। নাম বদলালে সবাইকে আবার সেট করতে হবে।

## নিয়ম

- ব্যবহার পাঁচ জায়গায় (`purpose`): `login`, `open` ([কুইক লক](quick-lock.md) খোলা), `fresh` ("Is it you?"), `big` ([বড় কাজের আগে](pin-before-big-actions.md)), `add`।
- প্রশ্ন session-এ থাকে, একবার ও ৫ মিনিট চলে। আঙুল/PIN যাচাই বাধ্যতামূলক (`user verification`)।
- যোগ করতে "Is it you?" লাগে, আর মালিককে ইমেইল যায় ("This wasn't me" বোতামসহ)। জনপ্রতি সর্বোচ্চ ১০টি।
- `count` পেছনে গেলে (নকল key) নেওয়া হয় না।
- admin বন্ধ করতে পারেন: `SecuritySettings.passkeys`। বন্ধ থাকলে আগেরগুলোও কাজ করে না, তবে মোছে না।
- পাসওয়ার্ড থেকেই যায়; passkey হারালে পাসওয়ার্ড দিয়ে ঢুকে সরিয়ে দিন।

## ডেটা ও URL

`Passkey`: `user`, `name`, `site`, `key_id`, `data` (public key), `count`, `device`, `created_at`, `last_used_at`। গোপন অংশ ফোনেই থাকে, server-এ কখনো আসে না।

`/accounts/`: `passkey_ask`, `passkey_done` (JSON), `passkey_remove`।
