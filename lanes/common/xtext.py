"""X caption length and post-id helpers. Pure Python, no FastAPI or Playwright.

Brain uses these to reject an over-long X caption before a job is queued and
to show a finished X job's new post id and link in /status. The X lane uses
them to read the new post's id from X's CreateTweet response.
"""
import json
import os
import re
import unicodedata

DEFAULT_MAX_CHARS = 280
URL_WEIGHT = 23  # X counts every link as 23 characters, whatever its length

# twitter-text v3: these code point ranges weigh 1, everything else weighs 2.
_LIGHT_RANGES = ((0, 4351), (8192, 8205), (8208, 8223), (8242, 8247))

# Links X turns into t.co: anything with a scheme, www., or a bare domain on a
# common TLD. This is an approximation of twitter-text's extractor.
_URL = re.compile(
    r"(?:https?://|www\.)[^\s]+"
    r"|\b[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*"
    r"\.(?:com|net|org|io|co|ai|dev|app|gg|me|tv|ly|xyz|us|uk|ca|de|info|biz|link|site)\b(?:/[^\s]*)?",
    re.IGNORECASE,
)

_ZWJ = 0x200D
_ZERO_WEIGHT = {0xFE0E, 0xFE0F, 0x20E3}  # variation selectors, keycap
_SKIN_TONES = range(0x1F3FB, 0x1F400)
_TAGS = range(0xE0020, 0xE0080)
_REGIONAL = range(0x1F1E6, 0x1F200)

_STATUS_ID = re.compile(r"^\d{1,25}$")
_SCREEN_NAME = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_STATUS_HREF = re.compile(r"/([A-Za-z0-9_]{1,15})/status/(\d{1,25})")


def max_chars() -> int:
    """X_MAX_CHARS from the environment; 0 turns the check off."""
    try:
        return max(0, int(os.environ.get("X_MAX_CHARS", str(DEFAULT_MAX_CHARS))))
    except ValueError:
        return DEFAULT_MAX_CHARS


def _light(cp: int) -> bool:
    return any(lo <= cp <= hi for lo, hi in _LIGHT_RANGES)


def _text_weight(text: str) -> int:
    total = 0
    joined = False  # the last code point was a ZWJ inside an emoji sequence
    regional_open = False
    for ch in text:
        cp = ord(ch)
        if cp in _ZERO_WEIGHT or cp in _TAGS:
            continue
        if cp == _ZWJ:
            joined = True
            continue
        if joined:
            joined = False
            continue  # the joined part of an emoji sequence adds nothing
        if cp in _SKIN_TONES:
            continue
        if cp in _REGIONAL:
            if regional_open:
                regional_open = False
                continue  # second half of a flag
            regional_open = True
            total += 2
            continue
        regional_open = False
        total += 1 if _light(cp) else 2
    return total


def weighted_length(text: str) -> int:
    """Approximate X's character count: links count 23, most CJK and emoji count 2."""
    text = unicodedata.normalize("NFC", text or "")
    total, last = 0, 0
    for m in _URL.finditer(text):
        total += _text_weight(text[last:m.start()]) + URL_WEIGHT
        last = m.end()
    return total + _text_weight(text[last:])


def long_caption_error(caption: str, limit: int = 25000) -> str | None:
    """Premium long posts: plain character count, limit 25,000."""
    count = len(unicodedata.normalize("NFC", caption or ""))
    if count <= limit:
        return None
    return f"X caption is {count} characters; the Premium limit is {limit}. Shorten it."


def caption_error(caption: str, limit: int | None = None) -> str | None:
    """Return a clear reason when an X caption is over the limit, else None."""
    limit = max_chars() if limit is None else limit
    if limit <= 0:
        return None
    count = weighted_length(caption)
    if count <= limit:
        return None
    return (f"X caption is {count} characters by X's count (links count {URL_WEIGHT}); "
            f"the limit is {limit}. Shorten it or raise X_MAX_CHARS.")


def post_url(status_id: str, screen_name: str = "") -> str:
    if not status_id:
        return ""
    if screen_name and _SCREEN_NAME.match(screen_name):
        return f"https://x.com/{screen_name}/status/{status_id}"
    return f"https://x.com/i/status/{status_id}"


def _dig(obj, *keys):
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def parse_create_tweet(body) -> tuple[str, str, str]:
    """Read (status_id, screen_name, error) from X's CreateTweet JSON response.

    error is X's own message when it answered 200 but refused the post
    (a duplicate, for example), and "" otherwise.
    """
    result = _dig(body, "data", "create_tweet", "tweet_results", "result")
    if isinstance(result, dict) and isinstance(result.get("tweet"), dict):
        result = result["tweet"]  # TweetWithVisibilityResults wrapper
    status_id = ""
    screen_name = ""
    if isinstance(result, dict):
        rid = result.get("rest_id")
        if isinstance(rid, (str, int)) and _STATUS_ID.match(str(rid)):
            status_id = str(rid)
        user = _dig(result, "core", "user_results", "result") or {}
        for name in (_dig(user, "core", "screen_name"), _dig(user, "legacy", "screen_name")):
            if isinstance(name, str) and _SCREEN_NAME.match(name):
                screen_name = name
                break
    if not status_id:
        screen_name = ""  # a handle without the post's id cannot make a link
    error = ""
    if not status_id and isinstance(body, dict) and isinstance(body.get("errors"), list):
        messages = [str(e.get("message", "")) for e in body["errors"] if isinstance(e, dict)]
        error = "; ".join(m for m in messages if m)[:300] or "X returned an error"
    return status_id, screen_name, error


def parse_status_href(href: str) -> tuple[str, str]:
    """Read (status_id, screen_name) from a link like /user/status/123."""
    found = _STATUS_HREF.search(href or "")
    if not found or found.group(1) == "i":
        return (found.group(2), "") if found else ("", "")
    return found.group(2), found.group(1)


def post_fields(detail: str) -> dict:
    """post_id and post_url for /status, read from a done X job's lane response."""
    try:
        data = json.loads(detail or "")
    except (TypeError, ValueError):
        return {"post_id": None, "post_url": None}
    if not isinstance(data, dict):
        return {"post_id": None, "post_url": None}
    sid = str(data.get("status_id") or "")
    if not _STATUS_ID.match(sid):
        return {"post_id": None, "post_url": None}
    url = data.get("url") if isinstance(data.get("url"), str) else ""
    if not re.match(r"^https://x\.com/[A-Za-z0-9_]{1,15}/status/" + sid + r"$", url):
        url = post_url(sid)
    return {"post_id": sid, "post_url": url}
