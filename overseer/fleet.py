"""fleet: SSH-based OS checks, lane login checks and allowlisted actions for overseer.

overseer runs as the Pi user and reaches every other Pi with a dedicated OpenSSH key
(~/.ssh/overseer_fleet) at that Pi's Tailscale IP. It does not use Tailscale SSH, so a
tailnet rule stuck in "check" mode cannot stall the poll. Nothing here runs arbitrary
commands: each action is a fixed command for a host listed in FLEET.

Checks (results land in overseer's STATE, so they show on / and /health and alert via ntfy):
  ssh:<host>    host answers SSH at all (distinguishes "Pi dead/unplugged" from "service down")
  os:<host>     disk, memory, temperature, under-voltage/throttling, failed or inactive units
  login:<lane>  lane /check: tiktok/insta logged in, clapper's Pixel attached + app installed
"""
import asyncio
import getpass
import json
import logging
import math
import os
import re
import socket
import time
from typing import Awaitable, Callable, Optional

import httpx

from overseer.guardrails import (BACKUP_COOLDOWN, BACKUP_RERUN, disk_script, global_under_cap, redact,
                                 restart_decision, under_cap)

log = logging.getLogger("overseer.fleet")

SELF = socket.gethostname()
PI_USER = os.environ.get("PI_USER", "").strip() or getpass.getuser()
# host=unit+unit,...  the units that make up each host's role
DEFAULT_FLEET = ("brain=uploader-brain,tiktok=uploader-lane@tiktok,insta=uploader-lane@insta,"
                 "clapper=uploader-lane@clapper,web=nginx,overseer=overseer+ollama")
FLEET_INTERVAL = float(os.environ.get("FLEET_INTERVAL", "300"))
LOGIN_INTERVAL = float(os.environ.get("LOGIN_CHECK_H", "6")) * 3600
LOGIN_FIRST_DELAY = float(os.environ.get("LOGIN_FIRST_DELAY", "300"))
LOGIN_LANES = [s.strip() for s in os.environ.get("LOGIN_LANES", "tiktok,insta,clapper").split(",") if s.strip()]
DISK_WARN = float(os.environ.get("DISK_WARN_PCT", "90"))
MEM_WARN = float(os.environ.get("MEM_WARN_PCT", "95"))
TEMP_WARN = float(os.environ.get("TEMP_WARN_C", "75"))
TEMP_CRIT = float(os.environ.get("TEMP_CRIT_C", "80"))
# the ntfy DOWN alert for an unreachable Pi waits this many minutes (rounded up to whole polls)
UNREACHABLE_ALERT_MIN = float(os.environ.get("UNREACHABLE_ALERT_MIN", "10"))
# restart a role's units when its health check is DOWN but the Pi still answers SSH. Off by default:
# restarting a lane mid-post can leave a half-made post (it is never auto-retried, only alerted).
AUTO_RESTART = os.environ.get("AUTO_RESTART", "0") == "1"
AUTO_REPAIR = os.environ.get("AUTO_REPAIR", "0") == "1"
RESTART_COOLDOWN = float(os.environ.get("RESTART_COOLDOWN", "3600"))
# Tailscale IPs. Override with FLEET_ADDR=brain=100.x.x.x,tiktok=...
DEFAULT_ADDR = {
    "brain": "100.92.46.64",
    "tiktok": "100.86.13.119",
    "insta": "100.112.114.65",
    "clapper": "100.112.133.95",
    "web": "100.124.240.34",
    "overseer": "100.102.218.55",
}
FLEET_KEY = os.environ.get("FLEET_SSH_KEY", os.path.expanduser("~/.ssh/overseer_fleet"))
# A check older than two poll intervals is stale. Cached numbers must not look current.
STALE_POLLS = 2


def parse_addr(spec: str) -> dict:
    out = dict(DEFAULT_ADDR)
    for item in filter(None, (s.strip() for s in spec.split(","))):
        name, _, addr = item.partition("=")
        if name.strip() and addr.strip():
            out[name.strip()] = addr.strip()
    return out


FLEET_ADDR = parse_addr(os.environ.get("FLEET_ADDR", ""))


def parse_fleet(spec: str) -> dict:
    out = {}
    for item in filter(None, (s.strip() for s in spec.split(","))):
        name, _, units = item.partition("=")
        if name.strip():
            out[name.strip()] = [u.strip() for u in units.split("+") if u.strip()]
    return out


