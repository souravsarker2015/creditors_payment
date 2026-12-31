#!/usr/bin/env bash
# Shut out strangers who guess at the server's door (SSH). Once, on the server:  bash deploy/door.sh
# Again after deploy/door/ or deploy/systemd/fintrack-door.* change. Off again:  bash deploy/door.sh off
# How strict is chosen in the app: Account → Email & background jobs → The server's door.
set -euo pipefail
cd "$(dirname "$0")/.."
here=$PWD
export DJANGO_SETTINGS_MODULE=${DJANGO_SETTINGS_MODULE:-config.settings.prod}
units="fintrack-door.path fintrack-door.timer"

if [ "${1:-}" = off ]; then
    sudo systemctl disable --now $units 2>/dev/null || true
    sudo rm -f /etc/ssh/sshd_config.d/10-fintrack-door.conf /usr/local/sbin/fintrack-door /etc/systemd/system/fintrack-door.{service,path,timer}
    sudo systemctl daemon-reload
    sudo sshd -t && sudo systemctl reload ssh.service
    rm -rf run
    echo "✓ Off: SSH is as it was"; exit 0
fi

if ! sudo sshd -T | grep -q '^persourcepenalties '; then
    echo "This server's SSH can't do it by itself (it needs OpenSSH 9.8 or newer)."; exit 1
fi
mkdir -p run
sudo install -o root -g root -m 755 deploy/door/fintrack-door /usr/local/sbin/fintrack-door
# Through a plain file: Ubuntu's `install` (uutils) fails now and then when it reads from a pipe.
unit=$(mktemp)
for f in service path timer; do
    sed "s#@HERE@#$here#g" "deploy/systemd/fintrack-door.$f" > "$unit"
    sudo install -o root -g root -m 644 "$unit" "/etc/systemd/system/fintrack-door.$f"
done
rm -f "$unit"
sudo systemctl daemon-reload
.venv/bin/python manage.py door
sudo systemctl enable --now $units
sudo systemctl start fintrack-door.service
sudo systemctl is-active --quiet ssh.service
echo "✓ In force:"; sudo sshd -T | grep -iE '^persourcepenalt'
echo "Before you close this window, sign in once more from another one."
