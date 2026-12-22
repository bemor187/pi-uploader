"""X lane: posts text, an image, or a reply through x.com with headless Chromium.

Same shape as the TikTok and Instagram lanes. Runs on the clapper Pi, port 8101,
so it does not share the phone with the Clapper app. Selectors live in x_flow.json
and fall back to the data-testid strings below. On failure a screenshot is saved
to ~/uploader-work/debug/<job>.png.
"""
import asyncio
import os
import re
import time
from pathlib import Path

from playwright.async_api import TimeoutError as PwTimeout

from lanes.common.browser import add_login_routes, browser_page, dismiss_popups, try_click, type_caption
from lanes.common.flow import load_flow, selector, validate_flow_patch
from lanes.common.lane import DEBUG_DIR, LaneError, create_app
from lanes.common.xtext import caption_error, parse_create_tweet, parse_status_href, post_url

FLOW = load_flow(Path(__file__).with_name("x_flow.json"))
COMPOSE_URL = "https://x.com/compose/post"
HOME_URL = "https://x.com/home"
LOGIN_URL = "https://x.com/i/flow/login"
LOGIN_HINT = "not logged in to X; open http://clapper:8101/login?token=LANE_TOKEN to log in"
REPLY_PREFIX = "__REPLYTO__:"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_STATUS_ID = re.compile(r"(?:status|statuses)/(\d+)")

_COMPOSER_DEFAULT = 'div[data-testid="tweetTextarea_0"]'
_FILE_DEFAULT = 'input[data-testid="fileInput"]'
_ATTACH_DEFAULT = 'div[data-testid="attachments"]'
_POST_DEFAULT = 'button[data-testid="tweetButton"], button[data-testid="tweetButtonInline"]'
_LOGGED_IN_DEFAULT = '[data-testid="SideNav_NewTweet_Button"], [data-testid="tweetTextarea_0"]'


def _use_flow(override: dict | None) -> dict:
    if override is None:
        return FLOW
    ok, reason = validate_flow_patch(FLOW, override)
    if not ok:
        raise LaneError(f"rejected flow patch: {reason}")
    return override


def _reply_url(reply_to: str) -> str:
    raw = (reply_to or "").strip()
    found = _STATUS_ID.search(raw)
    if found:
        return f"https://x.com/i/status/{found.group(1)}"
    if raw.isdigit():
        return f"https://x.com/i/status/{raw}"
    raise LaneError("reply_to must be a status id or an x.com / twitter.com status URL")


def _split_caption(caption: str) -> tuple[str | None, str]:
    text = caption or ""
    if not text.startswith(REPLY_PREFIX):
        return None, text
    first, _, rest = text.partition("\n")
    return _reply_url(first[len(REPLY_PREFIX):]), rest


async def _logged_in(page, marker: str) -> bool:
    url = page.url
    if "/login" in url or "/i/flow/login" in url:
        return False
    if await page.locator('input[autocomplete="username"]').count():
        return False
    return await page.locator(marker).count() > 0


async def _save_evidence(page, job_id: str):
    try:
        await page.screenshot(path=str(DEBUG_DIR / f"{job_id}.png"), full_page=True)
    except Exception:
        pass
    try:
        snap = await page.locator("body").aria_snapshot()
        (DEBUG_DIR / f"{job_id}.txt").write_text(str(snap)[:50000], encoding="utf-8")
    except Exception:
        pass


async def _open_composer(page, reply_url: str | None, composer_sel: str, logged_in_sel: str):
    await page.goto(reply_url or COMPOSE_URL, wait_until="domcontentloaded")
    await dismiss_popups(page)
    if not await _logged_in(page, logged_in_sel):
        raise LaneError(LOGIN_HINT)
    box = page.locator(composer_sel).first
    try:
        await box.wait_for(state="visible", timeout=20_000)
    except PwTimeout:
        if reply_url is None:
            raise LaneError("X composer did not appear", flow=True)
        await try_click(page, page.locator('button[data-testid="reply"]'), 5_000)
        try:
            await box.wait_for(state="visible", timeout=15_000)
        except PwTimeout:
            raise LaneError("X reply box did not appear", flow=True)
    return box


async def _attach(page, file_sel: str, attach_sel: str, image: Path):
    field = page.locator(file_sel).first
    try:
        await field.wait_for(state="attached", timeout=20_000)
    except PwTimeout:
        raise LaneError("X image button did not appear", flow=True)
    await field.set_input_files(str(image))
    try:
        await page.locator(attach_sel).first.wait_for(state="visible", timeout=60_000)
    except PwTimeout:
        raise LaneError("X did not show the attached image", flow=True)


async def _fill(page, box, text: str):
    await box.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")
    if text:
        await type_caption(page, text)