FLEET = parse_fleet(os.environ.get("FLEET", DEFAULT_FLEET))

# Runs on each Pi as `python3 - <units...>`; prints one JSON line. Stdlib only.
PROBE = r'''
import json, os, shutil, subprocess, sys
def run(*a):
    try:
        return subprocess.run(a, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""
d = {}
d["uptime_h"] = round(float(open("/proc/uptime").read().split()[0]) / 3600, 1)
d["load1"] = round(os.getloadavg()[0], 2)
d["cpus"] = os.cpu_count()
m = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
d["mem_pct"] = round(100 * (1 - m["MemAvailable"] / m["MemTotal"]))
du = shutil.disk_usage("/")
d["disk_pct"] = round(100 * du.used / du.total)
try:
    d["temp_c"] = round(int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000, 1)
except Exception:
    d["temp_c"] = None
t = run("vcgencmd", "get_throttled")
d["throttled"] = int(t.split("=")[1], 16) if "=" in t else None
d["failed_units"] = [l.split()[0] for l in run("systemctl", "--failed", "--no-legend", "--plain").splitlines() if l.strip()]
d["units"] = {u: run("systemctl", "is-active", u) or "unknown" for u in sys.argv[1:]}
print(json.dumps(d))
'''

# "reboot" is only reachable from the authenticated API by a human. Nothing automatic calls it
# (guardrails.NEVER says so too).
ACTIONS = ("status", "logs", "check", "restart", "update", "reboot")
SELF_FORBIDDEN = {"restart", "update", "reboot"}  # would kill overseer mid-request; use SSH

Record = Callable[..., Awaitable[None]]
_record: Optional[Record] = None
_alert: Optional[Callable[..., Awaitable[None]]] = None
_event: Optional[Callable[[str, str, str], None]] = None
_state: dict = {}
_lanes: dict = {}
SNAP: dict = {}           # host -> latest probe dict (+ problems, checked, last_ok)
_ssh_problem: dict = {}   # host -> last failure class, so a repeat poll does not re-alert
_last_restart: dict = {}  # target -> ts
_restart_times: dict = {}  # "host:unit" -> [timestamps]
_restart_cap_alert: dict = {}
_repair_times: list = []   # fleet-wide automatic unit repairs
_global_cap_alert: float = 0.0
_thermal_level: dict = {}  # host -> None|'warning'|'critical'
_backup_at: dict = {}
_disk_at: dict = {}
_lane_token: Optional[str] = None


def init(record: Record, alert, event, state: dict, lanes: dict):
    global _record, _alert, _event, _state, _lanes
    _record, _alert, _event, _state, _lanes = record, alert, event, state, lanes


# ---------------------------------------------------------------- ssh
def classify_ssh_failure(text: str) -> str:
    """Map an SSH failure onto one class. URLs in the text are not kept."""
    low = (text or "").lower()
    if "requires an additional check" in low:
        return "tailscale_ssh_check_mode"
    if ("permission denied" in low or "authentication failed" in low
            or "too many authentication failures" in low):
        return "auth_denied"
    if "timed out" in low or "timeout" in low:
        return "timeout"
    if ("no route to host" in low or "network is unreachable" in low
            or "connection refused" in low or "could not resolve" in low
            or "name or service not known" in low or "connection reset" in low
            or "host is unreachable" in low):
        return "host_unreachable"
    return "ssh_failed"


def ssh_failure_detail(code: str, text: str) -> str:
    """Detail safe to store and alert. Check-mode text often carries a one-time URL."""
    if code == "tailscale_ssh_check_mode":
        return "tailscale_ssh_check_mode: Tailscale SSH requires an additional check"
    line = ""
    for raw in reversed((text or "").splitlines()):
        if raw.strip():
            line = raw.strip()
            break
    line = re.sub(r"https?://\S+", "[url removed]", line)
    return f"{code}: {line[:180]}" if line else code


def ssh_argv(host: str, cmd: str) -> list:
    """OpenSSH to the host's Tailscale IP with the fleet key and no other identity."""
    return [
        "ssh", "-i", FLEET_KEY, "-o", "IdentitiesOnly=yes",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
        "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=10",
        f"{PI_USER}@{FLEET_ADDR.get(host, host)}", cmd,
    ]


