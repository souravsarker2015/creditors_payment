# সার্ভারের দরজা (SSH)

৩১ ডিসেম্বর ২০২৬-এ বানানো। ইন্টারনেটের সব সার্ভারেই অচেনা লোক সারা দিন SSH-এ ঢোকার চেষ্টা করে। আমাদেরটা শুধু key দিয়ে খোলে, তাই আন্দাজ করে ঢোকা যায় না। তবু কয়েকবার ভুল চেষ্টার পর সেই ঠিকানা কিছুক্ষণ আটকানো হয়, আর admin পাতা বলে কতগুলো আটকানো হলো: **Email & background jobs → The server's door** (`server_settings#door`)।

আটকায় SSH নিজেই (OpenSSH 9.8+ এর `PerSourcePenalties`)। fail2ban বা অন্য কোনো প্রোগ্রাম লাগে না, তাই ছোট সার্ভারে বাড়তি মেমরিও লাগে না।

## কীভাবে চলে

অ্যাপের নিজের root ক্ষমতা লাগে না। সে শুধু একটা ফাইলে দুটি সংখ্যা লেখে:

1. admin সেভ করেন → `door.ask` লেখে `run/door.json` (`{"tries": 3, "minutes": 60}`)।
2. `fintrack-door.path` ফাইলটা বদলাতে দেখে `fintrack-door.service` চালায় (root)।
3. `/usr/local/sbin/fintrack-door` সংখ্যা দুটি সীমার মধ্যে আনে (০–২০ বার, ১–১৪৪০ মিনিট; আর কিছু পড়ে না), `/etc/ssh/sshd_config.d/10-fintrack-door.conf` লেখে, `sshd -t` দিয়ে যাচাই করে, তারপর SSH reload। যাচাই না মিললে আগের ফাইল ফেরে। খোলা session কাটে না।

| ফাইল | কাজ |
|---|---|
| [core/door.py](../../apps/core/door.py) | কী চাই তা লেখা (`ask`), কী চালু আছে (`in_force`), log গোনা (`counts`), পাতার জন্য (`state`) |
| [deploy/door/fintrack-door](../../deploy/door/fintrack-door) | root হিসেবে চলা ছোট script |
| [deploy/door.sh](../../deploy/door.sh) | একবার বসানো; `off` দিলে সব তুলে নেয় |
| `deploy/systemd/fintrack-door.{service,path,timer}` | ফাইল বদলালে, আর দিনে একবার চালানো |
| `manage.py door` | পছন্দটা আবার লেখা (`update.sh`-ও চালায়, backup restore-এ setting বদলে গেলে) |

## নিয়ম

- `door_tries` বার (শুরুতে ৩) ভুল চেষ্টা অল্প সময়ে হলে প্রায় `door_minutes` মিনিট (শুরুতে ৬০) আটকানো। একবার connect করে যতবারই চেষ্টা করুক, সেটা এক চেষ্টা।
- তিন রকম চেষ্টার ওজন সমান (`authfail`, `noauth`, `grace-exceeded`)। নেই এমন নাম দিয়ে চেষ্টা করলে (অচেনারা প্রায় সবাই তাই করে) SSH সেটাকে `noauth`, মানে "চেষ্টা না করেই চলে গেছে" ধরে। `noauth` হালকা করলে প্রায় কেউ আটকায় না।
- প্রতি চেষ্টায় `মিনিট × 60 / বার` সেকেন্ড জমা হয়, আর জমা (`বার − 1`) চেষ্টার বেশি হলে দরজা বন্ধ (`min`)। অনেক ধীরে চেষ্টা করলে জমা মুছে যায়, আটকায় না।
- ০ বার = বন্ধ: ফাইলটা মুছে যায়, SSH-এর নিজের হালকা ব্যবস্থা থাকে।
- **নিজেকে আটকানো যায় না:** গত ১৪ দিনে key দিয়ে ঢুকেছে এমন ঠিকানা `PerSourcePenaltyExemptList`-এ থাকে। তালিকাটা দিনে একবার নতুন হয়।

## সংখ্যাগুলো

`journalctl -u ssh`-এর শেষ ৭ দিন থেকে (সার্ভারের user `adm` group-এ থাকায় পড়তে পারে), cache ১০ মিনিট। ২৪ ঘণ্টা ও ৭ দিনের: আটকানো ঠিকানা, আটকানো অবস্থায় ফেরত, ভুল চেষ্টা, কত ঠিকানা থেকে, আর key দিয়ে ঢোকা। কোনো ঠিকানা পাতায় বা API-তে যায় না।

log-এর লাইনে user-এর নাম অচেনা লোকের নিজের লেখা, তাই regex লাইনের শুরু আর শেষ থেকে মেলে: নামের ভেতরে "Accepted publickey" লিখে কেউ গোনা বদলাতে পারে না।

কেউ **পাসওয়ার্ড** দিয়ে ঢুকলে (হওয়ার কথা নয়) পাতায় আর status API-তে সতর্কতা আসে।

## সমস্যা হলে

- পাতায় "isn't in force yet" থেকে গেলে: `systemctl status fintrack-door`।
- `deploy/door/` বা `deploy/systemd/fintrack-door.*` বদলালে `bash deploy/door.sh` আবার চালান; `update.sh` এগুলো বসায় না।
- নিজে আটকে গেলে: অপেক্ষা করুন, অন্য ইন্টারনেট থেকে ঢুকুন, বা Oracle Console-এর Cloud Shell/serial console থেকে `bash deploy/door.sh off`।

## সত্যিই আটকায় কি না দেখা

আসল SSH-এ হাত না দিয়ে সার্ভারে অন্য port-এ (শুধু 127.0.0.1) আরেকটা sshd চালান: `sudo /usr/sbin/sshd -D -e -p 2299 -o ListenAddress=127.0.0.1 -o PidFile=none -o LogLevel=DEBUG1 -o "PerSourcePenalties …"` (লাইনটা `10-fintrack-door.conf` থেকে)। অন্য terminal থেকে `ssh -p 2299 nobody-here@127.0.0.1` চারবার: চতুর্থবার কোনো উত্তর আসবে না, আর log-এ থাকবে `drop connection … penalty`। শেষে Ctrl+C।

## টেস্ট

[test_door.py](../../apps/core/tests/test_door.py): log গোনা, সব বার ও মিনিটের জন্য ঠিক চেষ্টায় বন্ধ হওয়া, শুধু দুটি সংখ্যা নেওয়া, যাচাই না মিললে আগেরটা ফেরা, পাতা।
