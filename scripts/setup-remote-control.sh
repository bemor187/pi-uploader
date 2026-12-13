#!/usr/bin/env bash
# Run Claude Code remote-control (used by Duet) on brain as a boot service.
#   cd ~/pi-uploader && sudo ./scripts/setup-remote-control.sh
#
# Prerequisite: `claude` is installed for the Pi user (~/.local/bin/claude) and already
# logged in (~/.claude/.credentials.json). This script never reads or copies credentials.
#
# What it does:
#   1. creates ~/duet, the directory new remote sessions start in
#   2. marks ~/duet as trusted in ~/.claude.json (hasTrustDialogAccepted), because the
#      service has no TTY to answer the trust prompt (a backup of the file is kept)
#   3. installs and enables claude-remote-control.service (User=<pi user>)
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
RUN_USER="${SUDO_USER:-$(logname)}"
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$RUN_HOME/duet"
UNIT=/etc/systemd/system/claude-remote-control.service

[[ -x "$RUN_HOME/.local/bin/claude" ]] || { echo "no $RUN_HOME/.local/bin/claude; install Claude Code for $RUN_USER first"; exit 1; }
[[ -s "$RUN_HOME/.claude/.credentials.json" ]] || { echo "Claude is not logged in for $RUN_USER; run 'claude' once and log in"; exit 1; }

echo "==> stop any running remote-control so ~/.claude.json is not rewritten under us"
systemctl stop claude-remote-control 2>/dev/null || true
if pgrep -u "$RUN_USER" -f '^claude remote-control' >/dev/null; then
  echo "   a hand-started 'claude remote-control' is running for $RUN_USER; stopping it"
  pkill -INT -u "$RUN_USER" -f '^claude remote-control' || true
  for _ in $(seq 1 15); do pgrep -u "$RUN_USER" -f '^claude remote-control' >/dev/null || break; sleep 1; done
fi

echo "==> workspace $WORK"
install -d -o "$RUN_USER" -g "$RUN_USER" -m 755 "$WORK"

echo "==> trust $WORK in $RUN_HOME/.claude.json"
sudo -u "$RUN_USER" python3 - "$RUN_HOME/.claude.json" "$WORK" <<'PY'
import json, os, shutil, sys, time
path, work = sys.argv[1], sys.argv[2]
data = {}
if os.path.exists(path):
    shutil.copy2(path, f"{path}.bak-rc-{int(time.time())}")
    with open(path) as f:
        data = json.load(f)
proj = data.setdefault("projects", {}).setdefault(work, {})
if proj.get("hasTrustDialogAccepted") is True:
    print("   already trusted")
else:
    proj["hasTrustDialogAccepted"] = True
    tmp = f"{path}.tmp-rc"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    print("   trusted")
PY

echo "==> install $UNIT"
sed -e "s#__USER__#$RUN_USER#g" -e "s#__HOME__#$RUN_HOME#g" \
  "$SRC/systemd/claude-remote-control.service" > "$UNIT"
systemctl daemon-reload
systemctl enable --now claude-remote-control
sleep 5
systemctl --no-pager --lines=15 status claude-remote-control || true
