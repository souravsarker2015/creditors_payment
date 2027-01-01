# Offline, PWA, তাজা পাতা

## PWA ([pwa.py](../../apps/core/pwa.py))

- `manifest.webmanifest`, `/sw.js` (root scope), `/offline/`।
- পাতা সবসময় আগে network থেকে; ব্যর্থ বা ধীর হলে রাখা কপি। static ও CDN library cache হয়।
- `X-FT-Offline` চিহ্নিত পাতা ফোনে রাখা হয়।
- রাখা পাতার cache-এর নাম `ftpages-v3`। পাতার গঠন এমনভাবে বদলালে যে পুরোনো কপি আর চলে না, নম্বর বাড়ান (`pwa.py`-র `OLD_PAGES`, `offline.js`, `offline_settings.html`)।
- রাখা পাতাও [কুইক লক](../02-accounts/quick-lock.md)-এ ঢাকে, তাই প্রতিটি পাতায় (`/offline/`-এও) লকের বাক্স থাকে।
- service worker-এর `push` অংশ অ্যাপ বন্ধ থাকলেও notification দেখায় ([Web Push](phone-push.md)); sign out করলে সেই ফোনের subscription উঠে যায়।
- manifest-এর `share_target`: ফোনের অন্য অ্যাপ থেকে SMS, PDF বা লিংক নেওয়া ([ফোন থেকে Share](share-from-phone.md))।

## আগেভাগে পাতা রাখা (warm)

`offline.js` (`FT.offlineWarm`) পাতার তালিকা দেয়, service worker (`warm`) একটা একটা করে আনে। ছোট server আর মোবাইল ডেটার জন্য এই নিয়মগুলো রাখুন:

- **একবারে একটাই পালা।** চলার মধ্যে আরেকটা চাইলে `warm-busy` পায়। শুধু "Save everything now" (`asked`) আগেরটা থামিয়ে নিজে চলে।
- **ঠিক থাকা কপি আবার আনে না** (`stillFresh`): ভাষা একই, আর বয়স সীমার মধ্যে। "Save everything now"-এ কপিটা সর্বশেষ বদলের পরের কি না, তা-ও দেখে (`X-FT-Rev` = পাতা বানানোর সময়ের `ftv`)।
- শেষ হওয়ার খবর খোলা **সব** পাতায় যায় (`heard`), কারণ যে পাতা চেয়েছিল সেটা ততক্ষণে বন্ধ। আগে এই কারণেই একই পাতা বারবার আনা হতো।
- `ft-offline-run` (localStorage): কোনো পালা চলছে কি না, পাতা বদলালেও জানা যায় (৯০ সেকেন্ড সাড়া না পেলে বাতিল)।
- অনুরোধ যায় `priority: "low"`-তে; উত্তর আসতে যত সময় লাগে তত বিশ্রাম (০.১২–১.৫ সেকেন্ড); কেউ পাতা খুললে অপেক্ষা করে।
- sign out বা "Remove saved pages" (`forget`) করলে পালা থামে, পরে আসা পাতাও আর রাখা হয় না।

## Offline সেভ ([offline.py](../../apps/core/offline.py), [offline.js](../../static/js/offline.js))

| ঘর | কাজ |
|---|---|
| `_ft_key` | এককালীন key — একই key আবার এলে দ্বিতীয়বার সেভ হয় না, আগের উত্তরই ফেরে (`OfflineReceipt`, ৪৫ দিন) |
| `_ft_user` | কার session-এ লেখা — শেয়ার করা ফোনে অন্যের অ্যাকাউন্টে সেভ হয় না |
| `X-FT-Replay` | সারি থেকে পাঠানো: ছোট JSON উত্তর (saved / ঠিক করুন / sign in) |

সেভ হয় না offline-এ: `/accounts/`, `/admin/`, `/backup/`, My data, `/i18n/`। `/accounts/trusted/`-ও এর মধ্যে, তাই অন্যের হিসাব কোনো ফোনে থেকে যায় না।

কার্ড থাকলে "কার্ড হারিয়েছে?" পাতা (`/cards/lost/`) সবসময় ফোনে রাখা পাতাগুলোর মধ্যে থাকে: ব্যাংকের নম্বরটা ইন্টারনেট ছাড়াও পাওয়া চাই।

সেটিংস: `/core/offline/`।

## Freshness ([freshness.py](../../apps/core/freshness.py))

প্রতিটি পরিবর্তন `ftv` cookie বাড়ায়; পাতায় তার version ছাপা থাকে; পুরনো কপি দেখালে ব্রাউজার reload করে। যে POST কিছু দৃশ্যমান বদলায় না (যেমন Reader-এর ঘড়ি) সেগুলো "quiet" — নতুন এমন endpoint হলে সেখানে যোগ করুন।

## দ্রুত পাতা বদল

`base.html`-এ Speculation Rules ও View Transitions। **GET-এ কিছু বদলায় এমন link-এ `data-no-prefetch` দিন।**

## App icon shortcut ([launcher.py](../../apps/core/launcher.py))

`/core/shortcuts/` — সব অংশের tile; icon long-press-এর ৪টি shortcut ব্যবহারকারী বাছেন।
