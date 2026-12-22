"""X caption length and new-post id helpers. Pure Python: run with python3 -m unittest."""
import json
import os
import unittest
from unittest import mock

from lanes.common import xtext


def create_tweet_body(rest_id="1871234567890123456", screen_name="bemor", wrapped=False, new_core=True):
    user = {"core": {"screen_name": screen_name}} if new_core else {"legacy": {"screen_name": screen_name}}
    tweet = {"rest_id": rest_id, "core": {"user_results": {"result": user}}}
    result = {"__typename": "TweetWithVisibilityResults", "tweet": tweet} if wrapped else tweet
    return {"data": {"create_tweet": {"tweet_results": {"result": result}}}}


class WeightedLengthTests(unittest.TestCase):
    def test_plain_ascii_counts_one_each(self):
        self.assertEqual(xtext.weighted_length("hello"), 5)

    def test_caption_that_opens_with_a_handle_counts_as_text(self):
        self.assertEqual(xtext.weighted_length("@someone hi"), 11)

    def test_links_count_23_whatever_their_length(self):
        self.assertEqual(xtext.weighted_length("https://example.com/a/very/long/path?x=1"), 23)
        self.assertEqual(xtext.weighted_length("see x.co"), 4 + 23)
        self.assertEqual(xtext.weighted_length("read www.example.org now"), 5 + 23 + 4)

    def test_cjk_counts_two(self):
        self.assertEqual(xtext.weighted_length("日本"), 4)

    def test_emoji_sequences_count_two(self):
        self.assertEqual(xtext.weighted_length("🔥"), 2)
        self.assertEqual(xtext.weighted_length("👍🏽"), 2)  # skin tone
        self.assertEqual(xtext.weighted_length("👨‍👩‍👧"), 2)  # ZWJ family
        self.assertEqual(xtext.weighted_length("❤️"), 2)  # variation selector
        self.assertEqual(xtext.weighted_length("🇺🇸"), 2)  # flag

    def test_empty(self):
        self.assertEqual(xtext.weighted_length(""), 0)
        self.assertEqual(xtext.weighted_length(None), 0)


class CaptionErrorTests(unittest.TestCase):
    def test_at_the_limit_is_fine(self):
        self.assertIsNone(xtext.caption_error("a" * 280, 280))

    def test_over_the_limit_says_the_count_and_limit(self):
        msg = xtext.caption_error("a" * 281, 280)
        self.assertIn("281", msg)
        self.assertIn("280", msg)

    def test_reason_never_reads_as_a_flow_failure(self):
        from brain.pause import is_flow_failure
        self.assertFalse(is_flow_failure(xtext.caption_error("a" * 300, 280)))

    def test_zero_turns_the_check_off(self):
        self.assertIsNone(xtext.caption_error("a" * 5000, 0))

    def test_limit_comes_from_env(self):
        with mock.patch.dict(os.environ, {"X_MAX_CHARS": "10"}):
            self.assertIsNotNone(xtext.caption_error("a" * 11))
        with mock.patch.dict(os.environ, {"X_MAX_CHARS": "junk"}):
            self.assertEqual(xtext.max_chars(), 280)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(xtext.max_chars(), 280)


class CreateTweetTests(unittest.TestCase):
    def test_reads_id_and_handle(self):
        self.assertEqual(xtext.parse_create_tweet(create_tweet_body()), ("1871234567890123456", "bemor", ""))

    def test_reads_legacy_handle_and_visibility_wrapper(self):
        body = create_tweet_body(wrapped=True, new_core=False)
        self.assertEqual(xtext.parse_create_tweet(body)[:2], ("1871234567890123456", "bemor"))

    def test_x_error_with_no_post(self):
        body = {"errors": [{"message": "Status is a duplicate. (187)"}], "data": {}}
        sid, _, error = xtext.parse_create_tweet(body)
        self.assertEqual(sid, "")
        self.assertIn("duplicate", error)

    def test_garbage_gives_nothing(self):
        for body in (None, "text", {}, {"data": {"create_tweet": {}}}, create_tweet_body(rest_id="abc")):
            self.assertEqual(xtext.parse_create_tweet(body), ("", "", ""))

    def test_bad_handle_falls_back_to_i_url(self):
        sid, name, _ = xtext.parse_create_tweet(create_tweet_body(screen_name="not a handle!"))
        self.assertEqual(name, "")
        self.assertEqual(xtext.post_url(sid, name), f"https://x.com/i/status/{sid}")

    def test_toast_href(self):
        self.assertEqual(xtext.parse_status_href("/bemor/status/123"), ("123", "bemor"))
        self.assertEqual(xtext.parse_status_href("https://x.com/i/status/456"), ("456", ""))
        self.assertEqual(xtext.parse_status_href("/home"), ("", ""))


class PostFieldsTests(unittest.TestCase):
    def test_done_lane_response(self):
        detail = json.dumps({"ok": True, "lane": "x", "detail": "posted to X", "status_id": "123",
                             "url": "https://x.com/bemor/status/123", "reply_to": ""})
        self.assertEqual(xtext.post_fields(detail),
                         {"post_id": "123", "post_url": "https://x.com/bemor/status/123"})

    def test_url_that_does_not_match_the_id_is_replaced(self):
        detail = json.dumps({"status_id": "123", "url": "https://evil.example/123"})
        self.assertEqual(xtext.post_fields(detail)["post_url"], "https://x.com/i/status/123")

    def test_old_response_without_id(self):
        detail = json.dumps({"detail": "posted to X", "url": "https://x.com/compose/post"})
        self.assertEqual(xtext.post_fields(detail), {"post_id": None, "post_url": None})

    def test_not_json(self):
        self.assertEqual(xtext.post_fields("HTTP 500: boom"), {"post_id": None, "post_url": None})

    def test_post_url_chains_into_the_lane_reply_parser(self):
        # The lane's reply_to parser uses this pattern; post_url must satisfy it.
        import re
        url = xtext.post_url("123", "bemor")
        self.assertEqual(re.search(r"(?:status|statuses)/(\d+)", url).group(1), "123")


if __name__ == "__main__":
    unittest.main()
