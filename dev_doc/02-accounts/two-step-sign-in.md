# দুই ধাপের সাইন ইন (two-step / 2FA)

পাসওয়ার্ডের পরে আরেকটি কোড। প্রত্যেকে নিজে চালু বা বন্ধ করেন: Account & security → Two-step sign-in-এর সুইচ।

কোড: [twofactor.py](../../apps/accounts/twofactor.py) (নিয়ম), [totp.py](../../apps/accounts/totp.py) (অ্যাপের কোড, QR), [views.py](../../apps/accounts/views.py), [twostep.js](../../static/js/twostep.js)। টেস্ট: `apps/accounts/tests/test_two_step.py`, `test_security.py`।

## কোন উপায়টা কেন

| উপায় | কেমন | কখন |
|---|---|---|
| **Authenticator app** (`method="app"`) | সবচেয়ে ভালো: ইন্টারনেট ছাড়াই চলে, ইমেইল চুরি হলেও নিরাপদ। Google, Microsoft, Authy… সব চলে (TOTP, RFC 6238) | সবার জন্য |
| **ইমেইলে কোড** (`method="email"`) | অ্যাপ লাগে না। দুর্বলতা: password reset-ও একই ইমেইলে যায় | যিনি অ্যাপ চান না |
| **অ্যাপ + ইমেইল বিকল্প** (`email_backup=True`) | ফোন কাছে না থাকলে ইমেইলে কোড | নিজে চালু করলে |
| **Recovery code** | ১০টি, প্রতিটি একবার | ফোন হারালে |

[আঙুলের ছাপ বা মুখ](passkeys.md) দিয়ে সাইন ইন করলে পাসওয়ার্ড আর দ্বিতীয় ধাপ দুটোই হয়ে যায়; "Is it you?"-তেও চলে। সাইটের domain নাম লাগে।

## নিয়ম

- **অ্যাপের কোড:** ৬ সংখ্যা, ৩০ সেকেন্ড, ±১ ধাপ। ব্যবহৃত কোড আর চলে না, একসঙ্গে দুবার পাঠালেও একবারই গোনা হয়। বাংলা অঙ্কও (১২৩) চলে।
- **চালু করা:** QR (server-এ আঁকা, `segno`; বাইরের script নেই) → কোড → ১০টি recovery code। ফোনে QR-এর বদলে "Open in my authenticator app"। ফোনের ঘড়ি ভুল হলে (২০ মিনিট পর্যন্ত) কত মিনিট ভুল তা বলে।
- **ইমেইলের কোড:**
  - চালুর আগে একটি কোড পাঠিয়ে মিলিয়ে নেওয়া হয়, যাতে দরকারের দিন ইমেইল না-আসার সমস্যা না হয়।
  - session-এ শুধু hash থাকে। মেয়াদ admin-এর (`email_code_minutes`)। শেষ ৩টি কোড চলে (ধীর ইমেইলের জন্য); একটি ব্যবহার হলে সবগুলো বাতিল।
  - "Send again" ৪৫ সেকেন্ড পরে; ঘণ্টায় `limit_code_mail`টি।
  - worker দিয়ে নয়, সরাসরি পাঠানো হয় (`mailer.direct()`), যাতে না গেলে সঙ্গে সঙ্গে বলা যায়।
  - mail server না থাকলে এই উপায় দেখানোই হয় না (`mail_works`)।
- **"Is it you?"** (`_is_it_you`, `fresh`): সুরক্ষা বদলানোর আগে কোড লাগে (two-step বন্ধ থাকলে পাসওয়ার্ড), যদি শেষ ১৫ মিনিটে না দেওয়া হয়ে থাকে। বিশ্বস্ত device-এ সাইন ইন করলেও লাগে। তাই খোলা ফোন পেলেও কেউ নিজের অ্যাপ বা ইমেইল বসাতে পারে না।
- **বিশ্বস্ত device:** admin-এর `trust_days` দিন কোড চায় না (০ = সবসময় চায়)। পাসওয়ার্ড বদলালে বাকি সব device ভুলে যায়; যেটা থেকে বদলালেন সেটা থাকে।
- **ভুল কোড:** `limit_two_step` বার ভুল হলে আবার পাসওয়ার্ড থেকে, আর মালিককে ইমেইল ("কেউ আপনার পাসওয়ার্ড জানে")। এমন ৩ রাউন্ড (`ROUNDS`) হলে `limit_login_minutes` মিনিট বন্ধ। সাইন ইন করা অবস্থার পাতাগুলোতেও (`paused`) একই সংখ্যা।
- **পরামর্শ:** two-step চালু না থাকলে Home-এ একটি ছোট কার্ড; "Not now" দিলে ৩০ দিন চুপ (`UserProfile.two_step_later`)। Account পাতার উপরে "How safe is your account?" তালিকা (`checkup`)।

