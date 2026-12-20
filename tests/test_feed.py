import asyncio
import json
from decimal import Decimal
from queue import Empty, Queue
from threading import Event
from unittest.mock import AsyncMock, Mock

import pytest
from websocket import WebSocketException, WebSocketTimeoutException

from trade_alerts.domain import MarketDetails, Trade
from trade_alerts.repositories.subscriptions import remove_subscription, save_subscription
from trade_alerts.services import feed
from trade_alerts.services.trade_monitor import TradeMonitor


class FakeSocket:
    def __init__(self):
        self.incoming = Queue()
        self.sent = Queue()
        self.closed = Event()

    def settimeout(self, timeout):
        pass

    def send(self, message):
        self.sent.put(message if message == "PING" else json.loads(message))

    def recv(self):
        try:
            message = self.incoming.get(timeout=0.02)
        except Empty:
            raise WebSocketTimeoutException() from None
        if isinstance(message, Exception):
            raise message
        return message

    def close(self, timeout):
        self.closed.set()


def recorded_trade(**fields):
    return {
        "event_type": "last_trade_price",
        "market": "condition-1",
        "asset_id": "yes",
        "price": "0.50",
        "size": "10000",
        "side": "BUY",
        **fields,
    }


def test_feed_validates_asset_and_condition_and_accepts_both_outcomes(monkeypatch):
    socket = FakeSocket()
    connect = Mock(return_value=socket)
    monkeypatch.setattr(feed, "create_connection", connect)
    trades = Queue()
    worker = feed.MarketFeed(trades)
    worker.start()
    try:
        connect.assert_not_called()
        worker.set_assets({"yes": "condition-1", "no": "condition-1"})
        assert socket.sent.get(timeout=2) == {
            "type": "market", "assets_ids": ["no", "yes"], "initial_dump": False,
        }
        socket.incoming.put("invalid JSON")
        socket.incoming.put(json.dumps([
            [],
            recorded_trade(event_type="book"),
            recorded_trade(asset_id=[]),
            recorded_trade(asset_id="foreign"),
            recorded_trade(market="another-condition"),
            recorded_trade(size=None),
            recorded_trade(size="NaN"),
            recorded_trade(size="wrong"),
            recorded_trade(size="0"),
            recorded_trade(price="1.01"),
            recorded_trade(price="0"),
            recorded_trade(),
            recorded_trade(asset_id="no", price=0.25, size="24000"),
        ]))
        assert trades.get(timeout=2) == Trade("condition-1", "yes", Decimal("0.50"), Decimal("10000"))
        assert trades.get(timeout=2) == Trade("condition-1", "no", Decimal("0.25"), Decimal("24000"))
        assert trades.empty()
    finally:
        worker.stop()
    assert socket.closed.is_set()


def test_feed_drops_overflow_and_continues_receiving(monkeypatch, caplog):
    socket = FakeSocket()
    monkeypatch.setattr(feed, "create_connection", Mock(return_value=socket))
    overflow = Event()
    warn = feed.logger.warning

    def log_overflow(message):
        warn(message)
        overflow.set()

    monkeypatch.setattr(feed.logger, "warning", log_overflow)
    trades = Queue(maxsize=1)
    worker = feed.MarketFeed(trades)
    worker.set_assets({"yes": "condition-1"})
    worker.start()
    try:
        assert socket.sent.get(timeout=2)["assets_ids"] == ["yes"]
        socket.incoming.put(json.dumps([recorded_trade(), recorded_trade(size="12000")]))
        assert overflow.wait(timeout=2)
        assert trades.get(timeout=2).size == 10000
        assert trades.empty()
        assert "Trade queue full" in caplog.text
        socket.incoming.put(json.dumps(recorded_trade(size="14000")))
        assert trades.get(timeout=2).size == 14000
    finally:
        worker.stop()


def test_feed_reconnects_with_latest_assets(monkeypatch):
    first, second = FakeSocket(), FakeSocket()
    connect = Mock(side_effect=[first, second])
    monkeypatch.setattr(feed, "create_connection", connect)
    worker = feed.MarketFeed(Queue())
    worker.set_assets({"yes": "condition-1"})
    worker.start()
    try:
        assert first.sent.get(timeout=2)["assets_ids"] == ["yes"]
        first.incoming.put(WebSocketException("connection lost"))
        assert first.closed.wait(timeout=2)
        worker.set_assets({"no": "condition-1"})
        assert second.sent.get(timeout=3) == {
            "type": "market", "assets_ids": ["no"], "initial_dump": False,
        }
        worker.set_assets({})
        assert second.sent.get(timeout=2) == {"operation": "unsubscribe", "assets_ids": ["no"]}
        assert second.closed.wait(timeout=2)
        assert connect.call_count == 2
    finally:
        worker.stop()


