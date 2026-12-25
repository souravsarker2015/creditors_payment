# Settings ও deployment

**সংস্করণ:** Django 6.1, Python ৩.১২ বা নতুন (Django 6 পুরোনো Python-এ চলে না)। `requirements/`-এ সব package-এর সর্বশেষ সংস্করণ: `cryptography`, `pypdf` (ব্যাংকের স্টেটমেন্ট পড়া); prod-এ `gunicorn`, `psycopg` 3, `celery[redis]`; dev-এ `django-debug-toolbar`, `django-extensions`।

> Django 6.1-এ many-to-many field আর "concrete" নয় (`f.concrete` False)। backup বা restore-এ নিজের field চিনতে `apps.core.backup.own_field(f)` ব্যবহার করুন, নইলে many-to-many link হারিয়ে যায়।

## Settings ফাইল

| ফাইল | কোথায় | ডেটাবেস |
|---|---|---|
| [dev.py](../../config/settings/dev.py) | development (ডিফল্ট) | SQLite |
| [live.py](../../config/settings/live.py) | PythonAnywhere (আসল সাইট) | SQLite |
| [prod.py](../../config/settings/prod.py) | নিজের VPS (nginx + gunicorn) | PostgreSQL |

## চালানো

```bash
source .venv/bin/activate
pip install -r requirements/dev.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## `.env`

git-এ নেই; আসল environment variable অগ্রাধিকার পায়।

`DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` (দুটোই না থাকলে ইমেইল console-এ), `EMAIL_HOST`, `EMAIL_PORT`, `DEFAULT_FROM_EMAIL`, `SITE_URL` (worker-এর ইমেইলের লিংকের জন্য দরকার), `DJANGO_HSTS_SECONDS` (live ও prod; শুরুতে ৩৬০০)।

Admin অ্যাপের ভেতর থেকেও SMTP দিতে পারেন। সেটা থাকলে `.env`-এর চেয়ে অগ্রাধিকার পায় ([ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md))। Celery-র জন্য আছে `CELERY_BROKER_URL`, আর prod-এ cache-এর জন্য `REDIS_CACHE_URL`।

## Live সাইট

ধাপগুলো [README.md](../../README.md)-এর "Going live on PythonAnywhere"-এ। মূল কথা: `config.settings.live`, নিজস্ব secret key, **`/media/` static mapping থাকবে না**, cache ফাইল-ভিত্তিক (`.cache/`)।

## নিজের VPS (prod)

ধাপে ধাপে বাংলায়: [নিজের VPS-এ চালানো](../07-platform/vps-setup.md)। ফাইলগুলো `deploy/`-এ:

- `systemd/fintrack-web.service`: gunicorn, ১ process × ৪ thread (একজনের জন্য যথেষ্ট, 1 GB-তে মেমরি বাঁচায়), শুধু `127.0.0.1:8000`, `MemoryMax=400M`।
- `systemd/fintrack-worker.service` (`--pool solo`, একটাই process), `systemd/fintrack-beat.service`: Celery worker আর beat।
- `nginx/fintrack.conf`: শুধু `/static/` সরাসরি দেয়; `/media/` 404 দেয় (রসিদ অ্যাপ নিজে দেখায়); upload ২০০ MB।
- `nginx/fintrack-ip.conf`: ডোমেইন ছাড়া, IP-তে https (Let's Encrypt-এর ৬ দিনের IP certificate, snap-এর certbot ৫.৪+ দিয়ে, নিজে renew হয়)। port 80 শুধু যাচাই আর https-এ পাঠানোর জন্য।
- `redis-small.conf`: Redis ছোট রাখার নিয়ম।
- `update.sh`: পরে নতুন কোড আনার এক কমান্ড (backup → pull → package → migrate → collectstatic → restart)।
- `staticfiles/` (`STATIC_ROOT`) সার্ভারে `collectstatic` দিয়ে তৈরি হয়; `.gitignore`-এ আছে, তাই কখনো commit হয় না।

`prod.py`-এর নিয়ম:

- `SECURE_PROXY_SSL_HEADER`: https শেষ হয় nginx-এ, তাই এটা লাগে। না থাকলে অনন্ত redirect হয়।
- `CSRF_TRUSTED_ORIGINS` তৈরি হয় `DJANGO_ALLOWED_HOSTS` থেকে।
- HSTS শুরুতে এক ঘণ্টা থাকে (`DJANGO_HSTS_SECONDS`)।

## SQLite সতর্কতা

Live সাইট SQLite চালায়। যে transaction আগে পড়ে পরে লেখে, সমান্তরাল অনুরোধে "database is locked" দিতে পারে। **transaction-এর শুরুতে একটি write করুন**, আর autosave-এর মতো ঘনঘন request client-এ সারিবদ্ধ করুন। (`select_for_update` SQLite-এ কিছু lock করে না।)

## নির্ধারিত কাজ

| command | কাজ |
|---|---|
| `backup_export --keep N` | দৈনিক backup |
| `send_card_alerts` | কার্ড সতর্কতা; নিয়মিত কেনাকাটা লেখা; মাসের শুরুতে মাসিক সারাংশ |
| `send_farm_summaries` | খামারের সন্ধ্যার সারসংক্ষেপ |
| `send_work_emails` | productivity ইমেইল |
| `email_backup [--if-due]` | সাপ্তাহিক backup ইমেইলে (worker না থাকলে) |

এগুলো cron-এ চালানোর বদলে **Celery beat + worker** দিয়েও চালানো যায়। admin অ্যাপ থেকে চালু করেন, আর beat প্রতি মিনিটে সব দেখে: [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)। systemd ফাইল আছে `deploy/systemd/`-এ।

সকালের টাকার reminder: [upcoming-report-reminders](../03-personal-finance/upcoming-report-reminders.md)।

সময় অঞ্চল `Asia/Dhaka`।
