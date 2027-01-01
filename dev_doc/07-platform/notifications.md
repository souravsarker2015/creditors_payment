# Notification (উপরের বারের ঘণ্টা)

উপরের বারে একটা ঘণ্টা (bell), লাল ব্যাজে না-পড়া সংখ্যা (৯৯-এর বেশি হলে "99+")। চাপলে ছোট একটা panel খোলে: ডেস্কটপে বোতামের নিচে, ফোনে নিচ থেকে ওঠা sheet। পুরো তালিকা আছে **Notifications** পাতায় (`/notifications/`, নাম `notifications`)।

App: [apps/notifications/](../../apps/notifications/)। ব্যক্তিগত, ব্যবসা, productivity — তিন অংশের সব পাতাতেই ঘণ্টা দেখায় (`templates/base.html`)।

## কী কী জানায় (`Kind`)

| kind | কী | কোথা থেকে |
|---|---|---|
| `due` | ধার শোধ, টাকা আদায়, দোকানের বাকি, কিস্তি — তারিখের `notify_due_days` দিন আগে, আর তারিখ পার হলে | `overview.upcoming.forecast()` |
| `card` | কার্ডের বিলের শেষ তারিখ কাছে; নিয়মিত কেনাকাটা কার্ডে জায়গা না থাকায় লেখা যায়নি (`missed_on`); কার্ড সুস্থ ব্যবহারের সীমার বাইরে আর বিলের দিন `card_use_days`-এর মধ্যে ([healthy-use.md](../04-cards/healthy-use.md)); annual fee মওকুফের মনে করানো, পিছিয়ে থাকা আর সুখবর (`card-waive:`, স্তর `good`-সহ — [alerts-dates-waiver.md](../04-cards/alerts-dates-waiver.md)) | `forecast()`-এর `bill`, `CardRepeat.missed_on`, `cards.services.use_due` |
| `budget` | বাজেট সীমার কাছে (warn) বা ছাড়িয়ে গেছে (critical) | `budgets.services.statuses` |
| `short` | এ সপ্তাহের বাকি দিতে গিয়ে ওয়ালেটে টাকা কম পড়বে | `forecast().short` |
| `entered` | worker আপনার হয়ে যা লিখেছে: নিয়মিত আয়, নিয়মিত খরচ, কার্ডের নিয়মিত কেনাকাটা, auto-save। কার্ড থাকলে আয়ের খবরে চাপ দিলে ["কত টাকা কার্ডের জন্য?"](../04-cards/salary-to-plan.md) খোলে | `jobs.keep_records` |
| `goal` | সঞ্চয়ের লক্ষ্য পূরণ (auto-save থেমেছে) | `services.goal_reached` |
| `goal` (আরও) | লক্ষ্যের দিন পার (`goal-late:`), বা পরিকল্পনার চেয়ে পিছিয়ে (`goal-behind:`, মাসে একবার) | `sources.goals` |
| `card` (আরও) | কার্ডের অন্য সতর্কতা: limit পার, merchant-এর টাকা, পয়েন্টের মেয়াদ, ট্রায়াল, বাতিলের দিন, অভিযোগ, হারানো কার্ড, নতুন নম্বর, কার্ডের মেয়াদ, অটো-ডেবিটে টাকা কম (`sources.CARD_KEYS`) | `sources.cards` ← `cards.alerts.build` |
| `farm` | খামার: কিস্তি, নিয়মিত বিল ও পাওনা; কাগজের মেয়াদ; যন্ত্রের সার্ভিস; খাবার ও supplies কম; পুকুরের জরুরি বিষয় (পানি, মৃত্যু, lease); রাতে অক্সিজেন কমার ঝুঁকি | `sources.farm` |
| `work` | দেরি হওয়া কাজ, interview (আগের দিন ও সেদিন), চাকরির পরের ধাপ, offer-এর শেষ দিন (৩ দিন আগে), পরীক্ষা (৭ দিন ও ১ দিন আগে) | `sources.work` |
| `due` (আরও) | দেনাদার যেদিন দেবেন বলেছিলেন সেদিন, আর টাকা না এলে পরেও | `forecast()`-এর kind `said` — [একে একে মনে করানো](../03-personal-finance/remind-round.md) |
| `due` (আরও) | পাওনাদার বা দোকানকে আপনি যে দিন দিয়েছেন: `promise_eve_days` দিন আগে, ওই দিন, আর না দিলে পরেও; পরিবারের কেউ যেদিন দেবেন বলেছেন | `forecast()`-এর kind `mine` / `said` |
| `due` (আরও) | অনেক দিন ব্যালান্স মেলানো হয়নি | `sources.balances` — [ব্যালান্স মেলানো](../03-personal-finance/check-your-balances.md) |
| `due` (আরও) | গত মাসের গৃহস্থালির হিসাব পাঠানোর জন্য তৈরি | `sources.household` — [ঘরের সদস্য](../03-personal-finance/household.md) |
| `due` (আরও) | টাকা এসেছে: এই মাসে কাকে কত ফেরত দেবেন (`pay-day:`) | `sources.pay_day` — [কবে ঋণমুক্ত হবেন](../03-personal-finance/pay-back-plan.md) |
| `due` (আরও) | গত মাসে কত শোধ করলেন, ঋণমুক্তির দিন এগোল না পেছাল (`pay-month:`) | `sources.pay_month` |
| `due` (আরও) | নতুন দিনে রাজি হয়েছেন কি না (`agree:`) | `sources.agreed` |
| `due` (আরও) | কোনো জিনিসের ওয়ারেন্টি শেষ হচ্ছে (`warranty:`) | `sources.warranties` — [রসিদ ও ওয়ারেন্টি](../03-personal-finance/warranties.md) |
| `due` (আরও) | বড় খরচ কাছে, আর তার জন্য কত জমেছে (`big:`) | `sources.big_costs` — [বছরের বড় খরচ](../03-personal-finance/big-costs.md) |
| `due` (আরও) | আপনার চালানো সমিতিতে কেউ দেয়নি (`samity-run:`) | `sources.py` → `samity_run.bell` — [সমিতি](../03-personal-finance/samity.md) |
| `due` (আরও) | ধার দেওয়া জিনিস ফেরতের দিন, বা অনেক দিন হয়ে গেছে (`thing:`) | `sources.py` → `things.bell` — [ধার দেওয়া জিনিস](../03-personal-finance/things-lent.md) |
| `due` (আরও) | সমিতির কিস্তি বা আপনার পালা | `forecast()`-এর kind `samity` — [সমিতি](../03-personal-finance/samity.md) |
| `app` (আরও) | শুধু superuser: backup-এর পরীক্ষায় সব ফেরেনি (`trial:`), বা সব ঠিক (`trial-good:`) | `core.backup_trial` — [ব্যাকআপ কি সত্যিই ঠিক আছে](backup-trial.md) |
| `due` (আরও) | আপনার যাকাতের দিন | `sources.zakat` — [যাকাত](../03-personal-finance/zakat.md) |
| `safety` (আরও) | ["আমার কিছু হলে" কাগজ](../02-accounts/if-something-happens.md) এক বছর না দেখা; [ভরসার মানুষের](../02-accounts/trusted-person.md) মহড়া শেষ হয়নি | `sources.family` |
| `safety` | নতুন device-এ সাইন ইন হয়েছে ("Was it you?"), স্তর `critical` | `accounts.signins._tell_owner` — [নিরাপত্তার ইমেইল](../02-accounts/security-alerts.md); `accounts.trusted._tell_owner` — [ভরসার মানুষ](../02-accounts/trusted-person.md) দেখতে চাইলে বা দেখলে |
| `app` | শুধু superuser: worker থেমে গেছে; সাপ্তাহিক backup ইমেইল দেরি করছে; সার্ভারের ডিস্ক বা মেমরি admin-এর সীমা ছাড়িয়েছে (সপ্তাহে একবার); গত এক দিনে কোনো ইমেইল যায়নি (`mail-failed:<দিন>` — কতটি, শেষটির বিষয়, কাকে, কী ভুল; লিংক `server_settings#recent`; আর ভুল না থাকলে নিজে থেকে পড়া হয়ে যায়) | `services._for_admins`, `server_status.room` |

