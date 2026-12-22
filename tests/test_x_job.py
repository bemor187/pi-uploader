"""X job helpers: status ids, job captions, image sets, media_url, quote check, TweetDetail.

Pure Python: run with python3 -m unittest tests.test_x_job
"""
import json
import unittest

from lanes.common import xjob

ALLOWED = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".m4v", ".webm"}


class StatusIdTests(unittest.TestCase):
    def test_bare_id_and_urls(self):
        for raw in ("123", " 123 ", "https://x.com/bemor/status/123", "https://twitter.com/a/status/123?s=20",
                    "https://x.com/i/status/123", "https://mobile.twitter.com/a/statuses/123/photo/1"):
            self.assertEqual(xjob.status_id_of(raw), "123", raw)

    def test_rejects_other_hosts_and_junk(self):
        for raw in ("", None, "abc", "https://evil.example/a/status/123", "ftp://x.com/a/status/123",
                    "https://x.com/a/status/12a", "https://x.com/home", "x.com/a/status/123"):
            self.assertEqual(xjob.status_id_of(raw), "", raw)

    def test_new_post_url_chains(self):
        # A done job's post_url must work as the next reply_to.
        from lanes.common.xtext import post_url
        self.assertEqual(xjob.status_id_of(post_url("987", "bemor")), "987")
        self.assertEqual(xjob.status_id_of(post_url("987")), "987")


class CaptionTests(unittest.TestCase):
    def test_round_trips(self):
        self.assertEqual(xjob.decode_caption(xjob.encode_caption("hi", reply_to="1")), ("1", "", "hi"))
        self.assertEqual(xjob.decode_caption(xjob.encode_caption("hi", quote="2")), ("", "2", "hi"))
        self.assertEqual(xjob.decode_caption(xjob.encode_caption("@a hi\nline 2")), ("", "", "@a hi\nline 2"))

    def test_old_reply_marker_with_a_url_still_reads(self):
        old = "__REPLYTO__:https://x.com/u/status/55\nAgreed"
        self.assertEqual(xjob.decode_caption(old), ("55", "", "Agreed"))

    def test_bad_ids_raise(self):
        with self.assertRaises(ValueError):
            xjob.decode_caption("__QUOTE__:nope\nhi")
        with self.assertRaises(ValueError):
            xjob.encode_caption("hi", reply_to="1", quote="2")

    def test_required_features(self):
        self.assertEqual(xjob.required_features("hi", 0), set())
        self.assertEqual(xjob.required_features("__QUOTE__:1\nhi", 0), {"quote"})
        self.assertEqual(xjob.required_features("__REPLYTO__:1\nhi", 2), {"images"})
        self.assertTrue(set(xjob.X_FEATURES) >= {"images", "quote", "replies"})


class ImageSetTests(unittest.TestCase):
    def test_ok_sets(self):
        for exts in ([], [".mp4"], [".gif"], [".png"] * 4, [".jpg", ".png", ".webp"]):
            self.assertIsNone(xjob.image_set_error(exts), exts)

    def test_bad_sets(self):
        self.assertIn("at most 4", xjob.image_set_error([".png"] * 5))
        self.assertIn("GIF", xjob.image_set_error([".gif", ".png"]))
        self.assertIn("not video", xjob.image_set_error([".png", ".mp4"]))


class MediaUrlTests(unittest.TestCase):
    hosts = xjob.allowed_hosts(" web , M3 ")

    def test_hosts_parse(self):
        self.assertEqual(self.hosts, {"web", "m3"})
        self.assertEqual(xjob.allowed_hosts(""), set())

    def test_off_without_hosts(self):
        err, _ = xjob.media_url_error("http://web/a.png", set(), ALLOWED)
        self.assertIn("MEDIA_URL_HOSTS", err)

    def test_allowed(self):
        self.assertEqual(xjob.media_url_error("http://web/files/slide-1.PNG", self.hosts, ALLOWED), (None, ".png"))
        self.assertEqual(xjob.media_url_error("https://m3:8443/a/b.jpg?x=1", self.hosts, ALLOWED), (None, ".jpg"))

    def test_refused(self):
        for url in ("http://evil.example/a.png", "http://web.evil.example/a.png", "file:///etc/a.png",
                    "http://user:pw@web/a.png", "http://web/a.exe", "http://web/", "http://web:99999/a.png",
                    "not a url", "http://127.0.0.1/a.png"):
            err, _ = xjob.media_url_error(url, self.hosts, ALLOWED)
            self.assertIsNotNone(err, url)


