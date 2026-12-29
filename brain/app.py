"""brain: central upload API + SQLite job queue + per-lane dispatcher.

POST /upload        multipart: file (optional for text-only x), caption, platform
                    ("tiktok", "insta", "clapper", "x", or comma list),
                    optional reply_to or quote (for x), optional callback_url.
                    For x, file may repeat (up to 4 images, in order), and
                    media_url (repeatable) can stand in for file when its host
                    is on MEDIA_URL_HOSTS.
GET  /status/{id}   job status; a done X job also has post_id and post_url,
                    which the next post in a chain can send as reply_to
GET  /jobs          recent jobs
GET  /x/replies     ?status=<id or URL>: read-only counts and replies of an X post
POST /retry/{id}    re-queue a failed job (media is kept on failure)
POST /approve/{id}  let a draft X job post (APPROVE_TOKEN, not API_TOKEN)
POST /reject/{id}   drop a draft X job without posting (APPROVE_TOKEN)
GET  /health        brain + lane reachability

X jobs start as "draft" and are never dispatched until a person approves them
(X_REQUIRE_APPROVAL=1, the default). The approval key is separate from API_TOKEN,
so an agent that can queue posts cannot approve its own.
"""
import asyncio
import hmac
import json
import logging
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile

from brain.pause import should_pause
from lanes.common.xjob import (
    ACCOUNTS, DEFAULT_ACCOUNT, REPLY_PREFIX, allowed_hosts, normalize_account, encode_caption, image_set_error, media_url_error,
    required_features, status_id_of,
)
from lanes.common.xtext import caption_error, long_caption_error, post_fields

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
# media_url is off until hosts are listed. Exact host names, comma separated.
MEDIA_URL_HOSTS = allowed_hosts(os.environ.get("MEDIA_URL_HOSTS", ""))
try:
    MEDIA_URL_MAX_BYTES = int(float(os.environ.get("MEDIA_URL_MAX_MB", "25")) * (1 << 20))
except ValueError:
    MEDIA_URL_MAX_BYTES = 25 << 20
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
        cols = {row["name"] for row in con.execute("PRAGMA table_info(jobs)")}
        if "account" not in cols:
            # X account for the job: beemore187 (default) or bemorlabs.
            con.execute("ALTER TABLE jobs ADD COLUMN account TEXT")
        if "extra_media" not in cols:
            # Images 2..4 of a multi-image X post, as a JSON list of paths.
            con.execute("ALTER TABLE jobs ADD COLUMN extra_media TEXT")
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
    d["has_media"] = bool(d.get("media_path")) or bool(extra_paths(d))
    d.pop("media_path", None)
    d.pop("extra_media", None)
    if d.get("platform") == "x":
        d["account"] = d.get("account") or DEFAULT_ACCOUNT
    else:
        d.pop("account", None)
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

def extra_paths(job) -> list[Path]:
    try:
        raw = json.loads(job["extra_media"] or "[]")
    except (KeyError, IndexError, TypeError, ValueError):
        return []
    return [Path(p) for p in raw if isinstance(p, str)]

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

class LaneUnreachable(Exception):
    pass

async def lane_features(c: httpx.AsyncClient, platform: str) -> set:
    """What the lane says it can do. Raises LaneUnreachable when it can't be asked."""
    headers = {"Authorization": f"Bearer {LANE_TOKEN}"} if LANE_TOKEN else {}
    try:
        r = await c.get(LANES[platform].rstrip("/") + "/health", headers=headers, timeout=15)
    except httpx.HTTPError as e:
        raise LaneUnreachable(f"{type(e).__name__}: {e}")
    if r.status_code != 200:
        return set()
    try:
        body = r.json()
    except ValueError:
        return set()
    feats = body.get("features") if isinstance(body, dict) else None
    return {f for f in feats if isinstance(f, str)} if isinstance(feats, list) else set()

async def requeue_or_fail(job: dict, reason: str):
    """The lane never got the job: retry with backoff, then fail."""
    jid = job["id"]
    if job["attempts"] < MAX_CONNECT_ATTEMPTS:
        delay = min(600, 30 * 2 ** (job["attempts"] - 1))
        await asyncio.to_thread(
            set_status, jid, "queued", f"lane unreachable ({reason}); retry in {delay}s",
            time.time() + delay,
        )
        return
    await asyncio.to_thread(set_status, jid, "failed", f"lane unreachable: {reason}")
    await notify(jid)

