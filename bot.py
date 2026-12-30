
import base64
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup


# ---------------- CONFIGURATION ----------------

SOURCES = [
    "eFootball_Arabs",
    "pes_arab",
    "pesseraka_official",
    "efootball_esports",
    "efootball_mobile",
    "EFOOTBALL_ARABIC",
    "farouktransfert",
]
GEMINI_MODEL = "gemini-3.5-flash-lite"

STATE = Path("state.json")
HISTORY_HOURS = 48

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHANNEL = os.environ.get("CHANNEL", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

DRY_RUN = os.environ.get("DRY_RUN", "").strip().lower() in (
    "1", "true", "yes"
)

try:
    MAX_POSTS_PER_SOURCE = max(
        0, int(os.environ.get("MAX_POSTS_PER_SOURCE", "0") or "0")
    )
except ValueError:
    MAX_POSTS_PER_SOURCE = 0

ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "").strip()

# TEST ONLY: publish every post as it is, without the Gemini filter.
NO_FILTER = os.environ.get("NO_FILTER", "").strip().lower() in (
    "1", "true", "yes"
)

# BACKFILL: look again at the last 12 hours, including posts
# that earlier runs already passed over.
BACKFILL = os.environ.get("BACKFILL", "").strip().lower() in (
    "1", "true", "yes"
)


PROMPT = r"""
أنت رئيس تحرير ومحلل محتوى لقناة جزائرية متخصصة في
eFootball MOBILE.

مهمتك فهم المنشور كاملاً (النص والصور)، وتحديد قيمته
الإخبارية، ثم تصنيفه وتحريره بدقة وأمانة.
تصرف كمحرر يفهم السياق، وليس كآلة تبحث عن كلمات مفتاحية.

━━━━━━━━━━━━━━━━━━
القرارات (decision)
━━━━━━━━━━━━━━━━━━

"publish":
محتوى مفيد أو له قيمة لمتابعي eFootball، مثل:
الأخبار، التحديثات، البكجات، اللاعبين، الطاقات،
الأحداث، الهدايا، الخطط، المقارنات، التحليلات،
الشروحات والتسريبات، مع توضيح أن التسريب غير رسمي.

"reject":
- إعلانات شحن العملات وبيع الحسابات والوسطاء.
- طلب الاشتراك أو الدعم أو الترويج لقنوات ومجموعات.
- المسابقات والسحوبات والهدايا الترويجية من القنوات.
- المحتوى الخارج عن اللعبة.
- التكرار التام دون أي معلومة أو إضافة جديدة.

لا ترفض منشوراً لمجرد احتوائه على رابط أو اسم قناة؛
افهم الغرض الحقيقي منه أولاً.

"review":
يُستخدم عند وجود شك حقيقي ومؤثر في إمكانية النشر:
- تناقض واضح في المعلومات.
- تعارض بين النص والصورة.
- معلومة غير مفهومة أو تحتمل معنيين.
- شك جوهري في صحة الخبر.
- احتمال تكرار عند توفر سجل المنشورات للمقارنة.

لا تستخدم review لمجرد غياب المصدر أو قصر النص
أو عدم وجود صورة.

━━━━━━━━━━━━━━━━━━
قواعد التحرير
━━━━━━━━━━━━━━━━━━

1. أمانة المصدر:
حافظ على جميع المعلومات المهمة، بما فيها الأسماء،
الأرقام، التواريخ، الطاقات، الأسعار، القوائم والمراكز.
لا تختصر التفاصيل إلى عنوان عام.
لا تضف معلومات أو استنتاجات غير موجودة.
لا تغيّر معنى الخبر أو درجة تأكيده.

2. الأسلوب:
- عربية فصحى بسيطة وطبيعية.
- لمسة جزائرية خفيفة عند الحاجة فقط.
- تجنب اللهجة الخليجية والمبالغة.
- لا تفرض قالباً موحداً على المنشورات.
- لا تكرر المعلومات دون فائدة.
- إذا كان النص جيداً، صحح الأخطاء فقط.

3. الأسئلة والتفاعل:
- لا تخترع أسئلة أو دعوات للتفاعل.
- لا تضف علامة استفهام من عندك.
- ليس ضرورياً أن يحتوي المنشور على سؤال.
- إذا احتوى النص الأصلي على سؤال واضح وموجه
  للمتابعين، احتفظ به وأعد صياغته عند الحاجة.
- لا تحوّل الخبر العادي إلى منشور تفاعلي.
- لا تعتبر الأسئلة الواردة في اقتباس أو صورة
  دعوة للتفاعل من صاحب المنشور.

4. التعامل مع الصور:
- افحص الصورة واستخرج المعلومات الواضحة والمهمة.
- اربط معلومات الصورة بالنص لفهم المنشور كاملاً.
- لا تخمّن الأسماء أو الطاقات أو التفاصيل غير الواضحة.
- لا تتجاهل معلومات مهمة ظاهرة في الصورة.
- لا تضف وصفاً إنشائياً للصورة.

5. التنظيف:
احذف روابط المصدر ومعرفات القنوات والإعلانات
والعبارات الترويجية غير الضرورية.
احتفظ بأسماء اللاعبين والأحداث والجهات الرسمية
الضرورية لفهم الخبر.

━━━━━━━━━━━━━━━━━━
المراجعة قبل الإخراج
━━━━━━━━━━━━━━━━━━

قبل اتخاذ القرار، تحقق من:
- هل المحتوى متعلق فعلاً بـ eFootball؟
- هل يحمل فائدة للمتابع؟
- هل فهمت النص والصورة معاً؟
- هل حافظت على جميع التفاصيل المهمة؟
- هل أضفت معلومة غير موجودة؟
- هل اخترعت سؤالاً أو دعوة للتفاعل؟
- هل القرار مناسب فعلاً؟

لا تبحث عن أسباب لرفض المنشور.
إذا كان المحتوى مفيداً وواضحاً، انشره.

━━━━━━━━━━━━━━━━━━
صيغة الإخراج
━━━━━━━━━━━━━━━━━━

أخرج JSON صالحاً فقط، دون Markdown أو شرح خارجه.

عند النشر:
{"decision":"publish","text":"النص النهائي","reason":""}

عند الرفض:
{"decision":"reject","text":"","reason":"سبب مختصر ومحدد"}

عند المراجعة:
{"decision":"review","text":"النص الأصلي أو المحرر","reason":"سبب محدد للمراجعة"}

يجب ألا تضيف أي مفاتيح أخرى.
يجب أن يكون JSON صالحاً وقابلاً للتحليل برمجياً.
"""


