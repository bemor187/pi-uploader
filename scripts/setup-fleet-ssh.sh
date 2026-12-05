#!/usr/bin/env bash
# Give overseer a dedicated OpenSSH key and install it on the other Pis.
# Run as bemor on overseer:
#   ~/pi-uploader/scripts/setup-fleet-ssh.sh
# Idempotent. Does not change Tailscale, ACLs, or `tailscale set --ssh`.
# Prints nothing from the private key. Exits non-zero if any Pi rejects the key.
set -euo pipefail

KEY="${FLEET_SSH_KEY:-$HOME/.ssh/overseer_fleet}"
USER_NAME="${PI_USER:-bemor}"
SSH_BASE=(-o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new)
# name and Tailscale IP. Overseer checks itself locally and is not in this list.
PEERS=(
  "brain 100.92.46.64"
  "tiktok 100.86.13.119"
  "insta 100.112.114.65"
  "clapper 100.112.133.95"
  "web 100.124.240.34"
)

if [[ "$(id -un)" != "$USER_NAME" ]]; then
  echo "run as $USER_NAME (this script writes $KEY in that home directory)" >&2
  exit 1
fi

mkdir -p "$HOME/.ssh"
chmod 700 "$HOME/.ssh"
if [[ ! -s "$KEY" ]]; then
  ssh-keygen -t ed25519 -f "$KEY" -N "" -C "overseer-fleet@$(hostname)"
  echo "created $KEY"
else
  echo "key already exists: $KEY"
fi
chmod 600 "$KEY"
if [[ ! -s "$KEY.pub" ]]; then
  ssh-keygen -y -f "$KEY" > "$KEY.pub"
fi
chmod 644 "$KEY.pub"
PUB="$(cat "$KEY.pub")"
echo "fingerprint: $(ssh-keygen -lf "$KEY.pub")"

key_ok() {
  local ip=$1
  # ConnectTimeout only covers the TCP handshake. timeout bounds a check-mode hang.
  timeout 12 ssh -i "$KEY" -o IdentitiesOnly=yes "${SSH_BASE[@]}" "$USER_NAME@$ip" true
}

install_key() {
  local name=$1
  # Bootstrap over whatever SSH already works (often the hostname). The pubkey
  # is one line and has no shell metacharacters. sshd is started only if it
  # is not already active.
  timeout 25 ssh "${SSH_BASE[@]}" "$USER_NAME@$name" "umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; grep -qxF '$PUB' ~/.ssh/authorized_keys || echo '$PUB' >> ~/.ssh/authorized_keys; if systemctl is-active --quiet ssh || systemctl is-active --quiet sshd; then sudo -n systemctl enable ssh >/dev/null 2>&1 || sudo -n systemctl enable sshd >/dev/null 2>&1 || true; else sudo -n systemctl enable --now ssh >/dev/null 2>&1 || sudo -n systemctl enable --now sshd; fi; systemctl is-active ssh || systemctl is-active sshd"
}

fail=0
for pair in "${PEERS[@]}"; do
  name=${pair%% *}
  ip=${pair##* }
  if key_ok "$ip"; then
    echo "$name ($ip): fleet key works"
    continue
  fi
  echo "$name ($ip): fleet key failed; trying to install it via $name" >&2
  if install_key "$name" && key_ok "$ip"; then
    echo "$name ($ip): fleet key works"
  else
    echo "$name ($ip): FAILED. The fleet key command did not succeed. If the tailnet SSH rule is in check mode, sshd never sees the key. Tailscale SSH was not changed." >&2
    fail=1
  fi
done

if [[ $fail -ne 0 ]]; then
  echo "Not all 5 Pis accepted the fleet key. Do not run tailscale set --ssh=false." >&2
  exit 1
fi
echo "All 5 Pis accepted the fleet key. Tailscale SSH is still unchanged."
