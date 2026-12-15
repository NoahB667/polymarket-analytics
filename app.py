import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from queue import Empty, Full, Queue

import requests
from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core.db import Base, engine, get_db_session
from core.log_sanitizer import redact_urls
from core.redis_config import r
from core.websocket_order_book import WebSocketOrderBook
from models.orm import Subscription, Trade

logger = logging.getLogger(__name__)
market_streams: dict[str, WebSocketOrderBook] = {}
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


def get_token_ids(slug: str) -> list[str]:
    try:
        response = requests.get(
            "https://gamma-api.polymarket.com/events",
            params={"slug": slug},
            timeout=4,
        )
        response.raise_for_status()
        events = response.json()
        if not events:
            return []
        token_ids = []
        for market in events[0].get("markets", []):
            tokens = market.get("clobTokenIds")
            if isinstance(tokens, str):
                tokens = json.loads(tokens)
            if isinstance(tokens, list):
                token_ids.extend(str(token) for token in tokens)
        return list(dict.fromkeys(token_ids))
    except (requests.RequestException, ValueError, AttributeError, TypeError, KeyError) as exc:
        logger.warning("Market lookup failed for %s: %s", slug, redact_urls(exc))
        raise HTTPException(status_code=502, detail="Market lookup failed.") from exc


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
    stream = WebSocketOrderBook(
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    stop_writer = threading.Event()
    writer = threading.Thread(target=db_writer_worker, args=(stop_writer,), daemon=True)
    writer.start()
    try:
        with get_db_session() as db:
            slugs = db.query(Subscription.slug).distinct().all()
        for (slug,) in slugs:
            try:
                token_ids = get_token_ids(slug)
                if token_ids:
                    with streams_lock:
                        start_market_stream(slug, token_ids)
                else:
                    logger.warning("No tokens available to restore %s", slug)
            except HTTPException:
                logger.warning("Could not restore subscription for %s", slug)
        yield
    finally:
        with streams_lock:
            for stream in market_streams.values():
                stream.close()
            market_streams.clear()
        stop_writer.set()
        writer.join(timeout=5)


app = FastAPI(lifespan=lifespan)


@app.get("/")
def health_check():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable.") from exc
    return {"status": "healthy", "database": "healthy", "active_streams": len(market_streams)}


@app.get("/get-live-trades/{slug}")
def get_live_trades(slug: str, chat_id: int = Query(..., description="Telegram Chat ID")):
    with streams_lock, get_db_session() as db:
        needs_stream = slug not in market_streams
        if needs_stream:
            token_ids = get_token_ids(slug)
            if not token_ids:
                raise HTTPException(status_code=404, detail="No trades available for that slug.")

        sub = db.query(Subscription).filter_by(chat_id=str(chat_id), slug=slug).first()
        if sub is None:
            db.add(Subscription(chat_id=str(chat_id), slug=slug))
        if needs_stream:
            start_market_stream(slug, token_ids)
        try:
            db.commit()
        except SQLAlchemyError:
            if needs_stream:
                market_streams.pop(slug).close()
            raise
    return {"message": f"Collecting trades for {slug}", "recipient": chat_id}


@app.get("/untrack/{slug}")
def untrack_market(slug: str, chat_id: int = Query(..., description="Telegram Chat ID")):
    with streams_lock, get_db_session() as db:
        sub = db.query(Subscription).filter_by(chat_id=str(chat_id), slug=slug).first()
        if sub is None:
            raise HTTPException(status_code=404, detail="Subscription not found.")
        db.delete(sub)
        db.commit()

        remaining = db.query(Subscription.id).filter_by(slug=slug).first()
        if remaining is None:
            stream = market_streams.pop(slug, None)
            if stream is not None:
                stream.close()
    return {"message": f"Stopped tracking {slug} for this chat"}


@app.get("/metrics")
def get_ingestion_metrics():
    with streams_lock:
        streams = {slug: stream.get_stats() for slug, stream in market_streams.items()}
    return {
        "active_streams_count": len(streams),
        "database_write_queue_depth": trade_write_queue.qsize(),
        "streams": streams,
    }