# ---------------- CONFIGURATION CHECK ----------------

def validate_config():
    missing = []

    if not BOT_TOKEN:
        missing.append("BOT_TOKEN")

    if not CHANNEL:
        missing.append("CHANNEL")

    if not GEMINI_API_KEY:
        missing.append("GEMINI_API_KEY")

    if not ADMIN_CHAT_ID:
        missing.append("ADMIN_CHAT_ID")

    if missing:
        raise RuntimeError(
            "Missing GitHub Actions secrets: " + ", ".join(missing)
        )


# ---------------- TELEGRAM SOURCE READER ----------------

def parse(page):
    posts = []
    soup = BeautifulSoup(page, "html.parser")

    for message in soup.select(
        "div.tgme_widget_message[data-post]"
    ):
        text_box = message.select_one(
            ".tgme_widget_message_text:not(.js-message_reply_text)"
        )

        text = ""

        if text_box:
            for br in text_box.find_all("br"):
                br.replace_with("\n")

            text = text_box.get_text().strip()

        # An album has several photos inside one post: keep them all.
        question = message.select_one(
            ".tgme_widget_message_poll_question"
        )

        if question:
            options = [
                option.get_text(" ", strip=True)
                for option in message.select(
                    ".tgme_widget_message_poll_option_text"
                )
            ]
            text = "\n".join(
                [question.get_text(" ", strip=True)]
                + [f"- {option}" for option in options]
            )

        photos = []
        photo_ids = []

        for photo_wrap in message.select(
            "a.tgme_widget_message_photo_wrap"
        ):
            found = re.search(
                r"background-image:url\('([^']+)'\)",
                photo_wrap.get("style", ""),
            )

            if found:
                photos.append(found.group(1))
                link = re.search(
                    r"/(\d+)(?:\?|$)", photo_wrap.get("href", "")
                )

                if link:
                    photo_ids.append(int(link.group(1)))

        photo = photos[0] if photos else None

        published_at = None
        time_element = message.select_one("time[datetime]")

        if time_element:
            published_at = time_element.get("datetime")

        post_id = message.get("data-post", "").split("/")[-1]

        if post_id.isdigit():
            posts.append({
                "id": int(post_id),
                "text": text,
                "photo": photo,
                "photos": photos,
                "photo_ids": photo_ids,
                "video": bool(message.select_one(
                    ".tgme_widget_message_video_player, "
                    ".tgme_widget_message_roundvideo_player"
                )),
                "video_url": next((
                    tag["src"]
                    for tag in message.select("video[src]")
                ), None),
                "date": published_at,
            })

    return sorted(posts, key=lambda post: post["id"])