async def run_job(job: dict):
    jid, platform = job["id"], job["platform"]
    media = None
    extras = extra_paths(job)
    if job["media_path"]:
        media = Path(job["media_path"])
        if not media.exists() or media.stat().st_size == 0:
            await asyncio.to_thread(set_status, jid, "failed", "media file missing")
            return
    elif platform != "x":
        await asyncio.to_thread(set_status, jid, "failed", "media file missing")
        return
    if any(not p.exists() or p.stat().st_size == 0 for p in extras):
        await asyncio.to_thread(set_status, jid, "failed", "media file missing")
        return
    url = LANES[platform].rstrip("/") + "/run"
    headers = {"Authorization": f"Bearer {LANE_TOKEN}"} if LANE_TOKEN else {}
    account = (job.get("account") or DEFAULT_ACCOUNT) if platform == "x" else ""
    need = required_features(job["caption"] or "", len(extras), account) if platform == "x" else set()
    log.info("dispatching %s -> %s", jid, url)
    try:
        timeout = httpx.Timeout(LANE_TIMEOUT, connect=15)
        async with httpx.AsyncClient(timeout=timeout) as c:
            if need:
                # An older lane would post a quote marker as text or drop images 2..4.
                try:
                    missing = need - await lane_features(c, platform)
                except LaneUnreachable as e:
                    await requeue_or_fail(job, str(e))
                    return
                if missing:
                    await asyncio.to_thread(
                        set_status, jid, "failed",
                        f"the {platform} lane can't do {', '.join(sorted(missing))} yet; "
                        "update the lane's Pi with scripts/update.sh, then retry this job",
                    )
                    await notify(jid)
                    return
            data = {"job_id": jid, "caption": job["caption"] or ""}
            if account and account != DEFAULT_ACCOUNT:
                data["account"] = account
            with ExitStack() as stack:
                files = []
                if media:
                    # Keep video/mp4 for the browser lanes. Images go as bytes; the X lane uses the suffix.
                    mime = "video/mp4" if media.suffix.lower() in VIDEO_EXT else "application/octet-stream"
                    files.append(("file", (media.name, stack.enter_context(media.open("rb")), mime)))
                for path in extras:
                    files.append(("extra_file", (path.name, stack.enter_context(path.open("rb")),
                                                 "application/octet-stream")))
                if files:
                    resp = await c.post(url, headers=headers, data=data, files=files)
                else:
                    resp = await c.post(url, headers=headers, data=data)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        # Lane never received the job: safe to retry with backoff.
        await requeue_or_fail(job, str(e))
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
        for path in extras:
            path.unlink(missing_ok=True)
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
async def fetch_media_url(url: str, ext: str) -> Path:
    """Download one media_url into MEDIA. Hosts are checked before this is called.

    Redirects are not followed, so the allowlist can't be stepped around.
    """
    tmp = MEDIA / f"incoming-{uuid.uuid4().hex}{ext}"
    want = "video/" if ext in VIDEO_EXT else "image/"
    size = 0
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), follow_redirects=False) as c:
            async with c.stream("GET", url) as r:
                if r.status_code != 200:
                    raise HTTPException(400, f"media_url answered HTTP {r.status_code}: {url}")
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if not ctype.startswith(want):
                    raise HTTPException(400, f"media_url is {ctype or 'untyped'}, expected {want}*: {url}")
                declared = r.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MEDIA_URL_MAX_BYTES:
                    raise HTTPException(413, f"media_url is over MEDIA_URL_MAX_MB: {url}")
                with tmp.open("wb") as out:
                    async for chunk in r.aiter_bytes(1 << 20):
                        size += len(chunk)
                        if size > MEDIA_URL_MAX_BYTES:
                            raise HTTPException(413, f"media_url is over MEDIA_URL_MAX_MB: {url}")
                        out.write(chunk)
    except HTTPException:
        tmp.unlink(missing_ok=True)
        raise
    except (httpx.HTTPError, OSError) as e:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, f"could not fetch media_url ({type(e).__name__}): {url}")
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, f"media_url was empty: {url}")
    return tmp

async def save_upload(file: UploadFile, ext: str) -> Path:
    tmp = MEDIA / f"incoming-{uuid.uuid4().hex}{ext}"
    with tmp.open("wb") as out:
        while chunk := await file.read(1 << 20):
            out.write(chunk)
    if tmp.stat().st_size == 0:
        tmp.unlink()
        raise HTTPException(400, "empty file")
    return tmp

