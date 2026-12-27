# অপব্যবহার ঠেকানোর সীমা (rate limits)

কোড: [core/ratelimit.py](../../apps/core/ratelimit.py) · admin পাতা: `/accounts/account/email-and-jobs/#limits` ("Limits against misuse")

কেউ পাসওয়ার্ড আন্দাজ করলে, robot দুর্বল জায়গা খুঁজলে (`/wp-admin`, `/.env`, `/boaform/…`), পাতার ঢল নামলে বা কেউ বাটন চেপে অনেক ইমেইল পাঠালে অ্যাপ "অপেক্ষা করুন" বলে। প্রতিটি সংখ্যা admin-এর (`ServerSettings.limit_*`), কোডে বাঁধা কোনো সংখ্যা নেই।

## কোন সীমা

| ঘর (`ServerSettings`) | মানে | শুরুতে | কোথায় দেখা হয় |
|---|---|---|---|
| `limit_login_pair` | এক জায়গা থেকে এক অ্যাকাউন্টে ভুল পাসওয়ার্ড | ৫ | `accounts/forms.py` `login_failed` / `login_locked` |
| `limit_login_account` | যেকোনো জায়গা থেকে এক অ্যাকাউন্টে (ছড়ানো আক্রমণ) | ২০ | ঐ |
| `limit_login_place` | এক জায়গা থেকে যেকোনো অ্যাকাউন্টে | ৫০ | ঐ |
| `limit_login_minutes` | তারপর সাইন ইন কত মিনিট বন্ধ (প্রতিটি ভুলে আবার শুরু) | ১৫ | ঐ; দুই-ধাপের রাউন্ডেও |
| `limit_two_step` | ভুল দুই-ধাপের কোড, তারপর আবার পাসওয়ার্ড থেকে | ৫ | `twofactor.max_tries()` |
| `limit_pin` | ভুল [কুইক লক](../02-accounts/quick-lock.md) PIN, তারপর ডিভাইস সাইন আউট | ৫ | `quicklock.tries_allowed()` |
| `limit_code_mail` | এক অ্যাকাউন্টে ঘণ্টায় ইমেইলে সাইন ইনের কোড | ৫ | `twofactor.send_code` |
| `limit_signup` | এক জায়গা থেকে ঘণ্টায় নতুন অ্যাকাউন্ট | ৫ | `forms.signup_limited` |
| `limit_reset` | এক ঠিকানায় ঘণ্টায় পাসওয়ার্ড রিসেটের ইমেইল | ৩ | `ThrottledPasswordResetForm` |
| `limit_reset_place` | এক জায়গা থেকে ঘণ্টায় রিসেটের অনুরোধ (যত ঠিকানাই হোক) | ১০ | ঐ |
| `limit_visitor` | সাইন ইন ছাড়া এক জায়গা থেকে মিনিটে পাতা (০ = সীমা নেই) | ১২০ | `RateLimitMiddleware` |
| `limit_person` | সাইন ইন করা একজনের মিনিটে পাতা (admin কখনো না; ০ = সীমা নেই) | ০ | ঐ |
| `limit_missing` | ১০ মিনিটে এত না-থাকা পাতা (404) চাইলে জায়গাটি বন্ধ (০ = কখনো না) | ২০ | ঐ |
| `limit_shut_minutes` | বন্ধ কতক্ষণ | ৬০ | ঐ |
| `limit_mail` | একজন ঘণ্টায় বাটন চেপে কত ইমেইল পাঠাতে পারেন | ২০ | `ratelimit.mail_blocked` |
| `limit_skip_ips` | এই ঠিকানা/range কখনো পাতা বা বন্ধের সীমায় পড়ে না (ভুল পাসওয়ার্ড তবুও গোনা) | — | `ratelimit.trusted` |

- **দুই-ধাপের রাউন্ড:** ভুল কোড ফুরালে আবার পাসওয়ার্ড দিয়ে শুরু করা যায়; এমন **৩ রাউন্ড** (`twofactor.ROUNDS`) হলে অ্যাকাউন্টের সাইন ইনই `limit_login_minutes` বন্ধ ("Too many wrong codes for this account…")। আগে পাসওয়ার্ড জানা কেউ অসীমবার কোড আন্দাজ করতে পারত।
- **বাটনের ইমেইল:** "Email a reminder now", "Email the statement" (merchant), কার্ডের "Send one now", মাসিক কার্ড সারাংশ, Upcoming-এর মনে করানো, কাজের "Your day" পরীক্ষা, Productivity-র progress ইমেইল। সময় ধরে যাওয়া ইমেইল গোনা হয় না।

