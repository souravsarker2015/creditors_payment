# Backup, restore, import/export

> **নিয়ম: import/export কখনো ডেটা হারাবে না।** তিন অংশের (ব্যক্তিগত, ব্যবসা, productivity) backup, CSV ও import প্রতিটি টেবিল ও সংযোগ বহন করবে; coverage টেস্ট এবং আসল round trip দিয়ে প্রমাণ করতে হবে।

## চার ধরনের ফাইল

| ফাইল | কে | কী | restore |
|---|---|---|---|
| পুরো সিস্টেম (`/backup/`) | superuser | সব টেবিল + media | সব **প্রতিস্থাপন**, id অপরিবর্তিত |
| My data (`/core/my-data/`) | যে কেউ | নিজের ডেটা: CSV + restorable অংশ | নিজেরটুকু প্রতিস্থাপন, নতুন id |
| Work export (`/work/export/`) | productivity | tracker | **যোগ** করে ([ডক](../06-productivity/developer-and-data.md)) |
| Farm export | খামারের মালিক | CSV | restore নেই (পড়ার জন্য) |

## পুরো সিস্টেম ([backup.py](../../apps/core/backup.py))

`manifest.json` (টেবিলভিত্তিক সংখ্যা, migration, প্রতিটি ফাইলের SHA-256), `data.json`, `media/`।

restore-এর ধাপ:

1. ফাইল যাচাই: format, SHA-256, version, টেবিল ও সংখ্যা, অন্তত একটি সক্রিয় admin; unpack সীমা ২ GB; পথ নিরাপদ।
2. বর্তমান ডেটা `BACKUP_DIR`-এ `before-restore-…zip`।
3. এক transaction: মুছে load, constraint যাচাই, sequence reset, সংখ্যা মেলানো। অমিল হলে কিছুই বদলায় না।
4. এরপর media ফেরানো।

session ও admin log খালি হয় — সবাইকে আবার login করতে হয়। content type ও permission নাম দিয়ে মেলানো হয়।

```bash
python manage.py backup_export [file.zip] [--keep N]
python manage.py backup_restore file.zip [--yes] [--no-copy]
```

`--keep N` দৈনিক scheduled task-এর জন্য।

**পাসওয়ার্ডে তালা দেওয়া backup ([backup_lock.py](../../apps/core/backup_lock.py)):** admin "Lock emailed backups with a password" (`/accounts/account/email-and-jobs/#lock`)-এ পাসওয়ার্ড দিলে ইমেইলে যাওয়া প্রতিটি backup (সাপ্তাহিক ও কয়েক ঘণ্টা পরপর) তালা দিয়ে `….zip.locked` হিসেবে যায়। পাসওয়ার্ড না দিলে আগের মতো সাধারণ `.zip`।

- ফাইল: `FTLOCK1\n` (৮ বাইট) · scrypt salt (১৬) · তারপর ১ MB করে টুকরো: দৈর্ঘ্য (৪) · nonce (১২) · AES-256-GCM। প্রতিটি টুকরোর associated data = তার নম্বর আর শেষ কিনা — তাই টুকরো বাদ, অদলবদল বা কেটে ছোট করা ধরা পড়ে। key: scrypt (n=2^15, r=8, p=1)। `cryptography` আগে থেকেই আছে।
- পাসওয়ার্ড `ServerSettings.backup_lock`-এ SMTP পাসওয়ার্ডের মতোই এনক্রিপ্ট করে রাখা (`mailer.lock`), পাতায় আর কখনো দেখায় না; দুবার লিখতে হয়, অন্তত ৮ অক্ষর। "Remove the password" (data-confirm) দিলে আবার সাধারণ `.zip`।
- সার্ভারে রাখা কপি (`weekly-backup-…`, `auto-backup-…`) সাধারণই থাকে — এখানে restore করার জন্য; শুধু ইমেইলের attachment তালাবদ্ধ।
- সেভ করা পাসওয়ার্ড এই সার্ভারে পড়া না গেলে (অন্য `SECRET_KEY`) `backup_mail.LockUnreadable`: backup ইমেইলে **যায়ই না** (কখনো তালা ছাড়া নয়), কারণ admin পাতায় দেখায়।
- খোলা: Backup & restore → "Restore from a backup"-এ `.locked` ফাইল বাছলে "Backup password" ঘর আসে; `_stage` খুলে `.zip` বানায় (ভুল হলে "That password doesn't open this backup")। অথবা অ্যাপ আছে এমন যেকোনো কম্পিউটারে — সার্ভার, ডেটাবেস বা `SECRET_KEY` লাগে না:

```bash
python manage.py unlock_backup weekly-backup-….zip.locked [--out restored.zip]   # পাসওয়ার্ড চাইবে (দেখা যায় না)
```

`backup_restore` তালাবদ্ধ ফাইল পেলে আগে `unlock_backup` চালাতে বলে।

