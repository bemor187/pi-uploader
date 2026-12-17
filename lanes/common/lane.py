"""Shared FastAPI receiver used by every lane.

A lane module provides:  async def upload(video: Path, caption: str, job_id: str) -> dict
and optionally:          async def check() -> dict   (login / device check)
"""
import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Awaitable, Callable, Optional

from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, UploadFile

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

LANE_TOKEN = os.environ.get("LANE_TOKEN", "")
WORK = Path(os.environ.get("LANE_WORK", str(Path.home() / "uploader-work")))
DEBUG_DIR = WORK / "debug"


class LaneError(Exception):
    """Raised by a lane with a human-readable reason.

    flow=True marks a broken page step. Brain pauses the lane after two of
    those in a row. Login errors and post-click errors stay flow=False.
    """

    def __init__(self, message: str, *, flow: bool = False):
        super().__init__(("flow: " + message) if flow and not message.startswith("flow:") else message)
        self.flow = flow


def create_app(
    name: str,
    upload_fn: Callable[[Path, str, str], Awaitable[dict]],
    check_fn: Optional[Callable[[], Awaitable[dict]]] = None,
    dry_fn: Optional[Callable[[Optional[dict]], Awaitable[dict]]] = None,
) -> FastAPI:
    WORK.mkdir(parents=True, exist_ok=True)
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger(name)
    app = FastAPI(title=f"{name} lane")
    lock = asyncio.Lock()  # one upload at a time (one browser / one phone)
    app.state.lock = lock

    def auth(authorization: str = Header(default=""), token: str = ""):
        # header for scripts; ?token= so /check works from a phone browser
        if LANE_TOKEN and authorization != f"Bearer {LANE_TOKEN}" and token != LANE_TOKEN:
            raise HTTPException(401, "bad or missing token")

    @app.post("/run", dependencies=[Depends(auth)])
    async def run(job_id: str = Form(...), caption: str = Form(""), file: UploadFile | None = File(None)):
        if lock.locked():
            raise HTTPException(409, "busy")
        async with lock:
            safe_id = "".join(ch for ch in job_id if ch.isalnum() or ch in "-_")[:40] or "job"
            # Text-only jobs (the X lane) omit the file. Other lanes still receive a video.
            if file is None or not file.filename:
                video = WORK / f"{safe_id}.txt"
                video.write_bytes(b"")
                log.info("job %s: text-only, caption %d chars", safe_id, len(caption))
            else:
                ext = Path(file.filename).suffix or ".mp4"
                video = WORK / f"{safe_id}{ext}"
                with video.open("wb") as out:
                    shutil.copyfileobj(file.file, out, 1 << 20)
                log.info("job %s: %d bytes, caption %d chars", safe_id, video.stat().st_size, len(caption))
            try:
                result = await upload_fn(video, caption, safe_id)
            except LaneError as e:
                log.error("job %s failed: %s", safe_id, e)
                raise HTTPException(500, str(e))
            except Exception as e:
                log.exception("job %s crashed", safe_id)
                raise HTTPException(500, f"{type(e).__name__}: {e}")
            finally:
                video.unlink(missing_ok=True)
        log.info("job %s done: %s", safe_id, result)
        return {"ok": True, "lane": name, **(result or {})}

    @app.get("/health")
    async def health():
        return {"lane": name, "busy": lock.locked()}

    if check_fn:
        @app.get("/check", dependencies=[Depends(auth)])
        async def check():
            if lock.locked():
                raise HTTPException(409, "busy")
            async with lock:
                try:
                    return await check_fn()
                except LaneError as e:
                    raise HTTPException(500, str(e))
                except Exception as e:
                    log.exception("check crashed")
                    raise HTTPException(500, f"{type(e).__name__}: {e}")

    if dry_fn:
        @app.post("/dryrun", dependencies=[Depends(auth)])
        async def dryrun(body: Optional[dict] = Body(default=None)):
            """Walk the flow up to, but never clicking, Post or Share."""
            if lock.locked():
                raise HTTPException(409, "busy")
            async with lock:
                try:
                    result = await dry_fn((body or {}).get("flow"))
                except LaneError as e:
                    return {"ok": False, "error": str(e)}
                except Exception as e:
                    log.exception("dry run crashed")
                    return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            return result if isinstance(result, dict) else {"ok": True, "detail": str(result)}

    return app