class QuoteAttachedTests(unittest.TestCase):
    def body(self, url):
        return json.dumps({"variables": {"tweet_text": "hi", "attachment_url": url}})

    def test_true_false_unknown(self):
        self.assertTrue(xjob.quote_attached(self.body("https://x.com/a/status/42"), "42"))
        self.assertFalse(xjob.quote_attached(self.body("https://x.com/a/status/43"), "42"))
        self.assertFalse(xjob.quote_attached(json.dumps({"variables": {"tweet_text": "hi"}}), "42"))
        self.assertIsNone(xjob.quote_attached("", "42"))
        self.assertIsNone(xjob.quote_attached(None, "42"))


def tweet(rid, text, handle, reply_to=None, views=None, new_core=True, **counts):
    user = {"core": {"screen_name": handle}} if new_core else {"legacy": {"screen_name": handle}}
    legacy = {"full_text": text, "created_at": "Sat Dec 19 12:00:00 +0000 2026", **counts}
    if reply_to:
        legacy["in_reply_to_status_id_str"] = reply_to
    out = {"__typename": "Tweet", "rest_id": rid, "core": {"user_results": {"result": {
        "__typename": "User", "rest_id": "9" + rid, "legacy": {"name": handle}, **user}}}, "legacy": legacy}
    if views is not None:
        out["views"] = {"count": str(views), "state": "EnabledWithCount"}
    return out


def detail(*tweets):
    entries = [{"entryId": f"tweet-{i}", "content": {"itemContent": {"tweet_results": {"result": t}}}}
               for i, t in enumerate(tweets)]
    return {"data": {"threaded_conversation_with_injections_v2": {"instructions": [
        {"type": "TimelineAddEntries", "entries": entries}]}}}


class TweetDetailTests(unittest.TestCase):
    def test_counts_and_direct_replies(self):
        main = tweet("100", "the post", "bemor", views=136, reply_count=2, favorite_count=5,
                     retweet_count=1, quote_count=0)
        parent = tweet("50", "parent above", "someone")
        r1 = tweet("101", "@bemor me please", "fan1", reply_to="100")
        wrapped = {"__typename": "TweetWithVisibilityResults",
                   "tweet": tweet("102", "@bemor me too", "fan2", reply_to="100", new_core=False)}
        nested = tweet("103", "@fan1 reply to a reply", "bemor", reply_to="101")
        page1 = detail(parent, main, r1)
        page2 = detail(wrapped, nested, r1)
        out = xjob.parse_tweet_detail([page1, page2], "100")
        self.assertTrue(out["found"])
        self.assertEqual((out["views"], out["reply_count"], out["like_count"], out["repost_count"],
                          out["quote_count"]), (136, 2, 5, 1, 0))
        self.assertEqual([(r["status_id"], r["handle"]) for r in out["replies"]], [("101", "fan1"), ("102", "fan2")])
        self.assertEqual(out["replies"][0]["url"], "https://x.com/fan1/status/101")
        self.assertEqual(out["replies"][0]["text"], "@bemor me please")

    def test_long_text_and_limit(self):
        t = tweet("201", "short", "a", reply_to="200")
        t["note_tweet"] = {"note_tweet_results": {"result": {"text": "the whole long text"}}}
        out = xjob.parse_tweet_detail([detail(t, tweet("202", "b", "b", reply_to="200"))], "200", limit=1)
        self.assertFalse(out["found"])
        self.assertIsNone(out["views"])
        self.assertEqual(len(out["replies"]), 1)
        self.assertEqual(out["replies"][0]["text"], "the whole long text")

    def test_garbage(self):
        out = xjob.parse_tweet_detail([None, "x", {"data": []}, {"rest_id": "1", "legacy": "no"}], "1")
        self.assertEqual((out["found"], out["replies"]), (False, []))


if __name__ == "__main__":
    unittest.main()
