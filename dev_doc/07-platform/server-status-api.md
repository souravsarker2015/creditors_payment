# সার্ভারের অবস্থা ও status API

Admin-এর পাতা **Account & security → Email & background jobs → Server status** (`server_settings#status`)। সার্ভার এই মুহূর্তে কেমন আছে তা এখানে দেখায়। চাইলে একই তথ্য একটা ছোট API দিয়ে monitoring অ্যাপ, ফোনের widget বা script থেকেও জানা যায়।

কোড: [core/server_status.py](../../apps/core/server_status.py)। শুধু superuser।

## পাতায় যা দেখায়

- **Tile:** "All well" অথবা "N things to look at", সঙ্গে "Memory x% · disk y%" আর API চালু কিনা।
- **সতর্কতা** (`_warnings`), যেমন: ডিস্ক বা মেমরি admin-এর সীমা ছাড়িয়েছে; ডেটাবেস, cache বা Redis সাড়া দিচ্ছে না; সুইচ চালু অথচ worker থেমে আছে; সাপ্তাহিক backup দেরি করছে; শেষ পরীক্ষায় backup থেকে সব ফেরেনি; `DEBUG` চালু।
- **মিটার:** মেমরি আর ডিস্ক। admin-এর সীমায় পৌঁছালে লাল, তার ১৫% নিচ থেকে হলুদ।
- **তথ্য:** চালু আছে কতক্ষণ; চাপ (১, ৫, ১৫ মিনিট, কয়টা CPU); ডেটাবেস (কত ms, কত বড়, কয়টা connection); cache; Redis (কত MB, কয়টা কাজ অপেক্ষায়); অ্যাপের version (`.git` থেকে); কয়টা অ্যাকাউন্ট, এ সপ্তাহে কয়জন সক্রিয়।

## API

| URL | নাম | কী |
|---|---|---|
| `GET /api/status/` | `api_status` | সব তথ্য JSON-এ। token লাগে (`Authorization: Bearer <token>` বা `X-Status-Token`), অথবা সাইন ইন করা superuser। |
| `GET /api/health/` (HEAD-ও) | `api_health` | শুধু ঠিক আছে কিনা: `{"ok", "database", "cache", "worker": "ok"/"stopped"/"off"}`। ঠিক থাকলে 200, ডেটাবেস বা cache বন্ধ থাকলে 503। admin চাইলে token ছাড়াই খোলা (uptime monitor-এর জন্য)। |

`_gate`-এর ক্রম:

1. সুইচ বন্ধ → **404**, যেন এমন কিছু নেই।
2. এক address থেকে মিনিটে `status_rate`-এর বেশি → **429**। গোনা হয় cache-এ: `status-api:{ip}:{মিনিট}`।
3. token নেই বা ভুল, আর superuser-ও নন → **401**।
4. `status_ips` দেওয়া থাকলে, তার বাইরের address → **403** (superuser-এর বেলায় নয়)।

উত্তরে `Cache-Control: no-store` থাকে (`never_cache`)। শুধু GET চলে, অন্য কিছু পাঠালে 405।

### JSON-এ কী থাকে (`snapshot()`)

`time`, `timezone`, `app` (version, django, debug), `server` (uptime, load, cpus, memory, disk, process_mb, python), `database`, `cache`, `redis` (না থাকলে `null`), `jobs` (switch, worker_alive, in_background, শেষ tick, health ping), `backups` (`trial`: [শেষ পরীক্ষা](backup-trial.md) কবে, ঠিক ছিল কি না; সাপ্তাহিক, আর `regular_email`: কত ঘণ্টা পরপর, শেষ কবে গেল/দেখা হলো, দেরি কিনা), `usage` (কতজন, কোন টেবিলে কত সারি), `ai` (এ মাসের token), `email.set_up`, `door` ([সার্ভারের দরজা](server-door.md): কত চেষ্টা, কত ঠিকানা আটকানো; ঠিকানা কখনো নয়), `warnings`, `ok`।

- প্রতিটি অংশ আলাদা `try`-তে চলে। একটা ভাঙলে সেখানে `{"error": "<class>"}` বসে, বাকিগুলো ঠিকই আসে।
- **কখনো থাকে না:** কোনো গোপন তথ্য (key, পাসওয়ার্ড, token), কারও টাকার হিসাব, ইমেইল ঠিকানা। test-এ এটা যাচাই করা হয়।

## Token

- `new_token`: `fts_` + `secrets.token_urlsafe(32)`। ডেটাবেসে থাকে শুধু SHA-256 (`status_token_hash`), শেষ কয়েকটা অক্ষর (`status_token_hint`) আর কখন বানানো (`status_token_at`)।
- token **একবারই দেখানো হয়**: session-এর `status_token_once` থেকে বের করে পাতায় দেখায়, পাশে Copy বোতাম। পাতা আবার খুললে আর দেখায় না।
- মেলানো হয় `hmac.compare_digest` দিয়ে।
- সুইচ প্রথমবার চালু করলে, token না থাকলে নিজে থেকেই একটা বানায়। "Make a new token" দিলে পুরোনোটা সঙ্গে সঙ্গে অচল (`data-confirm`)। "Remove the token" (`status_token_forget`, `data-confirm`) দিলে শুধু সাইন ইন করা admin দেখতে পারেন।

