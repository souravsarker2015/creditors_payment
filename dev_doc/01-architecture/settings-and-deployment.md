# Settings ও deployment

**সংস্করণ:** Django 6.1, Python ৩.১২ বা নতুন (Django 6 পুরোনো Python-এ চলে না)। `requirements/`-এ সব package-এর সর্বশেষ সংস্করণ: `cryptography`; prod-এ `gunicorn`, `psycopg` 3, `celery[redis]`; dev-এ `django-debug-toolbar`, `django-extensions`।

> Django 6.1-এ many-to-many field আর "concrete" নয় (`f.concrete` False)। backup বা restore-এ নিজের field চিনতে `apps.core.backup.own_field(f)` ব্যবহার করুন, নইলে many-to-many link হারিয়ে যায়।

## Settings ফাইল

| ফাইল | কোথায় | ডেটাবেস |
|---|---|---|
| [dev.py](../../config/settings/dev.py) | development (ডিফল্ট) | SQLite |
| [live.py](../../config/settings/live.py) | PythonAnywhere (আসল সাইট) | SQLite |
| [prod.py](../../config/settings/prod.py) | অন্য production | PostgreSQL |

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

`DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` (দুটোই না থাকলে ইমেইল console-এ), `EMAIL_HOST`, `EMAIL_PORT`, `DEFAULT_FROM_EMAIL`, `SITE_URL`।

Admin অ্যাপের ভেতর থেকেও SMTP দিতে পারেন। সেটা থাকলে `.env`-এর চেয়ে অগ্রাধিকার পায় ([ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md))। Celery-র জন্য আছে `CELERY_BROKER_URL`, আর prod-এ cache-এর জন্য `REDIS_CACHE_URL`।

## Live সাইট

ধাপগুলো [README.md](../../README.md)-এর "Going live on PythonAnywhere"-এ। মূল কথা: `config.settings.live`, নিজস্ব secret key, **`/media/` static mapping থাকবে না**, cache ফাইল-ভিত্তিক (`.cache/`)।

## SQLite সতর্কতা

Live সাইট SQLite চালায়। যে transaction আগে পড়ে পরে লেখে, সমান্তরাল অনুরোধে "database is locked" দিতে পারে। **transaction-এর শুরুতে একটি write করুন**, আর autosave-এর মতো ঘনঘন request client-এ সারিবদ্ধ করুন। (`select_for_update` SQLite-এ কিছু lock করে না।)

## নির্ধারিত কাজ

| command | কাজ |
|---|---|
| `backup_export --keep N` | দৈনিক backup |
| `send_card_alerts` | কার্ড সতর্কতা; নিয়মিত কেনাকাটা লেখা; মাসের শুরুতে মাসিক সারাংশ |
| `send_farm_summaries` | খামারের সন্ধ্যার সারসংক্ষেপ |
| `send_work_emails` | productivity ইমেইল |

এগুলো cron-এ চালানোর বদলে **Celery beat + worker** দিয়েও চালানো যায়। admin অ্যাপ থেকে চালু করেন, আর beat প্রতি মিনিটে সব দেখে: [ইমেইল ও ব্যাকগ্রাউন্ডের কাজ](../07-platform/email-and-background-jobs.md)। systemd ফাইল আছে `deploy/systemd/`-এ।

সকালের টাকার reminder: [upcoming-report-reminders](../03-personal-finance/upcoming-report-reminders.md)।

সময় অঞ্চল `Asia/Dhaka`।
