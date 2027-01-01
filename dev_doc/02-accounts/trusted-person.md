# ভরসার মানুষ (Trusted person)

মালিক অসুস্থ হলে বা আরও খারাপ কিছু হলে তাঁর বেছে নেওয়া একজন **শুধু দেখতে** পারেন: কার কাছে পাওনা, কার কাছে দেনা, কার্ডের বিল, টাকা কোথায়, আর ["আমার কিছু হলে" কাগজ](if-something-happens.md)। মালিকের হাতে বারণ করার জন্য কিছু দিন থাকে।

কোড: [trusted.py](../../apps/accounts/trusted.py) (নিয়ম), [views_trusted.py](../../apps/accounts/views_trusted.py), template `accounts/trusted/`, ইমেইল `accounts/email/trusted.*`। টেস্ট: `apps/accounts/tests/test_trusted.py`।

## যেভাবে চলে

1. মালিক নাম, ইমেইল, ভাষা, কী কী দেখবেন (`PARTS`), একটি নোট আর দুটি সময় ঠিক করেন। "Is it you?" লাগে। মানুষটি ইমেইলে লিংক পান।
2. মালিক `quiet_days` (শুরুতে ৩০) দিন অ্যাপ না খুললে তবেই মানুষটি চাইতে পারেন।
3. মালিক সঙ্গে সঙ্গে ইমেইল, ঘণ্টা আর Home-এ খবর পান; আবার মাঝপথে আর শেষ দিনে। ইমেইলের "Don't allow" সাইন ইন ছাড়াই কাজ করে।
4. `wait_days` (শুরুতে ৭) দিনে উত্তর না এলে পাতা খোলে, `SecuritySettings.trusted_look_days` দিনের জন্য।

অবস্থা (`trusted.state`): `idle`, `asked`, `held` (দিন শেষ, কিন্তু মালিক ফিরেছেন: তিনিই উত্তর দেবেন), `open`, `refused` (৩০ দিন আর চাওয়া যায় না, `REST_DAYS`)।

## মহড়া (practice run)

মালিক "Send a practice run" চাপলে মানুষটি ইমেইলে লিংক পান, আর পুরোটা একবার করে দেখেন: কোড, চাওয়া, অপেক্ষা (এক চাপে পার), তারপর বানানো নাম আর টাকার পাতা (`trusted.practice_parts`)। শেষ করলে মালিক ঘণ্টায় খবর পান, তালিকায় তারিখ থাকে।

- **আসল কিছু খোলে না,** মালিককে কিছু জিজ্ঞেস করা হয় না, কোনো দিন গোনা হয় না, `trusted.state` বদলায় না।
- শুধু কোডের ইমেইলটা আসল, কারণ সেটা চেনাই মহড়ার আসল কাজ।
- কোন ধাপে আছেন তা session-এ (`PRACTICE`)। তারিখ: `practice_sent_at`, `practiced_at`।
- **শেষ না করলে মনে করায়:** পাঠানোর `ServerSettings.practice_remind_days` (শুরুতে ৭, ০ = কখনো না) দিন পরেও শেষ না হলে (`trusted.unfinished`) মালিক ঘণ্টায় খবর পান, আর তাঁর তালিকায় এক চাপের "Send it again" আসে। আবার পাঠালে দিন নতুন করে গোনা হয়। একবার শেষ করলে, বা সত্যিকারের চাওয়া চললে, আর বলে না। Key: `practice-late:<pk>:<দিন>`।
- মানুষটি নিজের পাতা থেকেও ("Try a practice run") শুরু করতে পারেন।

## নিরাপত্তা — বদলাবেন না

- মানুষটি কখনো সাইন ইন পান না, কিছু বদলাতে পারেন না। কার্ডের নম্বর, পাসওয়ার্ড, PIN দেখায় না।
- শুধু লিংকে কিছু খোলে না: প্রতি browser-এ ইমেইলে আসা ৬ সংখ্যার কোড লাগে (২ ঘণ্টা চলে)।
- ইমেইল বদলালে বা "Send the link again" দিলে নতুন লিংক হয়, পুরোনোটা বন্ধ।
- মালিককে ইমেইল পাঠানো না গেলে দিন গোনা শুরুই হয় না। মালিকের ইমেইল না থাকলে নিজে থেকে কখনো খোলে না।
- **শেষ দিনের মনে করানো না গেলে খোলে না।** server বন্ধ থেকে দিন পেরিয়ে গেলে আগে মনে করানো যায়, তারপর আরও এক দিন সময় থাকে।
- চাওয়ার পরে মালিক একবারও অ্যাপ খুললে নিজে থেকে খোলে না।
- "Don't allow" লিংকের GET-এ কিছু বদলায় না, পাতার বোতাম লাগে (mail অ্যাপ নিজে লিংক খোলে)।
- পাতায় `Referrer-Policy: same-origin`। **`no-referrer` দেবেন না:** browser তখন `Origin: null` পাঠায়, আর Django-র CSRF সব form আটকে দেয়।
- মালিক পাতা খোলার খবর পান; পরের দেখাগুলো [ইতিহাসে](security-history.md) থাকে।

## "মালিক ব্যবহার করছেন" মানে

`UserProfile.used_at` (`signins.mark_used`): হাতে খোলা পাতা (`Sec-Fetch-User`) বা কিছু পাঠানো। নিজে নিজে reload বা আগেভাগে আনা পাতা গোনা হয় না। ঘণ্টায় একবার লেখা হয়।

## ডেটা, কাজ ও URL

- `TrustedPerson`: জনপ্রতি সর্বোচ্চ ৩ জন (`MOST`)। "My data" backup-এ যায় না (লিংকের key থাকে), ফেরালেও আগেরটা যেমন ছিল থাকে। পুরো সিস্টেমের backup-এ যায়।
- worker: `trusted.run_due` ([ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)) মনে করানো আর খোলার কাজ করে। worker না থাকলে মানুষটি নিজের পাতা খুললে একই কাজ হয় (`trusted.catch_up`)।
- admin পুরো feature বন্ধ করতে পারেন: `SecuritySettings.trusted_people`। তখন কোনো লিংক খোলে না, দিনও শেষ হয় না।
- মালিকের: `/accounts/account/trusted/…` (`trusted_people`, `trusted_add`, `trusted_edit`, `trusted_preview`, `trusted_answer`, `trusted_send`, `trusted_practice_send`, `trusted_remove`)।
- মানুষটির: `/accounts/trusted/<key>/`; মহড়া: `/accounts/trusted/<key>/practice/`; মালিকের বারণ: `/accounts/trusted/<stop_key>/stop/`।

[সমিতির](../03-personal-finance/samity.md) টাকা ও বাকি কিস্তিও এই পাতায় আর পরিবারের কাগজে আসে।
