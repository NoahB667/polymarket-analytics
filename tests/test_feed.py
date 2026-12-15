import json
from threading import Event
from unittest.mock import Mock, patch

from trade_alerts.services.feed import MarketTradeStream


def trade(**fields):
    return {
        "event_type": "last_trade_price",
        "market": "0xmarket123",
        "asset_id": "12345",
        "price": "0.50",
        "size": "500.0",
        "side": "BUY",
        **fields,
    }


def test_python_ingestion_filters_and_dispatches_in_order():
    redis = Mock()
    redis.pipeline.return_value.execute.return_value = (
        "Will anti-gravity be solved?",
        {"12345": "Yes"},
    )
    received = Event()
    delivered = []

    def accept(details):
        delivered.append(details)
        if len(delivered) == 3:
            received.set()

    stream = MarketTradeStream(
        url="wss://example.test",
        token_ids=["12345"],
        message_callback=accept,
        redis_client=redis,
    )
    try:
        with patch("trade_alerts.services.markets.requests.get") as request:
            stream.on_message(None, "PONG")
            stream.on_message(None, "invalid JSON")
            stream.on_message(None, json.dumps(trade()))
            stream.on_message(None, json.dumps([
                trade(event_type="book"),
                trade(size="NaN"),
                trade(price=0.4, size=25),
                trade(asset_id="unsolicited"),
                trade(size="100000", side="SELL"),
            ]))
            assert received.wait(timeout=2)
            request.assert_not_called()

        assert [item["usd"] for item in delivered] == [250.0, 10.0, 50_000.0]
        assert delivered[0] == {
            "market": "0xmarket123",
            "asset_id": "12345",
            "price": 0.50,
            "size": 500.0,
            "usd": 250.0,
            "side": "BUY",
            "question": "Will anti-gravity be solved?",
            "outcome": "Yes",
        }
        assert delivered[-1]["side"] == "SELL"
        assert stream.get_stats()["rejected_total"] == 3
        assert stream.get_stats()["dropped_total"] == 0
        redis.pipeline.assert_called_once()
    finally:
        stream.close()
        stream._consumer_thread.join(timeout=1)


def test_python_ingestion_replays_a_burst_without_dropping_or_reordering():
    redis = Mock()
    redis.pipeline.return_value.execute.return_value = ("Question", {"12345": "Yes"})
    received = Event()
    sizes = []

    def accept(details):
        sizes.append(details["size"])
        if len(sizes) == 1000:
            received.set()

    stream = MarketTradeStream("wss://example.test", ["12345"], accept, redis)
    try:
        batch = [trade(size=size) for size in range(1, 1001)]
        stream.on_message(None, json.dumps(batch))
        assert received.wait(timeout=3)
        assert sizes == list(range(1, 1001))
        assert stream.get_stats()["dropped_total"] == 0
    finally:
        stream.close()
        stream._consumer_thread.join(timeout=1)


def test_reconnect_resubscribes_to_the_same_tokens(monkeypatch):
    stream = MarketTradeStream("wss://example.test", ["1", "2"], Mock())
    sockets = []
    stop_wait = stream._stop.wait

    def connect(url, *, on_message, on_open):
        socket = Mock()
        sockets.append(socket)

        def run_forever(**kwargs):
            on_open(socket)
            if len(sockets) == 2:
                stream.close()

        socket.run_forever.side_effect = run_forever
        return socket

    monkeypatch.setattr("trade_alerts.services.feed.WebSocketApp", connect)
    monkeypatch.setattr(stream, "_send_ping", Mock())
    monkeypatch.setattr(stream._stop, "wait", lambda timeout: stop_wait(0))
    try:
        stream.run()
        expected = {"assets_ids": ["1", "2"], "type": "market"}
        assert [json.loads(socket.send.call_args.args[0]) for socket in sockets] == [expected, expected]
        assert not stream.get_stats()["connected"]
    finally:
        stream.close()
        stream._consumer_thread.join(timeout=1)