async def run(host: str, cmd: str, stdin: Optional[str] = None, timeout: float = 60) -> tuple:
    """Run a shell command on host (locally if host is this machine). Returns (rc, output)."""
    argv = ["bash", "-c", cmd] if host == SELF else ssh_argv(host, cmd)
    p = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(p.communicate(stdin.encode() if stdin else None), timeout)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        return 124, f"timed out after {int(timeout)}s"
    return p.returncode, out.decode(errors="replace")


async def probe(host: str) -> dict:
    rc, out = await run(host, "python3 - " + " ".join(FLEET.get(host, [])), stdin=PROBE, timeout=40)
    if rc != 0:
        # Keep the tail of the output. The check-mode sentence is what we classify on.
        # ssh_failure_detail drops any URL before this is stored.
        raise RuntimeError((out or "").strip()[-800:] or f"exit {rc}")
    return json.loads(out.strip().splitlines()[-1])


_THROTTLE_BITS = (
    (0x1, "under-voltage now"), (0x2, "freq capped now"), (0x4, "throttled now"),
    (0x8, "soft temp limit now"), (0x10000, "under-voltage since boot"),
    (0x20000, "freq capped since boot"), (0x40000, "throttled since boot"),
    (0x80000, "soft temp limit since boot"),
)


def thermal(d: dict) -> tuple:
    """(level, text): level is None, 'warning' or 'critical'. Temperature and Pi throttle flags."""
    temp = d.get("temp_c")
    t = d.get("throttled")
    parts = []
    level = None
    if temp is not None and temp >= TEMP_WARN:
        level = "warning"
        parts.append(f"{temp}C")
    if temp is not None and temp >= TEMP_CRIT:
        level = "critical"
    if t is not None and t != 0:
        level = "critical"
        bits = ", ".join(name for bit, name in _THROTTLE_BITS if t & bit)
        parts.append(f"throttled=0x{t:x}" + (f" ({bits})" if bits else ""))
    return (level, "; ".join(parts)) if level else (None, "")


def problems(d: dict) -> list:
    p = []
    if d.get("disk_pct", 0) >= DISK_WARN:
        p.append(f"disk {d['disk_pct']}% full")
    if d.get("mem_pct", 0) >= MEM_WARN:
        p.append(f"memory {d['mem_pct']}% used")
    for u, s in (d.get("units") or {}).items():
        if s != "active":
            p.append(f"{u} {s}")
    if d.get("failed_units"):
        p.append("failed: " + " ".join(d["failed_units"][:5]))
    return p


def _remember_failure(host: str, code: str):
    """Drop cached metrics. Keep last_ok so the age of the last good check is still known."""
    prev = SNAP.get(host) or {}
    SNAP[host] = {
        "last_ok": prev.get("last_ok"),
        "problem": code,
        "checked": time.time(),
    }


def down_after_polls() -> int:
    return max(1, math.ceil(UNREACHABLE_ALERT_MIN * 60 / FLEET_INTERVAL))


async def ops_log(action: str, host: str, target: str, result: str, detail: str = ""):
    """POST one row to brain's /ops. Never raises; falls back to the local event log."""
    try:
        body = {"source": "overseer", "host": host, "action": action, "target": target,
                "result": result, "detail": redact(str(detail))[:2000]}
        body = {k: (v if k == "detail" else redact(str(v))[:120]) for k, v in body.items()}
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(f"{os.environ.get('BRAIN_URL', 'http://brain').rstrip('/')}/ops", json=body,
                             headers={"Authorization": f"Bearer {os.environ.get('API_TOKEN', '')}"})
            r.raise_for_status()
    except Exception as e:
        log.warning("ops log failed (%s): %s %s %s", type(e).__name__, action, host, target)
        try:
            if _event:
                await asyncio.to_thread(_event, "ops", f"{action} {host} {target}",
                                        redact(f"{result}: {detail}")[:500])
        except Exception:
            pass