## Admin-এর সেটিং (`ServerSettings`, ফর্ম `StatusApiForm`, `action=status`)

| field | ডিফল্ট | কী |
|---|---|---|
| `status_api_on` | বন্ধ | API চালু/বন্ধ |
| `status_ips` | ফাঁকা | কোন address থেকে আসা যাবে, কমা বা স্পেস দিয়ে; `/24`-এর মতো পরিসরও চলে। `parse_ips` দিয়ে যাচাই হয়, ভুল হলে বার্তা দেখায়; সেভের সময় সাজিয়ে লেখা হয় ("a, b/24")। |
| `status_health_open` | চালু | `/api/health/` token ছাড়া খোলা কিনা |
| `status_rate` | ৩০ | এক address থেকে মিনিটে কয়টা প্রশ্ন (১০/৩০/৬০/১২০) |
| `status_disk_warn`, `status_memory_warn` | ৯০% | কতটা ভরলে সতর্কতা (৭০/৮০/৮৫/৯০/৯৫%) |

migration `accounts/0015_notifications_and_status_api` (RunPython নেই)। `ServerSettings` `SITE_WIDE`, তাই "My data"-তে যায় না।

## HTTPS সার্টিফিকেট ([core/cert.py](../../apps/core/cert.py), ২৫ ডিসেম্বর ২০২৬)

সার্টিফিকেট নিজে নবায়ন হয় (certbot)। সেটা থেমে গেলে সাইট বন্ধ হওয়ার আগে কেউ টের পায় না, তাই অ্যাপ ঘণ্টায় একবার web server-কে তার সার্টিফিকেট জিজ্ঞেস করে (cache ৫৫ মিনিট; আগে বাইরের ঠিকানা, না পেলে `127.0.0.1`)।

- **সীমা দিনে নয়, মেয়াদের ভাগে:** IP ঠিকানার সার্টিফিকেট মাত্র ৬ দিনের, নামেরটা ৯০ দিনের। `ServerSettings.status_cert_warn` (Never, ১০, ২৫, ৩৩, ৪৫%; সাধারণ ২৫%), migration `accounts/0022`।
- সীমার নিচে বা মেয়াদ শেষ হলে: superuser-দের ঘণ্টায় (`cert:`), পাতার সতর্কতায়, আর JSON-এ `certificate` (`ends`, `left_pct`, `expired`, `low`)।
- সাইট https না হলে বা জিজ্ঞেস করা না গেলে কিছু দেখায় না।
- Test: [test_cert.py](../../apps/core/tests/test_cert.py)।

## Admin-দের ঘণ্টায়

ডিস্ক বা মেমরি সীমা ছাড়ালে superuser-রা ঘণ্টায় notification পান (`notifications.services._for_admins` → `server_status.room(s)`)। সপ্তাহে একবার করে আসে: key `disk-full:{YYYY-Www}` / `memory-high:{…}`। অবস্থা ঠিক হয়ে গেলে না-পড়াটা নিজে থেকেই পড়া হয়ে যায়। দেখুন [Notification](notifications.md)।

## কোন IP ধরা হয়

`client_ip` (core) প্রথমে `X-Real-IP` দেখে। nginx সেটা আগে পাঠাত না, ফলে live সাইটে সবাইকে 127.0.0.1 মনে হতো, আর যে কেউ header বানিয়ে পাঠাতে পারত। এখন দুটো nginx conf-এই আছে `proxy_set_header X-Real-IP $remote_addr;`, যা ব্রাউজারের পাঠানো মান মুছে আসল address বসায়। **conf বদলালে সার্ভারে হাতে install করতে হয়** — দেখুন [VPS](vps-setup.md)।

## ব্যবহারের উদাহরণ

```bash
curl -H "Authorization: Bearer fts_…" https://<server>/api/status/
```

- Uptime Kuma / UptimeRobot / Better Stack: `https://<server>/api/health/`-কে "HTTP 200" হিসেবে দেখতে দিন।
- এটা আর [বাইরের health check](email-and-background-jobs.md#বাইরের-health-check) আলাদা জিনিস। health check-এ worker নিজে বাইরে খবর পাঠায় (push), আর এখানে বাইরের সার্ভিস এসে জিজ্ঞেস করে (pull)।

## Test

[core/tests/test_server_status.py](../../apps/core/tests/test_server_status.py): বন্ধ থাকলে 404; token লাগে, ভুল token; IP-এর তালিকা; শুধু hash রাখা; উত্তরে গোপন কিছু নেই; প্রশ্নের সীমা (admin-এর সংখ্যা মানা হয়); health খোলা নাকি token দিয়ে; সাইন ইন করা admin; সতর্কতা (admin-এর সীমা); ডিস্ক ভরলে admin-এর ঘণ্টায়, সপ্তাহে একবার, ঠিক হলে পড়া; admin পাতা: token একবার দেখানো, ভুল address, token মোছা, notification-এর সেটিং, সাধারণ ব্যবহারকারী পারেন না।