## Admin-এর হাতে

Account & security → Security settings (`SecuritySettings`):

| ঘর | কাজ | শুরুতে |
|---|---|---|
| `two_factor` | ঐচ্ছিক / admin-দের বাধ্যতামূলক / সবার বাধ্যতামূলক ([TwoFactorPolicyMiddleware](../../apps/accounts/middleware.py)) | ঐচ্ছিক |
| `email_codes` | ইমেইলে কোড নেওয়া যাবে কি না। বন্ধ করলেও যাঁর একমাত্র উপায় ইমেইল, তিনি আটকান না | হ্যাঁ |
| `trust_days` | বিশ্বস্ত device কত দিন | ৩০ |
| `email_code_minutes` | ইমেইলের কোড কত মিনিট | ১০ |
| `alert_days` | ["This wasn't me"](security-alerts.md) লিংক কত দিন চলে | ৭ |
| `pin_minutes` | [বড় কাজের আগে](pin-before-big-actions.md) PIN দিলে কত মিনিট চলে (০ = প্রতিবার) | ৫ |
| `history_days` | [নিরাপত্তার ইতিহাস](security-history.md) কত দিন থাকে | ৩৬৫ |
| `trusted_people`, `trusted_look_days` | [ভরসার মানুষ](trusted-person.md) বাছা যাবে কি না; খোলার পর কত দিন দেখা যায় | হ্যাঁ, ৩০ |
| `passkeys` | [আঙুলের ছাপে সাইন ইন](passkeys.md) করা যাবে কি না | হ্যাঁ |

ভুলের সীমা আর ঘণ্টায় কয়টা ইমেইল: [অপব্যবহার ঠেকানোর সীমা](../07-platform/rate-limits.md)।

## ডেটা

`TwoFactor`: `method`, `secret` (encrypted), `email_backup`, `enabled`, `last_step`, `recovery_codes` (শুধু hash), `generation` (বাড়ালে সব বিশ্বস্ত device বাতিল)।

`secret` SMTP পাসওয়ার্ডের মতো `SECRET_KEY` দিয়ে encrypted। আগের encrypted-না-করা key পড়া যায়, পরের ব্যবহারে নিজে encrypted হয়।

## URL (`/accounts/`)

| URL | কাজ |
|---|---|
| `login/code/` (`?use=app`, `email`, `recovery`) | দ্বিতীয় ধাপ |
| `account/two-step/` | অ্যাপ দিয়ে চালু, বা ইমেইল থেকে অ্যাপে যাওয়া |
| `account/two-step/email/`, `email/off/` | ইমেইলে কোড, বা অ্যাপের বিকল্প |
| `account/two-step/new-email/` | নতুন ইমেইল মিলিয়ে নেওয়া |
| `account/two-step/is-it-you/` | "Is it you?" |
| `account/two-step/send-code/` | সাইন ইন করা অবস্থায় ইমেইলে কোড |
| `account/two-step/recovery-codes/`, `forget-devices/`, `off/`, `not-now/` | নতুন recovery code, device ভোলা, বন্ধ, Home-এর কার্ড |

নতুন কোনো পাতার নাম `two_factor` দিয়ে শুরু করুন: offline কপিতে এগুলো যায় না ([offline.py](../../apps/core/offline.py))।

## আটকে গেলে

1. Recovery code।
2. ইমেইলে কোড (চালু থাকলে)।
3. আরেকজন admin: People & access → ব্যক্তি → "Reset two-step sign-in"।
4. Server-এ: `.venv/bin/python manage.py two_step_off <username>` (`DJANGO_SETTINGS_MODULE=config.settings.prod` দিয়ে)।

**Server বদলালে:** backup অন্য `SECRET_KEY`-র server-এ তুললে অ্যাপের key পড়া যায় না। সাইন ইনের পাতা তা বলে দেয়; recovery code বা ইমেইলের কোডে ঢুকে two-step বন্ধ করে আবার চালু করতে হয় (বাধ্যতামূলক হলেও তখন বন্ধ করা যায়)। একই `SECRET_KEY` রাখলে কিছুই করতে হয় না।
