"""Flow repair for the browser lanes.

Runs only when brain has paused a lane after two flow-step failures, and
only when AUTO_REPAIR=1. Classification uses the local models first. A
selector patch is tested with the lane's /dryrun, which stops before Post
or Share. A passing dry run opens a pull request. Nothing here merges it,
posts a video, or edits a credential.
"""
import base64
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

import httpx

from lanes.common.flow import load_flow, validate_flow_patch
from overseer.guardrails import REPAIR_LIMIT_PER_DAY, parse_model_json, redact

log = logging.getLogger("overseer.repair")

AUTO_REPAIR = os.environ.get("AUTO_REPAIR", "0") == "1"
REPO = os.environ.get("REPAIR_REPO", "bemor187/pi-uploader")
REPAIR_ORDER = [s.strip() for s in os.environ.get(
    "REPAIR_AGENTS", "garlic,gemini,groq,openrouter,deepseek").split(",") if s.strip()]
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "google/gemma-4-26b-a4b-it:free")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "")
FLOW_FILES = {
    "tiktok": "lanes/tiktok/tiktok_flow.json",
    "insta": "lanes/insta/insta_flow.json",
}
CLASSIFY_ORDER = ("local", "garlic", "msi")

_alert = None
_ask = None
_agents = []
_run = None
_api_token = ""
_brain = ""
_db = None
_q = None
_busy = False


def init(alert, ask, agents, run, db, q, api_token: str, brain_url: str):
    global _alert, _ask, _agents, _run, _db, _q, _api_token, _brain
    _alert, _ask, _agents, _run = alert, ask, list(agents), run
    _db, _q = db, q
    _api_token = api_token or ""
    _brain = (brain_url or "").rstrip("/")


def _headers() -> dict:
    return {"Authorization": f"Bearer {_api_token}"} if _api_token else {}


def _gh_headers() -> Optional[dict]:
    token = os.environ.get("REPAIR_GH_TOKEN", "").strip()
    if not token:
        return None
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def _ensure_tables():
    with _db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS repairs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, lane TEXT,
                repairer TEXT, result TEXT, detail TEXT, pr_url TEXT);
            CREATE TABLE IF NOT EXISTS repair_prs (
                lane TEXT PRIMARY KEY, pr_url TEXT, branch TEXT, number INTEGER,
                opened REAL, applied INTEGER DEFAULT 0);
            """
        )


def _log_repair(lane: str, repairer: str, result: str, detail: str, pr_url: str = ""):
    _ensure_tables()
    with _db() as con:
        con.execute(
            "INSERT INTO repairs (ts, lane, repairer, result, detail, pr_url) VALUES (?,?,?,?,?,?)",
            (time.time(), lane, repairer, result, redact(detail)[:2000], pr_url),
        )


def attempts_today(lane: str) -> int:
    _ensure_tables()
    rows = _q("SELECT ts FROM repairs WHERE lane=? AND result='attempt' AND ts>?",
              (lane, time.time() - 86400))
    return len(rows)


_UPDATE_RETRY = 3600


def _recent_result(lane: str, result: str) -> bool:
    """True when this lane already logged result inside the retry window."""
    rows = _q(
        "SELECT 1 FROM repairs WHERE lane=? AND result=? AND ts>?",
        (lane, result, time.time() - _UPDATE_RETRY),
    )
    return bool(rows)


def _agent(name: str) -> Optional[dict]:
    for agent in _agents:
        if agent["name"] == name:
            return agent
    return None


async def _classify(detail: str, aria: str) -> str:
    prompt = "Failure:\n" + redact(detail)[:1200] + "\n\nPage:\n" + redact(aria)[:2000]
    system = "Reply with exactly one word: flow, login, or other."
    for name in CLASSIFY_ORDER:
        agent = _agent(name)
        if not agent or not agent.get("model"):
            continue
        try:
            text = await _ask(agent, agent["model"], prompt, system, timeout=90)
        except Exception as exc:
            log.info("classify %s skipped: %s", name, type(exc).__name__)
            continue
        word = (text or "").strip().lower().split()[:1]
        if word and word[0].strip(".,") in ("flow", "login", "other"):
            return word[0].strip(".,")
    return "flow"


def _key(name: str) -> str:
    return os.environ.get(name, "").strip()


async def _chat(client: httpx.AsyncClient, url: str, key: str, model: str, prompt: str,
                image: Optional[bytes] = None) -> str:
    content = prompt
    if image:
        b64 = base64.b64encode(image).decode()
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
        ]
    response = await client.post(
        url.rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "messages": [{"role": "user", "content": content}], "stream": False},
    )
    if response.status_code in (401, 402, 403, 429):
        raise RuntimeError(f"skip {response.status_code}")
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


async def _repairer_reply(name: str, prompt: str, image: Optional[bytes]) -> Optional[str]:
    """One repairer. None means skip (missing key, quota, or Cloudflare block)."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client:
        if name == "garlic":
            agent = _agent("garlic")
            if not agent or not agent.get("model"):
                return None
            return await _ask(agent, agent["model"], prompt, "", timeout=120)
        if name == "gemini":
            key = _key("GEMINI_API_KEY")
            if not key:
                return None
            return await _chat(client, "https://generativelanguage.googleapis.com/v1beta/openai",
                               key, GEMINI_MODEL, prompt, image)
        if name == "groq":
            key = _key("GROQ_API_KEY")
            if not key:
                return None
            listed = await client.get("https://api.groq.com/openai/v1/models",
                                      headers={"Authorization": f"Bearer {key}"})
            if listed.status_code != 200:
                raise RuntimeError(f"skip {listed.status_code}")
            ids = [m.get("id") for m in listed.json().get("data", []) if m.get("id")]
            model = GROQ_MODEL if GROQ_MODEL in ids else next(
                (i for i in ids if "llama" in i and "versatile" in i), ids[0] if ids else "")
            if not model:
                return None
            return await _chat(client, "https://api.groq.com/openai/v1", key, model, prompt)
        if name == "openrouter":
            key = _key("OPENROUTER_API_KEY")
            if not key or not OPENROUTER_MODEL.endswith(":free"):
                return None
            info = await client.get("https://openrouter.ai/api/v1/key",
                                    headers={"Authorization": f"Bearer {key}"})
            if info.status_code != 200:
                raise RuntimeError(f"skip {info.status_code}")
            remaining = (info.json().get("data") or {}).get("limit_remaining")
            if remaining == 0:
                raise RuntimeError("skip 429")
            return await _chat(client, "https://openrouter.ai/api/v1", key, OPENROUTER_MODEL, prompt)
        if name == "deepseek":
            key = _key("DEEPSEEK_API_KEY")
            if not key:
                return None
            return await _chat(client, "https://api.deepseek.com", key, DEEPSEEK_MODEL, prompt)
    return None


