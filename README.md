# Polymarket Real-Time Trade Alert System

Get Telegram alerts when a live trade meets your market’s USD threshold.

## Run

Create a `.env` file in the repo root with your Telegram bot token.

```dotenv
BOT_TOKEN=your_bot_token
```

```bash
docker compose up --build -d
docker compose logs -f telegram_bot
```

When you see `Application started`, open a private chat with the bot. For deployment, use a separate token and set `POSTGRES_PASSWORD` before the first start.

## Commands

| Command | Action |
| --- | --- |
| `/start`, `/help` | Show the command guide. |
| `/track <link-or-slug> <USD-threshold>` | Track a market or update its threshold. Select one or more markets for event links. |
| `/tracked` | List your markets, slugs, and thresholds. |
| `/untrack <market-link-or-slug>` | Stop tracking one market. |

Subscriptions survive restarts. The bot resumes live alerts after reconnecting, and logs failed sends. 

## Test

In a Python 3.11+ virtual environment:

```bash
python -m pip install -e '.[test]'
python -m pytest -q
```

Set `TEST_DATABASE_URL` to a separate PostgreSQL database to include integration tests.
