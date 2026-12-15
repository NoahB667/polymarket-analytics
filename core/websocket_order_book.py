import json
import logging
import math
import threading
import time
from collections.abc import Callable
from queue import Empty, Full, Queue

import redis
import requests
from websocket import WebSocketApp

from core.log_sanitizer import redact_urls

logger = logging.getLogger(__name__)


def get_market_metadata(market: str, redis_client: redis.Redis | None) -> dict:
    question_key = f"meta:question:{market}"
    outcomes_hash_key = f"meta:outcomes:{market}"

    if redis_client is not None:
        try:
            # 1. Fetch both the question string and the outcomes hash in parallel pipelines
            pipe = redis_client.pipeline()
            pipe.get(question_key)
            pipe.hgetall(outcomes_hash_key)
            cached_question, cached_outcomes = pipe.execute()

            if cached_question and cached_outcomes:
                return {
                    "question": cached_question,
                    "outcomes": cached_outcomes,
                }
        except Exception as e:
            logger.warning("Redis metadata lookup failed: %s", redact_urls(e))

    # Fallback to Live REST API if cache miss occurs
    url = f"https://clob.polymarket.com/markets/{market}"
    try:
        response = requests.get(url, timeout=2.0)
        response.raise_for_status()
        data = response.json()
        question = data.get("question", "N/A")
        outcomes = {}
        for token in data.get("tokens", []):
            token_id = str(token.get("token_id"))
            outcomes[token_id] = token.get("outcome", "N/A")

        if redis_client is not None:
            try:
                # 2. Write the fresh data back using an atomic pipeline
                pipe = redis_client.pipeline()
                pipe.setex(question_key, 86400, question)
                pipe.delete(outcomes_hash_key) # Clear old mapping
                pipe.hset(outcomes_hash_key, mapping=outcomes)
                pipe.expire(outcomes_hash_key, 86400)
                pipe.execute()
            except Exception:
                pass

        return {"question": question, "outcomes": outcomes}
    except Exception:
        return {"question": "N/A", "outcomes": {}}


class WebSocketOrderBook:
    """Read trade events and dispatch them in arrival order for one subscription."""

    def __init__(
        self,
        url: str,
        token_ids: list[str],
        message_callback: Callable[[dict], None],
        redis_client: redis.Redis | None = None,
        *,
        queue_capacity: int = 4096,
    ):
        self.url = url
        self.token_ids = tuple(token_ids)
        self._tokens = set(token_ids)
        self._callback = message_callback
        self._redis = redis_client
        self._trades: Queue[dict] = Queue(maxsize=queue_capacity)
        self._stop = threading.Event()
        self._connection_lock = threading.Lock()
        self._ws: WebSocketApp | None = None
        self._connected = False
        self._accepted = 0
        self._rejected = 0
        self._dropped = 0
        self._dispatch_errors = 0
        self._consumer_thread = threading.Thread(target=self._consume, daemon=True)
        self._consumer_thread.start()

    def on_message(self, ws, message: str) -> None:
        if self._stop.is_set() or message in {"PING", "PONG"}:
            return
        try:
            batch = json.loads(message)
        except (ValueError, RecursionError):
            self._rejected += 1
            return

        for event in batch if isinstance(batch, list) else (batch,):
            if isinstance(event, dict) and event.get("event_type") == "last_trade_price":
                self._enqueue_trade(event)

    def _enqueue_trade(self, event: dict) -> None:
        market = event.get("market")
        asset = event.get("asset_id")
        try:
            price = float(event["price"])
            size = float(event["size"])
        except (KeyError, TypeError, ValueError, OverflowError):
            self._rejected += 1
            return

        usd = price * size
        if (not isinstance(market, str) or not market
                or not isinstance(asset, str) or asset not in self._tokens
                or not 0 < price <= 1 or size <= 0 or not math.isfinite(usd)):
            self._rejected += 1
            return

        side = event.get("side")
        trade = {
            "market": market,
            "asset_id": asset,
            "price": price,
            "size": size,
            "usd": usd,
            "side": side if side in ("BUY", "SELL") else "UNKNOWN",
        }
        try:
            self._trades.put_nowait(trade)
            self._accepted += 1
        except Full:
            self._dropped += 1
            if self._dropped == 1 or self._dropped % 1000 == 0:
                logger.warning("WebSocket trade queue full. Dropped %d trades", self._dropped)

    def _consume(self) -> None:
        metadata_cache = {}
        while not self._stop.is_set():
            try:
                trade = self._trades.get(timeout=0.25)
            except Empty:
                continue

            try:
                market = trade["market"]
                expires_at, metadata = metadata_cache.get(market, (0, {}))
                now = time.monotonic()
                if expires_at <= now:
                    metadata = get_market_metadata(market, self._redis)
                    ttl = 3600 if metadata.get("outcomes") else 30
                    metadata_cache[market] = (now + ttl, metadata)
                trade["question"] = metadata.get("question", "N/A")
                trade["outcome"] = metadata.get("outcomes", {}).get(trade["asset_id"], "N/A")
                if not self._stop.is_set():
                    self._callback(trade)
            except Exception as exc:
                self._dispatch_errors += 1
                logger.error("Trade dispatch failed: %s", redact_urls(exc))
            finally:
                self._trades.task_done()

    def on_open(self, ws) -> None:
        if self._stop.is_set():
            ws.close()
            return
        ws.send(json.dumps({"assets_ids": self.token_ids, "type": "market"}))
        self._connected = True
        threading.Thread(target=self._send_ping, args=(ws,), daemon=True).start()

    def _send_ping(self, ws) -> None:
        while not self._stop.wait(5) and ws.sock and ws.sock.connected:
            try:
                ws.send("PING")
            except Exception:
                return

    def run(self) -> None:
        while not self._stop.is_set():
            ws = WebSocketApp(self.url, on_message=self.on_message, on_open=self.on_open)
            with self._connection_lock:
                if self._stop.is_set():
                    break
                self._ws = ws
            try:
                ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as exc:
                logger.warning("WebSocket connection failed: %s", redact_urls(exc))
            finally:
                self._connected = False
            self._stop.wait(5)

    def close(self) -> None:
        self._stop.set()
        with self._connection_lock:
            if self._ws is not None:
                self._ws.close()
        self._connected = False

    def get_stats(self) -> dict:
        return {
            "connected": self._connected,
            "queued_total": self._accepted,
            "rejected_total": self._rejected,
            "dropped_total": self._dropped,
            "dispatch_errors_total": self._dispatch_errors,
            "queue_depth": self._trades.qsize(),
        }