@app.post("/upload", dependencies=[Depends(auth)])
async def upload(
    file: list[UploadFile] | None = File(None),
    caption: str = Form(""),
    platform: str = Form(...),
    reply_to: str = Form(""),
    quote: str = Form(""),
    media_url: list[str] | None = Form(None),
    callback_url: str = Form(""),
    account: str = Form(""),
):
    platforms = [p.strip().lower() for p in platform.split(",") if p.strip()]
    bad = [p for p in platforms if p not in LANES]
    if not platforms or bad:
        raise HTTPException(400, f"platform must be one or more of {sorted(LANES)}")
    x_only = platforms == ["x"]
    if reply_to and not x_only:
        raise HTTPException(400, "reply_to is only supported for platform=x")
    if quote and not x_only:
        raise HTTPException(400, "quote is only supported for platform=x")
    if reply_to and quote:
        raise HTTPException(400, "send reply_to or quote, not both")
    reply_id = status_id_of(reply_to) if reply_to else ""
    if reply_to and not reply_id:
        raise HTTPException(400, "reply_to must be a status id or an x.com / twitter.com status URL")
    quote_id = status_id_of(quote) if quote else ""
    if quote and not quote_id:
        raise HTTPException(400, "quote must be a status id or an x.com / twitter.com status URL")
    try:
        account = normalize_account(account)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if account != DEFAULT_ACCOUNT and platforms != ["x"]:
        raise HTTPException(400, "account is only supported for platform=x")
    if "x" in platforms:
        # Checked before anything is saved or queued. X keeps Post disabled for an
        # over-long caption, and that late failure would count toward pausing the lane.
        limit = ACCOUNTS[account]["max_chars"]
        too_long = long_caption_error(caption, limit) if limit else caption_error(caption)
        if too_long:
            raise HTTPException(400, too_long)

    uploads = [f for f in (file or []) if f is not None and f.filename]
    urls = [u.strip() for u in (media_url or []) if u and u.strip()]
    if uploads and urls:
        raise HTTPException(400, "send file or media_url, not both")
    exts = []
    for f in uploads:
        ext = Path(f.filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise HTTPException(400, f"unsupported file type {ext}")
        exts.append(ext)
    for u in urls:
        err, ext = media_url_error(u, MEDIA_URL_HOSTS, ALLOWED_EXT)
        if err:
            raise HTTPException(400, err)
        exts.append(ext)
    if len(exts) > 1:
        if not x_only:
            raise HTTPException(400, "more than one file is only supported for platform=x (images)")
        too_many = image_set_error(exts)
        if too_many:
            raise HTTPException(400, too_many)
    for ext in exts:
        if ext in IMAGE_EXT and not x_only:
            raise HTTPException(400, "images are only supported for platform=x")
        if ext in VIDEO_EXT and "x" in platforms:
            raise HTTPException(400, "platform x accepts text or images, not a video")
    if not exts and (not x_only or not caption.strip()):
        raise HTTPException(400, "file required (text-only posts are platform=x with a caption)")

    saved: list[Path] = []
    try:
        for f, ext in zip(uploads, exts):
            saved.append(await save_upload(f, ext))
        for u, ext in zip(urls, exts):
            saved.append(await fetch_media_url(u, ext))
    except BaseException:
        for path in saved:
            path.unlink(missing_ok=True)
        raise

    final_caption = encode_caption(caption, reply_id, quote_id) if x_only else caption

    now, ids = time.time(), []
    try:
        with db() as con:
            for p in platforms:
                jid = uuid.uuid4().hex[:12]
                dest, extra = None, []
                if saved:
                    dest = str(MEDIA / f"{jid}{saved[0].suffix}")
                    shutil.copyfile(saved[0], dest)
                    # Only an x-only job can have more than one file, so there is one job here.
                    for i, path in enumerate(saved[1:], start=2):
                        target = MEDIA / f"{jid}-{i}{path.suffix}"
                        shutil.copyfile(path, target)
                        extra.append(str(target))
                status = "draft" if needs_approval(p) else "queued"
                con.execute(
                    "INSERT INTO jobs (id, platform, caption, media_path, extra_media, callback_url, "
                    "status, detail, created, updated, account) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (jid, p, final_caption if p == "x" else caption, dest,
                     json.dumps(extra) if extra else None, callback_url or None, status,
                     "waiting for approval" if status == "draft" else None, now, now,
                     account if p == "x" else None),
                )
                ids.append({"job_id": jid, "platform": p, "status": status})
    finally:
        for path in saved:
            path.unlink(missing_ok=True)
    out = {"jobs": ids}
    if len(ids) == 1:
        out["job_id"] = ids[0]["job_id"]
    return out

