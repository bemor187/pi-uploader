"""X lane: posts text, up to 4 images, a reply or a quote through x.com with headless Chromium.

It also has one read-only call, GET /replies?status=<id>, which opens the post
and reads its counts and replies from the data X's own page loads. It only
scrolls: it never clicks, types or posts.

Same shape as the TikTok and Instagram lanes. Runs on the clapper Pi, port 8101,
so it does not share the phone with the Clapper app. Selectors live in x_flow.json
and fall back to the data-testid strings below. On failure a screenshot is saved
to ~/uploader-work/debug/<job>.png.
"""
import asyncio
import contextvars
import os
import unicodedata
import re
import time
from pathlib import Path

from fastapi import Depends, HTTPException
from playwright.async_api import Error as PwError
from playwright.async_api import TimeoutError as PwTimeout

from lanes.common.browser import add_login_routes, browser_page, dismiss_popups, try_click, type_caption
from lanes.common.flow import load_flow, selector, validate_flow_patch
from lanes.common.lane import DEBUG_DIR, LaneError, create_app
from lanes.common.xjob import (
    ACCOUNTS, DEFAULT_ACCOUNT, REPLY_PREFIX, X_FEATURES, MAX_IMAGES, normalize_account, decode_caption, image_set_error, parse_tweet_detail,
    quote_attached, status_id_of,
)
from lanes.common.xtext import caption_error, long_caption_error, parse_create_tweet, parse_status_href, post_url

FLOW = load_flow(Path(__file__).with_name("x_flow.json"))
COMPOSE_URL = "https://x.com/compose/post"
HOME_URL = "https://x.com/home"
LOGIN_URL = "https://x.com/i/flow/login"
LOGIN_HINT = "not logged in to X; open http://clapper:8101/login?token=LANE_TOKEN to log in"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
BEMORLABS_LOGIN_HINT = ("login required: the @BemorLabs browser profile is not logged in to X; "
                        "open http://clapper:8101/login?account=bemorlabs&token=LANE_TOKEN to log in")
# Per-job account settings, so the shared composer helpers keep their old signatures.
_ACCOUNT: contextvars.ContextVar = contextvars.ContextVar("x_account", default=DEFAULT_ACCOUNT)


def _acct() -> dict:
    return ACCOUNTS[_ACCOUNT.get()]


def _login_hint() -> str:
    return BEMORLABS_LOGIN_HINT if _ACCOUNT.get() != DEFAULT_ACCOUNT else LOGIN_HINT

_COMPOSER_DEFAULT = 'div[data-testid="tweetTextarea_0"]'
_FILE_DEFAULT = 'input[data-testid="fileInput"]'
_ATTACH_DEFAULT = 'div[data-testid="attachments"]'
_POST_DEFAULT = 'button[data-testid="tweetButton"], button[data-testid="tweetButtonInline"]'
_LOGGED_IN_DEFAULT = '[data-testid="SideNav_NewTweet_Button"], [data-testid="tweetTextarea_0"]'
_DIALOG_DEFAULT = '[role="dialog"]'
_QUOTE_OPEN_DEFAULT = '[data-testid="retweet"], [data-testid="unretweet"]'
_QUOTE_ITEM_DEFAULT = '[role="menu"] a[href="/compose/post"]'
_ARTICLE = 'article[data-testid="tweet"]'


def _use_flow(override: dict | None) -> dict:
    if override is None:
        return FLOW
    ok, reason = validate_flow_patch(FLOW, override)
    if not ok:
        raise LaneError(f"rejected flow patch: {reason}")
    return override


def _status_url(status_id: str) -> str:
    return f"https://x.com/i/status/{status_id}"


def _reply_url(reply_to: str) -> str:
    sid = status_id_of(reply_to)
    if not sid:
        raise LaneError("reply_to must be a status id or an x.com / twitter.com status URL")
    return _status_url(sid)