async def _check_thermal(host: str, d: dict):
    level, text = thermal(d)
    d["thermal"] = {"level": level, "text": text}
    prev = _thermal_level.get(host)
    if level == prev:
        return
    _thermal_level[host] = level
    if _alert:
        if level == "warning":
            await _alert(f"TEMP WARN: {host}", f"{host}: {text}", "default", "thermometer")
        elif level == "critical":
            await _alert(f"TEMP CRIT: {host}", f"{host}: {text}", "urgent", "fire")
        elif prev:
            await _alert(f"TEMP OK: {host}", f"{host} back to normal", "low", "thermometer")
    await ops_log("thermal", host, host, level or "ok", text or f"back to normal (was {prev})")


async def _note_ssh_failure(host: str, text: str):
    code = classify_ssh_failure(text)
    detail = ssh_failure_detail(code, text)
    prev = _ssh_problem.get(host)
    was_down = _state.get(f"ssh:{host}", {}).get("ok") is False
    _ssh_problem[host] = code
    _remember_failure(host, code)
    log.warning("fleet ssh %s %s", host, code)
    if _record:
        mins = round(UNREACHABLE_ALERT_MIN)
        await _record(f"ssh:{host}", False, f"{detail} (unreachable for ~{mins} min)",
                      down_after=down_after_polls())
        if not was_down and _state.get(f"ssh:{host}", {}).get("ok") is False:
            await ops_log("unreachable", host, f"ssh:{host}", "down", detail)
    # record() alerts on the up->down edge. A change while already down needs its own alert.
    if prev != code and was_down and _alert:
        await _alert(f"ssh:{host} {code}", detail, "high", "warning")


async def check_host(host: str):
    try:
        d = await probe(host)
    except Exception as e:
        await _note_ssh_failure(host, str(e))
        return
    _ssh_problem[host] = None
    now = time.time()
    d.update(last_ok=now, problem=None, checked=now)
    was_down = _state.get(f"ssh:{host}", {}).get("ok") is False
    await _record(f"ssh:{host}", True, f"ok (up {d.get('uptime_h')}h)")
    if was_down and _state.get(f"ssh:{host}", {}).get("ok") is not False:
        await ops_log("unreachable", host, f"ssh:{host}", "recovered", f"up {d.get('uptime_h')}h")
    await _check_thermal(host, d)
    probs = problems(d)
    old = SNAP.get(host, {}).get("problems")
    new = [p for p in probs if p not in (old or [])]
    if old and new and _state.get(f"os:{host}", {}).get("ok") is False:
        # already DOWN, so record() won't alert again: say what got worse
        await _alert(f"WORSE: os:{host}", f"{host} new problem: {'; '.join(new)}", "high", "warning")
    d.update(problems=probs)
    SNAP[host] = d
    summary = f"ok (disk {d.get('disk_pct')}%, mem {d.get('mem_pct')}%, {d.get('temp_c')}C, load {d.get('load1')})"
    await _record(f"os:{host}", not probs, "; ".join(probs) or summary, down_after=1)


# ---------------------------------------------------------------- logins
async def lane_token() -> str:
    """brain's LANE_TOKEN is authoritative (overseer's own env may hold a random one)."""
    global _lane_token
    if _lane_token:
        return _lane_token
    rc, out = await run("brain", "sudo -n grep -m1 '^LANE_TOKEN=' /etc/uploader.env", timeout=30)
    if rc == 0 and "=" in out:
        _lane_token = out.strip().split("=", 1)[1].strip().strip('"\'')
    return _lane_token or os.environ.get("LANE_TOKEN", "")


async def check_login(c: httpx.AsyncClient, lane: str):
    base = _lanes.get(lane)
    if not base:
        return
    try:
        r = await c.get(f"{base.rstrip('/')}/check",
                        headers={"Authorization": f"Bearer {await lane_token()}"})
    except Exception as e:
        log.info("login check %s skipped: %s", lane, type(e).__name__)  # lane:<x> already alerts
        return
    if r.status_code == 409:
        log.info("login check %s skipped: lane busy", lane)
        return
    if r.status_code == 401:
        global _lane_token
        _lane_token = None  # refetch next time
    try:
        js = r.json()
    except ValueError:
        js = {}
    if r.status_code != 200:
        await _record(f"login:{lane}", False, f"HTTP {r.status_code}: {str(js)[:150]}", down_after=1)
        return
    if "logged_in" in js:
        ok = js["logged_in"] is True
        detail = "logged in" if ok else f"NOT logged in: {json.dumps(js)[:150]} -> {base}/login?token=..."
    else:  # clapper: phone + app
        ok = js.get("device") == "device" and bool(js.get("clapper_installed"))
        detail = "Pixel attached, Clapper installed" if ok else f"phone problem: {json.dumps(js)[:150]}"
    await _record(f"login:{lane}", ok, detail, down_after=1)


