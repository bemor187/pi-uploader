"""Outbox lead merge, since-filter, and sanitizing. Stdlib only."""
import json
import tempfile
import unittest
from pathlib import Path

from jobs import outbox


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.box = Path(tempfile.mkdtemp(prefix="jobs-outbox-"))

    def test_merge_keeps_first_seen_and_adds_new(self):
        n = outbox.merge_leads(self.box, [
            {"id": "a1", "title": "Tech", "company": "Acme", "url": "https://example/a1"},
        ], "run-1", now=100.0)
        self.assertEqual(n, 1)
        n = outbox.merge_leads(self.box, [
            {"id": "a1", "title": "Tech", "company": "Acme", "url": "https://example/a1"},
            {"id": "b2", "title": "Ops", "company": "Beta", "url": "https://example/b2"},
        ], "run-2", now=200.0)
        self.assertEqual(n, 1)
        leads = outbox.load_leads(self.box)
        self.assertEqual(leads["a1"]["first_seen"], 100.0)
        self.assertEqual(leads["a1"]["last_seen"], 200.0)
        self.assertEqual(leads["b2"]["first_run"], "run-2")

    def test_since_filters_first_seen(self):
        outbox.merge_leads(self.box, [{"id": "old", "title": "Old"}], "r1", now=50.0)
        outbox.merge_leads(self.box, [{"id": "new", "title": "New"}], "r2", now=150.0)
        rows = outbox.list_leads(self.box, since="100")
        self.assertEqual([r["id"] for r in rows], ["new"])
        rows = outbox.list_leads(self.box, since="1970-01-01T00:00:40+00:00")
        self.assertEqual({r["id"] for r in rows}, {"old", "new"})

    def test_sanitize_drops_secret_keys_and_keeps_job_fields(self):
        lead = outbox.sanitize_lead({
            "id": "x",
            "title": "Engineer",
            "company": "Co",
            "url": "https://jobs.example/x",
            "password": "nope",
            "refresh_token": "nope",
            "resume": "do not serve",
            "standard_answers": {"secret": True},
        })
        self.assertEqual(lead["title"], "Engineer")
        self.assertNotIn("password", lead)
        self.assertNotIn("refresh_token", lead)
        self.assertNotIn("resume", lead)
        self.assertNotIn("standard_answers", lead)

    def test_run_summaries_omit_email_bodies(self):
        outbox.write_run(self.box, {
            "id": "2026-12-30_120000",
            "started_at": "t0",
            "finished_at": "t1",
            "status": "ok",
            "new_leads": 2,
            "steps": [{"name": "gmail_intake", "status": "ok", "exit_code": 0,
                       "detail": "3 messages", "html": "<secret>"}],
            "incoming": [{"html": "<p>alert</p>"}],
        })
        runs = outbox.list_runs(self.box)
        self.assertEqual(len(runs), 1)
        dumped = json.dumps(runs)
        self.assertNotIn("<secret>", dumped)
        self.assertNotIn("<p>alert</p>", dumped)
        self.assertEqual(runs[0]["steps"][0]["exit_code"], 0)

    def test_forbidden_names(self):
        self.assertTrue(outbox.is_forbidden_path("master_resume.md"))
        self.assertTrue(outbox.is_forbidden_path("/etc/jobcollector.env"))
        self.assertFalse(outbox.is_forbidden_path("abc123"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
