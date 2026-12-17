"""X (Twitter) FastAPI lane for the Clapper Pi (Pixel 3a via ADB).

Posts text, text+image, or replies. Brain dispatches jobs here.
Calibrate UI with: python -m lanes.x.dump_ui
"""
import asyncio
import base64
import json
import os
import re
import shlex
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from lanes.common.adb_state import adb_state_is_device
from lanes.common.lane import DEBUG_DIR, LaneError, create_app

ADB = os.environ.get("ADB", "adb")
SERIAL = os.environ.get("ADB_SERIAL", "")
PACKAGE = os.environ.get("X_PACKAGE", "com.twitter.android")
FLOW_FILE = Path(os.environ.get("X_FLOW", str(Path(__file__).with_name("x_flow.json"))))
REMOTE_DIR = "/sdcard/DCIM/Uploader"
REPLY_PREFIX = "__REPLYTO__:"

async def adb(*args: str, timeout: float = 120, check: bool = True) -> str:
    cmd = [ADB] + (["-s", SERIAL] if SERIAL else []) + list(args)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise LaneError(f"adb timed out: {' '.join(args)}")
    text = out.decode(errors="replace")
    if check and proc.returncode != 0:
        raise LaneError(f"adb {' '.join(args)} failed: {text.strip()}")
    return text

async def shell(cmd: str, **kw) -> str:
    return await adb("shell", cmd, **kw)

async def ensure_device():
    out = await adb("get-state", check=False, timeout=15)
    if not adb_state_is_device(out):
        raise LaneError(f"phone not available over adb ({out.strip()}); check USB cable and debugging")
    await shell("input keyevent KEYCODE_WAKEUP")
    await shell("wm dismiss-keyguard", check=False)
    await shell("svc power stayon usb", check=False)

_BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

