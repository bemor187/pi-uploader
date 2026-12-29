"""X job helpers shared by brain and the X lane. Pure Python, no FastAPI or Playwright.

- status ids: reply_to, quote and /x/replies take a status id or an x.com / twitter.com status URL
- job captions: brain stores a reply or quote target as a first line the lane strips off
- image sets: X takes up to 4 images in one post, and a GIF must be alone
- lane features: brain checks the lane can do what a job needs before it sends the job
- media_url: brain fetches media only from hosts on MEDIA_URL_HOSTS
- TweetDetail: the read-only replies call parses the JSON X's own page loads
"""
import json
import re
from urllib.parse import urlsplit

REPLY_PREFIX = "__REPLYTO__:"
QUOTE_PREFIX = "__QUOTE__:"
MAX_IMAGES = 4
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

# Features an X lane reports in /health. Brain refuses to send a job that needs
# one the lane lacks, so an old lane never posts a quote marker as text or drops images.
FEATURE_IMAGES = "images"
FEATURE_QUOTE = "quote"
FEATURE_REPLIES = "replies"
FEATURE_ACCOUNTS = "accounts"  # lane takes an account field and has a separate @BemorLabs profile
X_FEATURES = (FEATURE_IMAGES, FEATURE_QUOTE, FEATURE_REPLIES, FEATURE_ACCOUNTS)

# X accounts. beemore187 is the default and keeps the original profile and 280 limit.
DEFAULT_ACCOUNT = "beemore187"
ACCOUNTS = {
    "beemore187": {"profile": "x", "handle": "Beemore187", "max_chars": None},
    "bemorlabs": {"profile": "x-bemorlabs", "handle": "BemorLabs", "max_chars": 25000},
}


def normalize_account(raw) -> str:
    """Account key for an account field ("" -> default). Raises ValueError when unknown."""
    # Called directly (tests) the default is FastAPI's Form object, not a string.
    name = (raw if isinstance(raw, str) else "").strip().lstrip("@").lower()
    if not name:
        return DEFAULT_ACCOUNT
    if name not in ACCOUNTS:
        raise ValueError(f"account must be one of {', '.join(ACCOUNTS)}")
    return name

