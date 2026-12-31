# নিজের VPS-এ চালানো (Oracle-এর ফ্রি VM, PostgreSQL)

PythonAnywhere (SQLite) থেকে নিজের সার্ভারে যাওয়ার পুরো পথ। সার্ভারটা ধরা হয়েছে এমন:

- Oracle VM.Standard.E2.1.Micro: 1 GB RAM, Ubuntu (Minimal)।
- ব্যবহারকারী `ubuntu`, প্রজেক্ট রাখা হবে `/home/ubuntu/creditors_payment`-এ।

অন্য নাম বা ফোল্ডার হলে `deploy/` ফাইলগুলোতে সেই জায়গাগুলো বদলে নিন।

## যা যা লাগবে

| অংশ | ফাইল | কাজ |
|---|---|---|
| gunicorn | [deploy/systemd/fintrack-web.service](../../deploy/systemd/fintrack-web.service) | অ্যাপের পাতা চালায় (শুধু `127.0.0.1:8000`-এ) |
| nginx | [deploy/nginx/fintrack.conf](../../deploy/nginx/fintrack.conf) | ইন্টারনেটের দরজা; https, `/static/` |
| Celery worker | [deploy/systemd/fintrack-worker.service](../../deploy/systemd/fintrack-worker.service) | ইমেইল পাঠায়, সময় ধরা কাজ করে |
| Celery beat | [deploy/systemd/fintrack-beat.service](../../deploy/systemd/fintrack-beat.service) | প্রতি মিনিটে worker-কে জাগায় |
| Redis | [deploy/redis-small.conf](../../deploy/redis-small.conf) | worker-এর queue আর cache (৩২ MB-এ সীমিত) |
| হালনাগাদ | [deploy/update.sh](../../deploy/update.sh) | পরে নতুন কোড আনতে এক কমান্ড |

মেমরির হিসাব, মোটামুটি:

| প্রোগ্রাম | মেমরি |
|---|---|
| Ubuntu নিজে | ~১৫০ MB |
| PostgreSQL | ~১০০ MB |
| gunicorn (১টি process, ৪ thread) | ~১২৫ MB |
| Celery worker (`--pool solo`, একটাই process) | ~১২০ MB |
| Celery beat | ~১১০ MB |
| Redis ও nginx | ~২০ MB |
| **মোট** | **~৬৫০ MB** |

এই মাপ এই সার্ভারেই দেখা (Python 3.14, ১৮ ডিসেম্বর ২০২৬)। তখন প্রায় ২৯০ MB খালি থাকে।

- gunicorn-এ ২টি process দিলে আরও ~১১০ MB লাগে। একজনের জন্য ১টি process আর ৪টি thread যথেষ্ট।
- Celery-র সাধারণ pool-এ একটা বাড়তি child process থাকে (~১০০ MB)। তাই worker `--pool solo`-তে চলে।

হঠাৎ চাপের জন্য ২ GB swap রাখুন (ধাপ ১)।

## ১. সার্ভার তৈরি

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git python3-venv python3-dev build-essential postgresql redis-server nginx
sudo snap install --classic certbot && sudo ln -sf /snap/bin/certbot /usr/local/bin/certbot   # নতুন certbot (৫.৪+)
sudo timedatectl set-timezone Asia/Dhaka

# ২ GB swap
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Django 6.1-এর জন্য Python 3.12 বা নতুন লাগে। দেখে নিন: `python3 --version`।

## ২. দরজা খোলা (Oracle-এর দুটি firewall)

Oracle-এ পোর্ট 80 আর 443 **দুই জায়গায়** খুলতে হয়। একটা বাদ পড়লে সাইট খুলবে না।

1. **Oracle console:** Networking → Virtual Cloud Networks → আপনার VCN → Security List → Add Ingress Rules।
   - Source `0.0.0.0/0`, TCP, পোর্ট `80`।
   - একইভাবে আরেকটি নিয়ম, পোর্ট `443`।
2. **সার্ভারের ভেতরের iptables:** Oracle-এর Ubuntu image নিজে থেকে শুধু SSH (22) খোলা রাখে।

   ```bash
   sudo apt install -y iptables-persistent
   n=$(sudo iptables -L INPUT --line-numbers | awk '/REJECT/ {print $1; exit}')     # REJECT লাইনের নম্বর
   sudo iptables -I INPUT "$n" -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo iptables -I INPUT "$n" -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo netfilter-persistent save
   ```

   - নতুন নিয়ম অবশ্যই `REJECT` লাইনের **উপরে** বসতে হবে। নিচে বসলে কোনো কাজ করে না।
   - `REJECT` কোন লাইনে থাকে, তা image ভেদে বদলায়। এই সার্ভারে ছিল ৫ নম্বরে। তাই নম্বরটা আগে খুঁজে নেওয়া হয়।
   - শেষে `sudo iptables -L INPUT --line-numbers` দিয়ে দেখে নিন।

