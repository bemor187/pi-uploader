"""Read-only Gmail job-alert intake. IMAP PEEK or Gmail API readonly. Stdlib only."""
from __future__ import annotations

import base64
import email
import imaplib
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from email import policy
from pathlib import Path

ALERT_QUERY = (
    'newer_than:{days}d (from:indeed.com OR from:indeedemail.com OR from:linkedin.com)'
)
IMAP_SEARCH = '(OR FROM "indeed.com" FROM "linkedin.com")'


def _env(name, default=""):
    return (os.environ.get(name) or default).strip()


def lookback_days():
    try:
        n = int(_env("GMAIL_LOOKBACK_DAYS", "2"))
    except ValueError:
        n = 2
    return max(1, min(n, 14))


def mode():
    return (_env("GMAIL_MODE", "off") or "off").lower()


def credentials_ready():
    m = mode()
    if m == "imap":
        return bool(_env("GMAIL_IMAP_USER") and _env("GMAIL_IMAP_APP_PASSWORD"))
    if m == "api":
        return bool(_env("GMAIL_CLIENT_ID") and _env("GMAIL_CLIENT_SECRET")
                    and _env("GMAIL_REFRESH_TOKEN"))
    return False


def message_from_bytes(raw, fallback_id=""):
    msg = email.message_from_bytes(raw, policy=policy.default)
    html = ""
    text = ""
    for part in msg.walk():
        if part.get_content_disposition() == "attachment":
            continue
        try:
            ctype = part.get_content_type()
            if ctype == "text/html":
                html += part.get_content()
            elif ctype == "text/plain":
                text += part.get_content()
        except Exception:
            continue
    ident = str(msg.get("Message-ID") or fallback_id or "")
    return {
        "id": ident,
        "from": str(msg.get("From") or ""),
        "subject": str(msg.get("Subject") or ""),
        "html": html,
        "text": text,
    }


def fetch_imap(user=None, password=None, host=None, days=None):
    user = user or _env("GMAIL_IMAP_USER")
    password = password or _env("GMAIL_IMAP_APP_PASSWORD")
    host = host or _env("GMAIL_IMAP_HOST", "imap.gmail.com")
    days = lookback_days() if days is None else days
    ctx = ssl.create_default_context()
    client = imaplib.IMAP4_SSL(host, 993, ssl_context=ctx)
    try:
        client.login(user, password)
        # readonly=True plus BODY.PEEK: do not mark messages as read.
        typ, _ = client.select("INBOX", readonly=True)
        if typ != "OK":
            raise RuntimeError("IMAP select failed")
        from datetime import datetime, timedelta, timezone
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
        typ, data = client.search(None, "SINCE", since, "OR", "FROM", "indeed.com",
                                  "FROM", "linkedin.com")
        if typ != "OK":
            typ, data = client.search(None, "SINCE", since)
        ids = (data[0] or b"").split()
        out = []
        for num in ids[-80:]:
            typ, fetched = client.fetch(num, "(BODY.PEEK[])")
            if typ != "OK" or not fetched:
                continue
            raw = b""
            for item in fetched:
                if isinstance(item, tuple) and len(item) >= 2:
                    raw = item[1]
                    break
            if raw:
                out.append(message_from_bytes(raw, fallback_id=num.decode()))
        return out
    finally:
        try:
            client.logout()
        except Exception:
            pass


def _http_json(url, data=None, headers=None, method=None):
    body = None
    hdrs = dict(headers or {})
    if data is not None and not isinstance(data, (bytes, bytearray)):
        body = urllib.parse.urlencode(data).encode()
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif isinstance(data, (bytes, bytearray)):
        body = data
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from e


def refresh_access_token(client_id=None, client_secret=None, refresh_token=None):
    payload = {
        "client_id": client_id or _env("GMAIL_CLIENT_ID"),
        "client_secret": client_secret or _env("GMAIL_CLIENT_SECRET"),
        "refresh_token": refresh_token or _env("GMAIL_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }
    data = _http_json("https://oauth2.googleapis.com/token", data=payload)
    token = data.get("access_token")
    if not token:
        raise RuntimeError("Gmail token refresh returned no access_token")
    return token


def _b64url(data):
    pad = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _walk_gmail_payload(payload, html, text):
    if not payload:
        return html, text
    mime = (payload.get("mimeType") or "").lower()
    body = payload.get("body") or {}
    data = body.get("data")
    if data and mime == "text/html":
        html += _b64url(data).decode("utf-8", errors="replace")
    elif data and mime == "text/plain":
        text += _b64url(data).decode("utf-8", errors="replace")
    for part in payload.get("parts") or []:
        html, text = _walk_gmail_payload(part, html, text)
    return html, text


def gmail_api_to_message(raw):
    headers = {h.get("name", "").lower(): h.get("value", "")
               for h in (raw.get("payload") or {}).get("headers") or []}
    html, text = _walk_gmail_payload(raw.get("payload") or {}, "", "")
    if not html and not text and raw.get("raw"):
        return message_from_bytes(_b64url(raw["raw"]), fallback_id=raw.get("id") or "")
    return {
        "id": headers.get("message-id") or raw.get("id") or "",
        "from": headers.get("from") or "",
        "subject": headers.get("subject") or "",
        "html": html,
        "text": text,
    }


def fetch_api(access_token=None, days=None, opener=None):
    token = access_token or refresh_access_token()
    days = lookback_days() if days is None else days
    query = ALERT_QUERY.format(days=days)
    headers = {"Authorization": "Bearer " + token}
    get = opener or (lambda url: _http_json(url, headers=headers))
    listed = get(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages?"
        + urllib.parse.urlencode({"q": query, "maxResults": "50"})
    )
    out = []
    for item in listed.get("messages") or []:
        mid = item.get("id")
        if not mid:
            continue
        raw = get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/"
            + urllib.parse.quote(mid)
            + "?format=full"
        )
        out.append(gmail_api_to_message(raw))
    return out


def collect(dest):
    """Fetch alerts and write dest as a JSON list parse_alerts.py accepts."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    m = mode()
    if m in ("", "off"):
        dest.write_text("[]\n", encoding="utf-8")
        return {"status": "skipped", "exit_code": 0, "detail": "GMAIL_MODE=off", "count": 0}
    if not credentials_ready():
        dest.write_text("[]\n", encoding="utf-8")
        return {"status": "skipped", "exit_code": 0,
                "detail": f"GMAIL_MODE={m} but credentials are not set", "count": 0}
    if m == "imap":
        messages = fetch_imap()
    elif m == "api":
        messages = fetch_api()
    else:
        raise RuntimeError("GMAIL_MODE must be imap, api, or off")
    dest.write_text(json.dumps(messages, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"status": "ok", "exit_code": 0, "detail": f"{len(messages)} messages",
            "count": len(messages)}