async def _brain_json(method: str, path: str, body: Optional[dict] = None):
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.request(method, _brain + path, headers=_headers(), json=body)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()


async def _page_text(host: str, job_id: str) -> tuple:
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", job_id or ""):
        return "", None
    text_rc, text = await _run(host, f"head -c 12000 ~/uploader-work/debug/{job_id}.txt", timeout=30)
    aria = text if text_rc == 0 else ""
    image = None
    size_rc, size = await _run(host, f"stat -c %s ~/uploader-work/debug/{job_id}.png", timeout=20)
    if size_rc == 0 and size.strip().isdigit() and int(size.strip()) < 1_500_000:
        rc, raw = await _run(host, f"base64 -w0 ~/uploader-work/debug/{job_id}.png", timeout=30)
        if rc == 0 and raw.strip():
            try:
                image = base64.b64decode(raw.strip(), validate=False)
            except Exception:
                image = None
    return aria, image


def _prompt(lane: str, base: dict, detail: str, aria: str) -> str:
    return (
        "The upload flow broke. Return ONLY the corrected flow JSON object. "
        "Keep every step id and action. You may change selector, text, or name. "
        "Do not add steps. Do not wrap the JSON in markdown.\n\n"
        "Current flow:\n" + json.dumps(base) + "\n\nFailure:\n" + redact(detail)[:1500]
        + "\n\nPage text:\n" + redact(aria)[:8000]
    )


async def _dry_run(lane: str, patched: dict) -> dict:
    token = os.environ.get("LANE_TOKEN", "")
    # brain's LANE_TOKEN is the one the lanes check. Overseer may have its own copy.
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=10)) as client:
        response = await client.post(
            f"http://{lane}:8100/dryrun",
            headers={"Authorization": f"Bearer {token}"} if token else {},
            json={"flow": patched},
        )
        try:
            body = response.json()
        except Exception:
            body = {"ok": False, "error": response.text[:300]}
        body["status"] = response.status_code
        return body


