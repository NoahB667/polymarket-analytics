# Developer guide to Polymarket trade alerts

The bot saves a USD threshold per chat and market in PostgreSQL. It opens a shared Polymarket feed for the outcomes that at least one chat follows, then sends Telegram alerts for qualifying live trades.

## Follow a trade through the app

1. A private-chat `/track` command parses the link or slug and validates the threshold. Gamma supplies market metadata and outcome asset IDs. A link to an event with several trackable markets opens the multi-select picker.
2. The subscription repository saves the market metadata and chat thresholds in one transaction. After commit, the bot signals the trade monitor to refresh the union of requested outcome asset IDs.
3. The feed thread subscribes to that union and queues valid `last_trade_price` messages. Each trade carries its market condition ID, outcome asset ID, price, and size. For example, 200 shares at $0.40 produce an $80 trade.
4. The trade monitor reads the current subscriptions for the trade's market. The alert handler compares the full trade value with each threshold, then rounds for display and sends the market question, outcome, value, and threshold to matching chats.

Two chats following the same market share its feed subscription. The last removal unsubscribes the outcomes. The market slug identifies a market in Telegram commands, the condition ID keys the market in PostgreSQL, and asset IDs identify its outcomes on the WebSocket. An event can contain several markets with different condition IDs.

## Run and verify locally

Follow the [README](README.md) to start Compose with a development bot token. Inspect startup and feed logs with `docker compose logs -f telegram_bot`. Look for `Application started` when the bot is ready and `Polymarket feed subscribed` after following an active market.

To check persistence, compare `/tracked` before and after `docker compose restart telegram_bot`. You can inspect saved rows from the database container without publishing a port.

```bash
docker compose exec db psql -U postgres -d polydb
```

```sql
SELECT market.slug, subscription.limit_usd
FROM subscription JOIN market ON subscription.market_id = market.condition_id
ORDER BY market.slug;
```

Run `python -m pytest -q` for the local suite. Set `TEST_DATABASE_URL` to a separate PostgreSQL database to include the schema, subscription, and restart tests. The test configuration disables local dotenv loading, uses a fake Telegram token, and creates and drops one schema per PostgreSQL test.

## File map

| File | Responsibility |
| --- | --- |
| [telegram/bot.py](src/trade_alerts/telegram/bot.py) | Starts Telegram polling, initializes the database, and manages the trade monitor lifecycle. |
| [telegram/commands.py](src/trade_alerts/telegram/commands.py) | Handles Telegram slash commands. |
| [telegram/picker.py](src/trade_alerts/telegram/picker.py) | Handles picker callbacks, pending selections, and the inline keyboard. |
| [telegram/sender.py](src/trade_alerts/telegram/sender.py) | Sends alerts through Telegram and redacts bot tokens from startup errors. |
| [domain.py](src/trade_alerts/domain.py) | Shared market, subscription, and trade values plus USD threshold validation. |
| [services/market_target.py](src/trade_alerts/services/market_target.py) | Parses Polymarket links and slugs offline. |
| [services/markets.py](src/trade_alerts/services/markets.py) | Resolves targets through Gamma and converts trackable results into market details. |
| [services/trades.py](src/trade_alerts/services/trades.py) | Parses Polymarket trade messages. |
| [services/feed.py](src/trade_alerts/services/feed.py) | Owns the WebSocket, heartbeats, and reconnects and queues validated trades. |
| [services/trade_monitor.py](src/trade_alerts/services/trade_monitor.py) | Keeps the feed subscription set current and reads thresholds for queued trades. |
| [services/alerts.py](src/trade_alerts/services/alerts.py) | Matches trades to subscriptions and sends alerts through the supplied sender. |
| [repositories/session.py](src/trade_alerts/repositories/session.py) | Provides the database engine, session factory, and schema initialization. |
| [repositories/subscriptions.py](src/trade_alerts/repositories/subscriptions.py) | Saves and reads market metadata and subscriptions. |
| [models/](src/trade_alerts/models/) | Defines the `market` and `subscription` tables. |
| [main.py](src/trade_alerts/main.py), [api/routes.py](src/trade_alerts/api/routes.py) | Provide the optional FastAPI database health check. |
| [Dockerfile](Dockerfile), [docker-compose.yml](docker-compose.yml) | Package the Telegram polling process and run it with PostgreSQL. |