## পাতার সীমা (`RateLimitMiddleware`, `AuthenticationMiddleware`-এর ঠিক পরে)

- **কখনো সীমা নয়:** `/static/`, `/media/`, `/api/` (status API-র নিজের সীমা `status_rate`), আর **সার্ভারের নিজের** অনুরোধ — nginx সবসময় `X-Real-IP` পাঠায়, তাই `X-Real-IP` ছাড়া loopback ঠিকানা মানে সার্ভারের ভেতর থেকে (health check, admin-এর curl)। test client-ও তাই (127.0.0.1)।
- সাইন ইন ছাড়া: জায়গা (`X-Real-IP`) ধরে মিনিটে গোনা; সাইন ইন করা: মানুষ ধরে (চালু থাকলে)।
- উত্তরে **429** আর `Retry-After`, ছোট একটি পাতা ([templates/429.html](../../templates/429.html)) যাতে ডেটাবেস লাগে না — বাংলা/ইংরেজি, আলো/অন্ধকার।
- **না-থাকা পাতা:** শুধু সাইন ইন ছাড়া, বিশ্বস্ত নয় এমন জায়গার 404 গোনা হয়। সীমা পার হলে জায়গাটি `limit_shut_minutes` বন্ধ ("This address is paused for a while")। ব্রাউজার নিজে যা চায় তা 404 নয়: `/favicon.ico` (অ্যাপের icon-এ redirect) আর `/robots.txt` ("Disallow: /" — ব্যক্তিগত টাকার অ্যাপ সার্চে আসবে না), দুটোই [core/pwa.py](../../apps/core/pwa.py)।
- limit পড়া না গেলে (ডেটাবেস বন্ধ) কাউকে আটকায় না।

## কোথায় গোনা হয়

- cache-এ (live-এ Redis, সব gunicorn worker মিলে এক)। পাতা আর ইমেইল fixed window: `rl:<scope>:<id>:<window-এর নম্বর>`; Redis হলে `incr` (TTL ঠিক থাকে), নইলে get + set।
- সাইন ইনের গোনা আগের মতো sliding: প্রতিটি ভুলে `cache.set(…, limit_login_minutes)` — ফাইল cache-এর `incr` সময় ৫ মিনিটে নামিয়ে দিত।
- admin-এর সংখ্যা ৩০ সেকেন্ড cache-এ (`ratelimit.conf()`, প্রতি পাতায় লাগে); admin সেভ করলে `ratelimit.forget()` — নতুন সংখ্যা সঙ্গে সঙ্গে।
- **কী আটকানো হলো:** `ratelimit.note()` শেষ ৩০টি মনে রাখে (৭ দিন, `ratelimit:events`)। admin পাতায় "Stopped lately" আর "Shut out now" (প্রতিটির পাশে "Let in now" → `ratelimit.let_in`), উপরে "Limits against misuse" টাইল। প্রতিটি log-এও যায় (`rate limit …`)।

## চিরতরে আটকানো (২৪ ডিসেম্বর ২০২৬)

- **বারবার ফিরে আসা ঠিকানা:** প্রতিটি shut-out `ratelimit.strike(ip)` দিয়ে গোনা হয় — cache-এ `ratelimit:strikes` (ঠিকানা → সময়ের তালিকা, শুধু শেষ ৭ দিন, নতুন ১০০টি ঠিকানা)। admin-এর `limit_block_after` বার (Never offer / ২ / ৩ / ৫ / ১০ বার এক সপ্তাহে; default ৩) হলে:
  - `#limits` কার্ডের উপরে হলুদ বাক্স "This address keeps coming back" — ঠিকানা, এই সপ্তাহে কতবার, শেষবার কবে; বাটন **"Block for good"** (`action=block_ip`, নিশ্চিত করতে বলে) আর **"Not now"** (`forgive_ip` → `ratelimit.forgive`: ওই ঠিকানার গোনা মুছে যায়; আবার বারবার এলে আবার দেখাবে)।
  - "Shut out now"-এর প্রতিটি লাইনেও "Block for good"।
  - "Stopped lately"-তে `again` ঘটনা ("… shut out 2 times this week — offered for blocking")।
  - admin-এর ঘণ্টায় notification (`Kind.APP`, key `block-offer:<ip>`): "An address keeps getting shut out", লিংক `#limits`। আটকানো বা "Not now" হলে তালিকা খালি হয়, notification পড়া হয়ে যায়।
  - "Never limit these addresses"-এ থাকা বা আগেই আটকানো ঠিকানা দেখানো হয় না।