### বাকি উৎস ([sources.py](../../apps/notifications/sources.py), ২৪ ডিসেম্বর ২০২৬)

- প্রতিটি ফাংশন `[(kind, level, title, body, url, key)]` ফেরায়। key-এর শুরু: `card:`, `farm:`, `work:`, `goal-late:`, `goal-behind:`, `zakat:`, `sheet-check:`, `practice-late:`, `household:`, `balances:` — সবগুলো `CHECK_PREFIXES`-এ, তাই আর সত্যি না থাকলে নিজে পড়া হয়।
- **কার্ড:** যা ঘণ্টা নিজের ভাষায় বলে (বিল, জায়গা না থাকা কেনাকাটা, সুস্থ সীমা, ফি মওকুফ) আর pay plan-এর ধাপ বাদ, যাতে এক কথা দুবার না আসে।
- **খামার:** শুধু যাঁর Business dashboard আছে, তাঁর প্রতিটি খামারের জন্য। **টাকার খবর শুধু `view_finance` অনুমতি থাকলে।** একাধিক খামার হলে লেখার আগে খামারের নাম। প্রতিটি খামারের প্রতিটি অংশ আলাদা `try`-তে। ৬০ দিনের (`FARM_BACK`) বেশি পুরোনো বিল আসে না। খাবার/supplies মাসে একবার, পুকুরের বিষয় সপ্তাহে একবার আবার বলে।
- **দেরি হওয়া কাজ:** সব মিলিয়ে একটাই লাইন; key-তে সবচেয়ে নতুন দেরি হওয়া কাজ, তাই নতুন কোনো কাজ দেরি হলেই কেবল আবার আসে।
- **২৫ ডিসেম্বর ২০২৬-এ যোগ:**
  - কার্ড: ব্যাংকে ডলার সরানো বাকি (`card:usd:`), মাসের সীমা বা ডলার কোটা **পার হলে** (শুধু `:over`/`:full`, "কাছে" নয়), সব শোধের পর আবার দেনা (`card:guard:`), নবায়ন (`renew:`), বিরতি শেষ (`back:`), WhatsApp-এ পাঠানোর হিসাব (`wastmt:`)।
  - Work (`sources._plans`): প্রস্তুতির পরীক্ষা (`work:prep:`), দিন পেরোনো লক্ষ্য (`work:goal:`), শেষ হওয়া sprint (`work:sprint:`), দেরি হওয়া roadmap (`work:roadmap:`, সব মিলিয়ে এক লাইন)।
  - Admin: HTTPS সার্টিফিকেট (`cert:`) — [সার্ভারের অবস্থা](server-status-api.md)।