def _split_caption(caption: str) -> tuple[str | None, str | None, str]:
    """(reply_url, quote_id, text) from the caption brain sent."""
    try:
        reply_id, quote_id, text = decode_caption(caption)
    except ValueError as e:
        raise LaneError(str(e))
    return (_status_url(reply_id) if reply_id else None), (quote_id or None), text


def _scoped(selectors: str, scope: str) -> str:
    """Put scope in front of every part of a comma list of selectors."""
    return ", ".join(f"{scope} {part.strip()}" for part in selectors.split(",") if part.strip())


async def _logged_in(page, marker: str) -> bool:
    url = page.url
    if "/login" in url or "/i/flow/login" in url:
        return False
    if await page.locator('input[autocomplete="username"]').count():
        return False
    return await page.locator(marker).count() > 0


_PROFILE_LINK = 'a[data-testid="AppTabBar_Profile_Link"]'


async def _signed_in_handle(page) -> str:
    """The handle of the account this profile is signed in as, "" when it can't be read."""
    link = page.locator(_PROFILE_LINK)
    try:
        await link.first.wait_for(state="attached", timeout=10_000)
        href = await link.first.get_attribute("href") or ""
    except Exception:
        return ""
    return href.strip("/").split("/")[0].split("?")[0]


async def _require_account(page):
    """For a non-default account, make sure the profile is signed in as that account."""
    if _ACCOUNT.get() == DEFAULT_ACCOUNT:
        return
    want = _acct()["handle"]
    got = await _signed_in_handle(page)
    if not got:
        raise LaneError(f"login required: could not confirm the @{want} profile is signed in")
    if got.lower() != want.lower():
        raise LaneError(f"login required: the @{want} profile is signed in as @{got}, not @{want}")


def _norm_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").replace("\u00a0", " ")
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


async def _composer_text(box) -> str:
    try:
        return await box.evaluate(
            """el => {
                const blocks = el.querySelectorAll('[data-block="true"]');
                if (blocks.length) return Array.from(blocks).map(b => b.textContent.replace(/\u200b/g, '')).join('\n');
                return el.innerText;
            }"""
        )
    except Exception:
        return await box.inner_text()


async def _verify_text(page, box, text: str) -> str:
    """Make sure the whole caption is in the composer before Post. Returns the composer text."""
    want = _norm_text(text)
    got = ""
    for _ in range(10):
        got = _norm_text(await _composer_text(box))
        if got == want or (not want and got == ""):
            return got
        await asyncio.sleep(0.5)
    raise LaneError(
        f"composer text does not match the caption ({len(got)} of {len(want)} characters landed); not posting"
    )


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
        raise LaneError(_login_hint())
    await _require_account(page)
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


async def _open_quote(page, quote_id: str, sels: dict):
    """Open X's Quote composer for quote_id: the Repost button, then Quote in its menu.

    The Repost button only opens a menu; nothing is reposted. Only the Quote item is clicked.
    """
    await page.goto(_status_url(quote_id), wait_until="domcontentloaded")
    await dismiss_popups(page)
    if not await _logged_in(page, sels["logged_in"]):
        raise LaneError(_login_hint())
    await _require_account(page)
    # The post itself, not a parent above it: its own timestamp links to its own id.
    article = page.locator(_ARTICLE).filter(has=page.locator(f'a[href$="/status/{quote_id}"] time')).first
    try:
        await article.wait_for(state="visible", timeout=20_000)
    except PwTimeout:
        raise LaneError("X post to quote did not load", flow=True)
    opener = article.locator(sels["quote_open"]).first
    try:
        await opener.wait_for(state="visible", timeout=10_000)
    except PwTimeout:
        raise LaneError("X Repost button did not appear on the post to quote", flow=True)
    await opener.click()
    item = page.locator(sels["quote_item"]).first
    try:
        await item.wait_for(state="visible", timeout=10_000)
    except PwTimeout:
        await page.keyboard.press("Escape")
        raise LaneError("X Repost menu had no Quote item", flow=True)
    await item.click()
    box = page.locator(sels["composer"]).first
    try:
        await box.wait_for(state="visible", timeout=20_000)
    except PwTimeout:
        raise LaneError("X quote composer did not appear", flow=True)
    return box


