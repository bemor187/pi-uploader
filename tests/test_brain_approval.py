"""X jobs wait as drafts until a person approves them. Imports brain's FastAPI app, so run it
in a venv with brain/requirements.txt installed: python3 -m unittest tests.test_brain_approval"""
import asyncio
import os
import tempfile
import unittest

os.environ["BRAIN_DATA"] = tempfile.mkdtemp(prefix="brain-approval-")
os.environ["API_TOKEN"] = "agent-token"
os.environ["APPROVE_TOKEN"] = "person-token"
os.environ.pop("X_REQUIRE_APPROVAL", None)

from fastapi import HTTPException  # noqa: E402

from brain import app as brain  # noqa: E402

PERSON = "Bearer person-token"


def run(coro):
    return asyncio.run(coro)


def queue_x(caption="@someone here you go", reply_to=""):
    out = run(brain.upload(file=None, caption=caption, platform="x", reply_to=reply_to, quote="",
                           media_url=None, callback_url=""))
    return out["job_id"], out


class ApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        brain.init_db()

    def setUp(self):
        with brain.db() as con:
            con.execute("DELETE FROM jobs")
        self.orig = (brain.APPROVE_TOKEN, brain.API_TOKEN, brain.X_REQUIRE_APPROVAL)

    def tearDown(self):
        brain.APPROVE_TOKEN, brain.API_TOKEN, brain.X_REQUIRE_APPROVAL = self.orig

    def status_of(self, jid):
        return brain.row_to_dict(brain.get_job(jid))["status"]

    def assert_http(self, code, coro):
        with self.assertRaises(HTTPException) as ctx:
            run(coro)
        self.assertEqual(ctx.exception.status_code, code)

    def test_x_job_starts_as_draft_and_is_never_claimed(self):
        jid, out = queue_x()
        self.assertEqual(out["jobs"][0]["status"], "draft")
        self.assertEqual(self.status_of(jid), "draft")
        self.assertIsNone(brain.claim_next("x"))

    def test_approve_queues_it_once(self):
        jid, _ = queue_x()
        self.assertEqual(run(brain.approve(jid, authorization=PERSON))["status"], "queued")
        claimed = brain.claim_next("x")
        self.assertEqual(claimed["id"], jid)
        self.assert_http(409, brain.approve(jid, authorization=PERSON))

    def test_reject_never_posts(self):
        jid, _ = queue_x()
        self.assertEqual(run(brain.reject(jid, authorization=PERSON))["status"], "rejected")
        self.assertIsNone(brain.claim_next("x"))
        self.assert_http(409, brain.approve(jid, authorization=PERSON))

    def test_agent_token_cannot_approve(self):
        jid, _ = queue_x()
        self.assert_http(401, brain.approve(jid, authorization="Bearer agent-token"))
        self.assert_http(401, brain.approve(jid, authorization=""))
        self.assertEqual(self.status_of(jid), "draft")

    def test_missing_or_reused_key_fails_closed(self):
        jid, _ = queue_x()
        brain.APPROVE_TOKEN = ""
        self.assert_http(503, brain.approve(jid, authorization="Bearer "))
        brain.APPROVE_TOKEN = brain.API_TOKEN = "same"
        self.assert_http(503, brain.approve(jid, authorization="Bearer same"))
        self.assertEqual(self.status_of(jid), "draft")

    def test_unknown_job(self):
        self.assert_http(404, brain.approve("000000000000", authorization=PERSON))

    def test_retry_of_a_failed_x_job_waits_for_approval_again(self):
        jid, _ = queue_x()
        run(brain.approve(jid, authorization=PERSON))
        brain.claim_next("x")
        brain.set_status(jid, "failed", "lane error after send")
        self.assertEqual(run(brain.retry(jid))["status"], "draft")
        self.assertIsNone(brain.claim_next("x"))

    def test_hold_can_be_turned_off(self):
        brain.X_REQUIRE_APPROVAL = False
        jid, out = queue_x()
        self.assertEqual(out["jobs"][0]["status"], "queued")
        self.assertEqual(brain.claim_next("x")["id"], jid)

    def test_status_shows_reply_and_media_flag(self):
        jid, _ = queue_x(reply_to="https://x.com/bemor/status/1")
        d = brain.row_to_dict(brain.get_job(jid))
        self.assertFalse(d["has_media"])
        self.assertNotIn("media_path", d)
        self.assertTrue(d["caption"].startswith(brain.REPLY_PREFIX))


if __name__ == "__main__":
    unittest.main()