@app.post("/x/dryrun", dependencies=[Depends(auth)])
async def x_dryrun(
    file: list[UploadFile] | None = File(None),
    caption: str = Form(""),
    reply_to: str = Form(""),
    quote: str = Form(""),
    account: str = Form(""),
):
    """Compose an X post (account, images, text) and stop before Post. Nothing is queued or posted."""
    try:
        account = normalize_account(account)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if reply_to and quote:
        raise HTTPException(400, "send reply_to or quote, not both")
    reply_id = status_id_of(reply_to) if reply_to else ""
    if reply_to and not reply_id:
        raise HTTPException(400, "reply_to must be a status id or an x.com / twitter.com status URL")
    quote_id = status_id_of(quote) if quote else ""
    if quote and not quote_id:
        raise HTTPException(400, "quote must be a status id or an x.com / twitter.com status URL")
    limit = ACCOUNTS[account]["max_chars"]
    too_long = long_caption_error(caption, limit) if limit else caption_error(caption)
    if too_long:
        raise HTTPException(400, too_long)
    uploads = [f for f in (file or []) if f is not None and f.filename]
    exts = []
    for f in uploads:
        ext = Path(f.filename).suffix.lower()
        if ext not in IMAGE_EXT:
            raise HTTPException(400, f"platform x accepts images (jpg, png, webp, gif), not {ext}")
        exts.append(ext)
    bad = image_set_error(exts)
    if bad:
        raise HTTPException(400, bad)
    saved: list[Path] = []
    try:
        for f, ext in zip(uploads, exts):
            saved.append(await save_upload(f, ext))
        data = {"job_id": "dry" + uuid.uuid4().hex[:8], "caption": encode_caption(caption, reply_id, quote_id),
                "dry_run": "1"}
        if account != DEFAULT_ACCOUNT:
            data["account"] = account
        headers = {"Authorization": f"Bearer {LANE_TOKEN}"} if LANE_TOKEN else {}
        url = LANES["x"].rstrip("/") + "/run"
        async with httpx.AsyncClient(timeout=httpx.Timeout(LANE_TIMEOUT, connect=15)) as c:
            if account != DEFAULT_ACCOUNT:
                try:
                    feats = await lane_features(c, "x")
                except LaneUnreachable as e:
                    raise HTTPException(502, f"x lane unreachable: {e}")
                if "accounts" not in feats:
                    raise HTTPException(501, "the x lane can't do accounts yet; update clapper")
            with ExitStack() as stack:
                files = [("file" if i == 0 else "extra_file",
                          (path.name, stack.enter_context(path.open("rb")), "application/octet-stream"))
                         for i, path in enumerate(saved)]
                if files:
                    r = await c.post(url, headers=headers, data=data, files=files)
                else:
                    r = await c.post(url, headers=headers, data=data)
        if r.status_code == 409:
            raise HTTPException(409, "x lane busy")
        if r.status_code != 200:
            raise HTTPException(502, f"x lane: HTTP {r.status_code}: {r.text[:500]}")
        return r.json()
    finally:
        for path in saved:
            path.unlink(missing_ok=True)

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
    if any(not p.exists() for p in extra_paths(r)):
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
    for path in ([Path(r["media_path"])] if r["media_path"] else []) + extra_paths(r):
        path.unlink(missing_ok=True)
    log.info("rejected %s", job_id)
    await notify(job_id)
    return row_to_dict(r)

@app.get("/x/replies", dependencies=[Depends(auth)])
async def x_replies(status: str, limit: int = 50):
    """Read-only: an X post's counts and replies, read by the X lane. Never posts or clicks."""
    sid = status_id_of(status)
    if not sid:
        raise HTTPException(400, "status must be a status id or an x.com / twitter.com status URL")
    headers = {"Authorization": f"Bearer {LANE_TOKEN}"} if LANE_TOKEN else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=15)) as c:
            r = await c.get(LANES["x"].rstrip("/") + "/replies", headers=headers,
                            params={"status": sid, "limit": max(1, min(limit, 200))})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"x lane unreachable ({type(e).__name__})")
    if r.status_code == 409:
        raise HTTPException(409, "x lane is busy with a post; try again in a minute")
    if r.status_code == 404:
        raise HTTPException(501, "the x lane can't read replies yet; update clapper with scripts/update.sh")
    if r.status_code != 200:
        raise HTTPException(502, f"x lane: HTTP {r.status_code}: {r.text[:300]}")
    return r.json()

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