async def _open_pr(lane: str, patched: dict, repairer: str, dry: dict) -> tuple:
    headers = _gh_headers()
    if not headers:
        raise RuntimeError("REPAIR_GH_TOKEN is not set")
    path = FLOW_FILES[lane]
    branch = f"repair/{lane}-{time.strftime('%Y%m%d-%H%M')}"
    async with httpx.AsyncClient(timeout=30) as client:
        ref = await client.get(f"https://api.github.com/repos/{REPO}/git/ref/heads/main", headers=headers)
        ref.raise_for_status()
        base_sha = ref.json()["object"]["sha"]
        made = await client.post(
            f"https://api.github.com/repos/{REPO}/git/refs", headers=headers,
            json={"ref": "refs/heads/" + branch, "sha": base_sha},
        )
        made.raise_for_status()
        current = await client.get(
            f"https://api.github.com/repos/{REPO}/contents/{path}?ref={branch}", headers=headers)
        sha = current.json().get("sha") if current.status_code == 200 else None
        put = await client.put(
            f"https://api.github.com/repos/{REPO}/contents/{path}", headers=headers,
            json={
                "message": f"fix({lane}): repair upload selectors",
                "content": base64.b64encode(json.dumps(patched, indent=2).encode()).decode(),
                "branch": branch,
                **({"sha": sha} if sha else {}),
            },
        )
        put.raise_for_status()
        dry_text = redact(json.dumps(dry)[:1500])
        body = (
            f"## Summary\n\nOverseer dry-ran a selector repair for `{lane}` "
            f"with `{repairer}`. The live flow file is unchanged until this merges.\n\n"
            f"## Dry run\n\n```\n{dry_text}\n```\n\n"
            "## Notes\n\nNo post was made. Merging does not publish a video.\n"
        )
        pr = await client.post(
            f"https://api.github.com/repos/{REPO}/pulls", headers=headers,
            json={"title": f"fix({lane}): repair upload selectors", "head": branch,
                  "base": "main", "body": body},
        )
        pr.raise_for_status()
        payload = pr.json()
        return payload["html_url"], payload["number"], branch


async def _remember_pr(lane: str, url: str, branch: str, number: int):
    _ensure_tables()
    with _db() as con:
        con.execute(
            "INSERT INTO repair_prs (lane, pr_url, branch, number, opened, applied) VALUES (?,?,?,?,?,0) "
            "ON CONFLICT(lane) DO UPDATE SET pr_url=excluded.pr_url, branch=excluded.branch, "
            "number=excluded.number, opened=excluded.opened, applied=0",
            (lane, url, branch, number, time.time()),
        )


async def repair_lane(lane: str, reason: str):
    if lane not in FLOW_FILES:
        await _alert(f"Repair skipped: {lane}", "This lane has no flow file. It stays paused.", "high", "warning")
        return
    if attempts_today(lane) >= REPAIR_LIMIT_PER_DAY:
        await _alert(f"Repair cap: {lane}",
                     f"{lane} already had {REPAIR_LIMIT_PER_DAY} repair attempts today. It stays paused.",
                     "high", "warning")
        return
    job_id = reason.split(":", 1)[0].strip()
    aria, image = await _page_text(lane, job_id)
    kind = await _classify(reason, aria)
    if kind == "login":
        await _alert(
            f"Login needed: {lane}",
            f"{lane} is paused. On the PC run: python scripts/export-login.py {lane}",
            "high", "warning")
        return
    base = load_flow(_flow_on_overseer(lane))
    if not base.get("steps"):
        await _alert(f"Repair skipped: {lane}", "The flow file on overseer has no steps.", "high", "warning")
        return
    prompt = _prompt(lane, base, reason, aria)
    await _alert(f"Repair started: {lane}", f"Classified as {kind}. Asking the repairers.", "default", "wrench")
    for name in REPAIR_ORDER:
        for _try in (1, 2):
            if attempts_today(lane) >= REPAIR_LIMIT_PER_DAY:
                await _alert(f"Repair cap: {lane}",
                             f"{lane} hit {REPAIR_LIMIT_PER_DAY} attempts today. It stays paused.",
                             "high", "warning")
                return
            try:
                reply = await _repairer_reply(name, prompt, image if name == "gemini" else None)
            except RuntimeError as exc:
                if str(exc).startswith("skip"):
                    log.info("repairer %s skipped: %s", name, exc)
                    break
                reply = None
                log.info("repairer %s failed: %s", name, exc)
            except Exception as exc:
                log.info("repairer %s failed: %s", name, type(exc).__name__)
                reply = None
            if not reply:
                break
            _log_repair(lane, name, "attempt", f"try {_try}")
            try:
                patched = parse_model_json(reply)
                ok, why = validate_flow_patch(base, patched)
            except Exception as exc:
                ok, why = False, str(exc)
            if not ok:
                prompt += f"\n\nThat was rejected ({why}). Return only the corrected flow JSON."
                continue
            dry = await _dry_run(lane, patched)
            if dry.get("ok") is True and dry.get("status") == 200:
                try:
                    url, number, branch = await _open_pr(lane, patched, name, dry)
                except Exception as exc:
                    await _alert(f"Repair PR failed: {lane}",
                                 f"{name} passed the dry run but opening the PR failed: {type(exc).__name__}",
                                 "high", "warning")
                    _log_repair(lane, name, "pr-failed", type(exc).__name__)
                    return
                await _remember_pr(lane, url, branch, number)
                _log_repair(lane, name, "pr", url, url)
                await _alert(f"Repair PR: {lane}",
                             f"{name} passed the dry run. Review and merge: {url} "
                             "The lane stays paused until then. No video was posted.",
                             "default", "white_check_mark")
                return
            prompt += "\n\nDry run failed: " + redact(json.dumps(dry)[:800]) + "\nReturn only the corrected flow JSON."
    await _alert(f"Repair failed: {lane}",
                 f"Every repairer failed for {lane}. The lane stays paused. Fix the flow by hand.",
                 "high", "warning")


