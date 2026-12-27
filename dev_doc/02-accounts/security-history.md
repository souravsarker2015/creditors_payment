# নিরাপত্তার ইতিহাস (Security history)

কে কখন ঢুকেছে, ভুল পাসওয়ার্ড বা PIN, নিরাপত্তার কোন সেটিং বদলেছে, ডেটার কপি কখন নেওয়া হয়েছে — সব এক পাতায়। প্রত্যেকে শুধু নিজেরটা দেখেন।

কোড: [history.py](../../apps/accounts/history.py), `views.security_history_view`। টেস্ট: `apps/accounts/tests/test_history.py`।

## কী কী লেখা হয় (`EventKind`)

| ভাগ (chip) | ঘটনা |
|---|---|
| Sign-ins | সাইন ইন, কীভাবে (পাসওয়ার্ড, কোড, আঙুলের ছাপ), নতুন ডিভাইস কি না |
| Sign-outs | নিজে, অন্য ডিভাইস থেকে, সব জায়গা থেকে, বেশি ভুল PIN-এ |
| Wrong tries | ভুল পাসওয়ার্ড, কোড, PIN |
| Changes | পাসওয়ার্ড, ইমেইল, username, two-step, recovery code, passkey, কুইক লক, "This wasn't me" |
| Data | ডেটা ডাউনলোড, backup ফেরানো, [বড় কিছু মোছা](pin-before-big-actions.md) |
| Trusted person | [ভরসার মানুষ](trusted-person.md) যোগ, চাওয়া, অনুমতি, দেখা, মহড়া শেষ করা |

## নিয়ম

- লিখতে `history.add(request, user, kind, **data)`। লেখা না গেলেও মূল কাজ থামে না (log-এ যায়)।
- একই জায়গা থেকে এক ঘণ্টার একই ভুল চেষ্টা এক লাইনে, `count`-সহ।
- admin অন্যের হয়ে কিছু করলে `by`-তে admin-এর নাম থাকে।
- থাকে `SecuritySettings.history_days` দিন (শুরুতে ৩৬৫)। দৈনিক কাজটি পুরোনোগুলো মোছে।
- এই feature-এর আগের সাইন ইনগুলো `SignIn` থেকে আসে (`_before`), তাই পাতা শুরুতেই ফাঁকা নয়।
- পুরো backup ফেরালে ইতিহাসও ফেরে, আর ফেরানোর ঘটনাটি নতুন লাইন হয়।

## এক মাস, চার সংখ্যায়

পাতার উপরে মাসটির সাইন ইন, নতুন ডিভাইস, ভুল চেষ্টা আর ডেটার কপি; তীর দিয়ে আগের ও পরের মাস (`history.month`, `Month`)। প্রতিটি ঘরে চাপ দিলে শুধু সেগুলোই দেখায়। একই সংখ্যা মাসে একবার [ইমেইলে](monthly-security-summary.md) যায়।

## ডেটা ও URL

`SecurityEvent`: `user`, `kind`, `data` (JSON), `by`, `count`, `first_at`, `at`, `ip`, `user_agent`, `device`। "My data" backup-এ যায় না; পুরো সিস্টেমের backup-এ যায়।

`security_history` → `/accounts/account/history/?show=…&month=2026-12`, ৪০টি করে, নিচে নামলে আরও আসে।
