import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, abort, request

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHANNEL = os.environ["CHANNEL"].strip()
ADMIN_CHAT_ID = os.environ["ADMIN_CHAT_ID"].strip()
ADMIN_USER_IDS = {x.strip() for x in os.environ.get("ADMIN_USER_IDS", "").split(",") if x.strip()}
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"].strip()
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"].strip()
GITHUB_REPOSITORY = os.environ["GITHUB_REPOSITORY"].strip()  # owner/repo
STATE_PATH = os.environ.get("STATE_PATH", "state.json").strip()
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "main").strip()
PUBLIC_WEBHOOK_URL = (os.environ.get("PUBLIC_WEBHOOK_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
GH_API = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/{STATE_PATH}"
app = Flask(__name__)


def tg(method, payload):
    r = requests.post(f"{API}/{method}", json=payload, timeout=25)
    data = r.json()
    if not r.ok or not data.get("ok"):
        raise RuntimeError(data.get("description", f"Telegram HTTP {r.status_code}"))
    return data["result"]


def read_state():
    r = requests.get(GH_API, headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}, params={"ref": GITHUB_BRANCH}, timeout=25)
    r.raise_for_status()
    obj = r.json()
    content = "".join(obj["content"].split())
    content += "=" * (-len(content) % 4)
    raw = base64.b64decode(content)
    state = json.loads(raw.decode("utf-8"))
    state.setdefault("review", {})
    state.setdefault("published", [])
    state.setdefault("recent", [])
    state.setdefault("day", {})
    state.setdefault("stats", {}).setdefault("published", 0)
    return state, obj["sha"]


class StateConflict(RuntimeError):
    """state.json changed on GitHub since we read it; safe to retry."""


def write_state(state, sha, message):
    content = base64.b64encode((json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode()).decode()
    r = requests.put(GH_API, headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}, json={"message": message, "content": content, "sha": sha, "branch": GITHUB_BRANCH}, timeout=25)
    if r.status_code == 409:
        raise StateConflict("state.json conflict")
    r.raise_for_status()


def mutate_state(fn, message):
    """Apply fn(state) and save, retrying on concurrent state writes.

    fn returns False to abort without saving; any other value is
    returned to the caller after a successful save.
    """
    for _ in range(4):
        state, sha = read_state()
        result = fn(state)
        if result is False:
            return False
        try:
            write_state(state, sha, message)
            return result
        except StateConflict:
            continue
    raise StateConflict("state.json kept changing; try again")


def record_published(state, msg, kind, text, topic=""):
    if msg:
        state["published"] = (state.get("published", []) + [{
            "msg": msg, "kind": kind, "text": text,
        }])[-60:]
    state["recent"] = (state.get("recent", []) + [text[:300]])[-60:]
    algiers = timezone(timedelta(hours=1))
    day = state.get("day", {})
    if day.get("date") == datetime.now(algiers).strftime("%Y-%m-%d"):
        day["count"] = day.get("count", 0) + 1
        if topic:
            day["last_topic"] = topic.strip().lower()


def mark_published(key, sent_ids):
    """Write published_ids into the review item (kept, not popped).

    This is the record the scheduled bot checks before republishing,
    so it must land even if the final cleanup write fails.
    """
    def mark(state):
        item = state["review"].get(key)
        if not item:
            return False
        item["published_ids"] = sent_ids
        return True
    return mutate_state(mark, f"Mark published review {key}")


def clear_publishing(key):
    def clear(state):
        item = state["review"].get(key)
        if not item:
            return False
        item.pop("publishing_at", None)
        return True
    return mutate_state(clear, f"Clear publishing review {key}")


def copy_review_item(item):
    """Copy an approved review post; return (ids, text_id, kind)."""
    ids = item.get("ids") or []
    if not ids:
        raise RuntimeError("Missing review message ids")
    try:
        sent = tg("copyMessages", {"chat_id": CHANNEL, "from_chat_id": ADMIN_CHAT_ID, "message_ids": ids})
    except Exception:
        # Keep album support: fallback copies every message in the group.
        sent = [tg("copyMessage", {"chat_id": CHANNEL, "from_chat_id": ADMIN_CHAT_ID, "message_id": mid}) for mid in ids]

    sent_ids = [m["message_id"] for m in sent if isinstance(m, dict) and m.get("message_id")]
    text_msg, kind = None, "text"
    for message in sent:
        if not isinstance(message, dict):
            continue
        if message.get("caption"):
            text_msg, kind = message["message_id"], "caption"
            break
        if message.get("text"):
            text_msg, kind = message["message_id"], "text"
            break
    return sent_ids, text_msg, kind


def edit_status(message_id, text, buttons=None):
    if message_id:
        tg("editMessageText", {"chat_id": ADMIN_CHAT_ID, "message_id": message_id, "text": text, "reply_markup": {"inline_keyboard": buttons or []}})


def allowed(query, message):
    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))
    user_id = str(query.get("from", {}).get("id", ""))
    private_admin = chat.get("type") == "private" and chat_id == ADMIN_CHAT_ID and user_id == ADMIN_CHAT_ID
    group_admin = chat_id == ADMIN_CHAT_ID and user_id in ADMIN_USER_IDS
    return private_admin or group_admin


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/telegram/webhook")
def telegram_webhook():
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(supplied, WEBHOOK_SECRET):
        abort(403)
    update = request.get_json(silent=True) or {}
    query = update.get("callback_query")
    if not query:
        return {"ok": True}

    message = query.get("message", {})
    try:
        if not allowed(query, message):
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "غير مصرح لك باتخاذ هذا القرار.", "show_alert": True})
            return {"ok": True}

        action, sep, key = query.get("data", "").partition(":")
        if sep and action == "keep":
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "خليناه."})
            edit_status(message.get("message_id"), "👍 خليت المنشور.")
            return {"ok": True}

        if sep and action == "del":
            # Duplicate removal: "del:<first message id>:<how many>".
            first, _, count = key.partition(":")
            for mid in range(int(first), int(first) + min(int(count), 10)):
                tg("deleteMessage", {"chat_id": CHANNEL, "message_id": mid})
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم الحذف."})
            edit_status(message.get("message_id"), "🗑 تم حذف المكرر.")
            return {"ok": True}

        if sep and action in ("dupdel", "dupkeep"):
            # Duplicate watchdog buttons: "dupdel:<older>:<newer>" deletes
            # the newer post; "dupkeep:<older>:<newer>" keeps both. The
            # older id rides along so a failed delete can still offer
            # the keep button. Admin check above already ran.
            older, _, newer = key.partition(":")
            if not (older.isdigit() and newer.isdigit()):
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "قرار غير صالح."})
                return {"ok": True}
            if action == "dupkeep":
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "خليناهم."})
                edit_status(message.get("message_id"),
                            f"✅ خليتهم في زوج: {older} و {newer}.")
                return {"ok": True}
            try:
                tg("deleteMessage", {"chat_id": CHANNEL,
                                     "message_id": int(newer)})
            except Exception as exc:
                # Already gone, too old, or no permission: say why,
                # drop the delete button, keep the keep button.
                reason = str(exc)[:200]
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": f"ما قدرتش نحذف: {reason}", "show_alert": True})
                edit_status(
                    message.get("message_id"),
                    f"⚠️ ما قدرتش نحذف المنشور {newer}: {reason}\n"
                    "تقدر تحذفو بيدك من القناة ولا تخليهم في زوج.",
                    [[{"text": "✅ خليهم",
                       "callback_data": f"dupkeep:{older}:{newer}"}]])
                return {"ok": True}
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم الحذف."})
            edit_status(message.get("message_id"),
                        f"🗑 تحذف المنشور {newer}.")
            return {"ok": True}

        if not sep or action not in ("ok", "no", "rw"):
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "قرار غير صالح."})
            return {"ok": True}

        message_id = message.get("message_id")

        if action == "no":
            def reject(state):
                if key not in state["review"]:
                    return False
                state["review"].pop(key)
                return True
            if mutate_state(reject, f"Reject review {key}") is False:
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "هذا الطلب غير موجود أو تمت معالجته."})
                return {"ok": True}
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم رفض المنشور."})
            edit_status(message_id, "❌ تم رفض المنشور.")
            return {"ok": True}

        if action == "rw":
            def rewrite(state):
                item = state["review"].get(key)
                if not item:
                    return False
                item["rewrite"] = True
                return True
            if mutate_state(rewrite, f"Rewrite review {key}") is False:
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "هذا الطلب غير موجود أو تمت معالجته."})
                return {"ok": True}
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "نعاود نصيغو."})
            edit_status(message_id, "✍️ راح توصلك صياغة جديدة خلال 30 دقيقة تقريباً.")
            return {"ok": True}

        # action == "ok": mark approved first (retry-safe), publish,
        # then record the published ids so nothing can publish twice.
        def approve(state):
            item = state["review"].get(key)
            if not item:
                return False
            item["approved"] = True
            # Stamp before copying: if we publish and then fail to save
            # state, the bot sees this and checks the channel instead
            # of publishing a duplicate.
            item.setdefault("publishing_at", time.time())
            return dict(item)

        item = mutate_state(approve, f"Approve review {key}")
        if item is False:
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "هذا الطلب غير موجود أو تمت معالجته."})
            return {"ok": True}

        if item.get("published_ids"):
            mutate_state(lambda state: state["review"].pop(key, None) is not None,
                         f"Clean published review {key}")
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "هذا المنشور منشور من قبل."})
            edit_status(message_id, "✅ تم نشر المنشور في القناة.")
            return {"ok": True}

        try:
            sent_ids, text_msg, kind = copy_review_item(item)
        except Exception as exc:
            # Nothing was published: clear the stamp so the scheduled
            # bot can retry. Approved flag stays set.
            try:
                clear_publishing(key)
            except Exception:
                app.logger.exception("Could not clear publishing stamp")
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تعذّر النشر حالياً، سيُعاد المحاولة لاحقاً."})
            edit_status(message_id, "🟠 تمت الموافقة، لكن تعذّر النشر حالياً. سيحاول البوت مجدداً.")
            return {"ok": True, "publish_error": str(exc)[:300]}

        try:
            mark_published(key, sent_ids)
        except Exception:
            # published_ids could not be saved, but publishing_at is
            # already in state, so the bot will verify the channel
            # before any retry instead of duplicating the post.
            app.logger.exception("Published but published_ids save failed")

        def finish(state):
            current = state["review"].pop(key, None)
            if current is None:
                return True
            state["stats"]["published"] = state["stats"].get("published", 0) + 1
            record_published(state, text_msg, kind,
                             current.get("text", ""), current.get("topic", ""))
            if current.get("poll"):
                day = state.get("day", {})
                day["polls"] = day.get("polls", 0) + 1
            return True

        try:
            mutate_state(finish, f"Publish approved review {key}")
        except Exception:
            app.logger.exception("Published but state commit failed")
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم النشر، لكن تعذّر تحديث السجل. أبلغ المطوّر."})
            edit_status(message_id, "✅ تم النشر في القناة. ⚠️ تعذّر تحديث سجل البوت تلقائياً.")
            return {"ok": True}

        tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم النشر بنجاح."})
        edit_status(message_id, "✅ تم نشر المنشور في القناة.")
        return {"ok": True}
    except Exception as exc:
        app.logger.exception("Webhook callback failed")
        # Telegram should receive 200 to avoid an uncontrolled retry storm;
        # the admin gets a clear failure alert when possible.
        try:
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "وقع خطأ أثناء المعالجة. جرّب مرة أخرى.", "show_alert": True})
        except Exception:
            pass
    return {"ok": True}


@app.post("/setup-webhook")
def setup_webhook():
    # Protect this endpoint with the same secret in the request body.
    data = request.get_json(silent=True) or {}
    if not hmac.compare_digest(str(data.get("secret", "")), WEBHOOK_SECRET):
        abort(403)
    result = tg("setWebhook", {"url": PUBLIC_WEBHOOK_URL + "/telegram/webhook", "secret_token": WEBHOOK_SECRET, "allowed_updates": ["callback_query"], "drop_pending_updates": False})
    return {"ok": bool(result), "webhook": PUBLIC_WEBHOOK_URL + "/telegram/webhook"}


if __name__ == "__main__":
    from waitress import serve

    if not PUBLIC_WEBHOOK_URL:
        raise RuntimeError("Render URL is missing.")

    tg("setWebhook", {
        "url": PUBLIC_WEBHOOK_URL + "/telegram/webhook",
        "secret_token": WEBHOOK_SECRET,
        "allowed_updates": ["callback_query"],
        "drop_pending_updates": False,
    })

    serve(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
