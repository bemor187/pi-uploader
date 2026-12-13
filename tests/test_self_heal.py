"""Self-healing: thermal levels, problems(), repair caps, unreachable delay, ops log."""
import asyncio
import math
import unittest
from unittest import mock

from overseer import fleet
from overseer.guardrails import global_under_cap


class ThermalTests(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(fleet.thermal({"temp_c": 74.9, "throttled": 0}), (None, ""))
        self.assertEqual(fleet.thermal({"temp_c": 75, "throttled": 0})[0], "warning")
        self.assertEqual(fleet.thermal({"temp_c": 80})[0], "critical")

    def test_throttled_is_critical_with_hex(self):
        level, text = fleet.thermal({"temp_c": 50, "throttled": 0x50000})
        self.assertEqual(level, "critical")
        self.assertIn("0x50000", text)
        self.assertIn("under-voltage since boot", text)
        self.assertIn("throttled since boot", text)

    def test_throttled_none_is_fine(self):
        self.assertEqual(fleet.thermal({"temp_c": 50, "throttled": None}), (None, ""))

    def test_problems_has_no_temp_or_throttle(self):
        probs = fleet.problems({"temp_c": 90, "throttled": 0x50005, "units": {}, "failed_units": []})
        self.assertEqual(probs, [])


class CapTests(unittest.TestCase):
    def test_global_cap(self):
        now = 10000.0
        self.assertTrue(global_under_cap([now - 10] * 9, now, limit=10))
        self.assertFalse(global_under_cap([now - 10] * 10, now, limit=10))
        self.assertTrue(global_under_cap([now - 7200] * 10, now, limit=10))

    def test_down_after(self):
        with mock.patch.object(fleet, "UNREACHABLE_ALERT_MIN", 10.0), mock.patch.object(fleet, "FLEET_INTERVAL", 300.0):
            self.assertEqual(fleet.down_after_polls(), 2)
        with mock.patch.object(fleet, "UNREACHABLE_ALERT_MIN", 10.0), mock.patch.object(fleet, "FLEET_INTERVAL", 240.0):
            self.assertEqual(fleet.down_after_polls(), math.ceil(600 / 240))
        with mock.patch.object(fleet, "UNREACHABLE_ALERT_MIN", 0.0):
            self.assertEqual(fleet.down_after_polls(), 1)


class OpsLogTests(unittest.TestCase):
    def test_never_raises_when_httpx_fails(self):
        events = []
        with mock.patch.object(fleet.httpx, "AsyncClient", side_effect=RuntimeError("boom")), \
                mock.patch.object(fleet, "_event", lambda *a: events.append(a)):
            asyncio.run(fleet.ops_log("restart", "brain", "uploader-brain", "ok", "Bearer abc123"))
        self.assertEqual(events[0][0], "ops")
        self.assertNotIn("abc123", " ".join(events[0]))


if __name__ == "__main__":
    unittest.main()
