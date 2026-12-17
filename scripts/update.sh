#!/usr/bin/env bash
# Quick code update without re-running full setup (no apt upgrade):
#   sudo ~/pi-uploader/scripts/update.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
U="${SUDO_USER:-$(logname)}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
sudo -u "$U" git -C "$SRC" pull --ff-only
rsync -a --exclude venv \
  --exclude lanes/clapper/clapper_flow.json \
  --exclude lanes/x/x_flow.json \
  "$SRC/" /opt/uploader/
if [[ ! -f /opt/uploader/lanes/x/x_flow.json && -f "$SRC/lanes/x/x_flow.json" ]]; then
  mkdir -p /opt/uploader/lanes/x
  cp "$SRC/lanes/x/x_flow.json" /opt/uploader/lanes/x/x_flow.json
fi
chown -R "$U:$U" /opt/uploader
# pick up new Python dependencies
if systemctl is-enabled uploader-brain >/dev/null 2>&1; then
  /opt/uploader/venv/bin/pip install -q -r /opt/uploader/brain/requirements.txt
fi
if systemctl is-enabled overseer >/dev/null 2>&1; then
  /opt/uploader/venv/bin/pip install -q -r /opt/uploader/overseer/requirements.txt
fi
for u in uploader-brain uploader-lane@tiktok uploader-lane@insta uploader-lane@clapper uploader-lane-x overseer overseer-epaper; do
  if systemctl is-enabled "$u" >/dev/null 2>&1; then systemctl restart "$u" && echo "restarted $u"; fi
done
# web: redeploy the hub + refresh the nginx site config (games/, files/ and a custom index.html are untouched)
if [[ -L /etc/nginx/sites-enabled/web ]]; then
  RUN_USER="$U" /opt/uploader/scripts/web-hub.sh   # hub site, token includes, hive feed
  cp /opt/uploader/web/nginx-web.conf /etc/nginx/sites-available/web
  nginx -t && systemctl reload nginx && echo "reloaded nginx (web)"
fi
# nightly backup: install or refresh the timer (and the receiver on overseer / brain)
cp /opt/uploader/systemd/pi-backup.service /opt/uploader/systemd/pi-backup.timer /etc/systemd/system/
case "$(hostname)" in
  overseer|brain) cp /opt/uploader/systemd/pi-backup-receiver.service /etc/systemd/system/
                  systemctl daemon-reload; systemctl enable pi-backup-receiver >/dev/null 2>&1
                  systemctl restart pi-backup-receiver ;;
esac
systemctl daemon-reload; systemctl enable --now pi-backup.timer >/dev/null 2>&1 || true
echo "updated to $(git -C "$SRC" log --oneline -1)"
sleep 3
"$SRC/scripts/check.sh" || echo "(problems above may just be services still starting; re-run scripts/check.sh in a minute)"
