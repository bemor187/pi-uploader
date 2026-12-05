"""Fleet SSH failure classes, one alert per change, and stale snapshots. No network."""
import asyncio
import time
import unittest

from overseer import fleet


class ClassifyTests(unittest.TestCase):
    def test_check_mode_phrase(self):
        text = "Tailscale SSH requires an additional check: https://login.tailscale.com/a/secret"
        self.assertEqual(fleet.classify_ssh_failure(text), "tailscale_ssh_check_mode")
        detail = fleet.ssh_failure_detail("tailscale_ssh_check_mode", text)
        self.assertEqual(detail, "tailscale_ssh_check_mode: Tailscale SSH requires an additional check")
        self.assertNotIn("http", detail)
        self.assertNotIn("secret", detail)

    def test_other_classes(self):
        self.assertEqual(fleet.classify_ssh_failure("Connection timed out"), "timeout")
        self.assertEqual(fleet.classify_ssh_failure("timed out after 40s"), "timeout")
        self.assertEqual(fleet.classify_ssh_failure("bemor@100.92.46.64: Permission denied (publickey)."), "auth_denied")
        self.assertEqual(fleet.classify_ssh_failure("ssh: connect to host 100.92.46.64 port 22: No route to host"), "host_unreachable")
        self.assertEqual(fleet.classify_ssh_failure("Connection refused"), "host_unreachable")
        self.assertEqual(fleet.classify_ssh_failure("something unexpected"), "ssh_failed")
        detail = fleet.ssh_failure_detail("timeout", "see https://example.com/secret now")
        self.assertEqual(detail, "timeout: see [url removed] now")
        self.assertNotIn("secret", detail)

    def test_ssh_argv_uses_the_fleet_key_and_tailscale_ip(self):
        fleet.FLEET_KEY = "/home/bemor/.ssh/overseer_fleet"
        fleet.PI_USER = "bemor"
        argv = fleet.ssh_argv("brain", "true")
        self.assertEqual(argv[0], "ssh")
        self.assertIn("-i", argv)
        self.assertEqual(argv[argv.index("-i") + 1], "/home/bemor/.ssh/overseer_fleet")
        self.assertIn("IdentitiesOnly=yes", argv)
        self.assertIn("BatchMode=yes", argv)
        self.assertIn("ConnectTimeout=5", argv)
        self.assertIn("StrictHostKeyChecking=accept-new", argv)
        self.assertIn("bemor@100.92.46.64", argv)
        self.assertNotIn("bemor@brain", argv)


class AlertOnceTests(unittest.TestCase):
    def setUp(self):
        fleet.SNAP.clear()
        fleet._ssh_problem.clear()
        fleet._state.clear()
        self.alerts = []

        async def record(name, ok, detail, extra=None, down_after=2):
            # Mirrors overseer.app.record's alert edge, without posting anywhere.
            s = fleet._state.setdefault(name, {"ok": None, "fails": 0})
            if ok:
                s["fails"] = 0
                if s.get("ok") is False:
                    self.alerts.append((f"UP: {name}", f"{name} is back ({detail})"))
                s["ok"] = True
                return
            s["fails"] = s.get("fails", 0) + 1
            if s["fails"] >= down_after and s.get("ok") is not False:
                s["ok"] = False
                self.alerts.append((f"DOWN: {name}", f"{name} is down: {detail}"))

        async def alert(title, msg, priority="default", tags=""):
            self.alerts.append((title, msg))

        fleet._record = record
        fleet._alert = alert

    def test_check_mode_alerts_once_and_a_new_class_alerts_again(self):
        text = "Tailscale SSH requires an additional check: https://login.tailscale.com/a/secret"
        asyncio.run(fleet._note_ssh_failure("brain", text))
        asyncio.run(fleet._note_ssh_failure("brain", text))
        self.assertEqual(len(self.alerts), 1)
        title, msg = self.alerts[0]
        self.assertEqual(title, "DOWN: ssh:brain")
        self.assertIn("tailscale_ssh_check_mode", msg)
        self.assertIn("Tailscale SSH requires an additional check", msg)
        self.assertNotIn("http", msg)
        self.assertNotIn("secret", msg)
        asyncio.run(fleet._note_ssh_failure("brain", "Connection timed out during banner exchange"))
        self.assertEqual(len(self.alerts), 2)
        self.assertIn("timeout", self.alerts[1][0])
        self.assertIn("timeout", self.alerts[1][1])
        self.assertNotIn("requires an additional check", self.alerts[1][1])

    def test_failure_drops_cached_metrics_and_marks_stale(self):
        now = time.time()
        fleet.SNAP["brain"] = {"temp_c": 81.0, "disk_pct": 40, "last_ok": now - 10, "checked": now - 10}
        asyncio.run(fleet._note_ssh_failure("web", "Connection timed out"))
        view = fleet.host_view("web", now=now)
        self.assertTrue(view["stale"])
        self.assertIsNone(view["last_ok"])
        self.assertNotIn("temp_c", view)
        self.assertNotIn("disk_pct", view)
        self.assertEqual(view["problem"], "timeout")

        asyncio.run(fleet._note_ssh_failure("brain", "Connection timed out"))
        dropped = fleet.host_view("brain", now=now)
        self.assertFalse(dropped["stale"])
        self.assertNotIn("temp_c", dropped)
        self.assertNotIn("disk_pct", dropped)
        self.assertEqual(dropped["problem"], "timeout")
        self.assertEqual(dropped["last_ok"], now - 10)

        fleet.SNAP["brain"] = {
            "temp_c": 81.0, "disk_pct": 40, "last_ok": now - 10, "checked": now - 10, "problem": None,
        }
        fresh = fleet.host_view("brain", now=now)
        self.assertFalse(fresh["stale"])
        self.assertEqual(fresh["temp_c"], 81.0)
        self.assertEqual(fresh["last_ok"], now - 10)

        old = fleet.host_view("brain", now=now + (3 * fleet.FLEET_INTERVAL))
        self.assertTrue(old["stale"])
        self.assertNotIn("temp_c", old)
        self.assertEqual(old["last_ok"], now - 10)


if __name__ == "__main__":
    unittest.main()