Port 25 Oracle বন্ধ রাখে। Gmail-এর 587 (STARTTLS) কাজ করে, তাই ইমেইলে সমস্যা নেই।

## ৩. ডোমেইন (না থাকলেও চলে)

অ্যাপ শুধু https-এ চলে। sign-in-এর cookie শুধু https-এ যায়, আর টাকার হিসাব খোলা ইন্টারনেটে এনক্রিপ্ট ছাড়া পাঠানো ঠিক নয়। https-এর জন্য দুটো পথ আছে:

- **ডোমেইন আছে:** ডোমেইনের DNS-এ একটা `A` record দিন, যেটা VM-এর public IP দেখায়। `ping আপনার-ডোমেইন` চালালে VM-এর IP দেখালে বুঝবেন হয়ে গেছে। পরে ধাপ ৮-এ `fintrack.conf` ব্যবহার করবেন।
- **ডোমেইন নেই:** Let's Encrypt ২০২৬ সালের জানুয়ারি থেকে শুধু IP-র জন্যও certificate দেয়, তাই সাইট খুলবে `https://130.210.108.142`-এ। ধাপ ৮-এ `fintrack-ip.conf` ব্যবহার করবেন। এই সার্ভার এভাবেই চলছে।
  - certificate মাত্র ~৬ দিনের, নিজে থেকে ~৪.৫ দিন পরপর renew হয়।
  - এর জন্য certbot ৫.৪ বা নতুন লাগে। Ubuntu-র apt-এর certbot (৪.০) পুরোনো, তাই ধাপ ১-এ snap থেকে বসানো হয়েছে।
  - পরে ডোমেইন নিলে ধাপ ৮-এর ["চালু সাইটে পরে নাম দেওয়া"](#চালু-সাইটে-পরে-নাম-দেওয়া) অংশটা করে নিন।

## ৪. PostgreSQL

```bash
sudo -u postgres createuser --pwprompt fintrack     # একটা শক্ত পাসওয়ার্ড দিন, .env-এ লাগবে
sudo -u postgres createdb -O fintrack fintrack
```

## ৫. কোড, package আর .env

```bash
cd ~ && git clone <আপনার repo> creditors_payment && cd creditors_payment
python3 -m venv .venv
.venv/bin/pip install -r requirements/prod.txt
cp .env.example .env && nano .env
echo 'export DJANGO_SETTINGS_MODULE=config.settings.prod' >> ~/.bashrc && source ~/.bashrc
```

`.env`-এ যা লিখবেন:

```ini
DJANGO_SECRET_KEY=<নিচের নিয়ম দেখুন>
DJANGO_ALLOWED_HOSTS=আপনার-ডোমেইন
SITE_URL=https://আপনার-ডোমেইন
DB_NAME=fintrack
DB_USER=fintrack
DB_PASSWORD=<ধাপ ৪-এর পাসওয়ার্ড>
DB_HOST=localhost
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
REDIS_CACHE_URL=redis://127.0.0.1:6379/1
EMAIL_HOST_USER=you@gmail.com
EMAIL_HOST_PASSWORD=<Gmail App Password>
DEFAULT_FROM_EMAIL=FinTrack <you@gmail.com>
```

**`DJANGO_SECRET_KEY`:** PythonAnywhere-এর `.env` থেকে **একই মান** কপি করে আনা সবচেয়ে সহজ। তাতে দুটি সুবিধা:

- অ্যাপে সেভ করা SMTP পাসওয়ার্ড নতুন সার্ভারেও পড়া যায় (পাসওয়ার্ডটি এই key দিয়ে encrypt করা)।
- "Trusted device" cookie-ও কাজ করে যায়।

নতুন key বানাতে চাইলে: `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`। তখন Email & background jobs পাতায় SMTP পাসওয়ার্ডটা আবার লিখতে হবে। পাতাটাই তা জানিয়ে দেবে।

**`SITE_URL`:** worker-এর পাঠানো ইমেইলে লিংক বানাতে লাগে। worker-এর হাতে কোনো পাতা নেই যেখান থেকে ঠিকানা জানবে।

তারপর:

```bash
.venv/bin/python manage.py migrate
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py createsuperuser        # অস্থায়ী admin, ধাপ ৬-এর restore-এ মুছে যাবে
.venv/bin/python manage.py check --deploy
```

## ৬. SQLite থেকে PostgreSQL: অ্যাপের নিজের Backup ও Restore দিয়ে

Backup ফাইলটা JSON, `.sql` নয়। তাই SQLite থেকে নেওয়া ফাইল PostgreSQL-এ হুবহু বসে যায়। প্রতিটি রেকর্ড একই id নিয়ে আসে, সঙ্গে প্রতিটি ছবি ও রসিদ। বিস্তারিত: [backup-restore.md](backup-restore.md)।

1. **দুই জায়গায় একই কোড রাখুন।** আগে PythonAnywhere-এ `git pull` আর `migrate` করুন।
   - পুরোনো কোডের backup নতুন কোডে চলে (upgrader আছে)। তবু একই কোড হলে কোনো ঝুঁকি থাকে না।
2. **পুরোনো সার্ভারে:** Account → Backup & restore → **Download backup**। একটা `.zip` নামবে।
3. **নতুন সার্ভারে, দুইভাবে করা যায়:**
   - **ব্রাউজারে:** অস্থায়ী admin দিয়ে ঢুকুন → Backup & restore → Restore from a backup → ফাইল দিন → Check → Restore। nginx ২০০ MB পর্যন্ত ফাইল নেয়।
   - **কমান্ডে (বড় ফাইল হলে):**

     ```bash
     scp fintrack-backup-*.zip ubuntu@<IP>:~/
     .venv/bin/python manage.py backup_restore ~/fintrack-backup-*.zip
     ```

4. Restore **সবকিছু বদলে দেয়**, ব্যবহারকারীরাও। অস্থায়ী admin আর থাকে না। এবার **পুরোনো username-পাসওয়ার্ড** দিয়ে ঢুকুন।
5. মিলিয়ে দেখুন। Backup & restore পাতায় "Records now"-এর সংখ্যা পুরোনো সার্ভারের সংখ্যার সমান হবে। কয়েকটা রসিদ বা ছবি খুলে দেখুন।
6. সব ঠিক থাকলে PythonAnywhere-এর সাইট বন্ধ করুন, যাতে দুই জায়গায় আলাদা আলাদা লেখা না হয়।

## ৭. প্রোগ্রামগুলো চালু (systemd)

```bash
sudo tee -a /etc/redis/redis.conf < deploy/redis-small.conf > /dev/null     # Redis ছোট রাখা: ৩২ MB, শুধু এই সার্ভারের ভেতরে
sudo systemctl restart redis-server
sudo cp deploy/systemd/fintrack-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fintrack-web fintrack-worker fintrack-beat
systemctl status fintrack-web --no-pager
```

এই তিনটি প্রোগ্রাম সার্ভার restart হলে নিজে থেকে আবার চালু হয়। কোনোটা পড়ে গেলে ৫–১০ সেকেন্ডে আবার ওঠে।

## ৮. nginx আর https

### ডোমেইন ছাড়া (IP-তে https)

```bash
sudo chmod 711 /home/ubuntu                 # nginx যেন staticfiles পড়তে পারে
sudo mkdir -p /var/www/letsencrypt
# প্রথমে শুধু http config (fintrack.conf), তাতে Let's Encrypt-এর যাচাইয়ের পথ যোগ করে:
sudo cp deploy/nginx/fintrack.conf /etc/nginx/sites-available/fintrack
sudo sed -i "s/server_name example.com;/server_name 130.210.108.142 _;/" /etc/nginx/sites-available/fintrack
sudo sed -i "s|    location /media/ {|    location /.well-known/acme-challenge/ {\n        root /var/www/letsencrypt;\n    }\n\n    location /media/ {|" /etc/nginx/sites-available/fintrack
sudo ln -sf /etc/nginx/sites-available/fintrack /etc/nginx/sites-enabled/fintrack
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
# certificate (Let's Encrypt-এর কাছে আপনার ইমেইল পাঠানো হয় না):
sudo certbot certonly --non-interactive --agree-tos --register-unsafely-without-email \
  --webroot -w /var/www/letsencrypt --ip-address 130.210.108.142 --required-profile shortlived \
  --cert-name fintrack --deploy-hook "systemctl reload nginx"
# এবার https config:
sudo cp deploy/nginx/fintrack-ip.conf /etc/nginx/sites-available/fintrack
sudo nginx -t && sudo systemctl reload nginx
sudo certbot renew --dry-run                # renew ঠিক চলবে কিনা (শুরুতে কয়েক মিনিট অপেক্ষা করে, সেটা স্বাভাবিক)
```

`.env`-এ দিন `DJANGO_ALLOWED_HOSTS=130.210.108.142` আর `SITE_URL=https://130.210.108.142`, তারপর `sudo systemctl restart fintrack-web fintrack-worker fintrack-beat`।

- renew চালায় snap-এর নিজের timer (`snap.certbot.renew.timer`, দিনে দুবার)। renew হলে `--deploy-hook` nginx reload করে।
- port 80 সবসময় খোলা রাখতে হবে, কারণ প্রতিটি renew-তে Let's Encrypt সেখানে যাচাই করে।
- renew ৬ দিন ধরে ব্যর্থ হলে সাইট "not secure" দেখাবে। `sudo certbot certificates` দিয়ে মেয়াদ দেখুন।

### ডোমেইন থাকলে

```bash
sudo chmod 711 /home/ubuntu                 # nginx যেন staticfiles পড়তে পারে (ফোল্ডারের তালিকা দেখতে পারে না)
sudo cp deploy/nginx/fintrack.conf /etc/nginx/sites-available/fintrack
sudo nano /etc/nginx/sites-available/fintrack     # server_name-এ আপনার ডোমেইন
sudo ln -s /etc/nginx/sites-available/fintrack /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d আপনার-ডোমেইন      # https যোগ করে, নিজে নিজে renew করে (snap-এর certbot-এ nginx plugin আছে)
```

### চালু সাইটে পরে নাম দেওয়া

IP-তে চলা সাইটে নাম যোগ করলে IP-ও আগের মতো চলে। নাম থাকলে [আঙুলের ছাপে সাইন ইন](../02-accounts/passkeys.md) করা যায়।

1. নামের A record-এ server-এর IP দিন। Account → Email & background jobs → Site address-এ নামটা লিখে দেখুন এখানে আসে কি না।
2. server-এ চালান:

```bash
cd ~/creditors_payment && bash deploy/domain.sh fintrack.example.com
```

script যা করে: নামটা সত্যি এই server-এ আসে কি না দেখে (না এলে কিছু না বদলে থামে) → certificate → [fintrack-name.conf](../../deploy/nginx/fintrack-name.conf) → `.env`-এ `DJANGO_ALLOWED_HOSTS` ও `SITE_URL` → restart। nginx মেনে না নিলে আগের config ফেরে। আবার চালালে সমস্যা নেই।

**সতর্কতা:** `/media/`-কে nginx দিয়ে কখনো খোলা রাখবেন না। রসিদ, মেমো, পুকুরের ছবি অ্যাপ নিজে দেখায়, শুধু যার দেখার অনুমতি আছে তাকে। config-এ `/media/` ইচ্ছে করেই 404 দেয়।

সব ঠিক থাকলে এক সপ্তাহ পর `.env`-এ `DJANGO_HSTS_SECONDS=31536000` দিন, তারপর `sudo systemctl restart fintrack-web`। শুরুতে এক ঘণ্টা রাখা হয়েছে, যাতে কোনো ভুল তাড়াতাড়ি ঠিক হয়ে যায়।

## ৯. অ্যাপে চালু করুন (Account → Email & background jobs)

1. **Email server:** "Save and send a test" চাপুন। পরীক্ষার ইমেইল এলে ইমেইল কাজ করছে।
2. **Background jobs:** এক মিনিট অপেক্ষা করুন, "The worker checked in" দেখাবে। তারপর "Celery beat and worker" বেছে Save।
3. **Quiet hours:** শুরু থেকেই চালু (রাত ১১টা থেকে সকাল ৭টা)। দরকার হলে সময় বদলান।
4. **Weekly backup by email:** একটা দিন বেছে নিন। এরপর সার্ভার হারালেও শেষ সপ্তাহের কপি inbox-এ থাকে।
5. **Outside health check:** healthchecks.io-তে একটা ফ্রি check বানিয়ে তার ঠিকানা দিন। worker বা পুরো সার্ভার থামলে সেই সার্ভিস আপনাকে ইমেইল করবে।
6. **Notifications:** শুরু থেকেই চালু। কত দিন আগে জানাবে, কত দিন রাখবে, পাতা খোলা থাকলে কত ঘনঘন দেখবে — দরকার হলে বদলান। দেখুন [Notification](notifications.md)।
7. **Server status:** সার্ভারের মেমরি, ডিস্ক আর সতর্কতা এখানে দেখা যায়। বাইরের monitor বা script থেকে জানতে চাইলে API চালু করুন (token একবারই দেখায়)। দেখুন [সার্ভারের অবস্থা](server-status-api.md)।

## পরে নতুন কোড আনা

```bash
cd ~/creditors_payment && bash deploy/update.sh
```

script-টি এক এক করে করে:

1. আগে একটা backup রাখে;
2. `git pull` করে;
3. package বসায়;
4. `migrate` আর `collectstatic` চালায়;
5. web, worker আর beat restart করে।

কোনো ধাপ ব্যর্থ হলে সেখানেই থেমে যায়।

**SSH-এ অচেনা লোক আটকানো:** একবার `bash deploy/door.sh` — [সার্ভারের দরজা](server-door.md)।

**`deploy/` ফোল্ডার নিজে বসে না।** `deploy/nginx/*.conf` বা `deploy/systemd/*.service` বদলালে script সেগুলো install করে না, হাতে করতে হয়:

```bash
# nginx (ডোমেইন ছাড়া IP-তে চললে fintrack-ip.conf, ডোমেইন থাকলে fintrack.conf — আগের মতোই server_name বসিয়ে)
sudo cp deploy/nginx/fintrack-ip.conf /etc/nginx/sites-available/fintrack
sudo nginx -t && sudo systemctl reload nginx
```

- ১৮ ডিসেম্বর ২০২৬: দুটো conf-এ `proxy_set_header X-Real-IP $remote_addr;` যোগ হয়েছে। এটা না থাকলে অ্যাপ সবাইকে 127.0.0.1 মনে করে। তখন sign-in-এর সীমা, status API-র address তালিকা আর প্রশ্নের সীমা ঠিকমতো কাজ করে না, আর কেউ নিজে header বানিয়ে পাঠাতে পারে।

## কিছু না চললে

| যা দেখছেন | কারণ | কী করবেন |
|---|---|---|
| সাইট খোলেই না (timeout) | Oracle-এর firewall | ধাপ ২-এর দুটি জায়গাই দেখুন |
| 502 Bad Gateway | gunicorn চলছে না | `journalctl -u fintrack-web -n 50` |
| CSS নেই, পাতা ভাঙা | nginx `staticfiles` পড়তে পারছে না | `sudo chmod 711 /home/ubuntu`, `collectstatic` |
| "Too many redirects" | https-এর খবর অ্যাপে পৌঁছাচ্ছে না | nginx-এ `X-Forwarded-Proto` আছে কিনা দেখুন (prod.py এটা পড়ে) |
| 400 Bad Request | ডোমেইন বা IP `DJANGO_ALLOWED_HOSTS`-এ নেই | `.env` ঠিক করে web restart |
| "Your connection is not private" | IP-র certificate renew হয়নি | `sudo certbot renew`, `sudo certbot certificates`; port 80 খোলা আছে কিনা |
| certbot বলে `--ip-address` চেনে না | apt-এর পুরোনো certbot | `sudo snap install --classic certbot` |
| ইমেইল যায় না | SMTP | Email & background jobs → Recent emails-এ কারণ লেখা থাকে |
| "worker hasn't checked in" | worker/beat বন্ধ | `journalctl -u fintrack-worker -u fintrack-beat -n 50` |
| মেমরি শেষ | swap নেই | ধাপ ১-এর swap; `free -h` |

## Oracle VM বন্ধ করে দেওয়ার ঝুঁকি

Oracle টানা ৭ দিন খুব কম CPU আর নেটওয়ার্ক ব্যবহার দেখলে ফ্রি VM ফেরত নিতে পারে ("idle")। Celery-র প্রতি মিনিটের কাজ এতই হালকা যে এটা ঠেকায় না।

তাই আসল সুরক্ষা হলো **Weekly backup by email** আর **Outside health check**:

- backup থাকলে নতুন VM-এ এই পুরো গাইড চালিয়ে ধাপ ৬-এ শেষ সপ্তাহের ফাইলটা restore করলেই হয়।
- health check সার্ভার থামার সঙ্গে সঙ্গে আপনাকে ইমেইলে জানায়।
