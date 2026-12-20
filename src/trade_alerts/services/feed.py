"""Receive Polymarket trades on a worker thread."""

import json
import logging
from collections.abc import Mapping
from decimal import Decimal
from queue import Full, Queue
from threading import Condition, Event, Thread
from time import monotonic

from websocket import WebSocket, WebSocketException, WebSocketTimeoutException, create_connection

from trade_alerts.domain import Trade
from trade_alerts.services.trades import parse_trade

logger = logging.getLogger(__name__)
MARKET_STREAM_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
HEARTBEAT_INTERVAL = 10
RECEIVE_TIMEOUT = 1
CONNECT_TIMEOUT = 5
MAX_BACKOFF = 30


class MarketFeed:
    def __init__(self, trades: Queue[Trade]):
        self._trades = trades
        self._assets: dict[str, str] = {}
        self._changed = Condition()
        self._stopped = Event()
        self._thread = Thread(target=self._run, name="polymarket-feed", daemon=True)
        self._next_overflow_warning = 0.0

    def set_assets(self, assets: Mapping[str, str]) -> None:
        """Replace the desired mapping from outcome asset ID to market condition ID."""
        with self._changed:
            self._assets = dict(assets)
            self._changed.notify()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Wake an idle worker and wait for it to close its socket."""
        with self._changed:
            self._stopped.set()
            self._changed.notify()
        if self._thread.ident is not None:
            self._thread.join()

    def _snapshot(self) -> dict[str, str]:
        with self._changed:
            return self._assets

    def _run(self) -> None:
        backoff = 1
        while not self._stopped.is_set():
            with self._changed:
                self._changed.wait_for(lambda: self._assets or self._stopped.is_set())
            if self._stopped.is_set():
                return

            socket = None
            connected_at = None
            try:
                socket = create_connection(MARKET_STREAM_URL, timeout=CONNECT_TIMEOUT)
                socket.settimeout(RECEIVE_TIMEOUT)
                connected_at = monotonic()
                self._receive(socket)
                backoff = 1
            except (OSError, WebSocketException) as error:
                if self._stopped.is_set():
                    return
                if connected_at is not None and monotonic() - connected_at >= 2 * HEARTBEAT_INTERVAL:
                    backoff = 1
                logger.warning("Polymarket feed disconnected (%s). Retrying in %s seconds.",
                               type(error).__name__, backoff)
            finally:
                if socket is not None:
                    socket.close(timeout=0)

            if self._snapshot() and not self._stopped.is_set():
                self._stopped.wait(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)

    def _receive(self, socket: WebSocket) -> None:
        assets = self._snapshot()
        if not assets or self._stopped.is_set():
            return
        subscribed = set(assets)
        socket.send(json.dumps({"type": "market", "assets_ids": sorted(subscribed), "initial_dump": False}))
        logger.info("Polymarket feed subscribed to %s outcomes.", len(subscribed))
        next_ping = monotonic() + HEARTBEAT_INTERVAL
        pong_deadline = None

        while not self._stopped.is_set():
            wanted = set(self._snapshot())
            for operation, difference in (("subscribe", wanted - subscribed), ("unsubscribe", subscribed - wanted)):
                if difference:
                    socket.send(json.dumps({"operation": operation, "assets_ids": sorted(difference)}))
            subscribed = wanted
            if not subscribed:
                return

            now = monotonic()
            if pong_deadline is not None and now >= pong_deadline:
                raise WebSocketTimeoutException("Polymarket heartbeat timed out.")
            if pong_deadline is None and now >= next_ping:
                socket.send("PING")
                pong_deadline = now + HEARTBEAT_INTERVAL
                next_ping = pong_deadline

            try:
                payload = socket.recv()
            except WebSocketTimeoutException:
                continue
            if not payload:
                raise WebSocketException("Polymarket closed the market socket.")
            if payload in ("PONG", b"PONG"):
                pong_deadline = None
                continue
            self._enqueue_trades(payload)

    def _enqueue_trades(self, payload: str | bytes) -> None:
        try:
            data = json.loads(payload, parse_float=Decimal)
        except (ValueError, ArithmeticError):
            return
        assets = self._snapshot()
        for message in data if isinstance(data, list) else [data]:
            if not isinstance(message, dict):
                continue
            asset_id = message.get("asset_id")
            market_id = assets.get(asset_id) if isinstance(asset_id, str) else None
            if market_id is None:
                continue
            trade = parse_trade(market_id, message)
            if trade is not None:
                try:
                    self._trades.put_nowait(trade)
                except Full:
                    now = monotonic()
                    if now >= self._next_overflow_warning:
                        logger.warning("Trade queue full. Dropping incoming trades until space is available.")
                        self._next_overflow_warning = now + 30
