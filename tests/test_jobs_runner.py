"""Runner sequencing, lock, LinkedIn exit 3, and owned-file guard. jobkit mocked."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from jobs import runner


def _workspace():
    root = Path(tempfile.mkdtemp(prefix="jobs-ws-"))
    (root / ".jobbot-root").write_text("portable job-search workspace\n", encoding="utf-8")
    (root / "application_log.csv").write_text(
        "timestamp,platform,category,job_title,company,location,url,score,status,reason\n",
        encoding="utf-8",
    )
    inbox = root / "inbox"
    inbox.mkdir()
    (inbox / "processed_alerts.json").write_text('{"messages":[]}\n', encoding="utf-8")
    tools = root / "tools"
    tools.mkdir()
    for name in ("parse_alerts.py", "ats_scan.py", "linkedin_scan.py",
                 "linkedin_details.py", "prefilter_fresh.py", "bulk_triage.py"):
        (tools / name).write_text("# mock\n", encoding="utf-8")
    return root


class FakeExec:
    def __init__(self, codes=None):
        self.calls = []
        self.codes = dict(codes or {})

    def __call__(self, argv, cwd=None, env=None, timeout=None):
        self.calls.append(list(argv))
        script = Path(argv[1]).name
        code = self.codes.get(script, 0)
        run_dir = Path(cwd)
        if script == "parse_alerts.py":
            out = Path(argv[argv.index("--out") + 1])
            out.write_text(json.dumps([{"id": "e1", "title": "From email"}]), encoding="utf-8")
        elif script == "ats_scan.py":
            (run_dir / "hits.json").write_text(
                json.dumps([{"id": "a1", "title": "From ats"}]), encoding="utf-8")
        elif script == "linkedin_scan.py":
            (run_dir / "new.json").write_text(
                json.dumps([{"id": "l1", "title": "From li", "url":
                             "https://www.linkedin.com/jobs/view/1"}]), encoding="utf-8")
            (run_dir / "li.json").write_text("[]", encoding="utf-8")
        elif script == "linkedin_details.py":
            out = Path(argv[argv.index("--out") + 1])
            cards = Path(argv[argv.index("--cards") + 1])
            out.write_text(cards.read_text(encoding="utf-8"), encoding="utf-8")
        elif script == "prefilter_fresh.py":
            out = Path(argv[argv.index("--out") + 1])
            out.write_text(json.dumps([{"id": "a1", "title": "From ats"}]), encoding="utf-8")
        elif script == "bulk_triage.py":
            Path(argv[argv.index("--out") + 1]).write_text("[]", encoding="utf-8")
            Path(argv[argv.index("--candidates") + 1]).write_text(
                json.dumps([{"id": "a1", "title": "From ats", "company": "Acme"}]),
                encoding="utf-8")
        stdout = f"{script} exit {code}\n"
        return code, stdout, ""


def _gmail_ok(dest):
    Path(dest).write_text(json.dumps([{"id": "m1", "html": "<a>job</a>"}]), encoding="utf-8")
    return {"status": "ok", "exit_code": 0, "detail": "1 messages", "count": 1}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.ws = _workspace()
        self.data = Path(tempfile.mkdtemp(prefix="jobs-data-"))
        self.outbox = self.data / "outbox"
        self.lock = self.data / "run.lock"
        self.cfg = {
            "workspace": str(self.ws),
            "outbox": str(self.outbox),
            "jobkit": str(self.data / "no-jobkit"),
            "lock": str(self.lock),
            "run_id": "2026-12-30_070000",
        }

    def test_step_order_and_cli_args(self):
        fake = FakeExec()
        summary = runner.run_once(self.cfg, execute=fake, gmail_collect=_gmail_ok)
        self.assertEqual(summary["status"], "ok")
        names = [Path(c[1]).name for c in fake.calls]
        self.assertEqual(names, [
            "parse_alerts.py", "ats_scan.py", "linkedin_scan.py",
            "linkedin_details.py", "prefilter_fresh.py", "bulk_triage.py",
        ])
        parse = fake.calls[0]
        self.assertIn("--root", parse)
        self.assertIn("--out", parse)
        self.assertNotIn("--mark-processed", parse)
        ats = fake.calls[1]
        self.assertNotIn("--refresh-boards", ats)
        self.assertTrue(any(a.endswith("2026-12-30_070000") for a in ats))
        li = fake.calls[2]
        self.assertIn("--out", li)
        details = fake.calls[3]
        self.assertIn("--cards", details)
        pre = fake.calls[4]
        self.assertIn("--cards", pre)
        triage = fake.calls[5]
        self.assertIn("--candidates", triage)
        self.assertEqual(summary["new_leads"], 1)
        log = (self.ws / "application_log.csv").read_text(encoding="utf-8")
        self.assertEqual(log.splitlines()[0].split(",")[0], "timestamp")
        self.assertEqual(len(log.splitlines()), 1)

    def test_linkedin_exit_3_stops_details_and_does_not_retry(self):
        fake = FakeExec(codes={"linkedin_scan.py": 3})
        summary = runner.run_once(self.cfg, execute=fake, gmail_collect=_gmail_ok)
        names = [Path(c[1]).name for c in fake.calls]
        self.assertEqual(names.count("linkedin_scan.py"), 1)
        self.assertNotIn("linkedin_details.py", names)
        self.assertIn("prefilter_fresh.py", names)
        self.assertIn("bulk_triage.py", names)
        steps = {s["name"]: s for s in summary["steps"]}
        self.assertEqual(steps["linkedin_scan"]["status"], "rate_limited")
        self.assertEqual(steps["linkedin_scan"]["exit_code"], 3)
        self.assertEqual(steps["linkedin_details"]["status"], "skipped")
        self.assertEqual(summary["status"], "partial")

    def test_linkedin_details_exit_3_is_not_retried(self):
        fake = FakeExec(codes={"linkedin_details.py": 3})
        summary = runner.run_once(self.cfg, execute=fake, gmail_collect=_gmail_ok)
        names = [Path(c[1]).name for c in fake.calls]
        self.assertEqual(names.count("linkedin_details.py"), 1)
        steps = {s["name"]: s for s in summary["steps"]}
        self.assertEqual(steps["linkedin_details"]["exit_code"], 3)
        self.assertEqual(steps["linkedin_details"]["status"], "rate_limited")

    def test_lock_skips_overlapping_run(self):
        held = runner.Lock(self.lock)
        self.assertTrue(held.acquire())
        try:
            fake = FakeExec()
            summary = runner.run_once(self.cfg, execute=fake, gmail_collect=_gmail_ok)
            self.assertEqual(summary["status"], "skipped_locked")
            self.assertEqual(fake.calls, [])
        finally:
            held.release()

    def test_refuses_forbidden_tools(self):
        with self.assertRaises(runner.RunnerError):
            runner.find_tool("score_decide.py", workspace=self.ws, jobkit=self.data)
        with self.assertRaises(runner.RunnerError):
            runner.find_tool("bulk_append.py", workspace=self.ws, jobkit=self.data)

    def test_detects_write_to_application_log(self):
        def vandal(argv, cwd=None, env=None, timeout=None):
            log = self.ws / "application_log.csv"
            log.write_text(log.read_text(encoding="utf-8") + "now,x,y,z,c,l,u,0,found,n\n",
                           encoding="utf-8")
            return FakeExec()(argv, cwd=cwd, env=env, timeout=timeout)

        summary = runner.run_once(self.cfg, execute=vandal, gmail_collect=_gmail_ok)
        self.assertEqual(summary["status"], "error")
        details = " ".join(s.get("detail") or "" for s in summary["steps"])
        self.assertIn("application_log.csv", details)

    def test_missing_workspace_is_an_error(self):
        cfg = dict(self.cfg)
        cfg["workspace"] = str(self.data / "missing")
        summary = runner.run_once(cfg, execute=FakeExec(), gmail_collect=_gmail_ok)
        self.assertEqual(summary["status"], "error")


if __name__ == "__main__":
    unittest.main(verbosity=2)