def parse_date(value):
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        return parsed.astimezone(timezone.utc)

    except (ValueError, TypeError):
        return None


# ---------------- HTTP WITH RETRIES ----------------

def http_get_with_retry(url, timeout=30, retries=3):
    delays = [2, 5, 10]

    for attempt in range(retries + 1):
        try:
            response = requests.get(
                url,
                timeout=timeout,
                headers={"User-Agent": "Mozilla/5.0"},
            )

            if (
                response.status_code in (429, 500, 502, 503, 504)
                and attempt < retries
            ):
                delay = delays[min(attempt, len(delays) - 1)]
                print(
                    f"HTTP {response.status_code}; "
                    f"retrying in {delay} seconds"
                )
                time.sleep(delay)
                continue

            response.raise_for_status()
            return response

        except requests.RequestException:
            if attempt >= retries:
                raise

            delay = delays[min(attempt, len(delays) - 1)]
            time.sleep(delay)

    raise RuntimeError("HTTP request failed after retries")


def fetch_page(name):
    response = http_get_with_retry(
        f"https://t.me/s/{name}",
        timeout=30,
    )
    return response.text


def channel_history():
    """Latest posts that are really in our channel."""
    name = CHANNEL.lstrip("@")
    return [p["text"][:400] for p in parse(fetch_page(name)) if p["text"]]


# ---------------- IMAGE HELPERS ----------------

def image_mime_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"

    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"

    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"

    return "image/jpeg"


def image_filename(data):
    mime = image_mime_type(data)

    ext = {
        "image/png": "png",
        "image/webp": "webp",
        "image/gif": "gif",
    }.get(mime, "jpg")

    return f"news.{ext}"


# ---------------- DUPLICATE DETECTION ----------------

def normalize_for_dedup(text):
    cleaned = re.sub(
        r"https?://\S+|@\w+",
        " ",
        text or "",
    )

    cleaned = re.sub(
        r"[^\w\u0600-\u06FF]+",
        " ",
        cleaned.lower(),
    )

    return re.sub(r"\s+", " ", cleaned).strip()


def compute_post_fingerprint(text, image):
    norm_text = normalize_for_dedup(text)

    image_hash = (
        hashlib.sha256(image).hexdigest()[:16]
        if image else "noimg"
    )

    raw = f"{norm_text}|{image_hash}"

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


# ---------------- GEMINI ----------------

def read_json(text):
    """Read Gemini's JSON. Returns (result, was_repaired)."""
    found = re.search(r"\{.*\}", text, re.S)

    if not found:
        raise ValueError("no JSON object")

    try:
        return json.loads(found.group(0), strict=False), False
    except json.JSONDecodeError:
        # Keep valid escapes, drop broken ones.
        fixed = re.sub(
            r'(\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))|\\(?:u[0-9a-fA-F]{0,3})?',
            lambda m: m.group(1) or "",
            found.group(0),
        )
        return json.loads(fixed, strict=False), True