async def _attach(page, file_sel: str, attach_sel: str, images: list[Path]):
    field = page.locator(file_sel).first
    try:
        await field.wait_for(state="attached", timeout=20_000)
    except PwTimeout:
        raise LaneError("X image button did not appear", flow=True)
    paths = [str(p) for p in images]
    try:
        await field.set_input_files(paths)
    except PwError as e:
        if len(paths) == 1 or "multiple" not in str(e).lower():
            raise
        # The file input took one file at a time: add them in order.
        for path in paths:
            await field.set_input_files(path)
            await asyncio.sleep(1.5)
    attached = page.locator(attach_sel).first
    try:
        await attached.wait_for(state="visible", timeout=60_000)
    except PwTimeout:
        raise LaneError("X did not show the attached image", flow=True)
    if len(paths) == 1:
        return
    # Wait until every image shows. If the preview has no <img> at all, the count
    # can't be read, so go on; a partial count means X dropped an image.
    shown = attached.locator("img")
    deadline = time.monotonic() + 60
    count = 0
    while time.monotonic() < deadline:
        count = await shown.count()
        if count >= len(paths):
            return
        await asyncio.sleep(1)
    if count:
        raise LaneError(f"X showed {count} of {len(paths)} images", flow=True)


async def _fill(page, box, text: str):
    await box.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")
    if text:
        await type_caption(page, text)


def _ends_with_suggestion_token(text: str) -> bool:
    """True when the caption ends in a hashtag or mention, which leaves X's suggestion list open."""
    tail = (text or "").rstrip()
    if not tail:
        return False
    token = tail.split()[-1]
    return len(token) > 1 and token[0] in "#@"


async def _suggestion_open(page) -> bool:
    lists = page.locator('[role="listbox"]')
    try:
        count = await lists.count()
    except Exception:
        return False
    for i in range(count):
        try:
            if await lists.nth(i).is_visible():
                return True
        except Exception:
            continue
    return False


async def _dismiss_suggestions(page, text: str = ""):
    """Close X's hashtag or mention suggestion list before clicking Post.

    Debug snapshots from the failed Dec 24 jobs show role=listbox still open,
    with the trailing hashtag selected. The Post click then does not publish.
    Escape closes that list when it is open. Do not press Escape otherwise:
    with no list open, Escape closes the composer and throws the post away.
    Home moves the caret off the trailing token and does not close the composer.
    """
    opened = await _suggestion_open(page)
    if opened:
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.4)
    if await _suggestion_open(page) or _ends_with_suggestion_token(text):
        await page.keyboard.press("Home")
        await asyncio.sleep(0.3)
    if await _suggestion_open(page):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.3)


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


async def _publish(page, post_sel: str) -> tuple[str, str, str]:
    """Click Post and return (status_id, screen_name, request_body) of the new post, "" when unknown."""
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
        return (*await _id_from_toast(page), "")
    response = await created.value
    try:
        sent = response.request.post_data or ""
    except Exception:
        sent = ""
    try:
        body = await response.json()
    except Exception:
        body = None
    status_id, screen_name, error = parse_create_tweet(body)
    if error:
        raise LaneError(f"clicked Post but X refused the post: {error}")
    if not status_id:
        status_id, screen_name = await _id_from_toast(page)
    return status_id, screen_name, sent


def _is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXT and path.exists() and path.stat().st_size > 100


def _images(media: Path, extra: list[Path] | None) -> list[Path]:
    size = media.stat().st_size if media.exists() else 0
    has_image = _is_image(media)
    if size > 100 and not has_image:
        raise LaneError("x lane only posts text or images (jpg, png, webp, gif)")
    extra = list(extra or [])
    if extra and not has_image:
        raise LaneError("extra images need a first image")
    for path in extra:
        if not _is_image(path):
            raise LaneError(f"{path.name} is not an image X can post (jpg, png, webp, gif)")
    images = ([media] if has_image else []) + extra
    bad = image_set_error([p.suffix.lower() for p in images])
    if bad:
        raise LaneError(bad)
    return images


