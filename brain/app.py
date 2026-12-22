"""brain: central upload API + SQLite job queue + per-lane dispatcher.

POST /upload        multipart: file (optional for text-only x), caption, platform
                    ("tiktok", "insta", "clapper", "x", or comma list),
                    optional reply_to (for x), optional callback_url
GET  /status/{id}   job status; a done X job also has post_id and post_url,
                    which the next post in a chain can send as reply_to
GET  /jobs          recent jobs
POST /retry/{id}    re-queue a failed job (media is kept on failure)
POST /approve/{id}  let a draft X job post (APPROVE_TOKEN, not API_TOKEN)
POST /reject/{id}   drop a draft X job without posting (APPROVE_TOKEN)

X jobs start as "draft" and are never dispatched until a person approves them
(X_REQUIRE_APPROVAL=1, the default). The approval key is separate from API_TOKEN,
so an agent that can queue posts cannot approve its own.
GET  /health        brain + lane reachability
"""
import asyncio
import hmac
import logging
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile

from brain.pause import should_pause
from lanes.common.xtext import caption_error, post_fields

log = logging.getLogger("brain")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DATA = Path(os.environ.get("BRAIN_DATA", "/var/lib/uploader"))
DB_PATH = DATA / "jobs.db"
MEDIA = DATA / "media"
API_TOKEN = os.environ.get("API_TOKEN", "")
LANE_TOKEN = os.environ.get("LANE_TOKEN", "")
LANE_TIMEOUT = float(os.environ.get("LANE_TIMEOUT", "1800"))
MAX_CONNECT_ATTEMPTS = int(os.environ.get("MAX_CONNECT_ATTEMPTS", "5"))
LANES = {
    "tiktok": os.environ.get("LANE_TIKTOK", "http://tiktok:8100"),
    "insta": os.environ.get("LANE_INSTA", "http://insta:8100"),
    "clapper": os.environ.get("LANE_CLAPPER", "http://clapper:8100"),
    "x": os.environ.get("LANE_X", "http://clapper:8101"),
}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
ALLOWED_EXT = VIDEO_EXT | IMAGE_EXT
REPLY_PREFIX = "__REPLYTO__:"
APPROVE_TOKEN = os.environ.get("APPROVE_TOKEN", "")
X_REQUIRE_APPROVAL = os.environ.get("X_REQUIRE_APPROVAL", "1").strip().lower() not in ("0", "false", "no", "off")


def needs_approval(platform: str) -> bool:
    return platform == "x" and X_REQUIRE_APPROVAL

# ---------------------------------------------------------------- database
def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con

def init_db():
    DATA.mkdir(parents=True, exist_ok=True)
    MEDIA.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.execute(
            """CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, platform TEXT NOT NULL, caption TEXT,
                media_path TEXT, callback_url TEXT,
                status TEXT NOT NULL,
                attempts INTEGER DEFAULT 0, not_before REAL DEFAULT 0,
                detail TEXT, created REAL, updated REAL)"""
        )
        con.execute(
            "UPDATE jobs SET status='failed', detail='interrupted by brain restart; "
            "check the platform before retrying', updated=? WHERE status='running'",
            (time.time(),),
        )
        con.execute(
            """CREATE TABLE IF NOT EXISTS lane_pause (
                platform TEXT PRIMARY KEY, paused INTEGER NOT NULL,
                reason TEXT, updated REAL)"""
        )

