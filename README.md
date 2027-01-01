Telegram eFootball News Bot

An automated Telegram news bot that monitors public eFootball channels, uses Google Gemini to classify and rewrite posts in Arabic, and publishes suitable updates to a destination channel. Posts that need a human decision are sent to an admin for review first.

Developer: Farouk MG
Repository: "Farouk-mzg/Telegram-new-bot-farouk" (https://github.com/Farouk-mzg/Telegram-new-bot-farouk)

---

Features

- Monitors public Telegram channels (see "SOURCES" in "bot.py").
- Reads text posts, photos, albums, videos, and polls.
- Uses Google Gemini to classify each batch of posts together:
  - Publish — suitable game-related news.
  - Review — content requiring admin approval (including low-confidence posts).
  - Reject — irrelevant, promotional, or duplicate content.
  - Update — corrects a post that is already published.
- Rewrites accepted content in simple Arabic with Algerian Darija touches,
  using a template per post type (pack, stats, official, leak,
  maintenance, gift, comparison). Leaks are labelled as unconfirmed.
  The bot never invents questions, advice, or stats/comparisons from
  images: information comes from the source text only.
- Spaces out posts about the same topic so the channel does not repeat
  itself back to back.
- Publishes with Telegram HTML formatting (bold title line).
- Single photos and videos are copied from the source at original
  quality: the source username is resolved to its numeric chat id
  via getChat (cached per run) before copyMessage, because copying
  by @username fails when the bot is not a member of the source.
  If resolving or copying fails, the preview image is uploaded
  instead, as before.
- Sends review candidates to the admin with Publish, Reject, and
  Rewrite buttons; button presses are handled instantly by the Render
  webhook ("webhook_app.py") and also retried by the scheduled bot.
- Checks recent destination-channel posts to help detect repeated or
  conflicting news, and can scan for duplicates on demand.
- Always-on duplicate watchdog: every scheduled run scans the last 20
  channel posts, and if two look like the same post twice it alerts
  the admin once per pair with 🗑 احذف الثانية / ✅ خليهم buttons
  (max 5 alerts per run; it never deletes anything by itself —
  deletion happens only when the admin presses the button, handled
  by the webhook). A
  Gemini semantic pass (same news, different wording) runs at most
  once per run and only when new posts appeared since the last check.
- Bridge/feed dedup: "farouktransfert" and the direct
  "fb_azzeddineGaming" feed carry the same page; a deterministic
  normalized-text check drops the bridge copy when the direct feed
  already brought the same post.
- Number guard: any number in a rewritten post that does not appear
  in the source text (Arabic-Indic digits normalized) sends the post
  to admin review instead of the channel, trusted/priority sources
  included; native polls are exempt, and clock times pass only as
  timezone conversions to Algiers time (04:00 UTC becoming 05:00 is
  a conversion, not an invented stat; an invented time still goes
  to review).
  This stops stats read from images from being published unverified.
- Daily admin report after 22:00 Algiers time: published posts,
  rejections, review queue, Facebook feed health, duplicate alerts.
- Engagement tracking: view counts of the last channel posts are
  snapshotted every run (the public preview exposes no reactions),
  with a raw-facts summary to the admin every Friday evening. No
  publishing decision uses this data yet.
- Uses text-and-image fingerprints to reduce duplicates.
- Retries Telegram flood-control (429) responses safely, and
  transient connection errors (reset/aborted) up to twice with
  backoff. Before retrying a channel publish it checks the public
  channel preview, so a post that already landed is not duplicated.
  Read timeouts are still not retried (the post may have been
  accepted), and other 4xx errors fail immediately.
- Saves progress and statistics in "state.json", merging changes made
  by the webhook while a scheduled run is in flight.
- Runs automatically through GitHub Actions every 15 minutes.

Publishing schedule (Algiers time)

- 00:00–08:00: collect only, nothing is published.
- Morning: a first batch, then important posts only until 12:00.
- Afternoon: about one post every half hour.
- Evening (19:00–20:00): up to three posts every hour.
- From 20:00 the queue is flushed: everything queued publishes the
  same day (up to 6 posts per run, continuing on the next run), so
  nothing carries to tomorrow. The 2-polls-a-day cap still applies.
- Urgent posts (priority 3, including the trusted source) go out
  immediately. There is no daily post limit.
- Text-only posts wait for admin approval, except from the trusted source.
- Review candidates expire after 7 days without a decision.

How It Works

1. GitHub Actions starts the workflow automatically or manually.
2. The bot reads recent posts from configured public Telegram channels.
3. It checks the processing queue and duplicate history.
4. Gemini evaluates the batch and prepares an Arabic version of each post,
   with a type, topic, and confidence score.
5. Suitable posts are queued and published on the schedule above;
   uncertain posts are sent for admin review.
6. Processing progress is saved in "state.json".

Requirements

- A Telegram bot created through "@BotFather" (https://t.me/BotFather).
- A destination Telegram channel where the bot can publish.
- An admin Telegram account/chat for review actions.
- A Gemini API key from "Google AI Studio" (https://aistudio.google.com/apikey).
- GitHub Actions enabled in the repository.
- Optional but recommended: a Render web service for "webhook_app.py"
  so review buttons respond instantly (see "render.yaml").

Configuration

GitHub Actions Secrets

Open Settings → Secrets and variables → Actions and add:

Secret | Description
"BOT_TOKEN" | Telegram bot token
"CHANNEL" | Destination channel, e.g. "@your_channel"
"GEMINI_API_KEY" | Google Gemini API key
"ADMIN_CHAT_ID" | Authorized admin Telegram ID
"ADMIN_USER_IDS" | Optional extra admin user IDs, comma-separated
"RSSHUB_ACCESS_KEY" | Optional RSSHub access key (only if the instance sets ACCESS_KEY)

Never publish your API keys or bot token.

Facebook pages (azzeddineGaming as a priority source and
yehiabeshir725 as a normal source) are read through a self-hosted
RSSHub JSON feed. "RSSHUB_BASE_URL" overrides the default instance
("https://farouk-rsshub.vercel.app"); set it and "RSSHUB_ACCESS_KEY"
in the workflow "env:" block. If the feed is unavailable (for
example Facebook rate-limiting until "FACEBOOK_COOKIE" is set on
the RSSHub instance), the bot logs it and continues with the
Telegram sources.

Render environment (webhook)

"BOT_TOKEN", "CHANNEL", "ADMIN_CHAT_ID", "ADMIN_USER_IDS",
"WEBHOOK_SECRET", "GITHUB_TOKEN" (contents write on this repository),
and "GITHUB_REPOSITORY" ("owner/repo"). See "render.yaml".

Main Settings

The following settings are defined in "bot.py":

Setting | Purpose
"SOURCES" | Public Telegram channels monitored by the bot
"TRUSTED" | Sources that always publish immediately
"GEMINI_MODEL" | Gemini model used
"HISTORY_HOURS" | Processing time window

Manual Workflow Options

Go to Actions → eFootball Bot → Run workflow.

Option | Default | Description
"check_duplicates" | "false" | Scan the last 20 channel posts for duplicates and ask the admin which to delete

Run Locally

1. Clone the repository

git clone https://github.com/Farouk-mzg/Telegram-new-bot-farouk.git
cd Telegram-new-bot-farouk

2. Install dependencies

python -m pip install -r requirements.txt

3. Configure environment variables

Set "BOT_TOKEN", "CHANNEL", "GEMINI_API_KEY", and "ADMIN_CHAT_ID".
Keep all credentials private. Set "DRY_RUN=1" to preview without
publishing or changing state.

4. Run the bot

python bot.py

5. Run the tests (mocked, no network or secrets needed)

python -m pip install -r requirements-webhook.txt
python -m unittest discover -s tests

Project Structure

.
├── .github/workflows/bot.yml   GitHub Actions automation
├── bot.py                      Main bot logic
├── webhook_app.py              Render webhook for review buttons
├── render.yaml                 Render service definition
├── requirements.txt            Bot dependencies
├── requirements-webhook.txt    Webhook dependencies
├── tests/                      Unit tests (mocked)
├── state.json                  Processing history and runtime state
└── README.md

The workflow saves updates to "state.json". Avoid deleting it unless you intentionally want to reset the bot's saved progress.

Troubleshooting

- Missing secrets: Check the repository's Actions secrets.
- Telegram errors: Verify the destination channel and bot permissions.
- Review buttons not working: Check "ADMIN_CHAT_ID" and the Render
  service health endpoint ("/health").
- Gemini errors: Verify the API key and available quota.
- Workflow failure: Inspect the failed run logs under the Actions tab. Never share logs containing credentials.

Notes

- The bot reads public Telegram channel previews without using a personal Telegram account.
- Gemini performs content classification and rewriting.
- Important news should be verified before publication.

---

Built and maintained by Farouk MG.