- **লেখা হালনাগাদ:** না-পড়া কোনো notification-এর key একই অথচ কথা বদলে গেলে ("2 tasks are late" → একটা), নতুন না এনে সেটার লেখাই বদলায়।
- migration `notifications/0002_farm_and_work` (নতুন kind)।

মাত্রা (`Level`): `info`, `good` (সবুজ), `warn` (হলুদ), `critical` (লাল) — সারির বাঁ পাশের রং আর আইকনে দেখায়, শুধু রঙে নয়।

## ডেটা: `Notification` ([notifications/models.py](../../apps/notifications/models.py))

| field | কী |
|---|---|
| `user` (FK, `related_name="notifications"`) | কার |
| `kind`, `level` | উপরের তালিকা |
| `title` (২০০), `body` (৪০০), `url` (৩০০) | কী লেখা, চাপলে কোথায় যাবে |
| `key` (১৫০, ফাঁকা হতে পারে) | একই জিনিস দুবার না আসার চাবি। `UniqueConstraint(user, key)`, শর্ত `key != ""` |
| `created_at`, `read_at` | কখন এলো; কখন পড়া হলো (`null` = না-পড়া) |

- index: `(user, read_at)` আর `(user, -created_at)`।
- `UserProfile.notify_off` (JSON list): কোন kind-গুলো এই মানুষ চান না।
- migration: `notifications/0001_initial`, `accounts/0015_notifications_and_status_api`। RunPython নেই, backup upgrader লাগে না।
- Backup coverage: `Notification` সবার নিজের ডেটা, তাই "My data" আর পুরো backup দুটোতেই যায়।

### key-এর নিয়ম