async def dump_nodes() -> list[dict]:
    await shell("rm -f /sdcard/ui.xml; uiautomator dump /sdcard/ui.xml", check=False, timeout=30)
    xml = await shell("cat /sdcard/ui.xml", check=False)
    start = xml.find("<?xml")
    if start < 0:
        return []
    try:
        root = ET.fromstring(xml[start:].strip())
    except ET.ParseError:
        return []
    nodes = []
    for n in root.iter("node"):
        m = _BOUNDS.match(n.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({
            "text": n.get("text", ""), "desc": n.get("content-desc", ""),
            "id": n.get("resource-id", ""), "class": n.get("class", ""),
            "clickable": n.get("clickable") == "true", "enabled": n.get("enabled") == "true",
            "x": (x1 + x2) // 2, "y": (y1 + y2) // 2,
        })
    return nodes

def _matches(node: dict, match: dict) -> bool:
    for key in ("text", "desc", "id", "class"):
        if key in match and node[key] != match[key]:
            return False
    for key in ("text", "desc", "id"):
        rk = f"{key}_re"
        if rk in match and not re.search(match[rk], node[key], re.I):
            return False
    if "any_re" in match and not any(re.search(match["any_re"], node[k], re.I) for k in ("text", "desc", "id")):
        return False
    if match.get("enabled") and not node["enabled"]:
        return False
    return True

async def find(match: dict, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    while True:
        nodes = await dump_nodes()
        hits = [n for n in nodes if _matches(n, match)]
        if hits:
            return hits[match.get("index", 0)] if len(hits) > match.get("index", 0) else hits[0]
        if time.monotonic() > deadline:
            return None
        await asyncio.sleep(1.2)

async def tap(node: dict):
    await shell(f"input tap {node['x']} {node['y']}")

async def type_text(text: str):
    ime = await shell("settings get secure default_input_method", check=False)
    if "com.android.adbkeyboard" in ime:
        b64 = base64.b64encode(text.encode()).decode()
        await shell(f"am broadcast -a ADB_INPUT_B64 --es msg {b64}")
        return
    ascii_text = text.encode("ascii", "ignore").decode()
    if ascii_text != text:
        print("warning: non-ASCII dropped; install ADBKeyBoard for full unicode")
    for i, line in enumerate(ascii_text.split("\n")):
        if i:
            await shell("input keyevent KEYCODE_ENTER")
        if line:
            esc = line.replace("%", r"\%").replace(" ", "%s")
            await shell(f"input text {shlex.quote(esc)}")

async def push_image(image: Path, job_id: str) -> str:
    remote = f"{REMOTE_DIR}/{job_id}{image.suffix}"
    await shell(f"mkdir -p {REMOTE_DIR}")
    await adb("push", str(image), remote, timeout=300)
    await shell(f"touch {remote}")
    await shell(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote}", check=False)
    return remote

async def open_compose(reply_to: str | None = None):
    await shell(f"am force-stop {PACKAGE}", check=False)
    if reply_to:
        url = reply_to if reply_to.startswith("http") else f"https://x.com/i/status/{reply_to}"
        await shell(f"am start -a android.intent.action.VIEW -d {shlex.quote(url)} -p {PACKAGE}", check=False)
        await asyncio.sleep(5)
    else:
        await shell(f"monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1", check=False)

async def run_flow(text: str, has_image: bool, replying: bool):
    flow = json.loads(FLOW_FILE.read_text())
    key = "reply_steps" if replying else "steps"
    steps = flow.get(key) or []
    if not steps:
        raise LaneError(f"X flow has no {key}; calibrate with: python -m lanes.x.dump_ui")
    for i, step in enumerate(steps):
        action = step["action"]
        timeout = step.get("timeout", 20)
        optional = step.get("optional", False)
        label = step.get("label", f"step {i}")
        when = step.get("when")
        if when == "image" and not has_image:
            continue
        if action == "sleep":
            await asyncio.sleep(step.get("seconds", 1))
            continue
        if action == "key":
            await shell(f"input keyevent {step['key']}")
            continue
        if action == "type_text":
            await type_text(text)
            continue
        if action == "hide_keyboard":
            if "mInputShown=true" in await shell("dumpsys input_method", check=False):
                await shell("input keyevent KEYCODE_BACK")
                await asyncio.sleep(1)
            continue
        if action == "attach_image":
            if not has_image:
                continue
            node = await find(step.get("match") or {}, timeout)
            if node is None:
                raise LaneError(f"X flow stuck at '{label}': image was not attached")
            await tap(node)
            await asyncio.sleep(step.get("after", 1.2))
            continue
        node = await find(step.get("match", {}), timeout)
        if node is None:
            if optional:
                continue
            raise LaneError(f"X flow stuck at '{label}': nothing matched {step.get('match')}")
        if action == "tap":
            await tap(node)
            await asyncio.sleep(step.get("after", 1.2))
        elif action == "wait":
            pass
        else:
            raise LaneError(f"unknown flow action {action}")

async def upload(media: Path, caption: str, job_id: str) -> dict:
    """Called by the shared lane /run endpoint. media may be an image or a dummy for text-only."""
    reply_to = None
    text = caption or ""
    if text.startswith(REPLY_PREFIX):
        first, _, rest = text.partition("\n")
        reply_to = first[len(REPLY_PREFIX):].strip()
        text = rest
    size = media.stat().st_size
    has_image = media.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"} and size > 100
    if size > 100 and not has_image:
        raise LaneError("x lane only posts text or an image (jpg, png, webp, gif)")
    remote = None
    try:
        await ensure_device()
        if has_image:
            remote = await push_image(media, job_id)
        await open_compose(reply_to)
        await run_flow(text, has_image, bool(reply_to))
        return {"detail": "posted to X", "reply_to": reply_to or ""}
    except Exception:
        try:
            await shell(f"screencap -p /sdcard/{job_id}.png", check=False)
            await adb("pull", f"/sdcard/{job_id}.png", str(DEBUG_DIR / f"{job_id}.png"), check=False)
            await shell(f"rm -f /sdcard/{job_id}.png", check=False)
        except Exception:
            pass
        raise
    finally:
        if remote:
            await asyncio.sleep(30)
            await shell(f"rm -f {remote}", check=False)

async def check() -> dict:
    await ensure_device()
    pkgs = await shell("pm list packages", check=False)
    return {
        "device": (await adb("get-state", check=False)).strip(),
        "x_installed": f"package:{PACKAGE}" in pkgs,
        "package": PACKAGE,
    }

app = create_app("x", upload, check)
