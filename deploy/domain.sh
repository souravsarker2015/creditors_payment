#!/usr/bin/env bash
# Give the site a name, on the server: bash deploy/domain.sh fintrack.example.com
# Before it: the name's A record must hold this server's IP (Account → Email & background jobs → Site address checks that).
# It gets a certificate, tells nginx and the app about the name, and restarts the app. The IP address keeps working.
# Safe to run again. Nothing is changed until the name is seen to lead here.
set -euo pipefail
cd "$(dirname "$0")/.."
name="${1:-}"
name="${name,,}"
if ! [[ "$name" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$ ]]; then
    echo "Usage: bash deploy/domain.sh fintrack.example.com" >&2; exit 2
fi
root=/var/www/letsencrypt
conf=/etc/nginx/sites-available/fintrack-name

echo "→ Does $name lead to this server?"
word="fintrack-$(date +%s)-$RANDOM"
sudo mkdir -p "$root/.well-known/acme-challenge"
echo "$word" | sudo tee "$root/.well-known/acme-challenge/$word" > /dev/null
answer="$(curl -s -m 15 "http://$name/.well-known/acme-challenge/$word" || true)"
sudo rm -f "$root/.well-known/acme-challenge/$word"
if [ "$answer" != "$word" ]; then
    echo "✗ Not yet. Set the A record of $name to this server's IP, wait some minutes, and run this again. Nothing was changed." >&2; exit 1
fi

echo "→ Certificate"
sudo certbot certonly --webroot -w "$root" -d "$name" --cert-name "$name" --deploy-hook "systemctl reload nginx" \
    --register-unsafely-without-email --agree-tos --non-interactive --keep-until-expiring

echo "→ nginx"
old="$(mktemp)"; had=0
if sudo test -f "$conf"; then sudo cat "$conf" > "$old"; had=1; fi
sed -e "s|SITE_NAME|$name|g" -e "s|/home/ubuntu/creditors_payment|$PWD|g" deploy/nginx/fintrack-name.conf | sudo tee "$conf" > /dev/null
sudo ln -sfn "$conf" /etc/nginx/sites-enabled/fintrack-name
if ! sudo nginx -t; then
    if [ "$had" = 1 ]; then sudo tee "$conf" < "$old" > /dev/null; else sudo rm -f "$conf" /etc/nginx/sites-enabled/fintrack-name; fi
    rm -f "$old"; echo "✗ nginx didn't accept it, so it's back as it was." >&2; exit 1
fi
rm -f "$old"
sudo systemctl reload nginx

echo "→ The app's settings (.env)"
python3 - "$name" <<'PY'
import os, sys, tempfile
name = sys.argv[1]
lines = open(".env", encoding="utf-8").read().splitlines()
out, seen = [], set()
for line in lines:
    key = line.split("=", 1)[0].strip()
    if key == "DJANGO_ALLOWED_HOSTS":
        hosts = [h.strip() for h in line.split("=", 1)[1].strip().strip("\"'").split(",") if h.strip()]
        line = "DJANGO_ALLOWED_HOSTS=" + ",".join([name] + [h for h in hosts if h != name])
    elif key == "SITE_URL":
        line = f"SITE_URL=https://{name}"
    seen.add(key)
    out.append(line)
if "DJANGO_ALLOWED_HOSTS" not in seen:
    out.append(f"DJANGO_ALLOWED_HOSTS={name}")
if "SITE_URL" not in seen:
    out.append(f"SITE_URL=https://{name}")
mode = os.stat(".env").st_mode & 0o777
fd, tmp = tempfile.mkstemp(dir=".")
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write("\n".join(out) + "\n")
os.chmod(tmp, mode)
os.replace(tmp, ".env")
PY

echo "→ Restarting"
sudo systemctl restart fintrack-web
for unit in fintrack-worker fintrack-beat; do
    if systemctl is-enabled --quiet "$unit" 2>/dev/null; then sudo systemctl restart "$unit"; fi
done
echo "✓ Open https://$name — then Account & security → Fingerprint or face."