- `due:{url}:{তারিখ}` / `late:{url}:{তারিখ}` — একই কিস্তি আগে "due" হিসেবে, তারিখ পেরোলে আবার "late" হিসেবে একবার আসে।
- `short:{তারিখ}`, `budget-over:{pk}:{YYYY-MM}`, `budget-warn:{pk}:{YYYY-MM}`, `repeat-miss:{pk}:{তারিখ}`, `card-use:{card}:{বিলের দিন}`, `worker:…`, `block-offer:<ip>` (এখন আটকানো বা "Not now" হলে নিজে পড়া হয়), `backup-late:…`, `disk-full:{YYYY-Www}`, `memory-high:{YYYY-Www}`।
- `add()` আগে key আছে কিনা দেখে, তারপর `bulk_create(ignore_conflicts=True)` (দুটো check একসাথে চললেও একটাই থাকে)। নতুন হলে `True` ফেরায়।
- **নিজে থেকে পড়া হয়ে যাওয়া:** check-এর key (`CHECK_PREFIXES`) দিয়ে আসা কোনো না-পড়া notification যদি এখন আর সত্যি না থাকে (যেমন টাকা শোধ হয়ে গেছে, বাজেট নতুন মাসে), পরের check সেটাকে পড়া ধরে নেয়। তাই ঘণ্টার সংখ্যা সবসময় এখনকার অবস্থা বলে।

## কে check করে

- **Worker চালু থাকলে** (`jobs.background()`): `tick` ঘণ্টায় একবার `scan_all(today)` চালায় — সবার জন্য, অ্যাপ খোলা থাক বা না থাক। admin `notify_on` বন্ধ করলে চলে না।
- **Worker না থাকলে** (`jobs.pages_do_it()`): `NotificationMiddleware` প্রতি মানুষের প্রতি ঘণ্টার প্রথম পাতার (২০০, HTML, GET; HTMX/prefetch/warm নয়) **উত্তর পাঠানোর পরে** (`response._resource_closers`, কার্ডের সতর্কতার মতো) `scan(user)` চালায়। `once_an_hour("notify-scan:{pk}:{তারিখ}:{ঘণ্টা}")`। কোনো পাতা অপেক্ষা করে না।
- `scan()` প্রতিটি অংশ (due, budgets, card misses, admin) আলাদা `try`-তে চালায়: একটা ভাঙলে বাকিরা চলে। লেখা হয় সেই মানুষের ভাষায় (`translation.override`)।
- **পুরোনো মোছা:** `prune()` — `notify_keep_days`-এর চেয়ে পুরোনো সব (পড়া হোক বা না হোক)। worker থাকলে দৈনিক `upkeep`-এ সবার জন্য; না থাকলে পাতার ঘণ্টার check-এ শুধু সেই মানুষের (`prune(user=…)`)। কোনো দেনা অনেক দিন দেরিতে থাকলে পুরোনো "late" মুছে যাওয়ার পর পরের check আবার একটা আনে — এটা ইচ্ছাকৃত, আবার মনে করানো।

## পাতা ও URL ([notifications/views.py](../../apps/notifications/views.py))

| URL | নাম | কী |
|---|---|---|
| `/notifications/` | `notifications` | পুরো তালিকা: All / Unread, kind-এর chip (প্রতিটিতে না-পড়া সংখ্যা), দিন অনুযায়ী ভাগ (Today, Yesterday, তারিখ), ৩০টা করে পাতা (infinite scroll) |
| `/notifications/panel/` | `notifications_panel` | ঘণ্টার panel-এর HTML (সর্বশেষ ৮টা) |
| `/notifications/count/` | `notifications_count` | JSON `{unread, latest}`; `?after=<id>` দিলে নতুনগুলোর `new: [{id, title, body, open}]` |
| `/notifications/<pk>/` | `notification_open` | পড়া করে তার `url`-এ পাঠায় (নিরাপদ redirect; বাইরের ঠিকানা হলে তালিকায়) |
| `/notifications/<pk>/read/` (POST) | `notification_read` | পড়া ⇄ না-পড়া; XHR হলে JSON |
| `/notifications/read-all/` (POST) | `notifications_read_all` | সব পড়া (`kind` দিলে শুধু সেটা) |
| `/notifications/clear/` (POST) | `notifications_clear` | পড়াগুলো মুছে ফেলে (`data-confirm`) |
| `/notifications/settings/` (POST) | `notifications_settings` | "Choose what you get": কোন kind চান। বন্ধ করা kind-এর না-পড়াগুলো পড়া হয়ে যায়। `app` শুধু superuser দেখেন |

