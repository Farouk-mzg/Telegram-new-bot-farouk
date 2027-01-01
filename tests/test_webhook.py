"""Webhook tests with mocks only: no network, no secrets."""
import base64
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("BOT_TOKEN", "test-token")
os.environ.setdefault("CHANNEL", "@test_channel")
os.environ.setdefault("ADMIN_CHAT_ID", "123")
os.environ.setdefault("WEBHOOK_SECRET", "test-secret")
os.environ.setdefault("GITHUB_TOKEN", "test-gh")
os.environ.setdefault("GITHUB_REPOSITORY", "owner/repo")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import webhook_app as wh  # noqa: E402


class ReadStateTest(unittest.TestCase):
    def test_base64_padding_and_defaults(self):
        payload = json.dumps({"review": {}}).encode()
        encoded = base64.b64encode(payload).decode().rstrip("=")
        response = mock.Mock()
        response.json.return_value = {"content": encoded, "sha": "abc"}
        response.raise_for_status.return_value = None
        with mock.patch.object(wh.requests, "get", return_value=response):
            state, sha = wh.read_state()
        self.assertEqual(sha, "abc")
        self.assertEqual(state["published"], [])
        self.assertEqual(state["stats"]["published"], 0)


class MutateStateTest(unittest.TestCase):
    def test_retries_on_conflict(self):
        states = [({"review": {"1": {}}}, "sha1"),
                  ({"review": {"1": {}}}, "sha2")]
        writes = [wh.StateConflict("conflict"), None]

        def fake_write(state, sha, message):
            outcome = writes.pop(0)
            if outcome:
                raise outcome

        with mock.patch.object(wh, "read_state", side_effect=states), \
                mock.patch.object(wh, "write_state", side_effect=fake_write):
            result = wh.mutate_state(
                lambda st: st["review"].pop("1") is not None, "test")
        self.assertTrue(result)

    def test_abort_does_not_write(self):
        with mock.patch.object(
                wh, "read_state", return_value=({"review": {}}, "sha")), \
                mock.patch.object(wh, "write_state") as write_mock:
            result = wh.mutate_state(lambda st: False, "test")
        self.assertFalse(result)
        write_mock.assert_not_called()


class CopyReviewItemTest(unittest.TestCase):
    def test_reports_caption_message(self):
        sent = [{"message_id": 50, "caption": "نص"},
                {"message_id": 51, "photo": []}]
        with mock.patch.object(wh, "tg", return_value=sent):
            ids, text_msg, kind = wh.copy_review_item({"ids": [5, 6]})
        self.assertEqual(ids, [50, 51])
        self.assertEqual((text_msg, kind), (50, "caption"))


if __name__ == "__main__":
    unittest.main()


class MarkPublishedTest(unittest.TestCase):
    def test_writes_published_ids_keeping_item(self):
        saved = {}

        def fake_read():
            return {"review": {"5": {"approved": True,
                                     "publishing_at": 123}}}, "sha"

        def fake_write(state, sha, message):
            saved.update(state)

        with mock.patch.object(wh, "read_state", side_effect=fake_read), \
                mock.patch.object(wh, "write_state", side_effect=fake_write):
            result = wh.mark_published("5", [50, 51])
        self.assertTrue(result)
        self.assertEqual(saved["review"]["5"]["published_ids"], [50, 51])
        self.assertIn("5", saved["review"])  # not popped yet

    def test_clear_publishing(self):
        saved = {}

        def fake_read():
            return {"review": {"5": {"approved": True,
                                     "publishing_at": 123}}}, "sha"

        def fake_write(state, sha, message):
            saved.update(state)

        with mock.patch.object(wh, "read_state", side_effect=fake_read), \
                mock.patch.object(wh, "write_state", side_effect=fake_write):
            wh.clear_publishing("5")
        self.assertNotIn("publishing_at", saved["review"]["5"])
        self.assertTrue(saved["review"]["5"]["approved"])


class DuplicateButtonTest(unittest.TestCase):
    """Watchdog delete/keep buttons, tg fully mocked."""

    def press(self, data, user_id=123, chat_id=123, tg_side_effect=None):
        calls = []

        def fake_tg(method, payload):
            calls.append((method, payload))
            if tg_side_effect:
                return tg_side_effect(method, payload)
            return True

        update = {"callback_query": {
            "id": "cb1", "data": data,
            "from": {"id": user_id},
            "message": {"message_id": 999,
                        "chat": {"id": chat_id, "type": "private"}},
        }}
        with mock.patch.object(wh, "tg", side_effect=fake_tg):
            response = wh.app.test_client().post(
                "/telegram/webhook", json=update,
                headers={"X-Telegram-Bot-Api-Secret-Token": "test-secret"})
        self.assertEqual(response.status_code, 200)
        return calls

    def test_delete_button_deletes_newer_and_confirms(self):
        calls = self.press("dupdel:138:143")
        self.assertIn(("deleteMessage",
                       {"chat_id": "@test_channel", "message_id": 143}),
                      calls)
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertIn("تحذف المنشور 143", edits[0]["text"])
        self.assertEqual(edits[0]["reply_markup"],
                         {"inline_keyboard": []})
        self.assertTrue(any(m == "answerCallbackQuery"
                            for m, _ in calls))

    def test_keep_button_edits_without_deleting(self):
        calls = self.press("dupkeep:138:143")
        self.assertFalse(any(m == "deleteMessage" for m, _ in calls))
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertIn("خليتهم في زوج", edits[0]["text"])
        self.assertEqual(edits[0]["reply_markup"],
                         {"inline_keyboard": []})

    def test_non_admin_cannot_delete(self):
        calls = self.press("dupdel:138:143", user_id=999, chat_id=999)
        self.assertFalse(any(m == "deleteMessage" for m, _ in calls))
        answers = [p for m, p in calls if m == "answerCallbackQuery"]
        self.assertIn("غير مصرح", answers[0]["text"])

    def test_delete_failure_keeps_keep_button(self):
        def fail_delete(method, payload):
            if method == "deleteMessage":
                raise RuntimeError("message to delete not found")
            return True

        calls = self.press("dupdel:138:143", tg_side_effect=fail_delete)
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertIn("ما قدرتش نحذف المنشور 143", edits[0]["text"])
        self.assertIn("message to delete not found", edits[0]["text"])
        keyboard = edits[0]["reply_markup"]["inline_keyboard"]
        self.assertEqual(
            [(b["text"], b["callback_data"]) for b in keyboard[0]],
            [("✅ خليهم", "dupkeep:138:143")])