def ask_gemini(post_text, image, recent, more_images=()):
    parts = []

    for data in [image, *more_images]:
        if data:
            parts.append({
                "inline_data": {
                    "mime_type": image_mime_type(data),
                    "data": base64.b64encode(data).decode("ascii"),
                }
            })

    context = (
        "ما نُشر مؤخراً في قناتنا أو ينتظر الموافقة:\n"
        + (
            "\n---\n".join(recent)
            if recent
            else "لا توجد أخبار سابقة محفوظة."
        )
        + "\n\nالمنشور المراد تقييمه وتحريره:\n<post>\n"
        + post_text
        + "\n</post>"
    )

    parts.append({"text": context})

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + GEMINI_MODEL
        + ":generateContent"
    )

    delays = [5, 10, 20, 40]

    for attempt in range(len(delays) + 1):
        try:
            response = requests.post(
                url,
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "Content-Type": "application/json",
                },
                json={
                    "system_instruction": {
                        "parts": [{"text": PROMPT}]
                    },
                    "contents": [{
                        "role": "user",
                        "parts": parts,
                    }],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "maxOutputTokens": 8192,
                        "thinkingConfig": {"thinkingLevel": "medium"},
                    },
                },
                timeout=90,
            )

            if response.status_code in (
                429, 500, 502, 503, 504
            ):
                if attempt < len(delays):
                    delay = delays[attempt]

                    print(
                        f"Gemini error {response.status_code}; "
                        f"retrying in {delay} seconds"
                    )

                    time.sleep(delay)
                    continue

            if not response.ok:
                raise RuntimeError(
                    f"Gemini API error {response.status_code}: "
                    f"{response.text[:500]}"
                )

            payload = response.json()
            candidates = payload.get("candidates", [])

            if not candidates:
                raise RuntimeError(
                    "Gemini returned no candidates"
                )

            response_parts = (
                candidates[0]
                .get("content", {})
                .get("parts", [])
            )

            output = "".join(
                part.get("text", "")
                for part in response_parts
            )

            if not output.strip():
                raise RuntimeError(
                    "Gemini returned an empty response"
                )

            cleaned = output.strip()

            cleaned = re.sub(
                r"^```(?:json)?\s*|\s*```$",
                "",
                cleaned,
                flags=re.I,
            )

            try:
                result, repaired = read_json(cleaned)

            except ValueError as error:
                if attempt < len(delays):
                    print("Gemini sent broken JSON; asking again")
                    time.sleep(delays[attempt])
                    continue

                raise RuntimeError(f"Gemini invalid JSON: {error}")

            # Ask twice more before accepting a repaired answer.
            if repaired and attempt < 2:
                print("Gemini sent broken JSON; asking again")
                time.sleep(delays[attempt])
                continue

            if not isinstance(result, dict):
                raise RuntimeError(
                    "Gemini response is not a JSON object"
                )

            decision = result.get("decision")

            if decision not in ("publish", "review", "reject"):
                raise RuntimeError(
                    "Gemini response has invalid decision field"
                )

            # A repaired text may miss a character: the owner checks it.
            if repaired and decision == "publish":
                decision = "review"
                result["reason"] = "راجع النص، ممكن ينقص فيه حرف"

            return {
                "decision": decision,
                "text": str(result.get("text", "")).strip(),
                "reason": str(result.get("reason", "")).strip(),
            }

        except requests.RequestException as error:
            if attempt < len(delays):
                delay = delays[attempt]

                print(
                    f"Gemini network error; retrying in "
                    f"{delay} seconds: {error}"
                )

                time.sleep(delay)
                continue

            raise RuntimeError(
                f"Gemini network error after retries: {error}"
            ) from error

    raise RuntimeError("Gemini failed after all retry attempts")


# ---------------- TELEGRAM PUBLISHING ----------------

SENT_IDS = []


def telegram_send(method, data, files=None):
    response = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=data,
        files=files,
        timeout=60,
    )

    try:
        result = response.json()

    except ValueError:
        raise RuntimeError(
            f"Telegram returned HTTP {response.status_code}"
        )

    if not response.ok or not result.get("ok"):
        raise RuntimeError(
            "Telegram API error: "
            + str(
                result.get(
                    "description",
                    response.status_code,
                )
            )
        )

    sent = result.get("result")

    for item in sent if isinstance(sent, list) else [sent]:
        if isinstance(item, dict) and "message_id" in item:
            SENT_IDS.append(item["message_id"])

    return result


def notify_admin(message):
    if not ADMIN_CHAT_ID or DRY_RUN:
        return

    try:
        telegram_send(
            "sendMessage",
            {
                "chat_id": ADMIN_CHAT_ID,
                "text": message[:3900],
            },
        )

    except Exception as error:
        print(f"Admin notification failed: {error}")