- POST/প্যারামিটার ছাড়া URL-গুলো `offline.SKIP_NAMES`-এ আছে।
- `context_processors.bell` প্রতিটি পাতায় `bell = {unread, poll}` দেয়; `notify_on` বন্ধ থাকলে `None`, তখন ঘণ্টাই দেখায় না।
- খালি অবস্থা: "You're all caught up" আর কী কী এখানে আসবে তার ছোট ব্যাখ্যা। ফিল্টারে কিছু না মিললে আলাদা বার্তা।

### একই রকমগুলো এক লাইনে ([groups.py](../../apps/notifications/groups.py), ২৯ ডিসেম্বর ২০২৬)

- key-এর প্রথম শব্দ মিললে (`late`, `signin`, `card:back`…) কয়েকটা মিলে এক লাইন ("7 are late"), চাপলে খোলে; পড়া আর না-পড়া আলাদা দলে। একটাই হলে সাধারণ সারি। কিছু জমা রাখা হয় না, তাই প্রতিটা আলাদা করেই পড়া বা মোছা যায়; "Mark all of these as read" শুধু সেই দলের (`ids`)।
- panel-এ তিন ভাগ: "Needs you" (`critical`), "New", "Seen before"।
- **লাল সংখ্যা শুধু জরুরি কিছু না-পড়া থাকলে।** নইলে ধূসর (`data-calm`)। `notifications_count` তাই `urgent`-ও ফেরায়।
- নতুন ধরনের key যোগ করলে `_title`-এ তার বহুবচনের লাইন দিন; না দিলে "…, and 3 more like it"।

## ঘণ্টার JavaScript ([static/js/bell.js](../../static/js/bell.js))

- template: [partials/bell.html](../../templates/partials/bell.html) (বোতাম, `popovertarget="ntf"`), [notifications/_popover.html](../../apps/notifications/templates/notifications/_popover.html) (`popover` dialog)।
- খুললে `notifications_panel` লোড করে। "Mark all read" POST করে (`X-CSRFToken`), ব্যাজ শূন্য করে।
- পাতা দেখা অবস্থায় (`visibilityState`) প্রতি `notify_poll` সেকেন্ডে `notifications_count` জিজ্ঞেস করে। ০ = শুধু পাতা খুললে। ট্যাব লুকানো থাকলে জিজ্ঞেস করে না।
- অ্যাপ হিসেবে install থাকলে আইকনে সংখ্যা (`navigator.setAppBadge`)। শর্টকাট **Alt+B**।
- **"Show them on this device too"**: ব্রাউজারের অনুমতি নিয়ে ফোন/কম্পিউটারে pop-up, প্রতিটি ডিভাইসে আলাদা। worker চালু থাকলে **অ্যাপ পুরো বন্ধ থাকলেও** আসে (২৫ ডিসেম্বর ২০২৬): [Web Push](phone-push.md)। worker না থাকলে শুধু অ্যাপ কোথাও খোলা থাকলে (`localStorage ft-bell-device`)।

## Admin (`ServerSettings`, পাতা `server_settings#notify`)