_ID = re.compile(r"^\d{1,25}$")
_STATUS_IN_URL = re.compile(r"(?:status|statuses)/(\d{1,25})(?:[/?#]|$)")
_X_HOSTS = {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
_HANDLE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


# ---------------------------------------------------------------- status ids
def status_id_of(raw) -> str:
    """The status id in a bare id or an x.com / twitter.com status URL, else ""."""
    text = str(raw or "").strip()
    if _ID.match(text):
        return text
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in _X_HOSTS:
        return ""
    found = _STATUS_IN_URL.search(parts.path + "/")
    return found.group(1) if found else ""


# ---------------------------------------------------------------- job captions
def encode_caption(caption: str, reply_to: str = "", quote: str = "") -> str:
    """The caption brain stores for an X job. reply_to and quote must already be ids."""
    if reply_to and quote:
        raise ValueError("send reply_to or quote, not both")
    if reply_to:
        return f"{REPLY_PREFIX}{reply_to}\n{caption}"
    if quote:
        return f"{QUOTE_PREFIX}{quote}\n{caption}"
    return caption


def decode_caption(stored: str) -> tuple[str, str, str]:
    """(reply_id, quote_id, caption) from a stored X job caption. Raises ValueError on a bad id."""
    text = stored or ""
    for prefix in (REPLY_PREFIX, QUOTE_PREFIX):
        if text.startswith(prefix):
            first, _, rest = text.partition("\n")
            sid = status_id_of(first[len(prefix):])
            if not sid:
                kind = "reply_to" if prefix == REPLY_PREFIX else "quote"
                raise ValueError(f"{kind} must be a status id or an x.com / twitter.com status URL")
            return (sid, "", rest) if prefix == REPLY_PREFIX else ("", sid, rest)
    return "", "", text


def required_features(stored_caption: str, extra_images: int, account: str = "") -> set:
    need = set()
    if extra_images:
        need.add(FEATURE_IMAGES)
    if (stored_caption or "").startswith(QUOTE_PREFIX):
        need.add(FEATURE_QUOTE)
    if account and account != DEFAULT_ACCOUNT:
        # An older lane ignores the account field and would post as @Beemore187.
        need.add(FEATURE_ACCOUNTS)
    return need


# ---------------------------------------------------------------- image sets
def image_set_error(exts: list) -> str | None:
    """Why X would refuse these files in one post, or None. exts are lower-case suffixes."""
    if len(exts) <= 1:
        return None
    if any(e not in IMAGE_EXT for e in exts):
        return "more than one file is only for X images (jpg, png, webp, gif), not video"
    if len(exts) > MAX_IMAGES:
        return f"X takes at most {MAX_IMAGES} images in one post; got {len(exts)}"
    if ".gif" in exts:
        return "X posts a GIF on its own; send it without other images"
    return None


# ---------------------------------------------------------------- media_url
def allowed_hosts(value: str) -> set:
    """MEDIA_URL_HOSTS as a set of lower-case host names. Empty turns media_url off."""
    return {h.strip().lower() for h in (value or "").split(",") if h.strip()}


def media_url_error(url: str, hosts: set, allowed_ext: set) -> tuple[str | None, str]:
    """(error, ext) for a media_url. error is None when brain may fetch it."""
    if not hosts:
        return "media_url is turned off; list allowed hosts in MEDIA_URL_HOSTS on brain", ""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port  # raises on a bad port
    except ValueError:
        return "media_url is not a valid URL", ""
    del port
    if parts.scheme not in ("http", "https"):
        return "media_url must start with http:// or https://", ""
    if parts.username or parts.password:
        return "media_url must not carry a user name or password", ""
    host = (parts.hostname or "").lower()
    if host not in hosts:
        return f"media_url host {host or '(none)'} is not in MEDIA_URL_HOSTS", ""
    name = parts.path.rsplit("/", 1)[-1]
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext not in allowed_ext:
        return f"media_url must end in one of {sorted(allowed_ext)}", ""
    return None, ext


# ---------------------------------------------------------------- quote check
def quote_attached(post_data, status_id: str) -> bool | None:
    """True/False when X's CreateTweet request does/doesn't quote status_id; None when unknown."""
    if not post_data:
        return None
    try:
        body = json.loads(post_data)
    except (TypeError, ValueError):
        return status_id in str(post_data)
    target = (body.get("variables") or {}).get("attachment_url") if isinstance(body, dict) else None
    if not isinstance(target, str):
        return False
    return status_id_of(target) == status_id


# ---------------------------------------------------------------- TweetDetail
def _dig(obj, *keys):
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _collect(obj, out: dict, depth: int = 0):
    if depth > 60:
        return
    if isinstance(obj, dict):
        legacy = obj.get("legacy")
        rid = obj.get("rest_id")
        if isinstance(legacy, dict) and "full_text" in legacy and isinstance(rid, str) and _ID.match(rid):
            out.setdefault(rid, obj)
        for value in obj.values():
            _collect(value, out, depth + 1)
    elif isinstance(obj, list):
        for value in obj:
            _collect(value, out, depth + 1)


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _handle(tweet: dict) -> str:
    user = _dig(tweet, "core", "user_results", "result") or {}
    for name in (_dig(user, "core", "screen_name"), _dig(user, "legacy", "screen_name")):
        if isinstance(name, str) and _HANDLE.match(name):
            return name
    return ""


def _text(tweet: dict) -> str:
    long_text = _dig(tweet, "note_tweet", "note_tweet_results", "result", "text")
    if isinstance(long_text, str) and long_text:
        return long_text
    return str(_dig(tweet, "legacy", "full_text") or "")


def parse_tweet_detail(bodies: list, status_id: str, limit: int = 50) -> dict:
    """The post's counts and its direct replies from X's TweetDetail responses."""
    tweets: dict = {}
    for body in bodies or []:
        _collect(body, tweets)
    main = tweets.get(status_id)
    out = {
        "status_id": status_id,
        "found": main is not None,
        "views": None,
        "reply_count": None,
        "like_count": None,
        "repost_count": None,
        "quote_count": None,
        "replies": [],
    }
    if main is not None:
        legacy = main.get("legacy") or {}
        out["views"] = _int(_dig(main, "views", "count"))
        out["reply_count"] = _int(legacy.get("reply_count"))
        out["like_count"] = _int(legacy.get("favorite_count"))
        out["repost_count"] = _int(legacy.get("retweet_count"))
        out["quote_count"] = _int(legacy.get("quote_count"))
    for rid, tweet in tweets.items():
        legacy = tweet.get("legacy") or {}
        if rid == status_id or legacy.get("in_reply_to_status_id_str") != status_id:
            continue
        handle = _handle(tweet)
        out["replies"].append({
            "status_id": rid,
            "handle": handle,
            "text": _text(tweet),
            "created_at": str(legacy.get("created_at") or ""),
            "url": f"https://x.com/{handle}/status/{rid}" if handle else f"https://x.com/i/status/{rid}",
        })
        if len(out["replies"]) >= limit:
            break
    return out
