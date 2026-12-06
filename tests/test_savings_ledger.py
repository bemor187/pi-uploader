"""Ledger math, price lookup, unknown spend, and old rows. No network and no FastAPI."""
import json
import tempfile
import unittest
from pathlib import Path

from overseer import ledger


def prices():
    return ledger.load_prices()


def job(**kwargs):
    base = {
        "ts": 1_700_000_000,
        "caller": "claude-code",
        "lane": "mac",
        "kind": "summarize",
        "chars_in": 400,
        "chars_out": 40,
        "outcome": "pass",
        "secs": 1.5,
    }
    base.update(kwargs)
    return base


class NormalizeTests(unittest.TestCase):
    def test_prompt_text_is_dropped(self):
        rec = ledger.normalize_job({
            **job(),
            "prompt": "secret prompt",
            "response": "secret answer",
            "content": "nope",
            "system": "nope",
        })
        blob = json.dumps(rec)
        self.assertNotIn("secret", blob)
        self.assertNotIn("prompt", blob)
        self.assertNotIn("response", blob)
        self.assertEqual(rec["chars_in"], 400)
        self.assertEqual(rec["est_tokens_in"], 100)
        self.assertEqual(rec["est_tokens_out"], 10)

    def test_real_token_counts_win(self):
        rec = ledger.normalize_job(job(tokens_in=7, tokens_out=3, chars_in=400, chars_out=40))
        tokens_in, tokens_out, estimated = ledger.counted_tokens(rec)
        self.assertEqual((tokens_in, tokens_out, estimated), (7, 3, False))

    def test_old_record_without_caller_is_other(self):
        old = {"ts": 1_700_000_000, "lane": "mac", "outcome": "pass",
               "chars_in": 8, "chars_out": 4}
        view = ledger.summarize([old], prices(), now=1_700_000_100)
        self.assertEqual(view["by_caller"], [
            {"caller": "other", "jobs": 1, "tokens_saved": 3}])
        self.assertEqual(view["totals"]["jobs_offloaded"], 1)
        self.assertIsNone(view["totals"]["usd_saved_est"])
        self.assertIsNone(view["totals"]["offload_share"])

    def test_duplicate_job_id_is_not_appended(self):
        path = Path(tempfile.mkdtemp()) / "savings.jsonl"
        first = ledger.append(path, job(job_id="job-1"))
        second = ledger.append(path, job(job_id="job-1", chars_in=8))
        self.assertTrue(first["stored"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(ledger.load(path)), 1)

    def test_garlic_lane_is_ps4(self):
        rec = ledger.normalize_job(job(lane="garlic"))
        self.assertEqual(rec["lane"], "ps4")


class MathTests(unittest.TestCase):
    def test_price_lookup_and_deepseek_upper_bound(self):
        table = prices()
        opus = table["services"]["claude-code"]
        self.assertEqual(opus["input_per_million"], 4)
        self.assertEqual(opus["output_per_million"], 20)
        self.assertIn("platform.claude.com", opus["source"])
        deepseek = table["services"]["deepseek"]
        self.assertEqual(deepseek["input_per_million"], 0.3)
        self.assertEqual(deepseek["output_per_million"], 1.2)
        rows = [
            job(chars_in=1_000_000, chars_out=0),
            job(caller="claude-code", lane="deepseek", chars_in=0, chars_out=0,
                tokens_in=1_000_000, tokens_out=0),
            job(caller="claude-code", lane="deepseek", outcome="fail",
                chars_in=30, chars_out=0),
        ]
        view = ledger.summarize(rows, table, now=1_700_000_100)
        self.assertEqual(view["totals"]["jobs_offloaded"], 1)
        self.assertEqual(view["totals"]["jobs_paid"], 1)
        self.assertEqual(view["totals"]["tokens_saved"], 250_000)
        self.assertEqual(view["totals"]["usd_saved_est"], 1.0)
        self.assertEqual(view["totals"]["deepseek_usd"], 0.3)
        claude = view["by_service"][0]
        self.assertEqual(claude["service"], "claude-code")
        self.assertFalse(claude["spend_known"])
        self.assertIsNone(claude["tokens_spent"])
        self.assertIsNone(view["totals"]["offload_share"])

    def test_unknown_spend_stays_unknown_until_a_snapshot(self):
        table = prices()
        rows = [job(caller="grok-bot", lane="free", chars_in=400, chars_out=0)]
        view = ledger.summarize(rows, table, now=1_700_000_100)
        row = view["by_service"][0]
        self.assertEqual(row["service"], "grok-bot")
        self.assertFalse(row["spend_known"])
        self.assertIsNone(row["tokens_spent"])
        self.assertEqual(row["usd_saved_est"], 0.0002)
        self.assertIsNone(view["totals"]["offload_share"])
        rows.append({
            "record": "usage",
            "ts": 1_700_000_050,
            "service": "grok-bot",
            "tokens": 100,
            "days": {"2023-11-14": {"tokens": 100}},
            "source": "fixture",
        })
        known = ledger.summarize(rows, table, now=1_700_000_100)
        row = known["by_service"][0]
        self.assertTrue(row["spend_known"])
        self.assertEqual(row["tokens_spent"], 100)
        self.assertEqual(known["totals"]["offload_share"], round(100 / 200, 6))

    def test_windows_are_today_seven_days_and_all(self):
        now = 1_700_000_000
        rows = [
            job(ts=now - 100, chars_in=4, chars_out=0),
            job(ts=now - 3 * 86400, chars_in=8, chars_out=0),
            job(ts=now - 10 * 86400, chars_in=12, chars_out=0),
        ]
        view = ledger.summarize(rows, prices(), now=now)
        self.assertEqual(view["windows"]["all"]["totals"]["jobs_offloaded"], 3)
        self.assertEqual(view["windows"]["days_7"]["totals"]["jobs_offloaded"], 2)
        self.assertGreaterEqual(view["windows"]["today"]["totals"]["jobs_offloaded"], 1)
        self.assertEqual(len(view["daily"]), 14)
        self.assertEqual(set(view["daily"][0]["lanes"]), set(ledger.CHART_LANES))


if __name__ == "__main__":
    unittest.main(verbosity=2)