**সাপ্তাহিক backup ইমেইলে:** admin একটা দিন আর সময় বাছলে worker প্রতি সপ্তাহে এই একই `.zip` admin-দের ইমেইল করে, আর সার্ভারে `weekly-backup-…zip` নামে রাখে। এতে সার্ভার হারালেও শেষ সপ্তাহের কপি inbox-এ থাকে। worker ছাড়া: `python manage.py email_backup --if-due`। বিস্তারিত: [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](email-and-background-jobs.md#সাপ্তাহিক-backup-ইমেইলে)।

**কয়েক ঘণ্টা পরপর backup ইমেইলে:** admin ৩/৬/১২/২৪ বা যেকোনো ঘণ্টা আর একটা ঠিকানা দিলে worker সেই ঠিকানায় একই `.zip` পাঠায় (ডিফল্টে শুধু কিছু বদলালে), আর সার্ভারে `auto-backup-…zip` নামে রাখে। বিস্তারিত: [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](email-and-background-jobs.md)।

`server_backups()` প্রতিটি কপির সঙ্গে `automatic` (restore-এর আগে নিজে থেকে রাখা), `weekly` (সাপ্তাহিক ইমেইলের কপি) আর `regular` (কয়েক ঘণ্টা পরপরের কপি, তালিকায় "the regular email's copy") জানায়।

নতুন সার্ভারে সরানো (SQLite → PostgreSQL), ধাপে ধাপে: [নিজের VPS-এ চালানো](vps-setup.md)।

## Migration ও পুরনো backup

পুরনো backup restore হয় যদি পরের migration-গুলো কেবল **যোগ** করে। কোনো migration-এ `RunPython`/`RunSQL` থাকলে পুরনো backup **প্রত্যাখ্যাত** হবে, যদি না [backup_upgrades.UPGRADES](../../apps/core/backup_upgrades.py)-এ একই পরিবর্তন backup-এর row-তে করার ধাপ নিবন্ধিত থাকে।

**ডেটা migration লিখলে upgrader লিখতেই হবে।** বর্তমানে: creditors 0011 ও 0013, debtors 0009, shops 0008, contributors 0007, household 0007, productivity 0038। (creditors 0011, household 0007 আর productivity 0038 ৩১ ডিসেম্বর ২০২৬-এ যোগ: তার আগে ওই পরিবর্তনের আগের backup ফেরানো যেত না।)

সপ্তাহে একবার backup সত্যি ফেরে কি না পরীক্ষা হয়: [ব্যাকআপ কি সত্যিই ঠিক আছে](backup-trial.md)।

## My data ([my_data.py](../../apps/core/my_data.py), [personal_backup.py](../../apps/core/personal_backup.py))

- টেবিল বাছাই স্বয়ংক্রিয় (`owned_models()` — `user`/`owner` ঘর ধরে)।
- বাদ: two-factor, sign-in, offline receipt, Recently deleted; work settings-এর token; `Merchant.link_key` (merchant-এর পেজের গোপন লিংক, ফেরানোর পরে নতুন তৈরি হয়)।
- ব্যবসার ডেটা এতে নেই।
- **নিজের পাসওয়ার্ড (২৫ ডিসেম্বর ২০২৬):** download-এর আগে পাসওয়ার্ড দিলে (দুবার লিখে, কমপক্ষে ৮ অক্ষর) ফাইলটা তালা দেওয়া `.locked` হয় (`my_data._sealed`, [backup_lock.py](../../apps/core/backup_lock.py))। খালি রাখলে আগের মতোই `.zip`। **পাসওয়ার্ড কোথাও রাখা হয় না**, তাই ভুলে গেলে ফাইলটা আর খোলা যায় না।
- তালা দেওয়া ফাইল restore করতে একই পাসওয়ার্ড লাগে। যাচাইয়ের পাতা থেকে তালা খোলা `.zip`-ও নামানো যায় (`?download=1`), Excel শিটগুলো পড়ার জন্য।
- restore: নিজেরটুকু মুছে নতুন id-তে load; ফাইলের বাইরের কোনো record-এ link থাকলে বাদ (অন্যের ডেটায় পৌঁছানো অসম্ভব); আগে সার্ভারে কপি (শেষ ৩টি)।
- text/JSON-এর ভেতরের id: [relink.py](../../apps/core/relink.py)। নতুন model যদি JSON-এ id রাখে তবে `backup_ids(new_id)` method দিন; text-এ link করা যায় এমন পাতা `LINKS`-এ যোগ করুন।

## টেস্ট সহায়তা ([backup_testing.py](../../apps/core/backup_testing.py))

`fill_every_table()` model থেকে নিজে প্রতিটি টেবিলে row বানায় — নতুন টেবিল স্বয়ংক্রিয়ভাবে coverage-এ আসে। সাধারণ নিয়মে বানানো না গেলে `RECIPES`-এ যোগ করুন।

## নতুন model যোগ করার checklist

1. model `apps.` প্যাকেজে ও `user`/`owner`/`business` দিয়ে যুক্ত।
2. CSV export/import (থাকলে) সব ঘর বহন করে।
3. Farm export / My data-য় আসে।
4. JSON/text-এ id থাকলে relink।
5. backup coverage টেস্ট চালান।
6. ডেটা migration থাকলে upgrader।