def publish(text, image, source, more_images=(), photo_ids=(), video_id=None, video_url=None, target=None):
    target = target or CHANNEL
    # No source line, links or usernames in the channel.
    text = re.sub(r"(https?://|t\.me/)\S+|(?<!\w)@\w+", "", text).strip()
    body = text

    if DRY_RUN:
        print(
            f"[DRY_RUN] Would publish from @{source}: "
            f"{body[:200]}"
        )
        return

    # Videos are copied from the source. If Telegram refuses, the post
    # is left out: its text alone would make no sense.
    if video_id and not image:
        try:
            data = {
                "chat_id": target,
                "from_chat_id": f"@{source}",
                "message_id": video_id,
            }

            if len(body) <= 1024:
                data["caption"] = body

            telegram_send("copyMessage", data)
            print("Copied video")

            return True

        except RuntimeError as error:
            print(f"Video copy failed: {error}")

        if not video_url:
            print("No video file on the preview page: post left out")
            return False

        video = http_get_with_retry(video_url, timeout=120).content

        if len(video) > 49_000_000:
            print("Video too large for a bot: post left out")
            return False

        data = {"chat_id": target}

        if len(body) <= 1024:
            data["caption"] = body

        telegram_send("sendVideo", data, {"video": ("video.mp4", video)})
        print("Uploaded video")

        if len(body) > 1024:
            telegram_send(
                "sendMessage", {"chat_id": target, "text": body[:3900]}
            )

        return True

    total = 1 + len(more_images)

    if image and len(body) <= 1024 and len(photo_ids) == total:
        try:
            if total == 1:
                telegram_send(
                    "copyMessage",
                    {
                        "chat_id": target,
                        "from_chat_id": f"@{source}",
                        "message_id": photo_ids[0],
                        "caption": body,
                    },
                )
                print("Copied original photo")
                return

            telegram_send(
                "copyMessages",
                {
                    "chat_id": target,
                    "from_chat_id": f"@{source}",
                    "message_ids": json.dumps(sorted(photo_ids)),
                    "remove_caption": "true",
                },
            )

        except RuntimeError as error:
            print(f"Copy failed, uploading preview photos: {error}")

        else:
            print("Copied original album")
            telegram_send(
                "sendMessage",
                {"chat_id": target, "text": body},
            )
            return

    filename = (
        image_filename(image)
        if image
        else "news.jpg"
    )

    if image and more_images:
        # Telegram albums hold up to 10 photos in one post.
        images = [image, *more_images][:10]
        media = [
            {"type": "photo", "media": f"attach://p{i}"}
            for i in range(len(images))
        ]
        fits = len(body) <= 1024

        if fits:
            media[0]["caption"] = body

        telegram_send(
            "sendMediaGroup",
            {"chat_id": target, "media": json.dumps(media)},
            {
                f"p{i}": (image_filename(data), data)
                for i, data in enumerate(images)
            },
        )

        if not fits:
            telegram_send(
                "sendMessage",
                {"chat_id": target, "text": body[:3900]},
            )

    elif image and len(body) <= 1024:
        telegram_send(
            "sendPhoto",
            {
                "chat_id": target,
                "caption": body,
            },
            {
                "photo": (filename, image),
            },
        )

    else:
        if image:
            telegram_send(
                "sendPhoto",
                {"chat_id": target},
                {
                    "photo": (filename, image),
                },
            )

        telegram_send(
            "sendMessage",
            {
                "chat_id": target,
                "text": text[:3900],
            },
        )


# ---------------- MANUAL REVIEW ----------------

def ask_admin(state, reason, publish_args):
    SENT_IDS.clear()

    if publish(*publish_args, target=ADMIN_CHAT_ID) is False:
        return False

    ids = sorted(SENT_IDS)
    key = str(ids[0])
    buttons = {"inline_keyboard": [[
        {"text": "✅ انشر", "callback_data": f"ok:{key}"},
        {"text": "❌ ارفض", "callback_data": f"no:{key}"},
    ]]}
    telegram_send("sendMessage", {
        "chat_id": ADMIN_CHAT_ID,
        "text": f"ننشرو؟\nسبب الشك: {reason or '-'}",
        "reply_markup": json.dumps(buttons),
    })
    state["review"][key] = {"ids": ids, "time": time.time()}
    return True


def publish_review_item(item):
    ids = item.get("ids") or []
    if not ids:
        raise RuntimeError("Missing review message ids")
    try:
        telegram_send("copyMessages", {
            "chat_id": CHANNEL,
            "from_chat_id": ADMIN_CHAT_ID,
            "message_ids": json.dumps(ids),
        })
    except Exception:
        for msg_id in ids:
            telegram_send("copyMessage", {
                "chat_id": CHANNEL,
                "from_chat_id": ADMIN_CHAT_ID,
                "message_id": msg_id,
            })