async def upload(media: Path, caption: str, job_id: str, *, extra: list[Path] | None = None,
                 dry: bool = False, flow: dict | None = None, account: str = "") -> dict:
    try:
        account = normalize_account(account)
    except ValueError as e:
        raise LaneError(str(e))
    token = _ACCOUNT.set(account)
    try:
        return await _upload(media, caption, job_id, extra=extra, dry=dry, flow=flow)
    finally:
        _ACCOUNT.reset(token)


async def _upload(media: Path, caption: str, job_id: str, *, extra: list[Path] | None = None,
                  dry: bool = False, flow: dict | None = None) -> dict:
    account = _ACCOUNT.get()
    flow = _use_flow(flow)
    composer_sel = selector(flow, "composer", _COMPOSER_DEFAULT)
    file_sel = selector(flow, "file_input", _FILE_DEFAULT)
    attach_sel = selector(flow, "attachments", _ATTACH_DEFAULT)
    post_sel = selector(flow, "post", _POST_DEFAULT)
    logged_in_sel = selector(flow, "logged_in", _LOGGED_IN_DEFAULT)
    reply_url, quote_id, text = _split_caption(caption)
    if quote_id:
        # The quote composer is a dialog over the post's page, and that page has its own
        # reply box and Reply button. Scope every step to the dialog so a quote can never
        # go out as a reply.
        dialog = selector(flow, "dialog", _DIALOG_DEFAULT)
        composer_sel, file_sel, attach_sel, post_sel = (
            _scoped(composer_sel, dialog), _scoped(file_sel, dialog),
            _scoped(attach_sel, dialog), _scoped(post_sel, dialog),
        )
    images = _images(media, extra)
    if not text.strip() and not images:
        raise LaneError("X post needs text or an image")
    limit = _acct()["max_chars"]
    too_long = long_caption_error(text, limit) if limit else caption_error(text)
    if too_long:
        # Not a flow error: X would keep Post disabled, and this must not pause the lane.
        raise LaneError(too_long)
    async with browser_page(_acct()["profile"]) as page:
        try:
            if quote_id:
                box = await _open_quote(page, quote_id, {
                    "logged_in": logged_in_sel,
                    "quote_open": selector(flow, "quote_open", _QUOTE_OPEN_DEFAULT),
                    "quote_item": selector(flow, "quote_item", _QUOTE_ITEM_DEFAULT),
                    "composer": composer_sel,
                })
            else:
                box = await _open_composer(page, reply_url, composer_sel, logged_in_sel)
            # Attach before typing. X re-renders the composer when a photo lands
            # and will drop text that was already in the box.
            if images:
                await box.click()
                await _attach(page, file_sel, attach_sel, images)
                box = page.locator(composer_sel).first
            await _fill(page, box, text)
            await _dismiss_suggestions(page, text)
            landed = await _verify_text(page, box, text)
            if dry:
                shot = DEBUG_DIR / f"{job_id}-dry.png"
                try:
                    await page.screenshot(path=str(shot))
                except Exception:
                    pass
                return {"ok": True, "dry_run": True, "stopped_before": "post", "url": page.url,
                        "account": account, "text_verified": True, "text_chars": len(landed),
                        "reply": bool(reply_url), "quote": bool(quote_id), "images": len(images),
                        "screenshot": str(shot)}
            status_id, screen_name, sent = await _publish(page, post_sel)
            result = {
                "detail": "posted to X",
                "status_id": status_id,
                "url": post_url(status_id, screen_name),
                "account": account,
                "reply_to": reply_url or "",
                "quote": _status_url(quote_id) if quote_id else "",
                "images": len(images),
            }
            warnings = []
            if not status_id:
                warnings.append("posted, but X did not return the new post's id; find it on the profile")
            if quote_id and quote_attached(sent, quote_id) is not True:
                warnings.append("posted, but X's request did not show the quoted post; check it on the profile")
            if warnings:
                result["warning"] = " ".join(warnings)
            return result
        except Exception:
            await _save_evidence(page, job_id)
            raise