| field | ডিফল্ট | কী |
|---|---|---|
| `notify_on` | চালু | পুরো সাইটে notification |
| `notify_due_days` | ৩ | কত দিন আগে দেওয়া-পাওয়ার কথা জানাবে (১/২/৩/৫/৭) |
| `notify_keep_days` | ৬০ | কত দিন রাখা হবে (১৪ … ৩৬৫) |
| `notify_poll` | ৬০ | পাতা খোলা থাকলে কত সেকেন্ড পরপর দেখবে (০/৩০/৬০/১২০/৩০০) |
| `digest_on` | চালু | সকালের ইমেইল (নিচে), সবার জন্য |
| `digest_hour` | ০৮:০০ | কখন |
| `month_email_on` | চালু | মাসের শুরুতে গত মাসের হিসাব ইমেইলে, সবার জন্য |
| `sheet_check_months` | 12 | "আমার কিছু হলে" কাগজ কত মাস না দেখলে জিজ্ঞেস করবে (০ = কখনো না) |
| `practice_remind_days` | 7 | মহড়া শেষ না হলে কত দিন পরে জানাবে (০ = কখনো না) |
| `promise_eve_days` | 1 | আপনি কাউকে দিন দিলে তার কত দিন আগে মনে করাবে (০ = শুধু ওই দিন) |
| `on_time_days` | 10 | মাস শেষের কত দিনের মধ্যে পরিবারের কেউ দিলে সময়মতো ([কে সময়মতো দেন](../03-personal-finance/who-pays-on-time.md)) |
| `room_days` | 14 | ধার বা শোধের সময় সামনের কত দিনের দেনা হিসাবে ধরবে ([টাকা থাকবে কি](../03-personal-finance/is-the-money-there.md)) |
| `balance_check_days` | 30 | কেউ ওয়ালেট ও কার্ড আসলের সাথে না মেলালে কত দিন পরে মনে করাবে (০ = কখনো না) ([ব্যালান্স মেলানো](../03-personal-finance/check-your-balances.md)) |
| `pay_day_days` | 5 | টাকা আসার পর কত দিন বলবে এই মাসে কাকে কত ফেরত দেবেন (০ = কখনো না) ([কবে ঋণমুক্ত হবেন](../03-personal-finance/pay-back-plan.md)) |
| `pay_month_days` | 7 | মাসের শুরুতে কত দিন বলবে গত মাসে কথামতো শোধ হলো কি না (০ = কখনো না) |
| `agree_days` | 3 | সময় চাওয়ার কত দিন পর জিজ্ঞেস করবে রাজি হয়েছেন কি না (০ = কখনো না) |
| `warranty_days` | 30 | ওয়ারেন্টি শেষ হওয়ার কত দিন আগে জানাবে (০ = কখনো না) |
| `samity_run_days` | 1 | আপনার চালানো সমিতিতে জমার দিনের কত দিন পরে বাকিদের কথা বলবে (০ = কখনো না) |
| `lent_days` | 30 | ফেরতের দিন না লেখা জিনিসের কথা কত দিন পর পর মনে করাবে (০ = কখনো না) |
| `big_cost_days` | 14 | বড় খরচের কত দিন আগে জানাবে (০ = কখনো না) ([বছরের বড় খরচ](../03-personal-finance/big-costs.md)) |
| `year_page_days` | 10 | জানুয়ারির প্রথম কত দিন গত বছরের পাতার কথা জানাবে (০ = কখনো না) ([আপনার বছর](../03-personal-finance/your-year.md)) |
| `household_send_days` | 7 | মাসের প্রথম কত দিন গৃহস্থালির গত মাসের হিসাবের কথা মনে করাবে (০ = কখনো না) |
| `zakat_days` | 30, 7, 1 | যাকাতের দিনের কত দিন আগে জানাবে (দিনটি নিজে সবসময়) |
| `push_on` | চালু | অ্যাপ বন্ধ থাকলেও ডিভাইসে পাঠানো ([Web Push](phone-push.md)) |
| `push_quiet_critical` | বন্ধ | রাতে চুপ থাকার সময়েও "Needs you" যাবে কি না |

ফর্ম `NotifySettingsForm`, `action=notify`। tile-এ দেখায় কে check করছে (worker ঘণ্টায় / পাতা খুললে)।

## সকালের ইমেইল ([digest.py](../../apps/notifications/digest.py))

যেদিন কেউ FinTrack খোলেননি, সেদিন সকালে তাঁর ঘণ্টায় অপেক্ষমাণ জরুরিগুলো (না-পড়া `warn` / `critical`, নতুন আগে, বড়জোর ৮টি + "And 3 more in the bell") নিয়ে একটি ছোট ইমেইল। শুধু worker পাঠায় (`jobs._due_jobs` → "morning summary")।

