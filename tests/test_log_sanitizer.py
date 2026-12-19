import asyncio
import logging
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
from telegram import Bot
from telegram.request import HTTPXRequest

from trade_alerts.repositories.subscriptions import SubscriptionDetails
from trade_alerts.services.alerts import Trade, deliver_alerts
from trade_alerts.services.telegram_sender import TelegramSender, configure_telegram_logging


def test_telegram_replay_keeps_bot_token_out_of_delivery_logs(caplog):
    token = "123456:FAKE_TEST_TOKEN"
    sent = []

    def respond(request):
        sent.append(parse_qs(request.content.decode()))
        if len(sent) == 1:
            return httpx.Response(
                400,
                json={"ok": False, "description": f"Bad Request: {request.url}"},
            )
        return httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "message_id": 42,
                    "date": 1700000000,
                    "chat": {"id": 2, "type": "private"},
                },
            },
        )

    async def replay():
        request = HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(respond)})
        bot = Bot(token, request=request)
        sender = TelegramSender(bot)
        trade = Trade("market", "yes", Decimal("0.5"), Decimal("10000"))
        subscriptions = [
            SubscriptionDetails(chat_id, "market", "rain", "Rain?", Decimal("5000"))
            for chat_id in ("1", "2")
        ]
        try:
            return await deliver_alerts(trade, subscriptions, {"yes": "Yes"}, sender)
        finally:
            await request.shutdown()

    caplog.set_level(logging.DEBUG)
    for name in ("telegram", "httpx", "httpcore"):
        caplog.set_level(logging.DEBUG, logger=name)
    configure_telegram_logging()

    assert asyncio.run(replay()) == ["2"]
    assert [message["chat_id"] for message in sent] == [["1"], ["2"]]
    assert sent[1]["text"] == ["Rain? · Yes\nTrade value: $5,000.00\nYour alert limit: $5,000.00"]
    assert "parse_mode" not in sent[1]
    assert "Alert delivery failed for chat 1 (BadRequest)" in caplog.text
    assert token not in caplog.text
