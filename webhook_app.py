import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timezone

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
    raw = base64.b64decode(obj["content"] + "==")
    state = json.loads(raw.decode("utf-8"))
    state.setdefault("review", {})
    state.setdefault("stats", {}).setdefault("published", 0)
    return state, obj["sha"]


def write_state(state, sha, message):
    content = base64.b64encode((json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode()).decode()
    r = requests.put(GH_API, headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}, json={"message": message, "content": content, "sha": sha, "branch": GITHUB_BRANCH}, timeout=25)
    if r.status_code == 409:
        raise RuntimeError("تعارض في تحديث state.json؛ أعد المحاولة بعد لحظات.")
    r.raise_for_status()


def copy_review_item(item):
    ids = item.get("ids") or []
    if not ids:
        raise RuntimeError("Missing review message ids")
    try:
        tg("copyMessages", {"chat_id": CHANNEL, "from_chat_id": ADMIN_CHAT_ID, "message_ids": ids})
    except Exception:
        # Keep album support: fallback copies every message in the group.
        for mid in ids:
            tg("copyMessage", {"chat_id": CHANNEL, "from_chat_id": ADMIN_CHAT_ID, "message_id": mid})


def edit_status(message_id, text):
    if message_id:
        tg("editMessageText", {"chat_id": ADMIN_CHAT_ID, "message_id": message_id, "text": text, "reply_markup": {"inline_keyboard": []}})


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

        if not sep or action not in ("ok", "no", "rw"):
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "قرار غير صالح."})
            return {"ok": True}

        # A small bounded retry handles a simultaneous scheduled GitHub update.
        last_error = None
        for attempt in range(4):
            state, sha = read_state()
            item = state["review"].get(key)
            if not item:
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "هذا الطلب غير موجود أو تمت معالجته."})
                return {"ok": True}

            message_id = message.get("message_id")
            if action == "no":
                state["review"].pop(key, None)
                write_state(state, sha, f"Reject review {key}")
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم رفض المنشور."})
                edit_status(message_id, "❌ تم رفض المنشور.")
                return {"ok": True}

            if action == "rw":
                item["rewrite"] = True
                write_state(state, sha, f"Rewrite review {key}")
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "نعاود نصيغو."})
                edit_status(message_id, "✍️ راح توصلك صياغة جديدة خلال 30 دقيقة تقريباً.")
                return {"ok": True}

            try:
                copy_review_item(item)
            except Exception as exc:
                # Preserve the item so the scheduled bot can retry later.
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تعذّر النشر حالياً، سيُعاد المحاولة لاحقاً."})
                edit_status(message_id, "🟠 تمت الموافقة، لكن تعذّر النشر حالياً. سيحاول البوت مجدداً.")
                return {"ok": True, "publish_error": str(exc)[:300]}

            state["stats"]["published"] = state["stats"].get("published", 0) + 1
            state["review"].pop(key, None)
            try:
                write_state(state, sha, f"Publish approved review {key}")
            except Exception as exc:
                # Avoid silently duplicating a successful Telegram publication.
                app.logger.exception("Published but state commit failed")
                tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم النشر، لكن تعذّر تحديث السجل. أبلغ المطوّر."})
                edit_status(message_id, "✅ تم النشر في القناة. ⚠️ تعذّر تحديث سجل البوت تلقائياً.")
                return {"ok": True}
            tg("answerCallbackQuery", {"callback_query_id": query["id"], "text": "تم النشر بنجاح."})
            edit_status(message_id, "✅ تم نشر المنشور في القناة.")
            return {"ok": True}
        if last_error:
            raise last_error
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
    if data.get("secret") != WEBHOOK_SECRET:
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
