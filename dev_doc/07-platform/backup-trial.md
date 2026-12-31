# ব্যাকআপ কি সত্যিই ঠিক আছে? (Backup trial)

৩১ ডিসেম্বর ২০২৬-এ বানানো। সপ্তাহে একবার সার্ভার সবচেয়ে নতুন backup-টা একটা **খালি পরীক্ষার জায়গায়** সত্যি সত্যি restore করে, আর প্রতিটা রেকর্ড ও ছবি ফাইলের সাথে মেলায়।

কোড: [core/backup_trial.py](../../apps/core/backup_trial.py), [config/settings/trial.py](../../config/settings/trial.py), command [backup_try](../../apps/core/management/commands/backup_try.py), [backup/_trial.html](../../templates/backup/_trial.html)।

## কীভাবে

1. `run()` সবচেয়ে নতুন backup বাছে (restore-এর আগের automatic কপি নয়)। কোনোটা না থাকলে শুধু পরীক্ষার জন্য একটা বানায়।
2. `manage.py backup_try --inside` **আলাদা process**-এ চলে, `config.settings.trial` দিয়ে: একটা temporary ফোল্ডারে নতুন SQLite ফাইল আর ছবির ফোল্ডার, সবচেয়ে কম priority-তে (`nice 19`)।
3. টেবিল এক ধাপে বানানো হয় (কয়েকশো migration চালালে অনেক সময় লাগে), তারপর অ্যাপের আসল `read_backup()` ও `restore_backup()` চলে।
4. `_differ`: ফাইলের প্রতিটা রেকর্ডের প্রতিটা ঘর মেলানো হয়। backup-এর পরে যোগ হওয়া ঘর দেখা হয় না। ছবির SHA-256 মেলানো হয়।
5. উত্তর `ServerSettings.trial_result`-এ; temporary ফোল্ডার মুছে যায়।

**আসল ডেটাবেসে হাত পড়ে না:** `inside()` শুধু `TRIAL_PLACE` আর SQLite হলে চলে, নইলে থেমে যায়। এক সময়ে একটাই চলে (`BUSY`), বড়জোর ১৫ মিনিট।

উত্তরে কারো রেকর্ড থাকে না: শুধু সংখ্যা, আর প্রতিটি admin-এর তিনটা যোগফল (আপনার দেনা, পাওনা, ওয়ালেট), যাতে নিজের টাকা চোখে মেলানো যায়।

## কখন

- `ServerSettings.trial_day` (শুরুতে শুক্রবার, ফাঁকা = বন্ধ), `trial_hour` (শুরুতে 05:00), `trial_tell` (ভালো হলেও জানাবে কি না)। সেটিং: `/accounts/account/email-and-jobs/#trial`।
- worker-এর tick সেটা **আলাদা task**-এ দেয় (`fintrack.backup_trial`), কারণ সাধারণ task ৪ মিনিটে থামানো হয়।
- worker না থাকলে প্রতি ঘণ্টার নির্ধারিত কাজ: `python manage.py backup_try --if-due`।
- "Try it now": Backup & restore পাতায় (`backup_try`, শুধু admin)।

## কী বলে

| `why` | মানে |
|---|---|
| (ok) | সব হুবহু ফিরেছে |
| `differs` | কিছু রেকর্ড বা ছবি বদলে ফিরেছে; কোন টেবিল তা লেখা থাকে |
| `refused` | ফাইলটা restore-ই নেয়নি, কারণসহ |
| `memory`, `slow`, `broke` | উত্তর পাওয়া যায়নি; লগে কারণ |

ভুল হলে সব admin-এর ঘণ্টায় (`trial:`), সেটিং যাই হোক। ভালো হলে শান্তভাবে একবার (`trial-good:`)। [status API](server-status-api.md)-তে `backups.trial`।

## টেস্ট

[test_backup_trial.py](../../apps/core/tests/test_backup_trial.py)
