"""Decisions the overseer is allowed to make on its own.

The model never picks the shell command. Restart, backup and disk cleanup
are fixed checks. A flow patch can only edit selector, text, or name on
steps that already exist.
"""
import os
import re

RESTART_LIMIT = 3
RESTART_WINDOW = 3600
BACKUP_COOLDOWN = 6 * 3600
REPAIR_LIMIT_PER_DAY = 3
REPAIR_GLOBAL_PER_HOUR = int(os.environ.get("REPAIR_GLOBAL_PER_HOUR", "10"))

# Spoken in alerts. The code paths below are the enforcement, not this string.
NEVER = (
    "reboot any Pi",
    "edit /etc/uploader.env or any credential",
    "change Tailscale, sshd, ufw, or sudoers",
    "expand a partition",
    "delete profiles, the job database, /srv/web/files, or /srv/web/games",
    "adb uninstall or factory-reset the phone",
    "click Post or Share",
    "merge a pull request",
    "run a shell command that did not come from this file",
)


def restart_decision(host: str, unit_state: str, lane_detail: str, is_self: bool) -> tuple:
    """Return (allowed, reason). A dead unit can be restarted. A live post cannot."""
    if is_self or host == "overseer":
        return False, "never restart overseer"
    detail = lane_detail or ""
    if "(busy)" in detail:
        return False, "lane is busy"
    if unit_state in ("inactive", "failed"):
        return True, f"unit is {unit_state}"
    if unit_state == "active" and detail.startswith("unreachable"):
        return False, "health timed out while the unit is still active"
    return False, f"unit is {unit_state or 'unknown'}"


def under_cap(timestamps: list, now: float, limit: int = RESTART_LIMIT, window: float = RESTART_WINDOW) -> bool:
    return sum(1 for ts in timestamps if now - ts < window) < limit


def global_under_cap(timestamps: list, now: float, limit: int = REPAIR_GLOBAL_PER_HOUR) -> bool:
    """Fleet-wide budget of automatic unit repairs per hour."""
    return under_cap(timestamps, now, limit=limit, window=RESTART_WINDOW)


def disk_script(home: str) -> str:
    """Fixed cleanup. home must already be a normal Pi home directory."""
    if not re.fullmatch(r"/home/[A-Za-z0-9_-]+", home) and home != "/root":
        raise ValueError("refusing disk cleanup outside a Pi home directory")
    debug = home + "/uploader-work/debug"
    return (
        "set -u\n"
        "sudo -n journalctl --vacuum-size=100M\n"
        "sudo -n apt-get clean\n"
        f"if [ -d {debug} ]; then find {debug} -type f -mtime +14 -delete; fi\n"
        "host=$(hostname)\n"
        'ls -1t "/var/backups/pi-stack/${host}-"*.tgz 2>/dev/null | tail -n +8 | xargs -r rm -f\n'
        "echo disk-cleanup-done\n"
    )


# Oneshoot backup. Exit 0 without starting a second copy when one is already running.
BACKUP_RERUN = (
    "if [ \"$(systemctl is-active pi-backup.service)\" = activating ]; then echo already-running; exit 0; fi; "
    "sudo -n systemctl start --wait pi-backup.service; echo backup-finished"
)


def redact(text: str) -> str:
    """Strip credentials before a log line or a model prompt."""
    out = text or ""
    out = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", out)
    out = re.sub(
        r"(?i)\b(api[_-]?key|token|secret|password|authorization)\b\s*[:=]\s*\S+",
        r"\1=[redacted]",
        out,
    )
    return out


def parse_model_json(text: str) -> dict:
    import json
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("model did not return a JSON object")
    data = json.loads(raw[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("model JSON was not an object")
    return data
