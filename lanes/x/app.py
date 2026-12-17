"""X (Twitter) uploader for the Clapper Pi (Pixel 3a via ADB).

Supports:
  - text posts
  - image + text posts
  - replies to a specific post (by URL or status ID)

Usage (on the clapper Pi):
  cd /opt/uploader
  ./venv/bin/python -m lanes.x.app --text \"Hello from the Pi\" 
  ./venv/bin/python -m lanes.x.app --text \"Nice one\" --image /path/to/photo.jpg
  ./venv/bin/python -m lanes.x.app --text \"Agreed\" --reply-to \"https://x.com/user/status/1234567890\"

Calibrate the flow with: python -m lanes.x.dump_ui
"""
import argparse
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
from lanes.common.lane import DEBUG_DIR, LaneError

ADB = os.environ.get(\"ADB\", \"adb\")
SERIAL = os.environ.get(\"ADB_SERIAL\", \"\")
PACKAGE = os.environ.get(\"X_PACKAGE\", \"com.twitter.android\")
FLOW_FILE = Path(os.environ.get(\"X_FLOW\", str(Path(__file__).with_name(\"x_flow.json\"))))
REMOTE_DIR = \"/sdcard/DCIM/Uploader\"

async def adb(*args: str, timeout: float = 120, check: bool = True) -> str:
    cmd = [ADB] + ([\"-s\", SERIAL] if SERIAL else []) + list(args)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise LaneError(f\"adb timed out: {' '.join(args)}\")
    text = out.decode(errors=\"replace\")
    if check and proc.returncode != 0:
        raise LaneError(f\"adb {' '.join(args)} failed: {text.strip()}\")
    return text

async def shell(cmd: str, **kw) -> str:
    return await adb(\"shell\", cmd, **kw)

async def ensure_device():
    out = await adb(\"get-state\", check=False, timeout=15)
    if not adb_state_is_device(out):
        raise LaneError(f\"phone not available over adb ({out.strip()}); check USB cable and debugging\")
    await shell(\"input keyevent KEYCODE_WAKEUP\")
    await shell(\"wm dismiss-keyguard\", check=False)
    await shell(\"svc power stayon usb\", check=False)

_BOUNDS = re.compile(r\"\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]\")

async def dump_nodes() -> list[dict]:
    await shell(\"rm -f /sdcard/ui.xml; uiautomator dump /sdcard/ui.xml\", check=False, timeout=30)
    xml = await shell(\"cat /sdcard/ui.xml\", check=False)
    start = xml.find(\"<?xml\")
    if start < 0:
        return []
    try:
        root = ET.fromstring(xml[start:].strip())
    except ET.ParseError:
        return []
    nodes = []
    for n in root.iter(\"node\"):
        m = _BOUNDS.match(n.get(\"bounds\", \"\"))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({
            \"text\": n.get(\"text\", \"\"), \"desc\": n.get(\"content-desc\", \"\"),
            \"id\": n.get(\"resource-id\", \"\"), \"class\": n.get(\"class\", \"\"),
            \"clickable\": n.get(\"clickable\") == \"true\", \"enabled\": n.get(\"enabled\") == \"true\",
            \"x\": (x1 + x2) // 2, \"y\": (y1 + y2) // 2,
        })
    return nodes

def _matches(node: dict, match: dict) -> bool:
    for key in (\"text\", \"desc\", \"id\", \"class\"):
        if key in match and node[key] != match[key]:
            return False
    for key in (\"text\", \"desc\", \"id\"):
        rk = f\"{key}_re\"
        if rk in match and not re.search(match[rk], node[key], re.I):
            return False
    if \"any_re\" in match and not any(re.search(match[\"any_re\"], node[k], re.I) for k in (\"text\", \"desc\", \"id\")):
        return False
    if match.get(\"enabled\") and not node[\"enabled\"]:
        return False
    return True

async def find(match: dict, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    while True:
        nodes = await dump_nodes()
        hits = [n for n in nodes if _matches(n, match)]
        if hits:
            return hits[match.get(\"index\", 0)] if len(hits) > match.get(\"index\", 0) else hits[0]
        if time.monotonic() > deadline:
            return None
        await asyncio.sleep(1.2)

async def tap(node: dict):
    await shell(f\"input tap {node['x']} {node['y']}\")

async def type_text(text: str):
    ime = await shell(\"settings get secure default_input_method\", check=False)
    if \"com.android.adbkeyboard\" in ime:
        b64 = base64.b64encode(text.encode()).decode()
        await shell(f\"am broadcast -a ADB_INPUT_B64 --es msg {b64}\")
        return
    ascii_text = text.encode(\"ascii\", \"ignore\").decode()
    if ascii_text != text:
        print(\"warning: non-ASCII dropped; install ADBKeyBoard for full unicode\")
    for i, line in enumerate(ascii_text.split(\"\\n\")):
        if i:
            await shell(\"input keyevent KEYCODE_ENTER\")
        if line:
            esc = line.replace(\"%\", r\"\\%\").replace(\" \", \"%s\")
            await shell(f\"input text {shlex.quote(esc)}\")

async def push_image(image: Path, job_id: str) -> str:
    remote = f\"{REMOTE_DIR}/{job_id}{image.suffix}\"
    await shell(f\"mkdir -p {REMOTE_DIR}\")
    await adb(\"push\", str(image), remote, timeout=300)
    await shell(f\"touch {remote}\")
    await shell(f\"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote}\", check=False)
    return remote

async def open_compose(reply_to: str | None = None):
    await shell(f\"am force-stop {PACKAGE}\", check=False)
    if reply_to:
        if reply_to.startswith(\"http\"):
            await shell(f\"am start -a android.intent.action.VIEW -d {shlex.quote(reply_to)} -p {PACKAGE}\", check=False)
        else:
            await shell(f\"am start -a android.intent.action.VIEW -d https://x.com/i/status/{reply_to} -p {PACKAGE}\", check=False)
        await asyncio.sleep(4)
    else:
        await shell(f\"monkey -p {PACKAGE} -c android.intent.category.LAUNCHER 1\", check=False)

async def run_flow(text: str, has_image: bool):
    flow = json.loads(FLOW_FILE.read_text())
    for i, step in enumerate(flow.get(\"steps\", [])):
        action = step[\"action\"]
        timeout = step.get(\"timeout\", 20)
        optional = step.get(\"optional\", False)
        label = step.get(\"label\", f\"step {i}\")
        if action == \"sleep\":
            await asyncio.sleep(step.get(\"seconds\", 1))
            continue
        if action == \"key\":
            await shell(f\"input keyevent {step['key']}\")
            continue
        if action == \"type_text\":
            await type_text(text)
            continue
        if action == \"hide_keyboard\":
            if \"mInputShown=true\" in await shell(\"dumpsys input_method\", check=False):
                await shell(\"input keyevent KEYCODE_BACK\")
                await asyncio.sleep(1)
            continue
        if action == \"attach_image\":
            if not has_image:
                continue
            node = await find({\"desc_re\": \"(photo|image|media|gallery|attach)\", \"id_re\": \"media|gallery|attach\"}, timeout)
            if node:
                await tap(node)
                await asyncio.sleep(2)
                newest = await find({\"id_re\": \"thumbnail|check|select\", \"index\": 0}, 10)
                if newest:
                    await tap(newest)
                done = await find({\"text_re\": \"^(Done|Add|Next)$\"}, 8)
                if done:
                    await tap(done)
            continue
        node = await find(step.get(\"match\", {}), timeout)
        if node is None:
            if optional:
                continue
            raise LaneError(f\"X flow stuck at '{label}': nothing matched {step.get('match')}\")
        if action == \"tap\":
            await tap(node)
            await asyncio.sleep(step.get(\"after\", 1.2))
        elif action == \"wait\":
            pass
        else:
            raise LaneError(f\"unknown flow action {action}\")

async def post(text: str, image: Path | None = None, reply_to: str | None = None, job_id: str = \"x\") -> dict:
    try:
        await ensure_device()
        remote = None
        if image:
            remote = await push_image(image, job_id)
        await open_compose(reply_to)
        await run_flow(text, bool(image))
        return {\"detail\": \"posted to X\", \"reply_to\": reply_to}
    except Exception:
        try:
            await shell(f\"screencap -p /sdcard/{job_id}.png\", check=False)
            await adb(\"pull\", f\"/sdcard/{job_id}.png\", str(DEBUG_DIR / f\"{job_id}.png\"), check=False)
            await shell(f\"rm -f /sdcard/{job_id}.png\", check=False)
        except Exception:
            pass
        raise
    finally:
        if remote:
            await asyncio.sleep(30)
            await shell(f\"rm -f {remote}\", check=False)

async def check() -> dict:
    await ensure_device()
    pkgs = await shell(\"pm list packages\", check=False)
    return {
        \"device\": (await adb(\"get-state\", check=False)).strip(),
        \"x_installed\": f\"package:{PACKAGE}\" in pkgs,
        \"package\": PACKAGE,
    }

def main():
    p = argparse.ArgumentParser(description=\"Post text/image or reply on X via the Pixel on Clapper Pi\")
    p.add_argument(\"--text\", required=True, help=\"Post or reply text\")
    p.add_argument(\"--image\", type=Path, help=\"Local image path to attach\")
    p.add_argument(\"--reply-to\", help=\"Tweet URL or status ID to reply to\")
    p.add_argument(\"--job-id\", default=\"cli\", help=\"Debug id\")
    args = p.parse_args()
    if args.image and not args.image.exists():
        raise SystemExit(f\"image not found: {args.image}\")
    result = asyncio.run(post(args.text, args.image, args.reply_to, args.job_id))
    print(json.dumps(result, indent=2))

if __name__ == \"__main__\":
    main()