- **আটকানো তালিকা:** `ServerSettings.limit_block_ips` (TextField, প্রতি লাইনে একটি ঠিকানা বা রেঞ্জ, যেমন `198.51.100.0/24`)। admin ফর্মের "Blocked for good" অংশে হাতে লেখা যায়; `ratelimit.block_list` গুছিয়ে রাখে (একই ঠিকানা একবার), ভুল লাইন হলে ফর্ম বলে দেয়।
  - তালিকার প্রতিটির পাশে "Unblock" (`unblock_ip`), আর আজ কতগুলো পাতা ফেরানো হলো (`turned_away_today`, `rl:blocked:all:<দিন>`)।
  - `ratelimit.block(ip)` আটকালে ওই ঠিকানার shut-out ও গোনাও মুছে দেয়।
- **৩০ দিনের জন্য আটকানো** ("Block for 30 days", `BLOCK_DAYS`): robot-এর ঠিকানা পরে অন্য কারও হয়ে যেতে পারে, তাই।
  - `ServerSettings.limit_block_until` (JSON): `{তালিকার লাইন: শেষ দিন}`। এখানে না থাকলে চিরতরে। মূল তালিকা `limit_block_ips`-ই থাকে।
  - শেষ দিন পেরোলে সঙ্গে সঙ্গে আর আটকায় না (`lines_now` তারিখ দেখে), worker-এর অপেক্ষা লাগে না। তালিকা থেকে লাইনটি মোছে দৈনিক upkeep (`drop_ended`)।
  - admin পাতার তালিকায় পাশে শেষ দিন দেখায় (`block_rows`)।
- **middleware:** আটকানো ঠিকানা **সব পাতায়** (`/api/`-সহ; শুধু `/static/` ও `/media/` বাদ) **403** পায় — একই ছোট পাতা `429.html` (`blocked=True`): "This address can't open this site"। সার্ভারের নিজের অনুরোধ আর "Never limit these addresses" কখনো আটকায় না (দুটোতেই থাকলে "never limit" জেতে)।
- **নিজেকে আটকানো যায় না:** admin এখন যে ঠিকানা থেকে পাতা খুলেছেন (`client_ip`), সেটি "Block for good" বা তালিকায় দিলে ফর্ম মানা করে।

## Test

- [core/tests/test_ratelimit.py](../../apps/core/tests/test_ratelimit.py): মিনিটে পাতা ও 429, সীমা নেই, সার্ভার ও বিশ্বস্ত ঠিকানা, সাইন ইন করা মানুষ আর admin, স্ক্যানার বন্ধ ও "Let in now", favicon/robots, admin-এর সংখ্যায় ভুল পাসওয়ার্ড, এক জায়গা থেকে রিসেট, signup, দুই-ধাপের তিন রাউন্ড, বাটনের ইমেইল, admin পাতায় সব সংখ্যা।
- [core/tests/test_block_for_good.py](../../apps/core/tests/test_block_for_good.py): সপ্তাহে গোনা, admin-এর সংখ্যায় প্রস্তাব (বন্ধ / বিশ্বস্ত / আগেই আটকানো হলে নয়), স্ক্যানার দুবার বন্ধ হলে প্রস্তাব, 403 সব পাতায়, never-limit জেতে, block/unblock, admin পাতার বাটন, "Not now", নিজের ঠিকানা আটকানো যায় না, তালিকা গোছানো, ঘণ্টার notification, ৩০ দিন পরে নিজে খুলে যাওয়া।
- test runner ([config/test_runner.py](../../config/test_runner.py)) প্রতিটি test-এর আগে locmem cache খালি করে, তাই গোনা এক test থেকে আরেকটিতে যায় না।

## সতর্কতা

- robot-রা সার্ভারের খালি IP বা বানানো নামে (`Host`) এলে Django 400 দেয়। আগে প্রতিটিতে log-এ পুরো traceback আসত, আসল ভুল চাপা পড়ত; এখন `django.security.DisallowedHost` log হয় না ([config/settings/logs.py](../../config/settings/logs.py))।

- আটকানোর গোনা cache-এ থাকে: Redis মুছে গেলে (restart-এ নয়, flush হলে) গোনা আবার শূন্য থেকে শুরু। আটকানো তালিকা ডেটাবেসে, তাই সেটা থাকে।
- live-এ nginx-এর নিজের `limit_req` নেই; সব সীমা অ্যাপে (admin বদলাতে পারেন)। খুব বড় ঢল এলে nginx-এ একটি সীমা যোগ করার কথা [backlog](../backlog.md)-এ আছে।
- `limit_skip_ips`-এ নিজের ঠিকানা দিলে নিজের ভুল পাসওয়ার্ড তবুও গোনা হয় — সেটা ইচ্ছাকৃত।