def test_feed_sends_text_heartbeat_and_retries_when_pong_is_missing(monkeypatch):
    first, second = FakeSocket(), FakeSocket()
    monkeypatch.setattr(feed, "create_connection", Mock(side_effect=[first, second]))
    monkeypatch.setattr(feed, "HEARTBEAT_INTERVAL", 0.1)
    worker = feed.MarketFeed(Queue())
    worker.set_assets({"yes": "condition-1"})
    worker.start()
    try:
        assert first.sent.get(timeout=2)["type"] == "market"
        assert first.sent.get(timeout=2) == "PING"
        first.incoming.put("PONG")
        assert first.sent.get(timeout=2) == "PING"
        assert first.closed.wait(timeout=2)
        assert second.sent.get(timeout=3)["assets_ids"] == ["yes"]
    finally:
        worker.stop()


def test_trade_monitor_uses_current_subscriptions_and_share_one_asset_subscription(postgres_db, monkeypatch):
    market = MarketDetails("condition-1", "market-1", "Will it rain?", {"yes": "Yes", "no": "No"})
    extra = MarketDetails("condition-2", "market-2", "Will it snow?", {"snow": "Yes"})
    save_subscription("1", market, Decimal("6000"))
    socket = FakeSocket()
    monkeypatch.setattr(feed, "create_connection", Mock(return_value=socket))
    runtime = TradeMonitor()
    sent = AsyncMock()

    async def next_frame():
        return await asyncio.to_thread(socket.sent.get, True, 2)

    async def scenario():
        messages = asyncio.Queue()

        async def send_message(chat_id, text):
            messages.put_nowait((chat_id, text))

        sent.send_message.side_effect = send_message
        await runtime.start(sent)
        try:
            assert (await next_frame())["assets_ids"] == ["no", "yes"]

            # A second chat and a threshold update leave the original asset union alone.
            await asyncio.to_thread(save_subscription, "2", market, Decimal("5000"))
            await asyncio.to_thread(save_subscription, "1", market, Decimal("5000"))
            await asyncio.to_thread(save_subscription, "2", extra, Decimal("5000"))
            runtime.subscriptions_changed()
            assert await next_frame() == {"operation": "subscribe", "assets_ids": ["snow"]}

            socket.incoming.put(json.dumps(recorded_trade(asset_id="no")))
            first = await asyncio.wait_for(messages.get(), timeout=2)
            second = await asyncio.wait_for(messages.get(), timeout=2)
            assert [first[0], second[0]] == ["1", "2"]
            assert "Will it rain? · No" in second[1]

            # A queued trade still uses the database even before the worker gets a refresh.
            await asyncio.to_thread(remove_subscription, "1", market.condition_id)
            socket.incoming.put(json.dumps(recorded_trade()))
            assert (await asyncio.wait_for(messages.get(), timeout=2))[0] == "2"

            await asyncio.to_thread(remove_subscription, "2", market.condition_id)
            runtime.subscriptions_changed()
            assert await next_frame() == {"operation": "unsubscribe", "assets_ids": ["no", "yes"]}
        finally:
            await runtime.stop()

    asyncio.run(scenario())
    assert socket.closed.is_set()


def test_trade_monitor_restores_two_market_thresholds_after_restart(postgres_db, monkeypatch):
    rain = MarketDetails("condition-1", "rain", "Will it rain?", {"yes": "Yes", "no": "No"})
    snow = MarketDetails("condition-2", "snow", "Will it snow?", {"snow": "Yes", "clear": "No"})
    save_subscription("1", rain, Decimal("10"))
    save_subscription("1", snow, Decimal("50"))
    first, second = FakeSocket(), FakeSocket()
    monkeypatch.setattr(feed, "create_connection", Mock(side_effect=[first, second]))

    async def assert_alerts(socket, expected):
        sender = AsyncMock()
        messages = asyncio.Queue()

        async def send_message(chat_id, text):
            messages.put_nowait((chat_id, text))

        sender.send_message.side_effect = send_message
        monitor = TradeMonitor()
        await monitor.start(sender)
        try:
            opening = await asyncio.to_thread(socket.sent.get, True, 2)
            assert opening["assets_ids"] == ["clear", "no", "snow", "yes"]
            socket.incoming.put(json.dumps([
                recorded_trade(market=snow.condition_id, asset_id="snow", size="80"),  # $40
                recorded_trade(size="80"),  # $40
                recorded_trade(market=snow.condition_id, asset_id="snow", size="120"),  # $60
            ]))
            observed = [await asyncio.wait_for(messages.get(), timeout=2) for _ in expected]
            assert observed == expected
            assert messages.empty()
        finally:
            await monitor.stop()

    expected = [
        ("1", "Will it rain? · Yes\nTrade value: $40.00\nYour alert limit: $10.00"),
        ("1", "Will it snow? · Yes\nTrade value: $60.00\nYour alert limit: $50.00"),
    ]
    asyncio.run(assert_alerts(first, expected))
    postgres_db.dispose()
    asyncio.run(assert_alerts(second, expected))
    assert first.closed.is_set() and second.closed.is_set()