def _flow_on_overseer(lane: str) -> Path:
    here = Path(__file__).resolve().parents[1]
    for root in (here, Path("/opt/uploader"), Path.home() / "pi-uploader"):
        candidate = root / FLOW_FILES[lane]
        if candidate.is_file():
            return candidate
    return here / FLOW_FILES[lane]


async def _check_merged():
    headers = _gh_headers()
    if not headers:
        return
    _ensure_tables()
    rows = _q("SELECT lane, pr_url, number FROM repair_prs WHERE applied=0 AND number IS NOT NULL")
    async with httpx.AsyncClient(timeout=20) as client:
        for row in rows:
            response = await client.get(
                f"https://api.github.com/repos/{REPO}/pulls/{row['number']}", headers=headers)
            if response.status_code != 200 or not response.json().get("merged"):
                continue
            lane = row["lane"]
            if _recent_result(lane, "updated"):
                rc, out = 0, ""
            elif _recent_result(lane, "update-failed"):
                continue
            else:
                try:
                    rc, out = await _run(lane, "sudo -n ~/pi-uploader/scripts/update.sh", timeout=900)
                except Exception as exc:
                    rc, out = 1, type(exc).__name__
                if rc != 0:
                    _log_repair(lane, "update", "update-failed", f"exit {rc}")
                    await _alert(
                        f"Repair update failed: {lane}",
                        f"{row['pr_url']} is merged but update.sh exited {rc}. "
                        "The lane stays paused. Nothing was posted.\n" + redact(out[-200:]),
                        "high", "warning")
                    continue
                _log_repair(lane, "update", "updated", "exit 0")
            try:
                resumed = await _brain_json("POST", f"/lanes/{lane}/resume")
            except Exception as exc:
                resumed = exc
            if not isinstance(resumed, dict):
                if not _recent_result(lane, "resume-failed"):
                    why = type(resumed).__name__ if isinstance(resumed, Exception) else "no resume"
                    _log_repair(lane, "update", "resume-failed", why)
                    await _alert(
                        f"Repair resume failed: {lane}",
                        f"{row['pr_url']} is merged and update.sh finished, but the lane "
                        f"was not resumed ({why}). It stays paused. Nothing was posted.",
                        "high", "warning")
                continue
            with _db() as con:
                con.execute("UPDATE repair_prs SET applied=1 WHERE lane=?", (lane,))
            await _alert(
                f"Repair merged: {lane}",
                f"{row['pr_url']} is merged and update.sh exited {rc}. The lane is resumed. "
                "Say if you want one test post. Nothing was posted automatically.",
                "default", "white_check_mark")


async def maybe_repair():
    """One pass: apply a merged repair if there is one, otherwise start one paused lane."""
    global _busy
    if not AUTO_REPAIR or _busy or _db is None:
        return
    _busy = True
    try:
        _ensure_tables()
        await _check_merged()
        lanes = await _brain_json("GET", "/lanes")
        if not isinstance(lanes, dict):
            return
        for lane, info in lanes.items():
            if not isinstance(info, dict) or not info.get("paused"):
                continue
            if _q("SELECT 1 FROM repair_prs WHERE lane=? AND applied=0", (lane,)):
                continue  # a PR is already waiting
            await repair_lane(lane, info.get("reason") or "")
            return
    except Exception:
        log.exception("repair pass failed")
    finally:
        _busy = False


def recent(limit: int = 20) -> list:
    if _q is None:
        return []
    try:
        return _q("SELECT ts, lane, repairer, result, detail, pr_url FROM repairs ORDER BY id DESC LIMIT ?",
                  (limit,))
    except Exception:
        return []
