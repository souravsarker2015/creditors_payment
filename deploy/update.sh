#!/usr/bin/env bash
# Bring the server up to the newest code: bash deploy/update.sh
# (pull, packages, database changes, CSS/JS, then restart the web app, the worker and beat).
set -euo pipefail
cd "$(dirname "$0")/.."
export DJANGO_SETTINGS_MODULE=config.settings.prod

echo "→ Saving a backup first"
.venv/bin/python manage.py backup_export --keep 10
echo "→ Getting the new code"
git pull --ff-only
echo "→ Packages"
.venv/bin/pip install -q -r requirements/prod.txt
echo "→ Database changes"
.venv/bin/python manage.py migrate --noinput
echo "→ CSS and JS"
.venv/bin/python manage.py collectstatic --noinput -v 0
.venv/bin/python manage.py check --deploy
if [ -d run ]; then .venv/bin/python manage.py door; fi          # the settings may have come back from a backup
echo "→ Restarting"
sudo systemctl restart fintrack-web
for unit in fintrack-worker fintrack-beat; do
    if systemctl is-enabled --quiet "$unit" 2>/dev/null; then sudo systemctl restart "$unit"; fi
done
echo "✓ Up to date: $(git log -1 --format='%h %s')"