def row_to_dict(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["has_media"] = bool(d.pop("media_path", None))
    if d.get("platform") == "x":
        fields = post_fields(d.get("detail") or "") if d.get("status") == "done" else {}
        d["post_id"] = fields.get("post_id")
        d["post_url"] = fields.get("post_url")
    return d

def is_paused(platform: str) -> bool:
    with db() as con:
        row = con.execute("SELECT paused FROM lane_pause WHERE platform=?", (platform,)).fetchone()
    return bool(row and row["paused"])

def pause_snapshot() -> dict:
    with db() as con:
        rows = con.execute("SELECT platform, paused, reason, updated FROM lane_pause").fetchall()
    known = {row["platform"]: {"paused": bool(row["paused"]), "reason": row["reason"] or "",
                               "updated": row["updated"]} for row in rows}
    for name in LANES:
        known.setdefault(name, {"paused": False, "reason": "", "updated": None})
    return known

def consider_pause(platform: str):
    with db() as con:
        rows = con.execute(
            "SELECT id, status, detail FROM jobs WHERE platform=? AND status IN ('done', 'failed') "
            "ORDER BY updated DESC LIMIT 5",
            (platform,),
        ).fetchall()
    if not should_pause([(row["status"], row["detail"] or "") for row in rows]):
        return
    newest = rows[0]
    reason = f"{newest['id']}: {(newest['detail'] or '')[:240]}"
    with db() as con:
        con.execute(
            "INSERT INTO lane_pause (platform, paused, reason, updated) VALUES (?,?,?,?) "
            "ON CONFLICT(platform) DO UPDATE SET paused=1, reason=excluded.reason, updated=excluded.updated",
            (platform, 1, reason, time.time()),
        )
    log.warning("paused %s after repeated flow failures", platform)

def claim_next(platform: str):
    if is_paused(platform):
        return None
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        r = con.execute(
            "SELECT * FROM jobs WHERE platform=? AND status='queued' AND not_before<=? "
            "ORDER BY created LIMIT 1",
            (platform, time.time()),
        ).fetchone()
        if r:
            con.execute(
                "UPDATE jobs SET status='running', attempts=attempts+1, updated=? WHERE id=?",
                (time.time(), r["id"]),
            )
        con.execute("COMMIT")
        return dict(r) if r else None
    finally:
        con.close()

def set_status(job_id: str, status: str, detail: str = "", not_before: float = 0):
    with db() as con:
        con.execute(
            "UPDATE jobs SET status=?, detail=?, not_before=?, updated=? WHERE id=?",
            (status, detail[:4000], not_before, time.time(), job_id),
        )

def get_job(job_id: str):
    with db() as con:
        return con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

# ---------------------------------------------------------------- dispatcher
async def notify(job_id: str):
    r = await asyncio.to_thread(get_job, job_id)
    if not r or not r["callback_url"]:
        return
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            await c.post(r["callback_url"], json=row_to_dict(r))
    except Exception as e:
        log.warning("webhook for %s failed: %s", job_id, e)

async def run_job(job: dict):
    jid, platform = job["id"], job["platform"]
    media = None
    if job["media_path"]:
        media = Path(job["media_path"])
        if not media.exists() or media.stat().st_size == 0:
            await asyncio.to_thread(set_status, jid, "failed", "media file missing")
            return
    elif platform != "x":
        await asyncio.to_thread(set_status, jid, "failed", "media file missing")
        return
    url = LANES[platform].rstrip("/") + "/run"
    headers = {"Authorization": f"Bearer {LANE_TOKEN}"} if LANE_TOKEN else {}
    log.info("dispatching %s -> %s", jid, url)
    try:
        timeout = httpx.Timeout(LANE_TIMEOUT, connect=15)
        async with httpx.AsyncClient(timeout=timeout) as c:
            data = {"job_id": jid, "caption": job["caption"] or ""}
            if media:
                # Keep video/mp4 for the browser lanes. Images go as bytes; the X lane uses the suffix.
                mime = "video/mp4" if media.suffix.lower() in VIDEO_EXT else "application/octet-stream"
                with media.open("rb") as fh:
                    resp = await c.post(
                        url,
                        headers=headers,
                        data=data,
                        files={"file": (media.name, fh, mime)},
                    )
            else:
                resp = await c.post(url, headers=headers, data=data)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        # Lane never received the job: safe to retry with backoff.
        if job["attempts"] < MAX_CONNECT_ATTEMPTS:
            delay = min(600, 30 * 2 ** (job["attempts"] - 1))
            await asyncio.to_thread(
                set_status, jid, "queued", f"lane unreachable ({e}); retry in {delay}s",
                time.time() + delay,
            )
            return
        detail = f"lane unreachable: {e}"
        await asyncio.to_thread(set_status, jid, "failed", detail)
        await notify(jid)
        return
    except httpx.HTTPError as e:
        # Upload may have happened (e.g. read timeout). Do not auto-retry.
        await asyncio.to_thread(
            set_status, jid, "failed", f"lane error after send ({type(e).__name__}: {e}); "
            "check the platform before retrying",
        )
        await notify(jid)
        return

    if resp.status_code == 409:
        await asyncio.to_thread(set_status, jid, "queued", "lane busy", time.time() + 30)
        return
    if resp.status_code == 200:
        await asyncio.to_thread(set_status, jid, "done", resp.text)
        if media:
            media.unlink(missing_ok=True)
    else:
        detail = f"HTTP {resp.status_code}: {resp.text}"
        await asyncio.to_thread(set_status, jid, "failed", detail)
        await asyncio.to_thread(consider_pause, platform)
    await notify(jid)

async def lane_worker(platform: str):
    while True:
        try:
            job = await asyncio.to_thread(claim_next, platform)
            if job:
                await run_job(job)
            else:
                await asyncio.sleep(2)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("worker %s crashed; continuing", platform)
            await asyncio.sleep(5)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    tasks = [asyncio.create_task(lane_worker(p)) for p in LANES]
    yield
    for t in tasks:
        t.cancel()

app = FastAPI(title="brain uploader", lifespan=lifespan)

def auth(authorization: str = Header(default="")):
    if API_TOKEN and authorization != f"Bearer {API_TOKEN}":
        raise HTTPException(401, "bad or missing token")

# ---------------------------------------------------------------- endpoints
@app.post("/upload", dependencies=[Depends(auth)])
async def upload(
    file: UploadFile | None = File(None),
    caption: str = Form(""),
    platform: str = Form(...),
    reply_to: str = Form(""),
    callback_url: str = Form(""),
):
    platforms = [p.strip().lower() for p in platform.split(",") if p.strip()]
    bad = [p for p in platforms if p not in LANES]
    if not platforms or bad:
        raise HTTPException(400, f"platform must be one or more of {sorted(LANES)}")
    if reply_to and platforms != ["x"]:
        raise HTTPException(400, "reply_to is only supported for platform=x")
    if "x" in platforms:
        # Checked before anything is saved or queued. X keeps Post disabled for an
        # over-long caption, and that late failure would count toward pausing the lane.
        too_long = caption_error(caption)
        if too_long:
            raise HTTPException(400, too_long)

    media_path = None
    if file and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise HTTPException(400, f"unsupported file type {ext}")
        if ext in IMAGE_EXT and platforms != ["x"]:
            raise HTTPException(400, "images are only supported for platform=x")
        if ext in VIDEO_EXT and "x" in platforms:
            raise HTTPException(400, "platform x accepts text or an image, not a video")
        tmp = MEDIA / f"incoming-{uuid.uuid4().hex}{ext}"
        with tmp.open("wb") as out:
            while chunk := await file.read(1 << 20):
                out.write(chunk)
        if tmp.stat().st_size == 0:
            tmp.unlink()
            raise HTTPException(400, "empty file")
        media_path = str(tmp)
    elif platforms != ["x"] or not caption.strip():
        raise HTTPException(400, "file required (text-only posts are platform=x with a caption)")

    final_caption = caption
    if reply_to and "x" in platforms:
        final_caption = f"{REPLY_PREFIX}{reply_to}\n{caption}"

    now, ids = time.time(), []
    with db() as con:
        for p in platforms:
            jid = uuid.uuid4().hex[:12]
            dest = None
            if media_path:
                ext = Path(media_path).suffix
                dest = str(MEDIA / f"{jid}{ext}")
                shutil.copyfile(media_path, dest)
            status = "draft" if needs_approval(p) else "queued"
            con.execute(
                "INSERT INTO jobs (id, platform, caption, media_path, callback_url, status, detail, "
                "created, updated) VALUES (?,?,?,?,?,?,?,?,?)",
                (jid, p, final_caption if p == "x" else caption, dest, callback_url or None, status,
                 "waiting for approval" if status == "draft" else None, now, now),
            )
            ids.append({"job_id": jid, "platform": p, "status": status})
    if media_path:
        Path(media_path).unlink(missing_ok=True)
    out = {"jobs": ids}
    if len(ids) == 1:
        out["job_id"] = ids[0]["job_id"]
    return out

@app.get("/status/{job_id}", dependencies=[Depends(auth)])
async def status(job_id: str):
    r = await asyncio.to_thread(get_job, job_id)
    if not r:
        raise HTTPException(404, "no such job")
    return row_to_dict(r)

@app.get("/jobs", dependencies=[Depends(auth)])
async def jobs(limit: int = 50):
    with db() as con:
        rows = con.execute(
            "SELECT * FROM jobs ORDER BY created DESC LIMIT ?", (min(limit, 500),)
        ).fetchall()
    return [row_to_dict(r) for r in rows]

@app.post("/retry/{job_id}", dependencies=[Depends(auth)])
async def retry(job_id: str):
    r = await asyncio.to_thread(get_job, job_id)
    if not r:
        raise HTTPException(404, "no such job")
    if r["status"] != "failed":
        raise HTTPException(409, f"job is {r['status']}, only failed jobs can be retried")
    if r["media_path"] and not Path(r["media_path"]).exists():
        raise HTTPException(410, "media no longer on disk; re-upload instead")
    # A retried X post goes back to waiting for approval: the first try may have posted.
    status = "draft" if needs_approval(r["platform"]) else "queued"
    detail = "manual retry; waiting for approval" if status == "draft" else "manual retry"
    with db() as con:
        con.execute(
            "UPDATE jobs SET status=?, attempts=0, not_before=0, detail=?, updated=? WHERE id=?",
            (status, detail, time.time(), job_id),
        )
    return {"job_id": job_id, "status": status}

def check_approver(authorization: str):
    """Approve and reject take APPROVE_TOKEN only. Missing or reused keys fail closed."""
    if not APPROVE_TOKEN:
        raise HTTPException(503, "APPROVE_TOKEN is not set on brain, so drafts stay held")
    if API_TOKEN and hmac.compare_digest(APPROVE_TOKEN, API_TOKEN):
        raise HTTPException(503, "APPROVE_TOKEN must differ from API_TOKEN, so drafts stay held")
    if not hmac.compare_digest(authorization or "", f"Bearer {APPROVE_TOKEN}"):
        raise HTTPException(401, "bad or missing approval key")

def decide_draft(job_id: str, status: str, detail: str):
    """Move a draft to status. Returns the row, or raises 404/409. Atomic, so a draft is decided once."""
    with db() as con:
        cur = con.execute(
            "UPDATE jobs SET status=?, detail=?, not_before=0, updated=? WHERE id=? AND status='draft'",
            (status, detail, time.time(), job_id),
        )
        if cur.rowcount == 1:
            return con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        row = con.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "no such job")
    raise HTTPException(409, f"job is {row['status']}, only drafts can be approved or rejected")