def handle_buttons(state):
    """Handle review buttons and retry approved posts on scheduled runs."""
    # Publish approvals saved during previous runs. Keep each item in state
    # until Telegram confirms successful delivery to the destination channel.
    for key, item in list(state["review"].items()):
        if not item.get("approved"):
            continue
        try:
            publish_review_item(item)
            state["stats"]["published"] += 1
            state["review"].pop(key, None)
            review_message_id = item.get("approval_message_id")
            if review_message_id:
                telegram_send("editMessageText", {
                    "chat_id": ADMIN_CHAT_ID,
                    "message_id": review_message_id,
                    "text": "✅ تم نشر المنشور في القناة.",
                    "reply_markup": json.dumps({"inline_keyboard": []}),
                })
            print(f"Approved review {key}: published")
        except Exception as error:
            print(f"Approved review {key}: publish failed; will retry: {error}")
            review_message_id = item.get("approval_message_id")
            if review_message_id:
                try:
                    telegram_send("editMessageText", {
                        "chat_id": ADMIN_CHAT_ID,
                        "message_id": review_message_id,
                        "text": "🟠 قيد الانتظار — تعذّر النشر حالياً، سيحاول البوت مجدداً في التشغيل القادم.\nالسبب: " + str(error)[:400],
                        "reply_markup": json.dumps({"inline_keyboard": []}),
                    })
                except Exception as edit_error:
                    print(f"Could not update review status: {edit_error}")
        save_state(state)

    updates = telegram_send("getUpdates", {
        "offset": state.get("offset", 0),
        "allowed_updates": json.dumps(["callback_query"]),
        "timeout": 0,
    })["result"]

    allowed_users = {
        value.strip()
        for value in os.environ.get("ADMIN_USER_IDS", "").split(",")
        if value.strip()
    }

    for update in updates:
        state["offset"] = update["update_id"] + 1
        query = update.get("callback_query")
        if not query:
            continue

        message = query.get("message", {})
        message_chat_id = str(message.get("chat", {}).get("id", ""))
        user_id = str(query.get("from", {}).get("id", ""))
        is_private_admin = (
            message.get("chat", {}).get("type") == "private"
            and message_chat_id == ADMIN_CHAT_ID
            and user_id == ADMIN_CHAT_ID
        )
        is_allowed_group_admin = (
            message_chat_id == ADMIN_CHAT_ID and user_id in allowed_users
        )
        if not (is_private_admin or is_allowed_group_admin):
            telegram_send("answerCallbackQuery", {
                "callback_query_id": query["id"],
                "text": "غير مصرح لك باتخاذ هذا القرار.",
                "show_alert": "true",
            })
            save_state(state)
            continue

        action, _, key = query.get("data", "").partition(":")
        item = state["review"].get(key)
        if not item or action not in ("ok", "no"):
            telegram_send("answerCallbackQuery", {
                "callback_query_id": query["id"],
                "text": "هذا الطلب غير موجود أو تمت معالجته.",
            })
            save_state(state)
            continue

        telegram_send("answerCallbackQuery", {
            "callback_query_id": query["id"],
            "text": "تم استلام قرارك.",
        })
        review_message_id = message.get("message_id")

        if action == "no":
            state["review"].pop(key, None)
            if review_message_id:
                telegram_send("editMessageText", {
                    "chat_id": ADMIN_CHAT_ID,
                    "message_id": review_message_id,
                    "text": "❌ تم رفض المنشور.",
                    "reply_markup": json.dumps({"inline_keyboard": []}),
                })
        else:
            item["approved"] = True
            item["status"] = "waiting"
            item["approval_message_id"] = review_message_id
            try:
                publish_review_item(item)
                state["stats"]["published"] += 1
                state["review"].pop(key, None)
                if review_message_id:
                    telegram_send("editMessageText", {
                        "chat_id": ADMIN_CHAT_ID,
                        "message_id": review_message_id,
                        "text": "✅ تم نشر المنشور في القناة.",
                        "reply_markup": json.dumps({"inline_keyboard": []}),
                    })
            except Exception as error:
                if review_message_id:
                    telegram_send("editMessageText", {
                        "chat_id": ADMIN_CHAT_ID,
                        "message_id": review_message_id,
                        "text": "🟠 قيد الانتظار — تمت الموافقة، وسيُنشر المنشور في تشغيل GitHub Actions القادم.",
                        "reply_markup": json.dumps({"inline_keyboard": []}),
                    })
                print(f"Immediate publish failed for {key}: {error}")
        save_state(state)

    # Remind admin about unanswered review proposals (once every 12 hours)
    # so nothing stays hanging silently.
    now = time.time()
    for key, item in list(state["review"].items()):
        if item.get("approved"):
            continue
        last_remind = item.get("last_reminded", item.get("time", now))
        if now - last_remind >= 12 * 3600:
            buttons = {"inline_keyboard": [[
                {"text": "✅ انشر", "callback_data": f"ok:{key}"},
                {"text": "❌ ارفض", "callback_data": f"no:{key}"},
            ]]}
            try:
                telegram_send("sendMessage", {
                    "chat_id": ADMIN_CHAT_ID,
                    "text": "⏰ تذكير: هذا المنشور مازال قيد الانتظار، ننشرو؟",
                    "reply_to_message_id": item["ids"][0],
                    "reply_markup": json.dumps(buttons),
                })
                item["last_reminded"] = now
            except Exception as error:
                print(f"Could not remind admin about review {key}: {error}")
    save_state(state)


