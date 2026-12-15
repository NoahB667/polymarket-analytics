import logging
import threading
import time
from queue import Empty, Full, Queue

from sqlalchemy.exc import SQLAlchemyError

from trade_alerts.models import Trade
from trade_alerts.repositories.session import get_db_session
from trade_alerts.services.feed import MarketTradeStream
from trade_alerts.repositories.redis import r

logger = logging.getLogger(__name__)
market_streams: dict[str, MarketTradeStream] = {}
streams_lock = threading.Lock()
trade_write_queue: Queue[dict] = Queue(maxsize=50_000)


def db_writer_worker(stop: threading.Event) -> None:
    while not stop.is_set() or not trade_write_queue.empty():
        try:
            payload = trade_write_queue.get(timeout=0.25)
        except Empty:
            continue

        try:
            with get_db_session() as db:
                db.add(Trade(**payload))
                db.commit()
        except SQLAlchemyError as exc:
            logger.error("Trade write failed for %s (%s)", payload["slug"], type(exc).__name__)
        finally:
            trade_write_queue.task_done()


def build_trade_callback(slug: str):
    def on_trade(details: dict) -> None:
        payload = {
            "slug": slug,
            "market": details["market"],
            "asset_id": str(details["asset_id"]),
            "price": details["price"],
            "size": details["size"],
            "usd": details["usd"],
            "side": details["side"],
            "question": details.get("question"),
            "outcome": details.get("outcome"),
            "timestamp": time.time(),
        }
        try:
            trade_write_queue.put_nowait(payload)
        except Full:
            logger.warning("Trade write queue full. Dropped a trade for %s", slug)

    return on_trade


def start_market_stream(slug: str, token_ids: list[str]) -> None:
    """Start a stream with streams_lock held."""
    stream = MarketTradeStream(
        url="wss://ws-subscriptions-clob.polymarket.com/ws/market",
        token_ids=token_ids,
        message_callback=build_trade_callback(slug),
        redis_client=r,
    )
    market_streams[slug] = stream
    try:
        threading.Thread(target=stream.run, daemon=True).start()
    except RuntimeError:
        market_streams.pop(slug)
        stream.close()
        raise
