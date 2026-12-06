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
        self.assertEqual(known["totals"]["offload_share_scope"], ["grok-bot"])
        self.assertEqual(known["totals"]["offload_share_excluded"], [])

    def test_usage_spend_is_each_token_type_times_its_model_rate(self):
        table = prices()
        opus = table["services"]["claude-code"]["models"]["claude-opus-5-5"]
        self.assertEqual(opus["cache_read_per_million"], 0.2)
        self.assertEqual(opus["cache_creation_5m_per_million"], 5)
        self.assertEqual(opus["cache_creation_1h_per_million"], 8)
        counts = {
            "input": 1_000_000, "output": 1_000_000, "cache_read": 1_000_000,
            "cache_creation": 2_000_000, "cache_creation_5m": 1_000_000,
            "cache_creation_1h": 1_000_000,
        }
        usage = {
            "record": "usage", "ts": 1_700_000_050, "service": "claude-code",
            "tokens": 5_000_000,
            "models": {"claude-opus-5-5": counts, "prompt": "secret"},
            "days": {"2023-11-14": {"tokens": 5_000_000, "models": {"claude-opus-5-5": counts}}},
            "source": "fixture",
        }
        stored = ledger.normalize_usage(usage)
        self.assertNotIn("secret", json.dumps(stored))
        self.assertNotIn("prompt", stored["models"])
        view = ledger.summarize(
            [job(tokens_in=0, tokens_out=0, chars_in=0, chars_out=0), usage],
            table, now=1_700_000_100)
        claude = view["by_service"][0]
        self.assertEqual(claude["tokens_spent_by_type"], {
            "input": 1_000_000, "output": 1_000_000,
            "cache_read": 1_000_000, "cache_creation": 2_000_000,
        })
        self.assertEqual(claude["usd_spent"], 4 + 20 + 0.2 + 5 + 8)
        self.assertEqual(claude["priced_model"], "claude-opus-5-5")

    def test_saved_dollars_follow_the_dominant_model_then_the_flat_rate(self):
        table = prices()
        sonnet_heavy = {
            "input": 10, "output": 10, "cache_read": 100, "cache_creation": 0,
            "cache_creation_5m": 0, "cache_creation_1h": 0,
        }
        opus_light = {
            "input": 1, "output": 0, "cache_read": 0, "cache_creation": 0,
            "cache_creation_5m": 0, "cache_creation_1h": 0,
        }
        usage = {
            "record": "usage", "ts": 1_700_000_050, "service": "claude-code",
            "tokens": 121,
            "models": {"claude-sonnet-5-5": sonnet_heavy, "claude-opus-5-5": opus_light},
            "days": {"2023-11-14": {"tokens": 121}},
            "source": "fixture",
        }
        priced = ledger.summarize(
            [job(tokens_in=1_000_000, tokens_out=0, chars_in=0, chars_out=0), usage],
            table, now=1_700_000_100)
        claude = priced["by_service"][0]
        self.assertEqual(claude["priced_model"], "claude-sonnet-5-5")
        self.assertEqual(claude["usd_saved_est"], 2.0)
        fallback = ledger.summarize(
            [job(tokens_in=1_000_000, tokens_out=0, chars_in=0, chars_out=0)],
            table, now=1_700_000_100)
        self.assertEqual(fallback["by_service"][0]["priced_model"], "claude-opus-5-5")
        self.assertEqual(fallback["by_service"][0]["usd_saved_est"], 4.0)

    def test_share_keeps_known_callers_and_lists_the_rest(self):
        table = prices()
        usage = {
            "record": "usage", "ts": 1_700_000_050, "service": "claude-code",
            "tokens": 3_000,
            "days": {"2023-11-14": {"tokens": 3_000}},
            "source": "fixture",
        }
        rows = [
            job(tokens_in=1_000, tokens_out=0, chars_in=0, chars_out=0),
            job(caller="grok-build", tokens_in=100, tokens_out=0, chars_in=0, chars_out=0),
            job(caller="other", tokens_in=50, tokens_out=0, chars_in=0, chars_out=0),
            usage,
        ]
        view = ledger.summarize(rows, table, now=1_700_000_100)
        self.assertEqual(view["totals"]["offload_share"], round(1_000 / 4_000, 6))
        self.assertEqual(view["totals"]["offload_share_scope"], ["claude-code"])
        self.assertEqual(view["totals"]["offload_share_excluded"], ["grok-build", "other"])
        self.assertIsNone(view["totals"]["usd_saved_est"])
        claude = next(row for row in view["by_service"] if row["service"] == "claude-code")
        self.assertTrue(claude["spend_known"])
        self.assertEqual(claude["tokens_spent"], 3_000)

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