@app.post("/approve/{job_id}")
async def approve(job_id: str, authorization: str = Header(default="")):
    check_approver(authorization)
    r = await asyncio.to_thread(decide_draft, job_id, "queued", "approved")
    log.info("approved %s", job_id)
    return row_to_dict(r)

@app.post("/reject/{job_id}")
async def reject(job_id: str, authorization: str = Header(default="")):
    check_approver(authorization)
    r = await asyncio.to_thread(decide_draft, job_id, "rejected", "rejected; not posted")
    if r["media_path"]:
        Path(r["media_path"]).unlink(missing_ok=True)
    log.info("rejected %s", job_id)
    await notify(job_id)
    return row_to_dict(r)

@app.get("/lanes", dependencies=[Depends(auth)])
async def lanes():
    return await asyncio.to_thread(pause_snapshot)

@app.post("/lanes/{platform}/pause", dependencies=[Depends(auth)])
async def pause_lane(platform: str):
    if platform not in LANES:
        raise HTTPException(404, "no such lane")
    with db() as con:
        con.execute(
            "INSERT INTO lane_pause (platform, paused, reason, updated) VALUES (?,?,?,?) "
            "ON CONFLICT(platform) DO UPDATE SET paused=1, reason=excluded.reason, updated=excluded.updated",
            (platform, 1, "paused by hand", time.time()),
        )
    return {"platform": platform, "paused": True}

@app.post("/lanes/{platform}/resume", dependencies=[Depends(auth)])
async def resume_lane(platform: str):
    if platform not in LANES:
        raise HTTPException(404, "no such lane")
    with db() as con:
        con.execute(
            "INSERT INTO lane_pause (platform, paused, reason, updated) VALUES (?,?,?,?) "
            "ON CONFLICT(platform) DO UPDATE SET paused=0, reason=excluded.reason, updated=excluded.updated",
            (platform, 0, "", time.time()),
        )
    return {"platform": platform, "paused": False}

@app.get("/health")
async def health():
    out = {"brain": "ok", "lanes": {}}
    async with httpx.AsyncClient(timeout=5) as c:
        for name, base in LANES.items():
            try:
                r = await c.get(base.rstrip("/") + "/health")
                out["lanes"][name] = r.json() if r.status_code == 200 else f"HTTP {r.status_code}"
            except Exception as e:
                out["lanes"][name] = f"unreachable: {type(e).__name__}"
    out["paused"] = {name: info["paused"] for name, info in pause_snapshot().items()}
    return out
