"""Unit tests with mocks only: no network, no secrets, no publishing."""
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("BOT_TOKEN", "test-token")
os.environ.setdefault("CHANNEL", "@test_channel")
os.environ.setdefault("GEMINI_API_KEY", "test-key")
os.environ.setdefault("ADMIN_CHAT_ID", "123")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402


def fresh_state():
    return {
        "last": {}, "recent": [], "seen_hashes": [], "review": {},
        "inbox": [], "queue": [], "published": [], "day": {},
        "stats": {"published": 0, "skipped": 0, "errors": 0},
    }


class FormatHtmlTest(unittest.TestCase):
    def test_title_bold_and_escaped(self):
        out = bot.format_html("🔥 عنوان <b>مزيف</b>\nنص & آخر")
        self.assertEqual(
            out, "<b>🔥 عنوان &lt;b&gt;مزيف&lt;/b&gt;</b>\nنص &amp; آخر")

    def test_empty(self):
        self.assertEqual(bot.format_html(""), "")


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def fake_send(method, data, files=None):
            self.calls.append((method, data))
            return {"ok": True, "result": {"message_id": len(self.calls)}}

        patcher = mock.patch.object(bot, "telegram_send", fake_send)
        patcher.start()
        self.addCleanup(patcher.stop)
        bot.DRY_RUN = False

    def test_video_long_caption_keeps_text(self):
        text = "🎬 عنوان\n" + "نص طويل " * 200
        self.assertTrue(bot.publish(
            text, None, "source", video_id=42, video_url="http://x/v.mp4"))
        methods = [m for m, _ in self.calls]
        self.assertEqual(methods, ["copyMessage", "sendMessage"])
        self.assertNotIn("caption", self.calls[0][1])
        self.assertIn("نص طويل", self.calls[1][1]["text"])

    def test_album_is_one_post_with_caption(self):
        self.assertTrue(bot.publish(
            "🌟 عنوان\nنص", b"img1", "source",
            more_images=[b"img2"], photo_ids=[10, 11]))
        self.assertEqual([m for m, _ in self.calls], ["sendMediaGroup"])
        self.assertIn("caption", self.calls[0][1]["media"])

    def test_single_photo_copy_returns_true(self):
        self.assertTrue(bot.publish(
            "🌟 عنوان\nنص", b"img", "source", photo_ids=[10]))
        self.assertEqual(self.calls[0][0], "copyMessage")
        self.assertEqual(self.calls[0][1]["parse_mode"], "HTML")

    def test_links_and_usernames_stripped(self):
        bot.publish("عنوان\nشوف https://t.me/x و @someone", None, "source")
        sent = self.calls[0][1]["text"]
        self.assertNotIn("t.me", sent)
        self.assertNotIn("@someone", sent)


class TelegramSendRetryTest(unittest.TestCase):
    def test_retries_429_then_succeeds(self):
        responses = []
        for status, payload in [
            (429, {"ok": False, "parameters": {"retry_after": 1}}),
            (200, {"ok": True, "result": {"message_id": 7}}),
        ]:
            r = mock.Mock(status_code=status, ok=status == 200)
            r.json.return_value = payload
            responses.append(r)
        with mock.patch.object(bot.requests, "post", side_effect=responses), \
                mock.patch.object(bot.time, "sleep"):
            result = bot.telegram_send("sendMessage", {"chat_id": "1", "text": "x"})
        self.assertTrue(result["ok"])


class MergeStateTest(unittest.TestCase):
    def test_webhook_changes_survive(self):
        base = fresh_state()
        base["review"] = {"1": {"text": "a"}, "2": {"text": "b"}}
        base["stats"]["published"] = 10

        ours = fresh_state()
        ours["review"] = {"1": {"text": "a"}, "2": {"text": "b"}}
        ours["stats"]["published"] = 12  # bot published 2 during the run
        ours["published"] = [{"msg": 100, "kind": "text", "text": "x"}]

        remote = fresh_state()
        # Webhook approved+published #1 (removed it), rewrite asked on #2.
        remote["review"] = {"2": {"text": "b", "rewrite": True}}
        remote["stats"]["published"] = 11  # webhook published 1
        remote["published"] = [{"msg": 99, "kind": "caption", "text": "y"}]

        merged = bot.merge_state(base, ours, remote)
        self.assertNotIn("1", merged["review"])
        self.assertTrue(merged["review"]["2"]["rewrite"])
        self.assertEqual(merged["stats"]["published"], 13)
        self.assertEqual({p["msg"] for p in merged["published"]}, {99, 100})


class DiversityTest(unittest.TestCase):
    def entry(self, topic, priority=1):
        return {"key": topic + str(priority), "topic": topic,
                "priority": priority, "review": False, "time": 0}

    def test_pick_diverse_spaces_topics(self):
        candidates = [self.entry("pack"), self.entry("pack"),
                      self.entry("modric"), self.entry("pack")]
        chosen = bot.pick_diverse(candidates, 3)
        self.assertEqual([c["topic"] for c in chosen], ["pack", "modric"])

    def test_pick_diverse_avoids_last_topic(self):
        candidates = [self.entry("pack"), self.entry("modric")]
        chosen = bot.pick_diverse(candidates, 1, avoid_topic="pack")
        self.assertEqual(chosen[0]["topic"], "modric")

    def test_pick_diverse_never_starves(self):
        candidates = [self.entry("pack"), self.entry("pack")]
        chosen = bot.pick_diverse(candidates, 2, avoid_topic="pack")
        self.assertEqual(len(chosen), 1)


class ReviewRecordTest(unittest.TestCase):
    def test_approved_review_is_recorded_and_not_republished(self):
        state = fresh_state()
        state["review"] = {"5": {
            "ids": [5], "time": 0, "text": "🌟 عنوان\nنص",
            "approved": True, "topic": "pack",
        }}
        with mock.patch.object(
                bot, "publish_review_item",
                return_value=([50], 50, "caption")) as publish_mock, \
                mock.patch.object(bot, "save_state"):
            bot.handle_buttons(state)
        publish_mock.assert_called_once()
        self.assertEqual(state["published"][0]["msg"], 50)
        self.assertEqual(state["stats"]["published"], 1)
        self.assertEqual(state["review"], {})

    def test_already_published_item_only_cleaned(self):
        state = fresh_state()
        state["review"] = {"5": {
            "ids": [5], "time": 0, "text": "x",
            "approved": True, "published_ids": [50],
        }}
        with mock.patch.object(bot, "publish_review_item") as publish_mock, \
                mock.patch.object(bot, "save_state"):
            bot.handle_buttons(state)
        publish_mock.assert_not_called()
        self.assertEqual(state["review"], {})


class SelectPostsTest(unittest.TestCase):
    def test_morning_batch_spaces_topics(self):
        state = fresh_state()
        now = datetime(2027, 1, 1, 9, 0, tzinfo=bot.ALGIERS)
        state["queue"] = [
            {"key": f"s/{i}", "topic": topic, "priority": 1,
             "review": False, "time": i}
            for i, topic in enumerate(["pack", "pack", "pack", "modric"])
        ]
        chosen = bot.select_posts(state, now)
        topics = [c["topic"] for c in chosen]
        self.assertEqual(topics.count("pack"), 1)
        self.assertIn("modric", topics)


if __name__ == "__main__":
    unittest.main()