- **কবে যায়:** `digest_hour`-এর পর; দিনে বড়জোর একবার (`UserProfile.digest_sent_at`); শুধু যখন শেষ ইমেইলের পরে অন্তত একটি **নতুন** এসেছে (একই পুরোনো খবর রোজ নয়, তবে নতুনের সঙ্গে পুরোনো না-পড়াগুলোও যায়); আজ অ্যাপ খুলে থাকলে (মধ্যরাতের পরে কোনো `SignIn.last_seen`) যায় না — ঘণ্টা তিনি দেখেছেন।
- **দুবার নয়:** যেগুলোর নিজের ইমেইল আছে সেগুলো বাদ (`left_out`) — সকালের টাকার মনে করানো চালু থাকলে `due` আর `short`, কার্ডের সতর্কতা ইমেইলে চালু থাকলে `card`, "Your day" ইমেইল চালু থাকলে `work`। ফলে বাজেট, admin-এর সতর্কতা ইত্যাদি এই ইমেইলেই প্রথম আসে।
- **প্রত্যেকের নিজের সুইচ:** `UserProfile.notify_email` (শুরুতে চালু) — Notifications পাতার "Choose what you get"-এ "Email me in the morning when something needs me"। শুধু admin চালু রাখলে আর worker চললে দেখায় (`_digest_state`); পাতায় না থাকলে সেভে বদলায় না (`digest_shown`)।
- প্রতিটি লাইনের লিংক `notification_open` — খুললেই পড়া হয়। ইমেইল তাঁর নিজের ভাষায় (`notifications/email/digest.html/.txt`); বিষয় "FinTrack: 2 things need you"।
- ইমেইল ব্যর্থ হলে `digest_sent_at` বদলায় না, পরের বার আবার চেষ্টা।
- একই জায়গায় আরও দুটি সুইচ: [মাসের নিরাপত্তার সারসংক্ষেপ](../02-accounts/monthly-security-summary.md) (`safety_shown`) আর [ইমেইল ও notification-এ টাকার অঙ্ক লুকানো](../02-accounts/hide-amounts.md) (`hide_shown`)।

## মাসের হিসাবের ইমেইলের সুইচ

"Choose what you get"-এ সকালের ইমেইলের পাশেই "how each month went" ইমেইলের সুইচ (`UserProfile.month_email`, শুরুতে চালু)। শুধু admin চালু রাখলে আর worker চললে দেখায়; পাতায় না থাকলে সেভে বদলায় না (`month_shown`)। ইমেইলটি: [মাস কেমন গেল](../03-personal-finance/upcoming-report-reminders.md#মাস-কেমন-গেল-ইমেইল)।

## Test

test-এ `server_status.room` সবসময় একটা শান্ত মান (`CALM`) দেয়, যাতে কোনো test এই মেশিনের ডিস্ক কতটা ভরা তার ওপর নির্ভর না করে।

[notifications/tests/test_notifications.py](../../apps/notifications/tests/test_notifications.py): add ও key; বন্ধ kind; সাইট বন্ধ; due/late/short/budget/card miss; পুরোনো সত্যি না থাকলে পড়া; একটা অংশ ভাঙলেও বাকিরা; ভাষা; পাতা, panel, count, open (নিরাপদ redirect), read/unread, read-all, clear, settings; অন্যের notification ছোঁয়া যায় না; worker থাকলে পাতা সরে দাঁড়ায়, ঘণ্টায় একবার; worker না থাকলে পাতার check পুরোনোগুলো মোছে (শুধু নিজের); worker-এর লেখা আয়/খরচ/কার্ড/auto-save-এর notification।

[notifications/tests/test_digest.py](../../apps/notifications/tests/test_digest.py): সকালের ইমেইল — জরুরিগুলো লিংকসহ, দিনে একবার ও শুধু নতুন, অ্যাপ খুললে নয়, পড়া ও অন্যেরগুলো নয়, অন্য ইমেইলের বিষয় বাদ, বাংলা, নিজের সুইচ, admin-এর ঘণ্টা ও বন্ধ, worker চালায়, পাতার সুইচ।

[notifications/tests/test_sources.py](../../apps/notifications/tests/test_sources.py): হারানো কার্ড, দেরি হওয়া কাজ এক লাইনে, interview/offer/পরীক্ষা, dashboard না থাকলে কিছু নয়, খামারের কাগজ/যন্ত্র/অক্সিজেন, টাকার খবর শুধু অনুমতিতে, এক অংশ ভাঙলে বাকিরা, লক্ষ্য, যাকাতের দিন, নতুন kind বন্ধ করা যায়।
