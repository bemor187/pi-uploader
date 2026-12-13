#!/usr/bin/env bash
# Self-healing baseline for any Pi in the stack. Idempotent. Never restarts a service.
#   sudo ./scripts/self-heal.sh [--dry-run]
# 1. pins the hardware watchdog (RuntimeWatchdogSec/RebootWatchdogSec) in a systemd drop-in
# 2. gives each stack unit that exists here a restart policy: Restart=always (nginx: on-failure),
#    RestartSec=10, and give up after 20 starts in 10 min (overseer then resets + restarts it)
set -euo pipefail

DRY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  "") ;;
  *) echo "usage: sudo $0 [--dry-run]"; exit 1 ;;
esac
[[ $DRY == 1 || $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }

UNITS=(uploader-brain uploader-lane@tiktok uploader-lane@insta uploader-lane@clapper overseer
       overseer-epaper pi-backup-receiver jobbot-review ollama nginx claude-remote-control)
SKIPPED=(pi-backup "pi-job@*" web-hub-hive)
CHANGED=0

# install_file <path> <content>: write only when different
install_file() {
  local path="$1" content="$2"
  if [[ -f $path && "$(cat "$path")" == "$content" ]]; then
    echo "unchanged: $path"; return 0
  fi
  CHANGED=1
  if [[ $DRY == 1 ]]; then echo "would write: $path"; return 0; fi
  mkdir -p "$(dirname "$path")"
  printf '%s\n' "$content" > "$path"
  echo "wrote: $path"
}

WD_CONF=/etc/systemd/system.conf.d/50-pi-stack-watchdog.conf
WD_BODY="[Manager]
RuntimeWatchdogSec=1m
RebootWatchdogSec=2m"
WD_BEFORE=0; [[ -f $WD_CONF && "$(cat "$WD_CONF")" == "$WD_BODY" ]] || WD_BEFORE=1
install_file "$WD_CONF" "$WD_BODY"
if [[ $WD_BEFORE == 1 && $DRY == 0 ]]; then systemctl daemon-reexec; echo "daemon-reexec done"; fi

for u in "${UNITS[@]}"; do
  if ! systemctl cat "$u.service" >/dev/null 2>&1; then
    echo "not on this host: $u"; continue
  fi
  # a template (uploader-lane@) makes every instance "exist"; only touch the enabled one
  if [[ $u == *@* && "$(systemctl is-enabled "$u.service" 2>/dev/null)" != enabled ]]; then
    echo "not on this host: $u (template instance not enabled)"; continue
  fi
  restart=always; [[ $u == nginx ]] && restart=on-failure
  install_file "/etc/systemd/system/$u.service.d/50-self-heal.conf" "[Unit]
StartLimitIntervalSec=600
StartLimitBurst=20
[Service]
Restart=$restart
RestartSec=10"
done
for u in "${SKIPPED[@]}"; do echo "skipped (oneshot, no restart policy): $u"; done

if [[ $DRY == 1 ]]; then echo "dry run: nothing changed"; exit 0; fi
[[ $CHANGED == 1 ]] && systemctl daemon-reload

echo
printf '%-34s %-11s %-12s %-22s %-6s %s\n' UNIT RESTART RESTARTUSEC STARTLIMITINTERVALUSEC BURST ENABLED
for u in "${UNITS[@]}"; do
  [[ -f /etc/systemd/system/$u.service.d/50-self-heal.conf ]] || continue
  g() { systemctl show -p "$1" --value "$u.service"; }
  printf '%-34s %-11s %-12s %-22s %-6s %s\n' "$u" "$(g Restart)" "$(g RestartUSec)" \
    "$(g StartLimitIntervalUSec)" "$(g StartLimitBurst)" "$(g UnitFileState)"
done
echo
systemctl show -p RuntimeWatchdogUSec