async def _click_post(page, post_sel: str):
    deadline = time.monotonic() + 20
    buttons = page.locator(post_sel)
    while True:
        count = await buttons.count()
        for i in range(count):
            btn = buttons.nth(i)
            if not await btn.is_visible():
                continue
            if not await btn.is_enabled():
                continue
            if (await btn.get_attribute("aria-disabled")) == "true":
                continue
            await btn.click()
            return
        if time.monotonic() > deadline:
            raise LaneError("X Post button never became clickable", flow=True)
        await asyncio.sleep(0.5)


async def _id_from_toast(page) -> tuple[str, str]:
    """Read the new post from the "Your post was sent. View" toast, if it has a link."""
    links = page.locator('[data-testid="toast"] a[href*="/status/"]')
    try:
        if await links.count():
            return parse_status_href(await links.first.get_attribute("href") or "")
    except Exception:
        pass
    return "", ""


async def _publish(page, post_sel: str) -> tuple[str, str]:
    """Click Post and return (status_id, screen_name) of the new post, "" when unknown."""
    confirm = page.locator('[data-testid="confirmationSheetConfirm"]')
    try:
        async with page.expect_response(
            lambda r: "CreateTweet" in r.url and r.status == 200, timeout=30_000
        ) as created:
            await _click_post(page, post_sel)
            await try_click(page, confirm, 1_500)
    except PwTimeout:
        toast = page.get_by_text(re.compile(r"your post was sent", re.I))
        if await toast.count() == 0:
            raise LaneError("clicked Post but X did not confirm the post; check the account")
        return await _id_from_toast(page)
    try:
        body = await (await created.value).json()
    except Exception:
        body = None
    status_id, screen_name, error = parse_create_tweet(body)
    if error:
        raise LaneError(f"clicked Post but X refused the post: {error}")
    if not status_id:
        status_id, screen_name = await _id_from_toast(page)
    return status_id, screen_name


async def upload(media: Path, caption: str, job_id: str, *, dry: bool = False, flow: dict | None = None) -> dict:
    flow = _use_flow(flow)
    composer_sel = selector(flow, "composer", _COMPOSER_DEFAULT)
    file_sel = selector(flow, "file_input", _FILE_DEFAULT)
    attach_sel = selector(flow, "attachments", _ATTACH_DEFAULT)
    post_sel = selector(flow, "post", _POST_DEFAULT)
    logged_in_sel = selector(flow, "logged_in", _LOGGED_IN_DEFAULT)
    reply_url, text = _split_caption(caption)
    size = media.stat().st_size if media.exists() else 0
    has_image = media.suffix.lower() in IMAGE_EXT and size > 100
    if size > 100 and not has_image:
        raise LaneError("x lane only posts text or an image (jpg, png, webp, gif)")
    if not text.strip() and not has_image:
        raise LaneError("X post needs text or an image")
    too_long = caption_error(text)
    if too_long:
        # Not a flow error: X would keep Post disabled, and this must not pause the lane.
        raise LaneError(too_long)
    async with browser_page("x") as page:
        try:
            box = await _open_composer(page, reply_url, composer_sel, logged_in_sel)
            # Attach before typing. X re-renders the composer when a photo lands
            # and will drop text that was already in the box.
            if has_image:
                await _attach(page, file_sel, attach_sel, media)
                box = page.locator(composer_sel).first
            await _fill(page, box, text)
            if dry:
                return {"ok": True, "dry_run": True, "stopped_before": "post", "url": page.url, "reply": bool(reply_url)}
            status_id, screen_name = await _publish(page, post_sel)
            result = {
                "detail": "posted to X",
                "status_id": status_id,
                "url": post_url(status_id, screen_name),
                "reply_to": reply_url or "",
            }
            if not status_id:
                result["warning"] = "posted, but X did not return the new post's id; find it on the profile"
            return result
        except Exception:
            await _save_evidence(page, job_id)
            raise


async def check() -> dict:
    async with browser_page("x") as page:
        await page.goto(HOME_URL, wait_until="domcontentloaded")
        try:
            await page.locator(_LOGGED_IN_DEFAULT).first.wait_for(state="visible", timeout=20_000)
        except PwTimeout:
            pass
        shot = DEBUG_DIR / "x-check.png"
        await page.screenshot(path=str(shot))
        return {"logged_in": await _logged_in(page, _LOGGED_IN_DEFAULT), "url": page.url, "screenshot": str(shot)}


async def dry_run(flow_override: dict | None = None) -> dict:
    dummy = DEBUG_DIR / "x-dry.txt"
    dummy.write_bytes(b"")
    return await upload(dummy, "dry run do not post", "dryrun", dry=True, flow=flow_override)


app = create_app("x", upload, check, dry_run)
add_login_routes(app, "x", LOGIN_URL)
