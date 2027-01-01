"""Unit tests with mocks only: no network, no secrets, no publishing."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("BOT_TOKEN", "test-token")
os.environ.setdefault("CHANNEL", "@test_channel")
os.environ.setdefault("GEMINI_API_KEY", "test-key")
os.environ.setdefault("ADMIN_CHAT_ID", "123")
# Tests must never touch the real state.json: DRY_RUN makes save_state a
# no-op, and STATE_FILE points at a throwaway file as a second guard.
# Direct assignment (not setdefault) so a stray env cannot undo this.
os.environ["DRY_RUN"] = "1"
os.environ["STATE_FILE"] = os.path.join(
    tempfile.mkdtemp(prefix="bot-tests-"), "state.json")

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
        bot.CHAT_ID_CACHE.clear()

        def fake_send(method, data, files=None):
            self.calls.append((method, data))
            if method == "getChat":
                return {"ok": True, "result": {"id": -1001234567890}}
            return {"ok": True, "result": {"message_id": len(self.calls)}}

        patcher = mock.patch.object(bot, "telegram_send", fake_send)
        patcher.start()
        self.addCleanup(patcher.stop)
        dry = mock.patch.object(bot, "DRY_RUN", False)
        dry.start()
        self.addCleanup(dry.stop)

    def test_video_long_caption_keeps_text(self):
        text = "🎬 عنوان\n" + "نص طويل " * 200
        self.assertTrue(bot.publish(
            text, None, "source", video_id=42, video_url="http://x/v.mp4"))
        methods = [m for m, _ in self.calls]
        self.assertEqual(methods, ["getChat", "copyMessage", "sendMessage"])
        self.assertNotIn("caption", self.calls[1][1])
        self.assertIn("نص طويل", self.calls[2][1]["text"])

    def test_album_is_one_post_with_caption(self):
        self.assertTrue(bot.publish(
            "🌟 عنوان\nنص", b"img1", "source",
            more_images=[b"img2"], photo_ids=[10, 11]))
        self.assertEqual([m for m, _ in self.calls], ["sendMediaGroup"])
        self.assertIn("caption", self.calls[0][1]["media"])

    def test_single_photo_copy_returns_true(self):
        self.assertTrue(bot.publish(
            "🌟 عنوان\nنص", b"img", "source", photo_ids=[10]))
        self.assertEqual(self.calls[0][0], "getChat")
        self.assertEqual(self.calls[1][0], "copyMessage")
        self.assertEqual(self.calls[1][1]["from_chat_id"], -1001234567890)
        self.assertEqual(self.calls[1][1]["parse_mode"], "HTML")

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

    def ok_response(self, message_id=7):
        r = mock.Mock(status_code=200, ok=True)
        r.json.return_value = {"ok": True, "result": {"message_id": message_id}}
        return r

    def test_connection_error_then_success_publishes_once(self):
        reset = bot.requests.ConnectionError(
            "('Connection aborted.', ConnectionResetError(104))")
        with mock.patch.object(
                bot.requests, "post",
                side_effect=[reset, self.ok_response()]) as post, \
                mock.patch.object(bot, "find_in_channel",
                                  return_value=None), \
                mock.patch.object(bot.time, "sleep") as sleep:
            result = bot.telegram_send(
                "sendMessage",
                {"chat_id": bot.CHANNEL, "text": "<b>عنوان</b>\nنص"})
        self.assertTrue(result["ok"])
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(3)

    def test_connection_error_already_in_channel_not_duplicated(self):
        reset = bot.requests.ConnectionError("Connection reset by peer")
        with mock.patch.object(
                bot.requests, "post", side_effect=[reset]) as post, \
                mock.patch.object(bot, "find_in_channel",
                                  return_value=154) as check, \
                mock.patch.object(bot.time, "sleep"):
            result = bot.telegram_send(
                "sendPhoto",
                {"chat_id": bot.CHANNEL, "caption": "<b>عنوان</b>\nنص"},
                {"photo": ("news.jpg", b"img")})
        self.assertEqual(result["result"]["message_id"], 154)
        self.assertEqual(post.call_count, 1)
        # The HTML title tags are stripped before the preview search.
        self.assertEqual(check.call_args[0][0], "عنوان\nنص")

    def test_persistent_connection_error_exhausts_retries(self):
        reset = bot.requests.ConnectionError("Connection reset by peer")
        with mock.patch.object(
                bot.requests, "post",
                side_effect=[reset, reset, reset]) as post, \
                mock.patch.object(bot, "find_in_channel",
                                  return_value=None), \
                mock.patch.object(bot.time, "sleep") as sleep:
            with self.assertRaises(bot.requests.ConnectionError):
                bot.telegram_send(
                    "sendMessage",
                    {"chat_id": bot.CHANNEL, "text": "عنوان\nنص"})
        self.assertEqual(post.call_count, 3)
        self.assertEqual([c[0][0] for c in sleep.call_args_list], [3, 8])

    def test_chunked_encoding_error_retried(self):
        broken = bot.requests.exceptions.ChunkedEncodingError("broken")
        with mock.patch.object(
                bot.requests, "post",
                side_effect=[broken, self.ok_response()]) as post, \
                mock.patch.object(bot.time, "sleep"):
            result = bot.telegram_send(
                "sendMessage", {"chat_id": "1", "text": "x"})
        self.assertTrue(result["ok"])
        self.assertEqual(post.call_count, 2)

    def test_400_not_retried(self):
        r = mock.Mock(status_code=400, ok=False)
        r.json.return_value = {"ok": False, "description": "Bad Request"}
        with mock.patch.object(
                bot.requests, "post", side_effect=[r]) as post, \
                mock.patch.object(bot.time, "sleep"):
            with self.assertRaises(RuntimeError):
                bot.telegram_send(
                    "sendMessage", {"chat_id": "1", "text": "x"})
        self.assertEqual(post.call_count, 1)

    def test_read_timeout_not_retried(self):
        # A read timeout may mean Telegram already accepted the post:
        # the pre-existing rule (no retry) must stay.
        timeout = bot.requests.exceptions.ReadTimeout("timed out")
        with mock.patch.object(
                bot.requests, "post", side_effect=[timeout]) as post, \
                mock.patch.object(bot.time, "sleep"):
            with self.assertRaises(bot.requests.exceptions.ReadTimeout):
                bot.telegram_send(
                    "sendMessage",
                    {"chat_id": bot.CHANNEL, "text": "عنوان\nنص"})
        self.assertEqual(post.call_count, 1)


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

    def _state(self, hour, minutes_ago, count=0, queued=1):
        import time as _time
        state = fresh_state()
        now = datetime(2027, 1, 1, hour, 0, tzinfo=bot.ALGIERS)
        state["day"] = {
            "date": "2027-01-01", "count": count, "polls": 0,
            "morning_done": True,
            "last_slot": _time.time() - minutes_ago * 60,
            "last_topic": "",
        }
        state["queue"] = [
            {"key": f"s/{i}", "topic": f"t{i}", "priority": 1,
             "review": False, "time": i}
            for i in range(queued)
        ]
        return state, now

    def test_no_daily_limit_at_25_published(self):
        state, now = self._state(hour=15, minutes_ago=31, count=25)
        self.assertEqual(len(bot.select_posts(state, now)), 1)

    def test_afternoon_due_at_30_not_10_minutes(self):
        state, now = self._state(hour=15, minutes_ago=30)
        self.assertEqual(len(bot.select_posts(state, now)), 1)
        state, now = self._state(hour=15, minutes_ago=10)
        self.assertEqual(bot.select_posts(state, now), [])

    def test_evening_batch_of_three_after_an_hour(self):
        state, now = self._state(hour=19, minutes_ago=61, queued=5)
        self.assertEqual(len(bot.select_posts(state, now)), 3)
        state, now = self._state(hour=19, minutes_ago=30, queued=5)
        self.assertEqual(bot.select_posts(state, now), [])

    def test_flush_from_20_empties_queue_ignoring_slot(self):
        # Last slot was a minute ago: evening rules would pick none,
        # the 20:00 flush picks everything queued.
        state, now = self._state(hour=20, minutes_ago=1, queued=4)
        self.assertEqual(len(bot.select_posts(state, now)), 4)

    def test_flush_cap_per_run(self):
        state, now = self._state(hour=21, minutes_ago=1, queued=10)
        self.assertEqual(len(bot.select_posts(state, now)), bot.FLUSH_CAP)

    def test_flush_still_respects_poll_cap(self):
        state, now = self._state(hour=20, minutes_ago=1, queued=3)
        state["day"]["polls"] = bot.POLL_DAILY_CAP
        for entry in state["queue"]:
            entry["poll"] = {"question": "؟", "options": ["أ", "ب"]}
        self.assertEqual(bot.select_posts(state, now), [])

    def test_night_selects_no_normal_posts(self):
        state, now = self._state(hour=1, minutes_ago=600, queued=3)
        self.assertEqual(bot.select_posts(state, now), [])


if __name__ == "__main__":
    unittest.main()


class DuplicatePublishRegressionTest(unittest.TestCase):
    """Media published + follow-up text failure must not raise/retry."""

    def run_publish(self, fail_method, **kwargs):
        calls = []
        bot.CHAT_ID_CACHE.clear()

        def fake_send(method, data, files=None):
            calls.append(method)
            if method == fail_method:
                raise RuntimeError("boom")
            if method == "getChat":
                return {"ok": True, "result": {"id": -1001234567890}}
            return {"ok": True, "result": {"message_id": len(calls)}}

        with mock.patch.object(bot, "telegram_send", fake_send), \
                mock.patch.object(bot, "notify_admin") as notify, \
                mock.patch.object(bot, "DRY_RUN", False):
            result = bot.publish(**kwargs)
        return result, calls, notify

    def test_video_copy_then_text_failure(self):
        text = "🎬 عنوان\n" + "نص طويل " * 200
        result, calls, notify = self.run_publish(
            "sendMessage", text=text, image=None, source="s",
            video_id=42, video_url="http://x/v.mp4")
        self.assertTrue(result)
        self.assertEqual(calls, ["getChat", "copyMessage", "sendMessage"])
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


class PollAndPriorityTest(unittest.TestCase):
    def test_clean_transfer_text(self):
        raw = ("هل من حظ 👀 💯 هل من حظ 👀 💯 "
               "Azzeddine Gaming | m.facebook.com • Dec 31, 2026")
        self.assertEqual(bot.clean_transfer_text(raw), "هل من حظ 👀 💯")

    def test_valid_poll(self):
        poll = {"question": "من الأفضل؟", "options": ["بيليه", "رومينيغه"]}
        self.assertEqual(bot.valid_poll(poll, poll), poll)
        self.assertIsNone(bot.valid_poll(
            {"question": "؟", "options": ["واحد"]}, poll))
        self.assertIsNone(bot.valid_poll(
            {"question": "؟", "options": ["أ", "ب", "ج"]}, poll))

    def test_parse_poll(self):
        page = """
        <div class="tgme_widget_message" data-post="chan/7">
          <div class="tgme_widget_message_poll_question">Кто лучше?</div>
          <div class="tgme_widget_message_poll_option_text">Пеле</div>
          <div class="tgme_widget_message_poll_option_text">Румменигге</div>
        </div>"""
        posts = bot.parse(page)
        self.assertEqual(posts[0]["poll"]["options"],
                         ["Пеле", "Румменигге"])

    def analyse_one(self, item, decision):
        state = fresh_state()
        state["inbox"] = [item]
        post = {"photo": None, "photos": [], "photo_ids": [],
                "video": False, "video_url": None, "poll": item.get("poll")}
        with mock.patch.object(bot, "fetch_post", return_value=post), \
                mock.patch.object(bot, "download", return_value=None), \
                mock.patch.object(bot, "gemini_json",
                                  return_value={"posts": [decision]}), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(bot.time, "sleep"):
            bot.analyse(state, datetime.now(bot.ALGIERS))
        return state["queue"]

    def base_item(self, source, **extra):
        item = {"key": f"{source}/1", "source": source, "id": 1,
                "text": "نص", "video": False, "time": 0, "poll": None}
        item.update(extra)
        return item

    def base_decision(self, key, **extra):
        decision = {"key": key, "action": "publish", "priority": 1,
                    "kind": "other", "topic": "", "confidence": 0.9,
                    "title": "🔥 عنوان", "text": "نص منشور",
                    "reason": "", "replaces": [], "target": 0,
                    "image_russian_text": False, "poll": None}
        decision.update(extra)
        return decision

    def test_russian_image_goes_to_review(self):
        queue = self.analyse_one(
            self.base_item("proefootball"),
            self.base_decision("proefootball/1",
                               image_russian_text=True))
        self.assertTrue(queue[0]["review"])

    def test_farouktransfert_always_priority_publish(self):
        queue = self.analyse_one(
            self.base_item("farouktransfert"),
            self.base_decision("farouktransfert/1", action="review",
                               confidence=0.2))
        self.assertFalse(queue[0]["review"])
        self.assertEqual(queue[0]["priority"], 3)

    def test_poll_translated_publishes_poll_only(self):
        original = {"question": "Кто лучше?",
                    "options": ["Пеле", "Румменигге"]}
        queue = self.analyse_one(
            self.base_item("proefootball", poll=original),
            self.base_decision(
                "proefootball/1", title="", text="",
                poll={"question": "من الأفضل؟",
                      "options": ["بيليه", "رومينيغه"]}))
        self.assertFalse(queue[0]["review"])
        self.assertEqual(queue[0]["poll"]["options"],
                         ["بيليه", "رومينيغه"])
        self.assertEqual(queue[0]["text"], "من الأفضل؟")

    def test_poll_incomplete_options_goes_to_review(self):
        original = {"question": "Кто лучше?",
                    "options": ["Пеле", "Румменигге"]}
        queue = self.analyse_one(
            self.base_item("proefootball", poll=original),
            self.base_decision(
                "proefootball/1", title="", text="",
                poll={"question": "من الأفضل؟", "options": ["بيليه"]}))
        self.assertTrue(queue[0]["review"])

    def test_poll_daily_cap_in_select(self):
        state = fresh_state()
        now = datetime.now(bot.ALGIERS).replace(hour=9, minute=0)
        state["day"] = {"date": now.strftime("%Y-%m-%d"), "count": 0,
                        "polls": 0, "morning_done": False,
                        "last_slot": 0, "last_topic": ""}
        for i in range(3):
            state["queue"].append({
                "key": f"proefootball/{i}", "source": "proefootball",
                "id": i, "text": "؟", "time": i, "priority": 2,
                "review": False, "topic": f"t{i}",
                "poll": {"question": "؟", "options": ["أ", "ب"]},
            })
        chosen = bot.select_posts(state, now)
        self.assertEqual(len(chosen), 2)

    def test_send_one_poll_publishes_and_counts(self):
        state = fresh_state()
        today = datetime.now(bot.ALGIERS).strftime("%Y-%m-%d")
        state["day"] = {"date": today, "count": 0, "polls": 0}
        entry = {"key": "proefootball/1", "source": "proefootball",
                 "id": 1, "text": "من الأفضل؟", "review": False,
                 "reason": "", "topic": "",
                 "poll": {"question": "من الأفضل؟",
                          "options": ["بيليه", "رومينيغه"]}}
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(
                bot, "telegram_send",
                return_value={"result": {"message_id": 55}}) as send:
            self.assertTrue(bot.send_one(state, entry))
        self.assertEqual(send.call_args[0][0], "sendPoll")
        self.assertEqual(state["day"]["polls"], 1)


class FacebookFeedTest(unittest.TestCase):
    def feed(self, items):
        return {"version": "https://jsonfeed.org/version/1.1",
                "title": "Page", "items": items}

    def item(self, **extra):
        item = {"id": "https://www.facebook.com/azzeddineGaming/posts/123",
                "url": "https://www.facebook.com/azzeddineGaming/posts/123",
                "content_text": "خبر جديد على البكج",
                "image": "https://scontent.example/img.jpg",
                "date_published": "2027-01-01T10:00:00Z"}
        item.update(extra)
        return item

    def test_parse_feed_stable_id_and_photo(self):
        posts = bot.parse_facebook_feed(
            self.feed([self.item()]), "fb_azzeddineGaming")
        again = bot.parse_facebook_feed(
            self.feed([self.item()]), "fb_azzeddineGaming")
        self.assertEqual(posts[0]["key"], again[0]["key"])
        self.assertTrue(posts[0]["key"].startswith("fb_azzeddineGaming/"))
        self.assertEqual(posts[0]["photo"],
                         "https://scontent.example/img.jpg")
        self.assertEqual(posts[0]["text"], "خبر جديد على البكج")
        self.assertIsNone(posts[0]["poll"])

    def test_html_stripped_and_image_extracted(self):
        posts = bot.parse_facebook_feed(self.feed([self.item(
            content_text="", image=None,
            content_html="<p>سطر أول<br>سطر ثاني</p>"
                         "<img src='https://scontent.example/a.jpg'>",
        )]), "fb_yehiabeshir725")
        self.assertIn("سطر أول", posts[0]["text"])
        self.assertNotIn("<p>", posts[0]["text"])
        self.assertEqual(posts[0]["photo"],
                         "https://scontent.example/a.jpg")

    def test_feed_url_key_url_encoded(self):
        with mock.patch.object(bot, "RSSHUB_ACCESS_KEY", "a+b/c="):
            url = bot.facebook_feed_url("azzeddineGaming")
        self.assertIn("format=json", url)
        self.assertIn("key=a%2Bb%2Fc%3D", url)

    def test_collect_facebook_dedup_and_first_run_window(self):
        from datetime import timedelta, timezone
        now = datetime.now(timezone.utc)
        fresh = self.item(
            date_published=(now - timedelta(hours=1)).isoformat())
        old = self.item(
            id="old-post", url="https://www.facebook.com/x/posts/9",
            date_published=(now - timedelta(hours=30)).isoformat())
        state = fresh_state()
        state["fb_seen"] = []
        with mock.patch.object(
                bot, "fetch_facebook_feed",
                return_value=self.feed([fresh, old])):
            errors = []
            bot.collect_facebook(state, errors)
            bot.collect_facebook(state, errors)
        self.assertEqual(errors, [])
        # Only the fresh post per page, once: the 30h-old one is
        # outside the 6h first-run window and run two dedups by key.
        self.assertEqual(len(state["inbox"]), 2)
        self.assertEqual(
            {i["source"] for i in state["inbox"]},
            {"fb_azzeddineGaming", "fb_yehiabeshir725"})

    def test_feed_failure_does_not_crash_collect(self):
        state = fresh_state()
        state["fb_seen"] = []
        with mock.patch.object(bot, "fetch_page", return_value=""), \
                mock.patch.object(
                    bot, "fetch_facebook_feed",
                    side_effect=RuntimeError("503 rate limit")):
            errors = bot.collect(state)
        self.assertEqual(state["inbox"], [])
        self.assertEqual(len(errors), 2)
        self.assertIn("fb_azzeddineGaming", errors[0])

    def test_azzeddine_priority_and_yehia_normal(self):
        self.assertIn("fb_azzeddineGaming", bot.PRIORITY_SOURCES)
        self.assertNotIn("fb_yehiabeshir725", bot.PRIORITY_SOURCES)
        self.assertIn("fb_yehiabeshir725", bot.PROMPT)
        self.assertIn("اللهجة المصرية", bot.PROMPT)

    def test_facebook_analyse_priority_override(self):
        state = fresh_state()
        state["inbox"] = [{
            "key": "fb_azzeddineGaming/abc", "source": "fb_azzeddineGaming",
            "id": "abc", "text": "خبر", "photo": "https://x/i.jpg",
            "poll": None, "video": False, "time": 0,
        }]
        decision = {"key": "fb_azzeddineGaming/abc", "action": "review",
                    "priority": 1, "kind": "other", "topic": "",
                    "confidence": 0.2, "title": "🔥 عنوان",
                    "text": "نص منشور", "reason": "", "replaces": [],
                    "target": 0, "image_russian_text": False, "poll": None}
        with mock.patch.object(bot, "download", return_value=b"img"), \
                mock.patch.object(bot, "gemini_json",
                                  return_value={"posts": [decision]}), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(bot.time, "sleep"):
            bot.analyse(state, datetime.now(bot.ALGIERS))
        self.assertFalse(state["queue"][0]["review"])
        self.assertEqual(state["queue"][0]["priority"], 3)
        self.assertEqual(state["queue"][0]["photo"], "https://x/i.jpg")

    def test_facebook_publish_args_use_stored_photo(self):
        entry = {"key": "fb_yehiabeshir725/abc",
                 "source": "fb_yehiabeshir725", "id": "abc",
                 "text": "🔥 عنوان\nنص", "photo": "https://x/i.jpg"}
        with mock.patch.object(bot, "download", return_value=b"img"):
            args = bot.publish_args_for(entry)
        self.assertEqual(args[1], b"img")
        self.assertEqual(args[3], [])

class DuplicateWatchdogTest(unittest.TestCase):
    def post(self, pid, text, photo=None):
        return {"id": pid, "text": text, "photo": photo,
                "photos": [photo] if photo else [], "photo_ids": [],
                "video": False, "poll": None, "video_url": None,
                "date": None}

    def test_exact_and_near_duplicates(self):
        text = "🔥 بكج جديد\nنزل بكج الأساطير اليوم في اللعبة مع بيليه ومولر"
        posts = [self.post(1, text),
                 self.post(2, text),
                 self.post(3, text.replace("اليوم", "الآن")),
                 self.post(4, "🎁 هدية\nاستلموا هدية رأس السنة من صندوق البريد")]
        pairs = {(a["id"], b["id"])
                 for a, b in bot.find_duplicate_pairs(posts)}
        self.assertIn((1, 2), pairs)
        self.assertIn((1, 3), pairs)
        self.assertFalse(any(4 in pair for pair in pairs))

    def test_short_generic_text_guard(self):
        posts = [self.post(1, "🔥 قريباً"), self.post(2, "🔥 قريباً"),
                 self.post(3, "شكراً لكم"), self.post(4, "شكراً لكم")]
        self.assertEqual(bot.find_duplicate_pairs(posts), [])

    def test_same_photo_same_title(self):
        posts = [
            self.post(1, "🎯 أداء مولر\nنص أول مختلف تماماً عن الثاني هنا",
                      photo="https://x/a.jpg"),
            self.post(2, "🎯 أداء مولر\nكلام آخر لا يشبه الأول في شيء أبداً",
                      photo="https://x/a.jpg"),
            self.post(3, "🎯 أداء مولر\nنص ثالث بصورة مختلفة عن البقية",
                      photo="https://x/b.jpg"),
        ]
        pairs = {(a["id"], b["id"])
                 for a, b in bot.find_duplicate_pairs(posts)}
        self.assertEqual(pairs, {(1, 2)})

    def preview_html(self):
        def block(pid, text):
            return (
                f'<div class="tgme_widget_message" '
                f'data-post="test_channel/{pid}">'
                f'<div class="tgme_widget_message_text">{text}</div>'
                f'<time datetime="2027-01-01T10:00:00+00:00"></time></div>'
            )
        text = "🔥 بكج جديد<br>نزل بكج الأساطير اليوم في اللعبة مع بيليه"
        return block(10, text) + block(11, text) + block(
            12, "🎁 هدية<br>استلموا الهدية من صندوق البريد داخل اللعبة")

    def test_watch_alerts_once_per_pair(self):
        state = fresh_state()
        alerts = []
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page",
                               return_value=self.preview_html()), \
                mock.patch.object(bot, "gemini_json",
                                  return_value={"groups": []}), \
                mock.patch.object(bot, "notify_admin",
                                  side_effect=lambda m, b=None:
                                  alerts.append(m)):
            bot.watch_duplicates(state)
            bot.watch_duplicates(state)
        self.assertEqual(len(alerts), 1)
        self.assertIn("https://t.me/test_channel/10", alerts[0])
        self.assertIn("https://t.me/test_channel/11", alerts[0])
        self.assertEqual(state["dup_alerted"], ["10:11"])

    def test_watch_alert_has_delete_keep_buttons(self):
        state = fresh_state()
        alerts = []
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page",
                                  return_value=self.preview_html()), \
                mock.patch.object(bot, "gemini_json",
                                  return_value={"groups": []}), \
                mock.patch.object(bot, "notify_admin",
                                  side_effect=lambda m, b=None:
                                  alerts.append((m, b))):
            bot.watch_duplicates(state)
        self.assertEqual(len(alerts), 1)
        buttons = alerts[0][1][0]
        self.assertEqual(
            [(b["text"], b["callback_data"]) for b in buttons],
            [("🗑 احذف الثانية", "dupdel:10:11"),
             ("✅ خليهم", "dupkeep:10:11")])

    def test_watch_alert_cap_defers_extra_pairs(self):
        def block(pid):
            text = "🔥 بكج جديد<br>نزل بكج الأساطير اليوم في اللعبة مع بيليه"
            return (
                f'<div class="tgme_widget_message" '
                f'data-post="test_channel/{pid}">'
                f'<div class="tgme_widget_message_text">{text}</div>'
                f'<time datetime="2027-01-01T10:00:00+00:00"></time></div>'
            )
        # 4 identical posts = 6 pairs; only 5 alerts per run.
        html = "".join(block(pid) for pid in (1, 2, 3, 4))
        state = fresh_state()
        alerts = []
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page", return_value=html), \
                mock.patch.object(bot, "gemini_json",
                                  return_value={"groups": []}), \
                mock.patch.object(bot, "notify_admin",
                                  side_effect=lambda m, b=None:
                                  alerts.append((m, b))):
            bot.watch_duplicates(state)
        self.assertEqual(len(alerts), 5)
        self.assertIn("1 زوج آخر", alerts[-1][0])
        self.assertEqual(len(state["dup_alerted"]), 5)

    def test_watch_fetch_failure_does_not_crash(self):
        state = fresh_state()
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page",
                                  side_effect=RuntimeError("boom")), \
                mock.patch.object(bot, "notify_admin") as notify:
            bot.watch_duplicates(state)
        notify.assert_not_called()


class NumberGuardTest(unittest.TestCase):
    def test_extract_normalizes_digits_and_separators(self):
        self.assertEqual(
            bot.extract_numbers("وعي ١٠٠ و 1,000 كوينز و 2.5% و ٢٠٢٧"),
            {"100", "1000", "2.5", "2027"})

    def test_unverified_image_numbers(self):
        source = "أداء أسطوري لمولر في البكج الجديد"
        output = "أداء مولر\nبوعي 100 بعد 26 مباراة"
        self.assertEqual(bot.unverified_numbers(output, source),
                         ["26", "100"])

    def test_numbers_in_source_pass(self):
        self.assertEqual(bot.unverified_numbers(
            "بكج 2027 بـ 100 كوينز", "pack 2027 costs ١٠٠ coins"), [])

    def test_number_words_in_source_pass(self):
        self.assertEqual(bot.unverified_numbers(
            "هدية 10 كوينز", "هدية عشرة كوينز"), [])

    def analyse_one(self, source, decision):
        state = fresh_state()
        state["inbox"] = [{
            "key": f"{source}/1", "source": source, "id": 1,
            "text": "أداء أسطوري لمولر", "photo": None,
            "poll": None, "video": False, "time": 0,
        }]
        now = datetime(2027, 1, 1, 13, 0, tzinfo=bot.ALGIERS)
        with mock.patch.object(bot, "fetch_post", return_value={
                "photo": None, "photos": [], "photo_ids": [],
                "video": False, "video_url": None, "id": 1}), \
                mock.patch.object(bot, "download", return_value=None), \
                mock.patch.object(bot, "gemini_json", return_value={
                    "posts": [dict(decision, key=f"{source}/1")]}), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(bot.time, "sleep"):
            bot.analyse(state, now)
        return state["queue"][0]

    def test_trusted_source_still_guarded(self):
        entry = self.analyse_one("eFHUBx", {
            "action": "publish", "title": "مولر", "text": "بوعي 100",
            "kind": "stats", "confidence": 0.9, "priority": 3})
        self.assertTrue(entry["review"])
        self.assertIn("100", entry["reason"])

    def test_poll_exempt_from_guard(self):
        state = fresh_state()
        state["inbox"] = [{
            "key": "src/1", "source": "src", "id": 1,
            "text": "من الأفضل؟\n- مولر 100\n- بيليه 99",
            "photo": None, "video": False, "time": 0,
            "poll": {"question": "من الأفضل؟",
                     "options": ["مولر 100", "بيليه 99"]},
        }]
        now = datetime(2027, 1, 1, 13, 0, tzinfo=bot.ALGIERS)
        with mock.patch.object(bot, "fetch_post", return_value={
                "photo": None, "photos": [], "photo_ids": [],
                "video": False, "video_url": None, "id": 1}), \
                mock.patch.object(bot, "download", return_value=None), \
                mock.patch.object(bot, "gemini_json", return_value={
                    "posts": [{"key": "src/1", "action": "publish",
                               "title": "", "text": "",
                               "poll": {"question": "من الأفضل؟",
                                        "options": ["مولر 100",
                                                    "بيليه 99"]},
                               "confidence": 0.9, "priority": 1}]}), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(bot.time, "sleep"):
            bot.analyse(state, now)
        self.assertFalse(state["queue"][0]["review"])


class ReportEngagementTest(unittest.TestCase):
    def test_views_count_parsing(self):
        self.assertEqual(bot.parse_views_count("3"), 3)
        self.assertEqual(bot.parse_views_count("1.2K"), 1200)
        self.assertEqual(bot.parse_views_count("4M"), 4000000)
        self.assertIsNone(bot.parse_views_count(""))

    def test_daily_report_exactly_once_and_content(self):
        state = fresh_state()
        now = datetime(2027, 1, 1, 22, 30, tzinfo=bot.ALGIERS)
        day = bot.ensure_day(state, now)
        day.update(count=2, rejected=3, review=1, dup_alerts=1,
                   published_titles=[{"msg": 141, "title": "مولر"}])
        state["fb_status"] = {
            "fb_azzeddineGaming": {"date": "2027-01-01", "ok": True},
            "fb_yehiabeshir725": {"date": "2027-01-01", "ok": False,
                                  "error": "rate limit"},
        }
        sent = []
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(
                bot, "notify_admin",
                side_effect=lambda m, b=None: sent.append(m) or True):
            bot.maybe_send_reports(state, now)
            bot.maybe_send_reports(state, now)
        daily = [m for m in sent if "تقرير اليوم" in m]
        self.assertEqual(len(daily), 1)
        self.assertIn("https://t.me/test_channel/141", daily[0])
        self.assertIn("azzeddineGaming: خدامة", daily[0])
        self.assertIn("yehiabeshir725: واقفة", daily[0])
        self.assertEqual(state["last_daily_report"], "2027-01-01")

    def test_daily_report_not_before_22(self):
        state = fresh_state()
        now = datetime(2027, 1, 1, 21, 30, tzinfo=bot.ALGIERS)
        with mock.patch.object(bot, "notify_admin") as notify:
            bot.maybe_send_reports(state, now)
        notify.assert_not_called()

    def test_engagement_storage_and_weekly(self):
        state = fresh_state()
        state["published"] = [{"msg": 10, "kind": "pack",
                               "text": "بكج", "topic": "pack"}]
        html = (
            '<div class="tgme_widget_message" '
            'data-post="test_channel/10">'
            '<div class="tgme_widget_message_text">🔥 بكج جديد</div>'
            '<span class="tgme_widget_message_views">12</span>'
            '<time datetime="2027-01-01T11:00:00+00:00"></time></div>'
            '<div class="tgme_widget_message" '
            'data-post="test_channel/11">'
            '<div class="tgme_widget_message_text">🎁 هدية</div>'
            '<span class="tgme_widget_message_views">1.2K</span>'
            '<time datetime="2027-01-01T11:30:00+00:00"></time></div>'
        )
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page", return_value=html):
            bot.collect_engagement(state)
        self.assertEqual(state["engagement"]["10"]["views"], 12)
        self.assertEqual(state["engagement"]["10"]["kind"], "pack")
        self.assertEqual(state["engagement"]["10"]["hour"], 12)
        self.assertEqual(state["engagement"]["11"]["views"], 1200)
        text = bot.weekly_engagement_text(state)
        self.assertIn("1200 مشاهدة", text)
        self.assertIn("pack: 12.0", text)

    def test_engagement_failure_does_not_crash(self):
        state = fresh_state()
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page",
                                  side_effect=RuntimeError("boom")):
            bot.collect_engagement(state)
        self.assertEqual(state.get("engagement", {}), {})


class ClockTimeGuardTest(unittest.TestCase):
    def test_timezone_conversions_pass(self):
        # UTC -> Algiers (+1), Mecca UTC+3 -> Algiers (-2),
        # Tashkent UTC+5 -> Algiers (-4); same time also passes.
        self.assertEqual(bot.unverified_numbers(
            "صيانة على 05:00 بتوقيت الجزائر",
            "Maintenance at 04:00 UTC"), [])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على ٥:٠٠ بتوقيت الجزائر",
            "Maintenance 4:00 UTC"), [])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 05:00 بتوقيت الجزائر",
            "الصيانة على 07:00 بتوقيت مكة"), [])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 05:00 بتوقيت الجزائر",
            "Техработы в 09:00 по Ташкенту"), [])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 05:00", "الصيانة على 05:00"), [])

    def test_invented_time_caught(self):
        self.assertEqual(bot.unverified_numbers(
            "صيانة على 18:30 بتوقيت الجزائر",
            "Maintenance at 04:00 UTC"), ["18:30"])
        self.assertEqual(bot.unverified_numbers(
            "صيانة على 05:15 بتوقيت الجزائر",
            "Maintenance at 04:00 UTC"), ["05:15"])

    def test_stated_timezone_pins_the_shift(self):
        # Source already in Algiers time: no shift allowed, so
        # 20:00 -> 21:00 is an invented time, not a conversion.
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 21:00 بتوقيت الجزائر",
            "الصيانة على 20:00 بتوقيت الجزائر"), ["21:00"])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 20:00 بتوقيت الجزائر",
            "الصيانة على 20:00 بتوقيت الجزائر"), [])
        # Stated UTC allows +1 only; Mecca -2 only.
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 03:00", "Maintenance at 04:00 UTC"),
            ["03:00"])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 05:00", "الصيانة على 07:00 بتوقيت مكة"), [])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 08:00", "الصيانة على 07:00 بتوقيت مكة"),
            ["08:00"])

    def test_hour_only_times(self):
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 05:00 بتوقيت الجزائر",
            "Maintenance at 4 AM UTC"), [])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على ٥ صباحاً بتوقيت الجزائر",
            "Maintenance at 4 AM UTC"), [])
        # Invented hour-only conversion is still caught.
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 05:00 بتوقيت الجزائر",
            "Maintenance at 6 AM UTC"), ["05:00"])
        self.assertEqual(bot.unverified_numbers(
            "الصيانة على 9 مساءً",
            "الصيانة على 20:00 بتوقيت الجزائر"), ["21:00"])

    def test_invented_stat_still_caught_with_time(self):
        self.assertEqual(bot.unverified_numbers(
            "صيانة 05:00 وبوعي 100", "Maintenance 04:00 UTC"), ["100"])


class BridgeDedupTest(unittest.TestCase):
    def item(self, source, key, text, when=0):
        return {"key": key, "source": source, "id": key,
                "text": text, "poll": None, "video": False,
                "time": when}

    def test_same_post_both_sources_one_survives(self):
        text = "نزل بكج الأساطير الجديد اليوم في اللعبة مع بيليه ومولر"
        state = fresh_state()
        state["inbox"] = [
            self.item("farouktransfert", "farouktransfert/1",
                      text + "\n" + text + "\nAzzeddine Gaming"),
            self.item("fb_azzeddineGaming", "fb_azzeddineGaming/abc", text),
        ]
        dropped = bot.drop_bridge_duplicates(state)
        self.assertEqual(dropped, 1)
        self.assertEqual([i["source"] for i in state["inbox"]],
                         ["fb_azzeddineGaming"])

    def test_different_posts_both_survive(self):
        state = fresh_state()
        state["inbox"] = [
            self.item("farouktransfert", "farouktransfert/1",
                      "نزل بكج الأساطير الجديد اليوم في اللعبة مع بيليه"),
            self.item("fb_azzeddineGaming", "fb_azzeddineGaming/abc",
                      "هدية رأس السنة متوفرة الآن في صندوق البريد داخل اللعبة"),
        ]
        self.assertEqual(bot.drop_bridge_duplicates(state), 0)
        self.assertEqual(len(state["inbox"]), 2)

    def test_short_texts_not_deduped_and_later_copy_dropped(self):
        state = fresh_state()
        state["inbox"] = [
            self.item("farouktransfert", "farouktransfert/1", "قريباً"),
            self.item("fb_azzeddineGaming", "fb_azzeddineGaming/abc",
                      "قريباً"),
        ]
        self.assertEqual(bot.drop_bridge_duplicates(state), 0)
        self.assertEqual(len(state["inbox"]), 2)

        text = "تسريب بكجات قادمة خلال شهر جانفي مع أساطير جدد في اللعبة"
        state["inbox"] = [self.item("fb_azzeddineGaming",
                                     "fb_azzeddineGaming/x", text)]
        bot.drop_bridge_duplicates(state)
        state["inbox"] = [self.item("farouktransfert",
                                     "farouktransfert/9", text)]
        self.assertEqual(bot.drop_bridge_duplicates(state), 1)
        self.assertEqual(state["inbox"], [])


    def test_same_source_identical_posts_both_survive(self):
        text = "صيانة مجدولة اليوم في اللعبة مع تعويض للاعبين جميعاً"
        for source in ("fb_azzeddineGaming", "farouktransfert"):
            state = fresh_state()
            state["inbox"] = [
                self.item(source, f"{source}/a", text, when=1_000_000),
                self.item(source, f"{source}/b", text, when=1_000_100),
            ]
            self.assertEqual(bot.drop_bridge_duplicates(state), 0)
            self.assertEqual(len(state["inbox"]), 2)

    def test_cross_source_over_48h_both_survive(self):
        text = "صيانة مجدولة في اللعبة مع تعويض كوينز للاعبين جميعاً"
        state = fresh_state()
        state["inbox"] = [
            self.item("fb_azzeddineGaming", "fb_azzeddineGaming/a",
                      text, when=1_000_000),
            self.item("farouktransfert", "farouktransfert/1",
                      text, when=1_000_000 + 49 * 3600),
        ]
        self.assertEqual(bot.drop_bridge_duplicates(state), 0)
        self.assertEqual(len(state["inbox"]), 2)

    def test_different_date_or_number_both_survive(self):
        state = fresh_state()
        state["inbox"] = [
            self.item("fb_azzeddineGaming", "fb_azzeddineGaming/a",
                      "صيانة مجدولة يوم 5 جانفي في اللعبة مع تعويض",
                      when=1_000_000),
            self.item("farouktransfert", "farouktransfert/1",
                      "صيانة مجدولة يوم 12 جانفي في اللعبة مع تعويض",
                      when=1_000_100),
        ]
        self.assertEqual(bot.drop_bridge_duplicates(state), 0)
        self.assertEqual(len(state["inbox"]), 2)

    def test_true_duplicate_within_48h_still_deduped(self):
        text = "نزل بكج الأساطير الجديد اليوم في اللعبة مع بيليه ومولر"
        state = fresh_state()
        state["inbox"] = [
            self.item("fb_azzeddineGaming", "fb_azzeddineGaming/a",
                      text, when=1_000_000),
        ]
        bot.drop_bridge_duplicates(state)
        # Bridge copy arrives in a later run, 2 hours on.
        state["inbox"] = [
            self.item("farouktransfert", "farouktransfert/7",
                      text, when=1_000_000 + 2 * 3600),
        ]
        self.assertEqual(bot.drop_bridge_duplicates(state), 1)
        self.assertEqual(state["inbox"], [])
        # Same text again after the window: a new post, kept.
        state["inbox"] = [
            self.item("farouktransfert", "farouktransfert/8",
                      text, when=1_000_000 + 72 * 3600),
        ]
        self.assertEqual(bot.drop_bridge_duplicates(state), 0)
        self.assertEqual(len(state["inbox"]), 1)


class SemanticWatchdogTest(unittest.TestCase):
    def preview(self):
        def block(pid, text):
            return (
                f'<div class="tgme_widget_message" '
                f'data-post="test_channel/{pid}">'
                f'<div class="tgme_widget_message_text">{text}</div>'
                f'<time datetime="2027-01-01T10:00:00+00:00"></time></div>'
            )
        return block(20, "🔥 بكج بيليه<br>نزل بكج الأساطير اليوم") + \
            block(21, "🎁 الأساطير وصلوا<br>بكج جديد فيه بيليه الآن")

    def test_semantic_pair_alerts_once_and_skips_without_new(self):
        state = fresh_state()
        alerts = []
        gemini = mock.Mock(return_value={
            "groups": [{"keep": 20, "remove": [21], "reason": "نفس الخبر"}]})
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page",
                                  return_value=self.preview()), \
                mock.patch.object(bot, "gemini_json", gemini), \
                mock.patch.object(bot, "notify_admin",
                                  side_effect=lambda m, b=None:
                                  alerts.append(m)):
            bot.watch_duplicates(state)
            bot.watch_duplicates(state)
        self.assertEqual(len(alerts), 1)
        self.assertIn("نفس الخبر بصياغة أخرى", alerts[0])
        self.assertEqual(gemini.call_count, 1)  # no new posts -> no call
        self.assertEqual(state["dup_alerted"], ["20:21"])

    def test_gemini_failure_does_not_crash(self):
        state = fresh_state()
        with mock.patch.object(bot, "DRY_RUN", False), \
                mock.patch.object(bot, "fetch_page",
                                  return_value=self.preview()), \
                mock.patch.object(bot, "gemini_json",
                                  side_effect=RuntimeError("boom")), \
                mock.patch.object(bot, "notify_admin") as notify:
            bot.watch_duplicates(state)
        notify.assert_not_called()


class CopyByChatIdTest(unittest.TestCase):
    """Single photos/videos copy via numeric chat id, not @username."""

    def setUp(self):
        bot.CHAT_ID_CACHE.clear()
        self.addCleanup(bot.CHAT_ID_CACHE.clear)

    def run_publish(self, fake_send, **kwargs):
        with mock.patch.object(bot, "telegram_send", fake_send), \
                mock.patch.object(bot, "DRY_RUN", False):
            return bot.publish(**kwargs)

    def test_getchat_cached_and_copy_uses_numeric_id(self):
        calls = []

        def fake_send(method, data, files=None):
            calls.append((method, data))
            if method == "getChat":
                return {"ok": True, "result": {"id": -1009876543210}}
            return {"ok": True, "result": {"message_id": len(calls)}}

        for photo_id in (10, 11):
            self.assertTrue(self.run_publish(
                fake_send, text="🌟 عنوان\nنص", image=b"img",
                source="pesseraka_official", photo_ids=[photo_id]))
        methods = [m for m, _ in calls]
        self.assertEqual(methods.count("getChat"), 1)
        copies = [d for m, d in calls if m == "copyMessage"]
        self.assertEqual(len(copies), 2)
        for data in copies:
            self.assertEqual(data["from_chat_id"], -1009876543210)

    def test_getchat_failure_falls_back_to_preview_upload(self):
        calls = []

        def fake_send(method, data, files=None):
            calls.append(method)
            if method == "getChat":
                raise RuntimeError("Telegram API error: chat not found")
            return {"ok": True, "result": {"message_id": len(calls)}}

        self.assertTrue(self.run_publish(
            fake_send, text="🌟 عنوان\nنص", image=b"img",
            source="source", photo_ids=[10]))
        self.assertEqual(calls, ["getChat", "sendPhoto"])

    def test_copy_failure_falls_back_to_preview_upload(self):
        calls = []

        def fake_send(method, data, files=None):
            calls.append(method)
            if method == "getChat":
                return {"ok": True, "result": {"id": -1009876543210}}
            if method == "copyMessage":
                raise RuntimeError(
                    "Telegram API error: Bad Request: "
                    "message to copy not found")
            return {"ok": True, "result": {"message_id": len(calls)}}

        self.assertTrue(self.run_publish(
            fake_send, text="🌟 عنوان\nنص", image=b"img",
            source="source", photo_ids=[10]))
        self.assertEqual(calls, ["getChat", "copyMessage", "sendPhoto"])

    def test_video_copy_uses_numeric_id(self):
        calls = []

        def fake_send(method, data, files=None):
            calls.append((method, data))
            if method == "getChat":
                return {"ok": True, "result": {"id": -1009876543210}}
            return {"ok": True, "result": {"message_id": len(calls)}}

        self.assertTrue(self.run_publish(
            fake_send, text="🎬 عنوان\nنص", image=None,
            source="source", video_id=42,
            video_url="http://x/v.mp4"))
        self.assertEqual([m for m, _ in calls], ["getChat", "copyMessage"])
        self.assertEqual(calls[1][1]["from_chat_id"], -1009876543210)


class StateIsolationTest(unittest.TestCase):
    def test_tests_cannot_touch_real_state(self):
        # DRY_RUN defaults on in tests and STATE points at a temp file,
        # so save_state can never overwrite the repo's real state.json.
        self.assertTrue(bot.DRY_RUN)
        self.assertNotEqual(
            bot.STATE.resolve(),
            (Path(__file__).resolve().parent.parent / "state.json").resolve())
