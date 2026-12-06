"""Route helpers. Imports the FastAPI app, so run this with the overseer test venv."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("OVERSEER_DATA", tempfile.mkdtemp(prefix="overseer-ledger-"))
os.environ.setdefault("AGENTS", "local=ollama:http://127.0.0.1:11434|qwen2.5:1.5b")
os.environ.setdefault("TASK_TOKEN", "unit-test-token")

from overseer import app, ledger  # noqa: E402


class FakeRequest:
    def __init__(self, headers):
        self.headers = headers


class LedgerRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "savings.jsonl"
        self.orig = ledger.ledger_path
        ledger.ledger_path = lambda: self.path

    def tearDown(self):
        ledger.ledger_path = self.orig

    async def test_post_stores_lengths_and_drops_prompt(self):
        result = await app.ledger_post({
            "prompt": "SECRET-PROMPT",
            "response": "SECRET-ANSWER",
            "caller": "grok-build",
            "lane": "mac",
            "outcome": "pass",
            "chars_in": 12,
            "chars_out": 4,
        })
        self.assertTrue(result["stored"][0]["stored"])
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("SECRET-PROMPT", text)
        self.assertNotIn("SECRET-ANSWER", text)
        self.assertIn("grok-build", text)

    async def test_skip_header_writes_nothing(self):
        app._note_task(
            FakeRequest({"x-ledger": "skip", "x-caller": "claude-code"}),
            lane="garlic", model="Qwen", outcome="pass",
            chars_in=20, chars_out=5, secs=1, kind="summarize")
        self.assertFalse(self.path.exists())

    async def test_direct_note_maps_garlic_and_hides_prompt(self):
        app._note_task(
            FakeRequest({"x-caller": "grok-bot"}),
            lane="garlic", model="Qwen", outcome="pass",
            chars_in=20, chars_out=5, secs=1.25, kind="summarize")
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('"lane":"ps4"', text)
        self.assertIn("grok-bot", text)
        self.assertNotIn("prompt", text)

    async def test_savings_reads_the_ledger(self):
        await app.ledger_post({
            "caller": "claude-code", "lane": "msi", "outcome": "pass",
            "chars_in": 8, "chars_out": 4, "ts": 1_700_000_000,
        })
        body = await app.savings()
        self.assertEqual(body["totals"]["jobs_offloaded"], 1)
        self.assertEqual(body["totals"]["tokens_saved"], 3)
        self.assertIn("windows", body)
        self.assertIn("today", body["windows"])

    def test_missing_token_is_rejected(self):
        with self.assertRaises(app.HTTPException) as caught:
            app.auth("", "")
        self.assertIn(caught.exception.status_code, (401, 503))


if __name__ == "__main__":
    unittest.main(verbosity=2)