class LaneScoreTests(unittest.TestCase):
    def test_empty_board_is_trial(self):
        lanes = ledger.summarize([], prices(), 1_700_000_000)["lanes"]
        self.assertEqual([row["lane"] for row in lanes], ["mac", "ps4", "msi", "free", "deepseek"])
        for row in lanes:
            self.assertEqual(row["verdict"], "trial")
            self.assertIsNone(row["score"])
            self.assertNotIn("status", row)
            self.assertEqual(row["recent"], "")

    def test_score_boundaries(self):
        now = 1_700_000_000

        def rows(lane, outcomes):
            return [job(ts=now, lane=lane, outcome=item, secs=1.5) for item in outcomes]

        performing = ledger.summarize(rows("mac", ["pass"] * 10), prices(), now)["lanes"][0]
        self.assertEqual(performing["pass"], 10)
        self.assertEqual(performing["fail"], 0)
        self.assertEqual(performing["score"], round(11 / 12, 4))
        self.assertEqual(performing["verdict"], "performing")
        self.assertEqual(performing["status"], "up")
        self.assertEqual(performing["recent"], "P" * 10)
        self.assertEqual(performing["p50_ms"], 1500)
        self.assertEqual(performing["jobs_today"], 10)

        retired = ledger.summarize(rows("ps4", ["pass"] * 2 + ["fail"] * 8), prices(), now)
        ps4 = next(row for row in retired["lanes"] if row["lane"] == "ps4")
        self.assertEqual(ps4["score"], 0.25)
        self.assertEqual(ps4["verdict"], "retired")
        self.assertEqual(ps4["status"], "down")

        probation = ledger.summarize(rows("msi", ["pass"] * 6 + ["fail"] * 4), prices(), now)
        msi = next(row for row in probation["lanes"] if row["lane"] == "msi")
        self.assertEqual(msi["score"], round(7 / 12, 4))
        self.assertEqual(msi["verdict"], "probation")

        window = ledger.summarize(rows("free", ["fail"] * 5 + ["pass"] * 60), prices(), now)
        free = next(row for row in window["lanes"] if row["lane"] == "free")
        self.assertEqual(free["pass"], 50)
        self.assertEqual(free["fail"], 0)
        self.assertEqual(len(free["recent"]), 50)
        self.assertEqual(free["jobs_today"], 65)
        self.assertEqual(free["verdict"], "performing")

    def test_old_row_refusal_failover_and_reset(self):
        now = 1_700_000_000
        old = ledger.summarize([job(ts=now, lane="garlic", outcome="pass")], prices(), now)
        ps4 = next(row for row in old["lanes"] if row["lane"] == "ps4")
        self.assertEqual(ps4["pass"], 1)
        self.assertEqual(ps4["verdict"], "trial")
        self.assertEqual(old["totals"]["jobs_offloaded"], 1)

        refused = ledger.summarize(
            [job(ts=now, lane="free", outcome="refusal") for _ in range(3)], prices(), now)
        free = next(row for row in refused["lanes"] if row["lane"] == "free")
        self.assertEqual(free["refusals"], 3)
        self.assertEqual(free["pass"], 0)
        self.assertEqual(free["fail"], 0)
        self.assertIsNone(free["score"])
        self.assertEqual(free["verdict"], "trial")
        self.assertEqual(free["recent"], "RRR")
        self.assertNotIn("p50_ms", free)

        hopped = ledger.normalize_job(job(
            ts=now, lane="ps4", outcome="pass", attempts=[
                {"lane": "mac", "outcome": "fail", "model": "gemma", "secs": 2,
                 "prompt": "SECRET-ATTEMPT"},
                {"lane": "cooled", "outcome": "cooled"},
                {"lane": "ps4", "outcome": "ok", "secs": 4},
            ]))
        blob = json.dumps(hopped)
        self.assertNotIn("SECRET", blob)
        self.assertNotIn("prompt", blob)
        self.assertEqual(hopped["attempts"][0]["outcome"], "fail")
        self.assertNotIn("prompt", hopped["attempts"][0])
        self.assertEqual(hopped["attempts"][1]["outcome"], "busy")
        self.assertEqual(hopped["attempts"][2]["outcome"], "pass")
        view = ledger.summarize([hopped], prices(), now)
        mac = view["lanes"][0]
        self.assertEqual(mac["fail"], 1)
        self.assertEqual(mac["failovers"], 1)
        self.assertEqual(mac["model"], "gemma")
        self.assertEqual(mac["status"], "down")
        ps4 = next(row for row in view["lanes"] if row["lane"] == "ps4")
        self.assertEqual(ps4["pass"], 1)
        self.assertEqual(ps4["failovers"], 0)
        self.assertEqual(ps4["p50_ms"], 4000)
        self.assertEqual(view["totals"]["jobs_offloaded"], 1)

        after = ledger.summarize([
            job(ts=now - 10, lane="mac", outcome="fail"),
            {"record": "reset", "lane": "mac", "ts": now - 5, "prompt": "NOPE"},
            job(ts=now, lane="mac", outcome="pass", secs=2),
        ], prices(), now)["lanes"][0]
        self.assertEqual(after["fail"], 0)
        self.assertEqual(after["pass"], 1)
        self.assertEqual(after["recent"], "P")
        self.assertEqual(after["verdict"], "trial")
        self.assertEqual(after["score"], round(2 / 3, 4))

    def test_reset_row_stores_no_prompt_and_does_not_count_as_a_job(self):
        now = 1_700_000_000
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "savings.jsonl"
            stored = ledger.append(path, {
                "record": "reset", "lane": "msi", "ts": now, "prompt": "SECRET-RESET",
            })
            self.assertTrue(stored["stored"])
            loaded = ledger.load(path)
        self.assertEqual(loaded, [{"record": "reset", "ts": float(now), "lane": "msi"}])
        self.assertNotIn("SECRET", json.dumps(loaded))
        view = ledger.summarize(
            loaded + [job(ts=now, lane="msi", outcome="pass")], prices(), now)
        self.assertEqual(view["totals"]["jobs_offloaded"], 1)
        msi = next(row for row in view["lanes"] if row["lane"] == "msi")
        self.assertEqual(msi["pass"], 1)

    def test_twelve_failures_retire_and_a_reset_returns_trial(self):
        now = 1_700_000_000
        fails = [job(ts=now, lane="mac", outcome="fail") for _ in range(12)]
        retired = ledger.summarize(fails, prices(), now)["lanes"][0]
        self.assertEqual(retired["fail"], 12)
        self.assertEqual(retired["pass"], 0)
        self.assertLess(retired["score"], 0.5)
        self.assertEqual(retired["score"], round(1 / 14, 4))
        self.assertEqual(retired["verdict"], "retired")
        self.assertEqual(retired["status"], "down")
        self.assertEqual(retired["recent"], "F" * 12)
        reset = ledger.summarize(
            fails + [{"record": "reset", "lane": "mac", "ts": now + 1}],
            prices(), now + 2)["lanes"][0]
        self.assertEqual(reset["verdict"], "trial")
        self.assertIsNone(reset["score"])
        self.assertEqual(reset["fail"], 0)
        self.assertEqual(reset["recent"], "")
        self.assertNotIn("status", reset)


if __name__ == "__main__":
    unittest.main(verbosity=2)
