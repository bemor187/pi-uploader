"""Pure checks for pause, flow patches, and the repair allowlist. No network."""
import unittest

from brain.pause import is_flow_failure, should_pause
from lanes.common.flow import validate_flow_patch
from lanes.common.adb_state import adb_state_is_device
from overseer.guardrails import disk_script, parse_model_json, redact, restart_decision, under_cap


BASE = {"version": 1, "steps": [
    {"id": "file_input", "action": "set_file", "selector": "input[type=\"file\"]"},
    {"id": "post", "action": "post", "selector": "button.post", "final": True},
]}


class PauseTests(unittest.TestCase):
    def test_login_is_not_a_flow_failure(self):
        self.assertFalse(is_flow_failure("HTTP 500: not logged in to Instagram"))

    def test_locator_timeout_is_a_flow_failure(self):
        self.assertTrue(is_flow_failure('TimeoutError: Locator.click waiting for div[contenteditable="true"]'))

    def test_post_click_is_not_retried_as_a_flow(self):
        self.assertFalse(is_flow_failure("flow: clicked Post but never saw TikTok's confirmation"))

    def test_two_flow_failures_pause(self):
        recent = [("failed", "flow: caption didn't stick"), ("failed", "Locator.wait_for")]
        self.assertTrue(should_pause(recent))

    def test_a_success_breaks_the_streak(self):
        recent = [("failed", "flow: caption didn't stick"), ("done", "posted")]
        self.assertFalse(should_pause(recent))

    def test_adb_requires_the_exact_word(self):
        self.assertTrue(adb_state_is_device("device"))
        self.assertFalse(adb_state_is_device("no devices/emulators found"))


class PatchTests(unittest.TestCase):
    def test_selector_edit_is_allowed(self):
        patched = {"version": 1, "steps": [
            {"id": "file_input", "action": "set_file", "selector": "input[type=\"file\"].new"},
            {"id": "post", "action": "post", "selector": "button.post", "final": True},
        ]}
        ok, _ = validate_flow_patch(BASE, patched)
        self.assertTrue(ok)

    def test_action_change_is_rejected(self):
        patched = {"version": 1, "steps": [
            {"id": "file_input", "action": "post", "selector": "input"},
            {"id": "post", "action": "post", "selector": "button.post", "final": True},
        ]}
        ok, reason = validate_flow_patch(BASE, patched)
        self.assertFalse(ok)
        self.assertIn("action", reason)

    def test_code_path_is_rejected(self):
        patched = {"version": 1, "steps": [
            {"id": "file_input", "action": "set_file", "selector": "lanes/tiktok/app.py"},
            {"id": "post", "action": "post", "selector": "button.post", "final": True},
        ]}
        ok, _ = validate_flow_patch(BASE, patched)
        self.assertFalse(ok)

    def test_broken_visibility_pattern_is_rejected(self):
        base = {"version": 1, "steps": [
            {"id": "visibility_label", "action": "read", "text": "Who can (see|watch)"},
        ]}
        broken = {"version": 1, "steps": [
            {"id": "visibility_label", "action": "read", "text": "Who can (see"},
        ]}
        ok, reason = validate_flow_patch(base, broken)
        self.assertFalse(ok)
        self.assertIn("pattern", reason)
        good = {"version": 1, "steps": [
            {"id": "visibility_label", "action": "read", "text": "Who can (see this post|watch this video)"},
        ]}
        ok, _ = validate_flow_patch(base, good)
        self.assertTrue(ok)


class GuardTests(unittest.TestCase):
    def test_dead_unit_can_restart(self):
        ok, _ = restart_decision("tiktok", "failed", "ok", False)
        self.assertTrue(ok)

    def test_busy_lane_is_not_restarted(self):
        ok, reason = restart_decision("tiktok", "failed", "ok (busy)", False)
        self.assertFalse(ok)
        self.assertIn("busy", reason)

    def test_overseer_is_never_restarted(self):
        ok, _ = restart_decision("overseer", "failed", "", True)
        self.assertFalse(ok)

    def test_health_timeout_while_active_is_not_a_restart(self):
        ok, _ = restart_decision("tiktok", "active", "unreachable: ConnectTimeout", False)
        self.assertFalse(ok)

    def test_restart_cap(self):
        now = 1_000_000
        stamps = [now - 10, now - 20, now - 30]
        self.assertFalse(under_cap(stamps, now))

    def test_disk_script_stays_in_the_debug_dir(self):
        script = disk_script("/home/bemor")
        self.assertIn("/home/bemor/uploader-work/debug", script)
        self.assertNotIn("uploader-profiles", script)
        self.assertNotIn("/srv/web", script)
        with self.assertRaises(ValueError):
            disk_script("/var/lib")

    def test_redact_and_json(self):
        self.assertNotIn("secret-token", redact("Authorization: Bearer secret-token"))
        self.assertEqual(parse_model_json("```json\n{\"version\": 1}\n```"), {"version": 1})


if __name__ == "__main__":
    unittest.main()