async def check(account: str = "") -> dict:
    account = normalize_account(account)
    token = _ACCOUNT.set(account)
    try:
        return await _check(account)
    finally:
        _ACCOUNT.reset(token)


async def _check(account: str) -> dict:
    async with browser_page(_acct()["profile"]) as page:
        await page.goto(HOME_URL, wait_until="domcontentloaded")
        try:
            await page.locator(_LOGGED_IN_DEFAULT).first.wait_for(state="visible", timeout=20_000)
        except PwTimeout:
            pass
        shot = DEBUG_DIR / "x-check.png"
        await page.screenshot(path=str(shot))
        logged = await _logged_in(page, _LOGGED_IN_DEFAULT)
        handle = await _signed_in_handle(page) if logged else ""
        out = {"account": account, "logged_in": logged, "handle": handle, "url": page.url, "screenshot": str(shot)}
        if account != DEFAULT_ACCOUNT and not (logged and handle.lower() == _acct()["handle"].lower()):
            out["error"] = "login required"
        return out


async def dry_run(flow_override: dict | None = None) -> dict:
    dummy = DEBUG_DIR / "x-dry.txt"
    dummy.write_bytes(b"")
    return await upload(dummy, "dry run do not post", "dryrun", dry=True, flow=flow_override)


async def read_replies(status: str, limit: int = 50, scrolls: int = 8) -> dict:
    """Read a post's counts and replies. Read-only: it loads and scrolls, never clicks or types.

    Replies X hides behind "Show more replies" or "Show probable spam" are not read,
    since opening them takes a click.
    """
    sid = status_id_of(status)
    if not sid:
        raise LaneError("status must be a status id or an x.com / twitter.com status URL")
    seen: list = []

    def keep(response):
        if "TweetDetail" in response.url and response.status == 200:
            seen.append(response)

    bodies: list = []
    async with browser_page("x") as page:
        page.on("response", keep)
        await page.goto(_status_url(sid), wait_until="domcontentloaded")
        if not await _logged_in(page, _LOGGED_IN_DEFAULT):
            raise LaneError(_login_hint())
        try:
            await page.locator(_ARTICLE).first.wait_for(state="visible", timeout=20_000)
        except PwTimeout:
            raise LaneError("X post did not load; it may be deleted or private")
        read, idle = 0, 0
        for _ in range(max(0, scrolls) + 1):
            await asyncio.sleep(1.5)
            for response in seen[read:]:
                try:
                    bodies.append(await response.json())
                except Exception:
                    pass
            if len(seen) == read:
                idle += 1
            else:
                idle = 0
            read = len(seen)
            parsed = parse_tweet_detail(bodies, sid, limit)
            if len(parsed["replies"]) >= limit or idle >= 2:
                break
            await page.mouse.wheel(0, 4000)
    parsed = parse_tweet_detail(bodies, sid, limit)
    parsed["url"] = _status_url(sid)
    if not parsed["found"]:
        parsed["warning"] = "X's page did not return this post's data; counts are unknown"
    return parsed


app = create_app("x", upload, check, dry_run, features=X_FEATURES, max_extra_files=MAX_IMAGES - 1)
add_login_routes(app, "x", LOGIN_URL, profiles={k: v["profile"] for k, v in ACCOUNTS.items()})


@app.get("/check-account", dependencies=[Depends(app.state.auth)])
async def check_account(account: str = ""):
    if app.state.lock.locked():
        raise HTTPException(409, "busy")
    async with app.state.lock:
        try:
            return await check(account)
        except ValueError as e:
            raise HTTPException(400, str(e))


@app.get("/replies", dependencies=[Depends(app.state.auth)])
async def replies(status: str, limit: int = 50):
    if app.state.lock.locked():
        raise HTTPException(409, "busy")
    async with app.state.lock:
        try:
            return await read_replies(status, max(1, min(limit, 200)))
        except LaneError as e:
            raise HTTPException(500, str(e))
