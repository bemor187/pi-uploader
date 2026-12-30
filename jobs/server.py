#!/usr/bin/env python3
"""Read-only job-lead HTTP server. Bearer token on every path except /health."""
from __future__ import annotations

import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# Allow `python3 /opt/jobcollector/jobs/server.py` as well as `python3 -m jobs.server`.
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobs import outbox, paths  # noqa: E402

HEALTH_PATH = "/health"


def read_token():
    return (os.environ.get("JOBS_READ_TOKEN") or "").strip()


def outbox_dir():
    return os.environ.get("JOBCOLLECTOR_OUTBOX") or str(paths.OUTBOX)


def authorized(header, token):
    if not token or token in ("change-me", "changeme"):
        return False
    if not header:
        return False
    prefix = "Bearer "
    if not header.startswith(prefix):
        return False
    got = header[len(prefix):].strip()
    if len(got) != len(token):
        return False
    return hmac.compare_digest(got, token)


class Handler(BaseHTTPRequestHandler):
    server_version = "jobcollector/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == HEALTH_PATH:
            self._send(200, {"ok": True, "role": "jobs"})
            return
        token = read_token()
        if not authorized(self.headers.get("Authorization"), token):
            self._send(401, {"error": "unauthorized"})
            return
        box = outbox_dir()
        if path == "/runs":
            qs = parse_qs(parsed.query)
            try:
                limit = int((qs.get("limit") or ["20"])[0])
            except ValueError:
                limit = 20
            limit = max(1, min(limit, 100))
            self._send(200, {"runs": outbox.list_runs(box, limit=limit)})
            return
        if path == "/leads":
            qs = parse_qs(parsed.query)
            since = (qs.get("since") or [None])[0]
            try:
                rows = outbox.list_leads(box, since=since)
            except ValueError as e:
                self._send(400, {"error": str(e)})
                return
            self._send(200, {"leads": rows, "count": len(rows)})
            return
        if path.startswith("/leads/"):
            lead_id = path[len("/leads/"):]
            if not lead_id or "/" in lead_id or outbox.is_forbidden_path(lead_id):
                self._send(404, {"error": "not found"})
                return
            lead = outbox.get_lead(box, lead_id)
            if not lead:
                self._send(404, {"error": "not found"})
                return
            self._send(200, lead)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        self._deny_write()

    def do_PUT(self):
        self._deny_write()

    def do_DELETE(self):
        self._deny_write()

    def _deny_write(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != HEALTH_PATH:
            token = read_token()
            if not authorized(self.headers.get("Authorization"), token):
                self._send(401, {"error": "unauthorized"})
                return
        self._send(405, {"error": "read only"})


def serve(host=None, port=None):
    host = host or os.environ.get("JOBS_HOST", "0.0.0.0")
    port = int(port or os.environ.get("JOBS_PORT", "8300"))
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.serve_forever()


def main():
    serve()


if __name__ == "__main__":
    main()