async def logins_once():
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5)) as c:
        await asyncio.gather(*(check_login(c, l) for l in LOGIN_LANES))


# ---------------------------------------------------------------- self-heal
def _target_host(target: str) -> Optional[str]:
    if target == "brain":
        return "brain"
    if target.startswith("lane:"):
        return target.split(":", 1)[1]
    return None


async def auto_restart():
    if not AUTO_RESTART:
        return
    for target, s in list(_state.items()):
        host = _target_host(target)
        if not host or host not in FLEET or host == SELF or s.get("ok") is not False:
            continue
        if _state.get(f"ssh:{host}", {}).get("ok") is not True:
            continue  # Pi itself is gone: a restart can't help, a human must
        if time.time() - _last_restart.get(target, 0) < RESTART_COOLDOWN:
            continue
        _last_restart[target] = time.time()
        res = await do_action(host, "restart", who="auto")
        await ops_log("restart", host, target, "ok" if res.get("ok") else "failed",
                      f"exit {res.get('rc')}: {res['output'][-300:]}")
        await _alert(f"Auto-restart: {host}",
                     f"{target} was down but {host} answers SSH, so restarted "
                     f"{' '.join(FLEET[host])}: {res['output'][-300:]}", "default", "wrench")


_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9@._-]{0,80}")


def _unit_ok(name: str) -> bool:
    return bool(_UNIT_NAME.fullmatch(name or ""))


async def _restart_dead_units():
    for host, units in FLEET.items():
        if host == SELF or _state.get(f"ssh:{host}", {}).get("ok") is not True:
            continue
        detail = _state.get(f"lane:{host}", {}).get("detail") or ""
        states = (SNAP.get(host) or {}).get("units") or {}
        for unit in units:
            if not _unit_ok(unit):
                continue
            allowed, why = restart_decision(host, states.get(unit), detail, host == SELF)
            if not allowed:
                continue
            key = f"{host}:{unit}"
            times = _restart_times.setdefault(key, [])
            now = time.time()
            if not under_cap(times, now):
                if now - _restart_cap_alert.get(key, 0) > RESTART_COOLDOWN:
                    _restart_cap_alert[key] = now
                    await ops_log("restart", host, unit, "skipped", "per-unit cap (3/hour)")
                    await _alert(f"Restart cap: {host}",
                                 f"{unit} is still down and already restarted 3 times this hour. Leaving it.",
                                 "high", "warning")
                continue
            global _global_cap_alert
            if not global_under_cap(_repair_times, now):
                if now - _global_cap_alert > RESTART_COOLDOWN:
                    _global_cap_alert = now
                    await ops_log("restart", host, unit, "skipped", "repair budget used up (fleet-wide cap)")
                    await _alert("Repair budget used up",
                                 f"{unit} on {host} is down but the fleet-wide hourly repair budget is used up. Leaving it.",
                                 "high", "warning")
                continue
            rc, out = await run(
                host, f"sudo -n systemctl reset-failed {unit}; sudo -n systemctl restart {unit} && systemctl is-active {unit}",
                timeout=120)
            times.append(now)
            _repair_times.append(now)
            await ops_log("restart", host, unit, "ok" if rc == 0 else "failed", f"exit {rc}: {out[-300:]}")
            await _alert(f"Auto-restart: {unit}",
                         f"{why} on {host}. exit {rc}: {out[-300:]}", "default", "wrench")


async def _rerun_backups():
    for host in FLEET:
        if host == SELF:
            continue
        if _state.get(f"backup:{host}", {}).get("ok") is not False:
            continue
        if _state.get(f"ssh:{host}", {}).get("ok") is not True:
            continue
        if time.time() - _backup_at.get(host, 0) < BACKUP_COOLDOWN:
            continue
        _backup_at[host] = time.time()
        rc, out = await run(host, BACKUP_RERUN, timeout=600)
        await ops_log("backup_rerun", host, "pi-backup.service", "ok" if rc == 0 else "failed", f"exit {rc}: {out[-300:]}")
        await _alert(f"Backup rerun: {host}", f"exit {rc}: {out[-300:]}", "default", "wrench")