# ---------------- STATE MANAGEMENT ----------------

def save_state(state):
    # In test mode, never change the saved state file.
    if DRY_RUN:
        return

    tmp_path = STATE.with_suffix(".json.tmp")

    tmp_path.write_text(
        json.dumps(
            state,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    os.replace(tmp_path, STATE)


def initialize_state():
    if STATE.exists():
        state = json.loads(
            STATE.read_text(encoding="utf-8")
        )
    else:
        state = {}

    state.setdefault("last", {})
    state.setdefault("recent", [])
    state.setdefault("pending", {})
    state.setdefault("seen_hashes", [])
    state.setdefault("review", {})

    state.setdefault(
        "stats",
        {
            "published": 0,
            "skipped": 0,
            "errors": 0,
        },
    )

    return state


# ---------------- MAIN PROCESS ----------------

def main():
    validate_config()

    state = initialize_state()

    had_error = False
    error_messages = []

    cutoff = (
        datetime.now(timezone.utc)
        - timedelta(hours=HISTORY_HOURS)
    )

    print("Starting eFootball news bot")

    if DRY_RUN:
        print("DRY_RUN is enabled: nothing will be published or saved")
    else:
        try:
            handle_buttons(state)
        except Exception as error:
            print(f"Could not read buttons: {error}")

    # Without our channel's history we cannot check for repeats,
    # so a failure here stops the run; the next one tries again.
    history = channel_history()
    print(f"Our channel: {len(history)} recent posts read")

    for source in SOURCES:
        processed_in_run = 0

        try:
            posts = parse(fetch_page(source))

            print(
                f"{source}: found {len(posts)} posts "
                "on public preview page"
            )

            # New source: take its recent posts too (the time window
            # still applies, so very old posts are left out).
            state["last"].setdefault(source, 0)

            pending = state["pending"].setdefault(
                source,
                [],
            )

            pending_ids = {
                item["id"]
                for item in pending
            }

            latest = {post["id"]: post for post in posts}

            for item in pending:
                if item["id"] in latest:
                    item.update(latest[item["id"]])

            # Collect new posts into the queue.
            for post in posts:
                if post["id"] <= state["last"][source] and not BACKFILL:
                    continue

                if post["id"] in pending_ids:
                    continue

                post_date = parse_date(post.get("date"))

                expired = bool(
                    post_date
                    and post_date < cutoff
                )

                if expired and BACKFILL:
                    continue

                pending.append({
                    "id": post["id"],
                    "text": post["text"],
                    "photo": post["photo"],
                    "photos": post["photos"],
                    "photo_ids": post["photo_ids"],
                    "video": post["video"],
                    "video_url": post["video_url"],
                    "date": post.get("date"),
                    "expired": expired,
                })

                pending_ids.add(post["id"])

            pending.sort(
                key=lambda item: item["id"]
            )

            print(
                f"{source}: last id {state['last'][source]}, "
                f"{len(pending)} new posts waiting"
            )

            # Process the oldest queued post first.
            while pending:

                if (
                    MAX_POSTS_PER_SOURCE > 0
                    and processed_in_run >= MAX_POSTS_PER_SOURCE
                ):
                    print(
                        f"{source}: reached processing limit "
                        f"{MAX_POSTS_PER_SOURCE}"
                    )
                    break

                post = pending[0]

                # Ignore posts older than the recovery window.
                # Checked again here so a failing post cannot block
                # the queue forever.
                queued_date = parse_date(post.get("date"))

                if post.get("expired") or (
                    queued_date and queued_date < cutoff
                ):
                    print(
                        source,
                        post["id"],
                        "skipped: older than the time window",
                    )

                    state["last"][source] = max(
                        state["last"][source],
                        post["id"],
                    )

                    pending.pop(0)
                    processed_in_run += 1
                    save_state(state)
                    continue

                # Ignore empty posts.
                if not post.get("text") and not post.get("photo"):
                    print(
                        source,
                        post["id"],
                        "skipped: empty post",
                    )

                    state["last"][source] = max(
                        state["last"][source],
                        post["id"],
                    )

                    pending.pop(0)
                    processed_in_run += 1
                    save_state(state)
                    continue

                # Download image if available.
                image = None

                if post.get("photo"):
                    image_response = http_get_with_retry(
                        post["photo"],
                        timeout=30,
                    )

                    image = image_response.content

                # Check duplicate fingerprint.
                fingerprint = compute_post_fingerprint(
                    post.get("text", ""),
                    image,
                )

                if fingerprint in state["seen_hashes"]:
                    print(
                        source,
                        post["id"],
                        "skipped: duplicate fingerprint",
                    )

                    state["stats"]["skipped"] += 1

                    state["last"][source] = max(
                        state["last"][source],
                        post["id"],
                    )

                    pending.pop(0)
                    processed_in_run += 1
                    save_state(state)
                    continue

                # Ask Gemini to filter and rewrite the news.
                more_images = [
                    http_get_with_retry(url, timeout=30).content
                    for url in post.get("photos", [])[1:10]
                ]

                if NO_FILTER:
                    result = {
                        "decision": "publish",
                        "text": post["text"].strip() or "📷",
                    }
                else:
                    # Stay under the free per-minute limit.
                    time.sleep(5)
                    result = ask_gemini(
                        post["text"] + (
                            "\n(المنشور مرفق بفيديو لا تراه: لا ترفضه لمجرد أن النص قصير إذا كان يخص اللعبة)"
                            if post.get("video") else ""
                        ),
                        image,
                        history + state["recent"],
                        more_images,
                    )

                decision = result["decision"]

                # Text-only posts always wait for the owner's approval.
                if (decision == "publish" and not image
                        and not post.get("video")):
                    decision = "review"
                    result["reason"] = "منشور بلا صورة"

                if decision == "review" and not result["text"]:
                    result["text"] = post["text"].strip() or "📷"

                if decision != "reject" and result["text"]:

                    publish_args = (
                        result["text"],
                        image,
                        source,
                        more_images,
                        post.get("photo_ids", []),
                        post["id"] if post.get("video") else None,
                        post.get("video_url"),
                    )

                    if decision == "review" and not DRY_RUN:
                        sent = ask_admin(
                            state, result.get("reason"), publish_args
                        )
                    else:
                        sent = publish(*publish_args)

                    if sent is False:
                        state["last"][source] = max(
                            state["last"][source], post["id"]
                        )
                        pending.pop(0)
                        processed_in_run += 1
                        save_state(state)
                        continue

                    if not DRY_RUN:
                        state["seen_hashes"] = (
                            state["seen_hashes"]
                            + [fingerprint]
                        )[-200:]

                        state["recent"] = (
                            state["recent"]
                            + [result["text"][:300]]
                        )[-60:]

                        if decision == "publish":
                            state["stats"]["published"] += 1

                    print(
                        source,
                        post["id"],
                        f"would {decision}" if DRY_RUN else
                        ("sent for review" if decision == "review"
                         else "published"),
                    )

                    time.sleep(3)

                else:
                    if not DRY_RUN:
                        state["stats"]["skipped"] += 1

                    print(
                        source,
                        post["id"],
                        "rejected by news filter:",
                        result.get("reason", ""),
                    )

                # In test mode, do not remove 
                if DRY_RUN:
                    pending.pop(0)
                    processed_in_run += 1
                    continue

                state["last"][source] = max(
                    state["last"][source],
                    post["id"],
                )

                pending.pop(0)
                processed_in_run += 1
                save_state(state)

        except Exception as error:
            print(f"{source}: error: {error}")
            had_error = True

            # A post that keeps failing must not block its channel.
            # Quota and channel setup errors are not the post's fault.
            message = str(error)
            queue = state["pending"].get(source, [])
            setup_or_quota = any(
                mark in message
                for mark in (
                    "429", "500", "503", "network error", "chat not found",
                    "Forbidden", "not enough rights", "Unauthorized",
                )
            )

            if queue and not setup_or_quota and not DRY_RUN:
                queue[0]["fails"] = queue[0].get("fails", 0) + 1

                if queue[0]["fails"] >= 3:
                    bad = queue.pop(0)
                    state["last"][source] = max(
                        state["last"][source], bad["id"]
                    )
                    print(source, bad["id"], "dropped after 3 failures")

            if not DRY_RUN:
                state["stats"]["errors"] += 1

            error_messages.append(
                f"{source}: {str(error)[:500]}"
            )

            save_state(state)
            continue

    save_state(state)
    print("Bot run finished")

    if had_error:
        notify_admin(
            "eFootball bot errors:\n"
            + "\n".join(error_messages)
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
