# Google Drive-এ backup-এর দ্বিতীয় কপি

বানানো হয়েছে ২৫ ডিসেম্বর ২০২৬। কোড: [drive.py](../../apps/core/drive.py), [backup_mail.py](../../apps/core/backup_mail.py) (`drive_now`)। Admin পাতার `#drive`।

ইমেইলের প্রতিটি backup (সাপ্তাহিক ও কয়েক ঘণ্টা পরপর) admin-এর নিজের Google Drive-এও যায়। ইমেইলের মতো ২৫ MB-র সীমা নেই।

## একবার সংযোগ

সাইটের ঠিকানা একটা খালি IP, আর Google সাধারণ sign-in শুধু domain-এ দেয়। তাই **TV-র পদ্ধতি** (device code): অ্যাপ একটা কোড দেখায়, admin সেটা google.com/device-এ লেখেন।

1. [Google Cloud](https://console.cloud.google.com/projectcreate)-এ একটা project।
2. **Google Drive API** চালু।
3. **Google Auth Platform**-এর পাতা ভরে Audience-এ **Publish app**। "Testing"-এ রাখলে Google ৭ দিন পরে সংযোগ কেটে দেয়।
4. Clients-এ **TVs and Limited Input devices** ধরনের client। তার ID ও secret admin পাতায় বসিয়ে "Connect Google Drive"।

পাতা `driveWait` দিয়ে GET `account/email-and-jobs/drive/` (`server_settings_drive`) কয়েক সেকেন্ড পরপর জিজ্ঞেস করে "হ্যাঁ" বলা হলো কি না।

## নিয়ম

- **অনুমতি:** শুধু `drive.file` — অ্যাপ নিজে যে ফাইল রেখেছে সেটুকুই দেখে, Drive-এর আর কিছু নয়।
- **তালা:** backup পাসওয়ার্ড দেওয়া থাকলে Drive-এর কপিও তালা দেওয়া।
- **যাচাই:** ৪ MB করে টুকরো পাঠানোর পরে Google-এর checksum নিজেরটার সাথে মেলানো হয়। না মিললে কপিটা মুছে ভুল জানানো হয়।
- **কয়টা থাকে:** প্রতি ধরনের শেষ `drive_keep` (১০)টা, "FinTrack backups" folder-এ।
- **ভুল হলে ইমেইল থামে না।** কারণ `drive_error`-এ থাকে, admin পাতায় ও ঘণ্টায় দেখায়।
- ইমেইলের ঠিকানা না থাকলেও Drive সংযুক্ত থাকলে backup হয়।
- **বিচ্ছিন্ন করলে** চাবি এখানে মোছে আর Google-কেও জানানো হয়। আগের কপিগুলো Drive-এ থাকে।

## Admin-এর কাজ (`action`)

`drive_start` (কোড আনা), `drive_cancel`, `drive_save` (চালু/বন্ধ, কয়টা কপি), `drive_now` ("Copy one now"), `drive_off`।

## ডেটা (`ServerSettings`, migration `accounts/0024_drive`)

`drive_on`, `drive_client_id`, `drive_client_secret` ও `drive_token` (দুটোই encrypt করা), `drive_token_at`, `drive_folder`, `drive_keep`, `drive_sent_at`, `drive_size`, `drive_error`।

## Test

[test_drive.py](../../apps/core/tests/test_drive.py)। test কখনো Google-এ যায় না (`drive._http` বদলে দেওয়া)।
