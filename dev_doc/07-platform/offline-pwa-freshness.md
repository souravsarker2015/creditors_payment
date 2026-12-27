# Offline, PWA, তাজা পাতা

## PWA ([pwa.py](../../apps/core/pwa.py))

- `manifest.webmanifest`, `/sw.js` (root scope), `/offline/`।
- পাতা সবসময় আগে network থেকে; ব্যর্থ বা ধীর হলে রাখা কপি। static ও CDN library cache হয়।
- `X-FT-Offline` চিহ্নিত পাতা ফোনে রাখা হয়।
- রাখা পাতার cache-এর নাম `ftpages-v3`। পাতার গঠন এমনভাবে বদলালে যে পুরোনো কপি আর চলে না, নম্বর বাড়ান (`pwa.py`-র `OLD_PAGES`, `offline.js`, `offline_settings.html`)।
- রাখা পাতাও [কুইক লক](../02-accounts/quick-lock.md)-এ ঢাকে, তাই প্রতিটি পাতায় (`/offline/`-এও) লকের বাক্স থাকে।
- service worker-এর `push` অংশ অ্যাপ বন্ধ থাকলেও notification দেখায় ([Web Push](phone-push.md)); sign out করলে সেই ফোনের subscription উঠে যায়।
- manifest-এর `share_target`: ফোনের অন্য অ্যাপ থেকে SMS, PDF বা লিংক নেওয়া ([ফোন থেকে Share](share-from-phone.md))।

## Offline সেভ ([offline.py](../../apps/core/offline.py), [offline.js](../../static/js/offline.js))

| ঘর | কাজ |
|---|---|
| `_ft_key` | এককালীন key — একই key আবার এলে দ্বিতীয়বার সেভ হয় না, আগের উত্তরই ফেরে (`OfflineReceipt`, ৪৫ দিন) |
| `_ft_user` | কার session-এ লেখা — শেয়ার করা ফোনে অন্যের অ্যাকাউন্টে সেভ হয় না |
| `X-FT-Replay` | সারি থেকে পাঠানো: ছোট JSON উত্তর (saved / ঠিক করুন / sign in) |

সেভ হয় না offline-এ: `/accounts/`, `/admin/`, `/backup/`, My data, `/i18n/`। `/accounts/trusted/`-ও এর মধ্যে, তাই অন্যের হিসাব কোনো ফোনে থেকে যায় না।

সেটিংস: `/core/offline/`।

## Freshness ([freshness.py](../../apps/core/freshness.py))

প্রতিটি পরিবর্তন `ftv` cookie বাড়ায়; পাতায় তার version ছাপা থাকে; পুরনো কপি দেখালে ব্রাউজার reload করে। যে POST কিছু দৃশ্যমান বদলায় না (যেমন Reader-এর ঘড়ি) সেগুলো "quiet" — নতুন এমন endpoint হলে সেখানে যোগ করুন।

## দ্রুত পাতা বদল

`base.html`-এ Speculation Rules ও View Transitions। **GET-এ কিছু বদলায় এমন link-এ `data-no-prefetch` দিন।**

## App icon shortcut ([launcher.py](../../apps/core/launcher.py))

`/core/shortcuts/` — সব অংশের tile; icon long-press-এর ৪টি shortcut ব্যবহারকারী বাছেন।
