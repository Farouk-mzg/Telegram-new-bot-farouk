Telegram eFootball News Bot

An automated Telegram news bot that monitors public eFootball channels, uses Google Gemini to classify and rewrite posts in Arabic, and publishes suitable updates to a destination channel. Posts that need a human decision are sent to an admin for review first.

Developer: Farouk MG
Repository: "Farouk-mzg/Telegram-new-bot-farouk" (https://github.com/Farouk-mzg/Telegram-new-bot-farouk)

---

Features

- Monitors public Telegram channels.
- Reads text posts, photos, albums, videos, and polls.
- Uses Google Gemini to classify incoming posts:
  - Publish — suitable game-related news.
  - Review — content requiring admin approval.
  - Reject — irrelevant, promotional, or duplicate content.
- Rewrites accepted content in simple Arabic.
- Sends review candidates to the admin with Publish and Reject buttons.
- Checks recent destination-channel posts to help detect repeated or conflicting news.
- Uses text-and-image fingerprints to reduce duplicates.
- Saves progress and statistics in "state.json".
- Retries selected temporary network and API failures.
- Runs automatically through GitHub Actions.

How It Works

1. GitHub Actions starts the workflow automatically or manually.
2. The bot reads recent posts from configured public Telegram channels.
3. It checks the processing queue and duplicate history.
4. Gemini evaluates the content and prepares an Arabic version.
5. Suitable posts are published; uncertain posts are sent for admin review.
6. Processing progress is saved in "state.json".

Note: Text-only posts are currently sent for manual review, even if Gemini classifies them as publishable.

Requirements

- A Telegram bot created through "@BotFather" (https://t.me/BotFather).
- A destination Telegram channel where the bot can publish.
- An admin Telegram account/chat for review actions.
- A Gemini API key from "Google AI Studio" (https://aistudio.google.com/apikey).
- GitHub Actions enabled in the repository.

Configuration

GitHub Actions Secrets

Open Settings → Secrets and variables → Actions and add:

Secret| Description
"BOT_TOKEN"| Telegram bot token
"CHANNEL"| Destination channel, e.g. "@your_channel"
"GEMINI_API_KEY"| Google Gemini API key
"ADMIN_CHAT_ID"| Authorized admin Telegram ID

Never publish your API keys or bot token.

Main Settings

The following settings are defined in "bot.py":

Setting| Purpose
"SOURCES"| Public Telegram channels monitored by the bot
"GEMINI_MODEL"| Gemini model used
"HISTORY_HOURS"| Processing time window

Manual Workflow Options

Go to Actions → telegram-news-bot → Run workflow.

Option| Default| Description
"backfill"| "false"| Re-check posts within the recent 12-hour backfill window
"no_filter"| "false"| Bypass Gemini filtering for testing

Warning: Do not enable "no_filter" during normal operation.

Run Locally

1. Clone the repository

git clone https://github.com/Farouk-mzg/Telegram-new-bot-farouk.git
cd Telegram-new-bot-farouk

2. Install dependencies

python -m pip install requests beautifulsoup4

3. Configure environment variables

Set these required variables:

- "BOT_TOKEN"
- "CHANNEL"
- "GEMINI_API_KEY"
- "ADMIN_CHAT_ID"

Keep all credentials private.

4. Run the bot

python bot.py

Project Structure

.
├── .github/
│   └── workflows/
│       └── bot.yml
├── bot.py
├── state.json
└── README.md

- "bot.py" — Main bot logic.
- "bot.yml" — GitHub Actions automation.
- "state.json" — Processing history and runtime state.
- "README.md" — Project documentation.

The workflow saves updates to "state.json". Avoid deleting it unless you intentionally want to reset the bot's saved progress.

Troubleshooting

- Missing secrets: Check the repository's Actions secrets.
- Telegram errors: Verify the destination channel and bot permissions.
- Review buttons not working: Check "ADMIN_CHAT_ID".
- Gemini errors: Verify the API key and available quota.
- Workflow failure: Inspect the failed run logs under the Actions tab. Never share logs containing credentials.

Notes

- The bot reads public Telegram channel previews without using a personal Telegram account.
- Gemini performs content classification and rewriting.
- Important news should be verified before publication.

---

Built and maintained by Farouk MG.
