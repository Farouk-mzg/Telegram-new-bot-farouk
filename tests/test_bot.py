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


class DuplicatePublishRegressionTest(unittest.TestCase):
    """Media published + follow-up text failure must not raise/retry."""

    def run_publish(self, fail_method, **kwargs):
        calls = []

        def fake_send(method, data, files=None):
            calls.append(method)
            if method == fail_method:
                raise RuntimeError("boom")
            return {"ok": True, "result": {"message_id": len(calls)}}

        with mock.patch.object(bot, "telegram_send", fake_send), \
                mock.patch.object(bot, "notify_admin") as notify:
            bot.DRY_RUN = False
            result = bot.publish(**kwargs)
        return result, calls, notify

    def test_video_copy_then_text_failure(self):
        text = "🎬 عنوان\n" + "نص طويل " * 200
        result, calls, notify = self.run_publish(
            "sendMessage", text=text, image=None, source="s",
            video_id=42, video_url="http://x/v.mp4")
        self.assertTrue(result)
        self.assertEqual(calls, ["copyMessage", "sendMessage"])
        notify.assert_called_once()

    def test_photo_then_text_failure(self):
        text = "🌟 عنوان\n" + "نص طويل " * 200
        result, calls, notify = self.run_publish(
            "sendMessage", text=text, image=b"img", source="s",
            photo_ids=[])
        self.assertTrue(result)
        self.assertEqual(calls, ["sendPhoto", "sendMessage"])
        notify.assert_called_once()

    def test_album_then_text_failure(self):
        text = "🌟 عنوان\n" + "نص طويل " * 200
        result, calls, notify = self.run_publish(
            "sendMessage", text=text, image=b"a", source="s",
            more_images=[b"b"], photo_ids=[1, 2])
        self.assertTrue(result)
        self.assertEqual(calls, ["sendMediaGroup", "sendMessage"])


class PublishingMarkerTest(unittest.TestCase):
    def approved_state(self, **extra):
        state = fresh_state()
        item = {"ids": [5], "time": 0, "text": "🌟 عنوان\nنص",
                "approved": True, "topic": "pack"}
        item.update(extra)
        state["review"] = {"5": item}
        return state

    def test_in_flight_found_in_channel_not_republished(self):
        import time as time_module
        state = self.approved_state(publishing_at=time_module.time())
        with mock.patch.object(bot, "publish_review_item") as pub, \
                mock.patch.object(bot, "find_in_channel", return_value=777), \
                mock.patch.object(bot, "save_state"):
            bot.handle_buttons(state)
        pub.assert_not_called()
        self.assertEqual(state["published"][0]["msg"], 777)
        self.assertEqual(state["review"], {})

    def test_in_flight_recent_not_found_waits(self):
        import time as time_module
        state = self.approved_state(publishing_at=time_module.time())
        with mock.patch.object(bot, "publish_review_item") as pub, \
                mock.patch.object(bot, "find_in_channel", return_value=None), \
                mock.patch.object(bot, "save_state"):
            bot.handle_buttons(state)
        pub.assert_not_called()
        self.assertIn("5", state["review"])

    def test_in_flight_old_not_found_retries_next_run(self):
        import time as time_module
        state = self.approved_state(
            publishing_at=time_module.time() - 3600)
        with mock.patch.object(bot, "publish_review_item") as pub, \
                mock.patch.object(bot, "find_in_channel", return_value=None), \
                mock.patch.object(bot, "notify_admin"), \
                mock.patch.object(bot, "save_state"):
            bot.handle_buttons(state)
        pub.assert_not_called()
        self.assertNotIn("publishing_at", state["review"]["5"])

    def test_marker_saved_before_publishing(self):
        state = self.approved_state()
        saved = []
        with mock.patch.object(
                bot, "publish_review_item",
                return_value=([50], 50, "caption")), \
                mock.patch.object(
                    bot, "save_state",
                    side_effect=lambda st: saved.append(
                        dict(st["review"].get("5", {})))):
            bot.handle_buttons(state)
        self.assertTrue(any("publishing_at" in snap for snap in saved))


class MergeRecentDayTest(unittest.TestCase):
    def test_webhook_recent_and_day_survive_merge(self):
        base = fresh_state()
        base["recent"] = ["old"]
        base["day"] = {"date": "2027-01-01", "count": 5,
                       "morning_done": True, "last_slot": 100,
                       "last_topic": "pack"}
        ours = fresh_state()
        ours["recent"] = ["old", "bot post"]
        ours["day"] = {"date": "2027-01-01", "count": 7,
                       "morning_done": True, "last_slot": 200,
                       "last_topic": "pack"}
        remote = fresh_state()
        remote["recent"] = ["old", "webhook post"]
        remote["day"] = {"date": "2027-01-01", "count": 6,
                         "morning_done": True, "last_slot": 150,
                         "last_topic": "modric"}

        merged = bot.merge_state(base, ours, remote)
        self.assertEqual(merged["recent"],
                         ["old", "bot post", "webhook post"])
        self.assertEqual(merged["day"]["count"], 8)  # 7 + 6 - 5
        self.assertEqual(merged["day"]["last_topic"], "modric")
        self.assertEqual(merged["day"]["last_slot"], 200)


class PromptRulesTest(unittest.TestCase):
    def test_original_editorial_rules_present(self):
        self.assertIn("فلا تخترع سؤالاً", bot.PROMPT)
        self.assertIn("ولا تستخرج مقارنة أو طاقات", bot.PROMPT)
        self.assertIn("لا تضف معلومة ولا نصيحة ولا رأياً", bot.PROMPT)

    def test_no_verdict_or_image_stats(self):
        self.assertNotIn("يستاهل؟", bot.PROMPT)
        self.assertNotIn("الطاقات الظاهرة", bot.PROMPT)
        self.assertNotIn("نصيحة كوينز", bot.PROMPT)


class SourcesTest(unittest.TestCase):
    def test_proefootball_is_normal_source_not_trusted(self):
        self.assertIn("proefootball", bot.SOURCES)
        self.assertNotIn("proefootball", bot.TRUSTED)

    def test_russian_source_prompt_rule(self):
        self.assertIn("بعض المصادر بالروسية", bot.PROMPT)
        self.assertIn("احذف توقيع المصدر", bot.PROMPT)
