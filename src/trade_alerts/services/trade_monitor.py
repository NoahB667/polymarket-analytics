"""Run the live feed and deliver queued trades against current subscriptions."""

import asyncio
import logging
from queue import Empty, Queue

from sqlalchemy.exc import SQLAlchemyError

from trade_alerts.domain import MarketDetails, Trade
from trade_alerts.repositories.subscriptions import active_markets, subscriptions_for_market
from trade_alerts.services.alerts import MessageSender, deliver_alerts
from trade_alerts.services.feed import MarketFeed

logger = logging.getLogger(__name__)
TRADE_QUEUE_SIZE = 4096


class TradeMonitor:
    def __init__(self):
        self._trades: Queue[Trade] = Queue(maxsize=TRADE_QUEUE_SIZE)
        self._feed = MarketFeed(self._trades)
        self._markets: dict[str, MarketDetails] = {}
        self._changed = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self, sender: MessageSender) -> None:
        await self._refresh_assets()
        self._feed.start()
        self._tasks = [
            asyncio.create_task(self._watch_subscriptions(), name="refresh-feed-assets"),
            asyncio.create_task(self._consume_trades(sender), name="deliver-live-alerts"),
        ]

    def subscriptions_changed(self) -> None:
        """Notify the feed after a subscription change has committed."""
        self._changed.set()

    async def stop(self) -> None:
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            await asyncio.to_thread(self._feed.stop)

    async def _refresh_assets(self) -> None:
        markets = await asyncio.to_thread(active_markets)
        self._markets = {market.condition_id: market for market in markets}
        self._feed.set_assets({asset_id: market.condition_id
                               for market in markets for asset_id in market.outcomes})

    async def _watch_subscriptions(self) -> None:
        while True:
            await self._changed.wait()
            self._changed.clear()
            try:
                await self._refresh_assets()
            except SQLAlchemyError as error:
                logger.warning("Could not refresh feed subscriptions (%s). Retrying.",
                               type(error).__name__)
                await asyncio.sleep(1)
                self._changed.set()

    async def _consume_trades(self, sender: MessageSender) -> None:
        while True:
            try:
                trade = await asyncio.to_thread(self._trades.get, True, 0.25)
            except Empty:
                continue

            market = self._markets.get(trade.market_id)
            if market is not None:
                try:
                    subscriptions = await asyncio.to_thread(subscriptions_for_market, trade.market_id)
                    await deliver_alerts(trade, subscriptions, market.outcomes, sender)
                except (SQLAlchemyError, ArithmeticError) as error:
                    logger.warning("Could not process trade for %s (%s).", trade.market_id,
                                   type(error).__name__)
