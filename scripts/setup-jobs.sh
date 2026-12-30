#!/usr/bin/env bash
# Idempotent install of the jobs role (job-lead collector). Safe to re-run on overseer:
# does not touch overseer.service, ollama, :8200, :11434, or /etc/uploader.env.
#   sudo ./scripts/setup-jobs.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }

SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/jobcollector
DATA=/var/lib/jobcollector
WORKSPACE="$DATA/job-search"
ENVF=/etc/jobcollector.env
JOBKIT_REPO="${JOBKIT_REPO:-https://github.com/bemor187/jobkit.git}"
# Pin jobkit to the commit inspected when this role was added.
JOBKIT_PIN="${JOBKIT_PIN:-dbe9f60b619d73e4a58d7e385ee142d16c7d19a2}"
USER_NAME=jobcollector

step() { echo; echo "==> $*"; }

step "System packages (python3, git; no OS full-upgrade)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 git ca-certificates >/dev/null

step "System user $USER_NAME"
if ! getent passwd "$USER_NAME" >/dev/null; then
  useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin --user-group "$USER_NAME"
fi

step "Directories"
mkdir -p "$APP" "$DATA/outbox/runs" "$DATA/state" "$WORKSPACE"
chown -R "$USER_NAME:$USER_NAME" "$DATA"
chmod 700 "$DATA" "$WORKSPACE" "$DATA/outbox" "$DATA/state"

step "Collector code -> $APP"
mkdir -p "$APP/jobs"
# Copy only the collector package; leave a previously pinned jobkit tree in place until refresh.
cp -a "$SRC/jobs/." "$APP/jobs/"
find "$APP/jobs" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
chown -R root:root "$APP/jobs"
chmod 755 "$APP" "$APP/jobs"
chmod 644 "$APP/jobs/"*.py

step "Pin jobkit $JOBKIT_PIN -> $APP/jobkit"
if [[ -d "$APP/jobkit/.git" ]]; then
  git -C "$APP/jobkit" fetch --depth 1 origin "$JOBKIT_PIN" || git -C "$APP/jobkit" fetch origin
  git -C "$APP/jobkit" checkout -q "$JOBKIT_PIN"
else
  rm -rf "$APP/jobkit"
  git clone -q "$JOBKIT_REPO" "$APP/jobkit"
  git -C "$APP/jobkit" checkout -q "$JOBKIT_PIN"
fi
# jobkit is source only; the collector never runs jobkit's apply/score tools.
chown -R root:root "$APP/jobkit"
chmod -R a+rX "$APP/jobkit"

if [[ -f "$WORKSPACE/.jobbot-root" ]]; then
  step "Refresh jobkit tools in the workspace (user data kept)"
  if [[ -x "$APP/jobkit/skills/jobkit-setup/scripts/init_workspace.sh" ]]; then
    sudo -u "$USER_NAME" env JOBBOT_ROOT="$WORKSPACE" \
      bash "$APP/jobkit/skills/jobkit-setup/scripts/init_workspace.sh" \
      "$WORKSPACE" --skills-dir "$APP/jobkit/skills" --update-tools
  fi
  # Main bot owns these files. Keep them readable for dedup, not writable by the collector.
  for f in "$WORKSPACE/application_log.csv" "$WORKSPACE/inbox/processed_alerts.json"; do
    if [[ -f "$f" ]]; then
      chown "$USER_NAME:$USER_NAME" "$f"
      chmod a-w "$f" || true
    fi
  done
  chown -R "$USER_NAME:$USER_NAME" "$WORKSPACE"
  chmod 700 "$WORKSPACE"
else
  echo "Workspace $WORKSPACE is empty. Copy your job-search tree there after setup (README 4d)."
fi

step "Config $ENVF"
if [[ ! -f $ENVF ]]; then
  TOKEN="$(openssl rand -hex 24)"
  sed "s/^JOBS_READ_TOKEN=.*/JOBS_READ_TOKEN=$TOKEN/" "$SRC/jobcollector.env.example" > "$ENVF"
  chmod 600 "$ENVF"
  chown root:root "$ENVF"
  echo "JOBS_READ_TOKEN=$TOKEN   <- save this; curl uses Authorization: Bearer"
else
  echo "$ENVF exists; leaving it alone"
  chmod 600 "$ENVF"
  chown root:root "$ENVF"
  if grep -q '^JOBS_READ_TOKEN=change-me$' "$ENVF"; then
    TOKEN="$(openssl rand -hex 24)"
    sed -i "s/^JOBS_READ_TOKEN=.*/JOBS_READ_TOKEN=$TOKEN/" "$ENVF"
    echo "JOBS_READ_TOKEN=$TOKEN   <- generated because the placeholder was still set"
  fi
fi

step "systemd units (does not restart overseer or ollama)"
cp "$SRC/systemd/jobcollector.service" \
   "$SRC/systemd/jobcollector-run.service" \
   "$SRC/systemd/jobcollector-run.timer" \
   /etc/systemd/system/
systemctl daemon-reload
systemctl enable jobcollector.service
systemctl restart jobcollector.service
systemctl enable --now jobcollector-run.timer

# Firewall: overseer already allows tailscale0. Add the same rules if ufw is present
# and this is a first-time jobs-only host. Never reset ufw.
if command -v ufw >/dev/null; then
  ufw allow in on tailscale0 >/dev/null || true
fi

sleep 1
systemctl --no-pager --lines=5 status jobcollector.service || true
echo
echo "Done: jobs collector. overseer :8200 and Ollama were not restarted."
echo "Health: curl -fsS http://127.0.0.1:8300/health"
echo "Leads:  curl -fsS -H \"Authorization: Bearer \$JOBS_READ_TOKEN\" http://127.0.0.1:8300/leads"
echo "Fill Gmail settings in $ENVF, copy the workspace to $WORKSPACE, then:"
echo "  sudo systemctl start jobcollector-run.service"
