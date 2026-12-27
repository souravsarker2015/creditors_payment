# কুইক লক (Quick lock)

কয়েক মিনিট দূরে থাকলে ছোট একটি PIN চায়, যাতে খোলা ফোন হাতে পেলেও কেউ টাকার হিসাব না দেখে। প্রত্যেকে নিজে চালু করেন: Account & security → Quick lock।

কোড: [quicklock.py](../../apps/accounts/quicklock.py) (নিয়ম), [views_lock.py](../../apps/accounts/views_lock.py), [middleware.py](../../apps/accounts/middleware.py)-র `QuickLockMiddleware`, [lock.js](../../static/js/lock.js), [lock.html](../../templates/partials/lock.html), [lock_head.html](../../templates/partials/lock_head.html)। টেস্ট: `apps/accounts/tests/test_quick_lock.py`।

## নিয়ম

- **সিদ্ধান্ত server-এর।** সময় পার হলে ওই সাইন ইন PIN ছাড়া কোনো পাতাই পায় না; JavaScript বন্ধ করেও এড়ানো যায় না। সময় = ঠিক করা মিনিট + ৬০ সেকেন্ড (`GRACE`), কারণ পাতা ছোঁয়ার খবর ৪০ সেকেন্ডে একবার পাঠায়।
- **"ব্যবহার" মানে হাতের কাজ:** পাতা খোলা, htmx, বা পাতার পাঠানো খবর (`/accounts/lock/here/`)। ঘণ্টার নিজে নিজে খোঁজ বা আগেভাগে আনা (prefetch, warm) গোনা হয় না।
- **লেখা হারায় না।** পাতা নিজের জায়গায় থেকেই ঢেকে যায়, PIN দিলে আগের লেখা থেকেই চলে। অন্য tab-ও একসঙ্গে লক হয় ও খোলে।
- **PIN:** ৪–৬ সংখ্যা, বাংলা অঙ্কও চলে। 1111, 1234, 2580 ধরনের সহজগুলো নেওয়া হয় না।
- **কোথায়:** শুধু ফোন ও ট্যাবলেট (শুরুতে), বা সব ডিভাইস। ঠিক হয় **সাইন ইনের সময়ের** user agent দেখে, তাই ফোনে "Desktop site" দিলে লক উঠে যায় না।
- **ভুল PIN:** admin-এর `limit_pin` বার (শুরুতে ৫) হলে ডিভাইসটি সাইন আউট হয়, রাখা পাতা মোছে, মালিক ইমেইল পান। PIN ভুলে গেলেও পাসওয়ার্ড দিয়ে সাইন ইন করলেই খোলে।
- **নেটওয়ার্ক ছাড়া:** রাখা পাতাও লক হয়। PIN ফোনেই মেলানো হয় (PBKDF2, ৩ লাখ ধাপ), ৫ বার ভুল হলে ইন্টারনেট লাগে।
- **লক থাকা অবস্থায়:**
  - পাতা → PIN-এর পাতায় (`next`-সহ); XHR, htmx, prefetch → ৪২৩।
  - নেটওয়ার্ক ছাড়া রাখা entry → `{"why": "busy"}`, PIN-এর পরে যায়।
  - অন্য অ্যাপ থেকে Share → নেওয়া হয় (আবার চাওয়া যায় না), তবে পাতা ঢাকা থাকে।
- একই PIN [বড় কাজের আগেও](pin-before-big-actions.md) চায় (`QuickLock.big`), কম্পিউটারেও।
- লক চালু, বদল বা বন্ধ করতে ["Is it you?"](two-step-sign-in.md) লাগে।

## ডেটা

| কোথায় | কী |
|---|---|
| `QuickLock` (জনপ্রতি একটি; আছে = চালু) | `pin` (`SECRET_KEY` মেশানো hash), `digits`, `after` (মিনিট), `where`, `big` |
| `SignIn` | `hand_at` (শেষ ছোঁয়া), `locked_at`, `pin_tries` |
| ফোনের `localStorage["ft-lock"]` | কোন সাইন ইন, সময়, শেষ ছোঁয়া, offline যাচাইয়ের hash। সাইন আউটে মোছে |

- অন্য `SECRET_KEY`-র server-এ PIN পড়া যায় না। তখন লক বন্ধ ধরা হয়, নতুন PIN দিতে হয়।
- "My data" backup-এ যায় না; পুরো সিস্টেমের backup-এ টেবিল হিসেবে থাকে।

## URL (`/accounts/`)

| নাম | কাজ |
|---|---|
| `quick_lock` | চালু, বদল, বন্ধ |
| `quick_lock_page` | লকের পাতা |
| `pin_page` | বড় কাজের আগে PIN |
| `quick_lock_open`, `quick_lock_now`, `quick_lock_here` | PIN মেলানো, এখনই লক, "কেউ ব্যবহার করছে" |

## সীমাবদ্ধতা

- ফোনের নিজের lock screen-এ notification-এ টাকার অঙ্ক দেখা যেতে পারে। কী দেখাবে তা [Notification](../07-platform/notifications.md)-এর সেটিংসে।
- এটি খোলা ফোন থেকে চোখ আড়াল করে; ফোন হারালে "Where you're signed in" থেকে সাইন আউট করুন।