async def _clear_disks():
    home = f"/home/{PI_USER}"
    try:
        script = disk_script(home)
    except ValueError as exc:
        log.warning("disk cleanup refused: %s", exc)
        return
    for host, snap in list(SNAP.items()):
        if (snap or {}).get("disk_pct", 0) < DISK_WARN:
            continue
        if host != SELF and _state.get(f"ssh:{host}", {}).get("ok") is not True:
            continue
        if time.time() - _disk_at.get(host, 0) < BACKUP_COOLDOWN:
            continue
        _disk_at[host] = time.time()
        rc, out = await run(host, script, timeout=180)
        await ops_log("disk_cleanup", host, "/", "ok" if rc == 0 else "failed",
                      f"disk was {snap.get('disk_pct')}%. exit {rc}: {out[-300:]}")
        await _alert(f"Disk cleanup: {host}",
                     f"disk was {snap.get('disk_pct')}%. exit {rc}: {out[-300:]}", "default", "wrench")


async def remediate():
    await _restart_dead_units()
    await _rerun_backups()
    await _clear_disks()
    from overseer import repair
    await repair.maybe_repair()


async def fleet_loop():
    next_login = time.time() + LOGIN_FIRST_DELAY
    while True:
        try:
            await asyncio.gather(*(check_host(h) for h in FLEET))
            if AUTO_REPAIR:
                await remediate()
            else:
                await auto_restart()
            if LOGIN_LANES and time.time() >= next_login:
                next_login = time.time() + LOGIN_INTERVAL
                await logins_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("fleet pass crashed; continuing")
        await asyncio.sleep(FLEET_INTERVAL)


# ---------------------------------------------------------------- actions
async def do_action(host: str, action: str, lines: int = 200, who: str = "api") -> dict:
    if host not in FLEET:
        raise ValueError(f"host must be one of {sorted(FLEET)}")
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {list(ACTIONS)}")
    if host == SELF and action in SELF_FORBIDDEN:
        raise ValueError(f"'{action}' on overseer itself would kill this request; ssh in instead")
    units = " ".join(FLEET[host])
    if action == "status":
        try:
            d = await probe(host)
            d["problems"] = problems(d)
            return {"host": host, "action": action, "ok": True, "output": json.dumps(d), "data": d}
        except Exception as e:
            return {"host": host, "action": action, "ok": False, "output": str(e)}
    lines = max(10, min(int(lines), 1000))
    cmd, timeout = {
        "logs": (" ; ".join(f"echo '== {u}'; sudo -n journalctl -u {u} -n {lines} --no-pager -o short-iso"
                            for u in FLEET[host]), 60),
        "check": ("~/pi-uploader/scripts/check.sh", 180),
        "restart": (f"sudo -n systemctl restart {units} && systemctl is-active {units}", 120),
        "update": ("sudo -n ~/pi-uploader/scripts/update.sh", 900),
        "reboot": ("sudo -n systemd-run --on-active=3 systemctl reboot && echo 'rebooting in 3s'", 30),
    }[action]
    rc, out = await run(host, cmd, timeout=timeout)
    if action != "logs" and _event:
        await asyncio.to_thread(_event, "action", f"{action} {host}", f"by {who}, exit {rc}: {out[-500:]}")
    return {"host": host, "action": action, "ok": rc == 0, "rc": rc, "output": out[-20000:]}


def host_view(host: str, now: Optional[float] = None) -> dict:
    """One host for /fleet. Stale views omit cached disk/temp/mem so they cannot look current."""
    now = time.time() if now is None else now
    snap = SNAP.get(host) or {}
    last_ok = snap.get("last_ok")
    limit = STALE_POLLS * FLEET_INTERVAL
    stale = last_ok is None or (now - last_ok) > limit
    base = {
        "ssh": _state.get(f"ssh:{host}", {}).get("detail"),
        "last_ok": last_ok,
        "stale": stale,
        "checked": snap.get("checked"),
        "problem": snap.get("problem"),
    }
    if stale:
        return base
    fresh = {k: v for k, v in snap.items() if k not in ("problem",)}
    fresh.update(base)
    return fresh


def snapshot() -> dict:
    return {h: host_view(h) for h in FLEET}
