import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from trade_alerts.domain import MarketDetails, SubscriptionDetails, Trade
from trade_alerts.repositories.subscriptions import (
    save_subscription,
    subscriptions_for_market,
)
from trade_alerts.services.alerts import deliver_alerts
from trade_alerts.services.trades import parse_trade
from trade_alerts.telegram.sender import TelegramSender


@pytest.fixture
def market():
    return MarketDetails(
        condition_id="condition-1",
        slug="will-it-rain",
        question="Will it rain?",
        outcomes={"yes-token": "Yes", "no-token": "No"},
    )


@pytest.fixture
def sender():
    return AsyncMock()


@pytest.fixture
def trade_event(market):
    return {
        "event_type": "last_trade_price",
        "market": market.condition_id,
        "asset_id": "yes-token",
        "price": "0.50",
        "size": "10000",
        "side": "BUY",
    }


def test_replay_notifies_only_matching_chats(market, sender, trade_event):
    def subscription(chat_id, limit, market_id=market.condition_id):
        return SubscriptionDetails(chat_id, market_id, market.slug, "Rain & <wind>?", Decimal(limit))

    subscriptions = [
        subscription("chat-1", "5000"),
        subscription("chat-2", "6000"),
        subscription("other-market-chat", "1", "another-condition"),
    ]

    async def replay():
        events = [
            {**trade_event, "size": "9999.98"},  # $4,999.99
            {**trade_event, "size": "9999.999"},  # Rounds to $5,000.00 for display.
            {**trade_event, "size": "6000"},
            {**trade_event, "size": "6000"},
            {**trade_event, "asset_id": "unknown-token"},
            trade_event,
            {**trade_event, "asset_id": "no-token", "size": "12000"},
        ]
        deliveries = []
        for event in events:
            trade = parse_trade(market.condition_id, event)
            assert trade is not None
            deliveries.append(await deliver_alerts(trade, subscriptions, market.outcomes, sender))

        other_event = {**trade_event, "market": "another-condition", "asset_id": "other-yes-token"}
        other_trade = parse_trade("another-condition", other_event)
        assert other_trade is not None
        deliveries.append(
            await deliver_alerts(other_trade, subscriptions, {"other-yes-token": "Yes"}, sender)
        )
        return deliveries

    assert asyncio.run(replay()) == [
        [], [], [], [], [], ["chat-1"], ["chat-1", "chat-2"], ["other-market-chat"]
    ]
    assert sender.send_message.await_args_list[0].kwargs == {
        "chat_id": "chat-1",
        "text": "Rain & <wind>? · Yes\nTrade value: $5,000.00\nYour alert limit: $5,000.00",
    }
    assert "Rain & <wind>? · No" in sender.send_message.await_args_list[2].kwargs["text"]


@pytest.mark.parametrize(
    ("size", "expected_deliveries"),
    [("9999.98", 0), ("10000", 1)],
)
def test_alerts_when_trade_meets_or_exceeds_limit(postgres_db, market, sender, size, expected_deliveries):
    save_subscription("chat-1", market, Decimal("5000"))
    trade = Trade(market.condition_id, "yes-token", Decimal("0.50"), Decimal(size))

    delivered = asyncio.run(
        deliver_alerts(trade, subscriptions_for_market(market.condition_id), market.outcomes, sender)
    )

    assert len(delivered) == expected_deliveries
    assert sender.send_message.await_count == expected_deliveries
    if expected_deliveries:
        assert "$5,000.00" in sender.send_message.await_args.kwargs["text"]
        assert "Yes" in sender.send_message.await_args.kwargs["text"]


def test_separate_trades_are_compared_individually(postgres_db, market, sender):
    save_subscription("chat-1", market, Decimal("5000"))
    subscriptions = subscriptions_for_market(market.condition_id)

    for _ in range(2):
        asyncio.run(
            deliver_alerts(
                Trade(market.condition_id, "yes-token", Decimal("1"), Decimal("3000")),
                subscriptions,
                market.outcomes,
                sender,
            )
        )

    sender.send_message.assert_not_awaited()


def test_one_failed_chat_does_not_prevent_delivery_to_another(postgres_db, market, sender):
    save_subscription("chat-1", market, Decimal("5000"))
    save_subscription("chat-2", market, Decimal("2000"))
    sender.send_message.side_effect = [RuntimeError("chat unavailable"), None]
    trade = Trade(market.condition_id, "no-token", Decimal("0.5"), Decimal("10000"))

    delivered = asyncio.run(
        deliver_alerts(trade, subscriptions_for_market(market.condition_id), market.outcomes, sender)
    )

    assert delivered == ["chat-2"]
    assert sender.send_message.await_count == 2
    assert "No" in sender.send_message.await_args_list[1].kwargs["text"]


@pytest.mark.parametrize(
    "message",
    [
        {"event_type": "book"},
        {"event_type": "last_trade_price", "market": "other", "asset_id": "yes-token", "price": "0.5", "size": "10"},
        {"event_type": "last_trade_price", "market": "condition-1", "asset_id": "yes-token", "price": "nan", "size": "10"},
        {"event_type": "last_trade_price", "market": "condition-1", "asset_id": "yes-token", "price": "invalid", "size": "10"},
        {"event_type": "last_trade_price", "market": "condition-1", "asset_id": "yes-token", "price": "0.5", "size": None},
        {"event_type": "last_trade_price", "market": "condition-1", "asset_id": "yes-token", "price": "0", "size": "10"},
    ],
)
def test_parse_trade_ignores_messages_that_are_not_valid_trades(message):
    assert parse_trade("condition-1", message) is None


def test_parse_trade_accepts_valid_feed_message():
    message = {
        "event_type": "last_trade_price",
        "market": "condition-1",
        "asset_id": "yes-token",
        "price": "0.5",
        "size": "10",
    }

    assert parse_trade("condition-1", message) == Trade(
        "condition-1", "yes-token", Decimal("0.5"), Decimal("10")
    )


def test_telegram_sender_sets_bounded_timeouts():
    bot = AsyncMock()
    sender = TelegramSender(bot)

    asyncio.run(sender.send_message("chat-1", "Trade alert"))

    assert bot.send_message.await_args.kwargs["connect_timeout"] == 5
    assert bot.send_message.await_args.kwargs["read_timeout"] == 10
    assert bot.send_message.await_args.kwargs["write_timeout"] == 10
    assert bot.send_message.await_args.kwargs["pool_timeout"] == 5
    assert bot.send_message.await_args.kwargs["parse_mode"] is None
