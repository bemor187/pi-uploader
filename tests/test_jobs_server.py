"""Read server auth and outbox endpoints. Stdlib unittest + http.server."""
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from jobs import outbox, server


class ServerAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = Path(tempfile.mkdtemp(prefix="jobs-http-"))
        os.environ["JOBS_READ_TOKEN"] = "unit-test-read-token"
        os.environ["JOBCOLLECTOR_OUTBOX"] = str(cls.box)
        outbox.merge_leads(cls.box, [{
            "id": "lead-1",
            "title": "Support Tech",
            "company": "Example",
            "url": "https://www.indeed.com/viewjob?jk=abc",
            "password": "should-not-leak",
        }], "run-a", now=1_700_000_000)
        outbox.write_run(cls.box, {
            "id": "run-a",
            "started_at": "2026-12-30T12:00:00+00:00",
            "finished_at": "2026-12-30T12:05:00+00:00",
            "status": "ok",
            "new_leads": 1,
            "steps": [
                {"name": "linkedin_scan", "status": "rate_limited", "exit_code": 3,
                 "detail": "LinkedIn rate limited; not retrying"},
            ],
        })
        # A workspace-looking file next to the outbox must never be served.
        secret = cls.box.parent / "master_resume.md"
        secret.write_text("SECRET RESUME", encoding="utf-8")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path, token=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body

    def test_health_needs_no_token(self):
        status, body = self._get("/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["role"], "jobs")

    def test_leads_without_token_are_401(self):
        status, body = self._get("/leads")
        self.assertEqual(status, 401)
        self.assertNotIn(b"Support Tech", body)

    def test_wrong_token_is_401(self):
        status, _ = self._get("/runs", token="wrong-token-value-here")
        self.assertEqual(status, 401)

    def test_runs_and_leads_with_token(self):
        status, body = self._get("/runs", token="unit-test-read-token")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["runs"][0]["steps"][0]["exit_code"], 3)
        status, body = self._get("/leads", token="unit-test-read-token")
        self.assertEqual(status, 200)
        leads = json.loads(body)["leads"]
        self.assertEqual(leads[0]["id"], "lead-1")
        self.assertNotIn("password", leads[0])
        status, body = self._get("/leads/lead-1", token="unit-test-read-token")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["title"], "Support Tech")

    def test_since_query(self):
        status, body = self._get("/leads?since=1800000000", token="unit-test-read-token")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["count"], 0)
        status, body = self._get("/leads?since=1600000000", token="unit-test-read-token")
        self.assertEqual(json.loads(body)["count"], 1)

    def test_does_not_serve_workspace_or_env_paths(self):
        for path in ("/master_resume.md", "/etc/jobcollector.env",
                     "/leads/../master_resume.md", "/standard_answers.json"):
            status, body = self._get(path, token="unit-test-read-token")
            self.assertIn(status, (404, 401))
            self.assertNotIn(b"SECRET RESUME", body)
            self.assertNotIn(b"JOBS_READ_TOKEN", body)

    def test_placeholder_token_rejects_even_matching_header(self):
        os.environ["JOBS_READ_TOKEN"] = "change-me"
        try:
            status, _ = self._get("/leads", token="change-me")
            self.assertEqual(status, 401)
        finally:
            os.environ["JOBS_READ_TOKEN"] = "unit-test-read-token"


if __name__ == "__main__":
    unittest.main(verbosity=2)
