"""Exercise the installed bot with a real test database and simulated Telegram requests."""

import asyncio
import json
import os
from unittest.mock import patch

from sqlalchemy import inspect
from telegram.request import HTTPXRequest

from trade_alerts.repositories.session import engine
from trade_alerts.telegram import bot

CHAT_ID = 101
BOT_USER = {"id": 123456, "is_bot": True, "first_name": "Smoke", "username": "ci_smoke_bot"}
HUMAN_USER = {"id": CHAT_ID, "is_bot": False, "first_name": "Test"}
CHAT = {"id": CHAT_ID, "type": "private"}
MESSAGE = {"message_id": 1, "date": 1700000000, "chat": CHAT}


def main() -> None:
    application = bot.build_application(os.environ["BOT_TOKEN"])
    update_sent = False
    replies = []

    async def telegram_request(self, url, method, request_data=None, **timeouts):
        nonlocal update_sent
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "getMe":
            result = BOT_USER
        elif endpoint == "deleteWebhook":
            result = True
        elif endpoint == "getUpdates":
            result = []
            if not update_sent:
                update_sent = True
                result = [{
                    "update_id": 1,
                    "message": {
                        **MESSAGE,
                        "from": HUMAN_USER,
                        "text": "/help",
                        "entities": [{"type": "bot_command", "offset": 0, "length": 5}],
                    },
                }]
            else:
                await asyncio.sleep(0.05)
        elif endpoint == "sendMessage":
            replies.append(request_data.parameters)
            result = {**MESSAGE, "message_id": 2}
            asyncio.get_running_loop().call_soon(application.stop_running)
        else:
            raise AssertionError(f"Unexpected Telegram API endpoint: {endpoint}")

        return 200, json.dumps({"ok": True, "result": result}).encode()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.call_later(20, application.stop_running)

    with patch.object(HTTPXRequest, "do_request", telegram_request):
        application.run_polling(bootstrap_retries=0)

    assert {"market", "subscription"} <= set(inspect(engine).get_table_names())
    assert len(replies) == 1
    assert int(replies[0]["chat_id"]) == CHAT_ID
    assert "/track" in replies[0]["text"]
    print("The built bot initialized PostgreSQL, polled Telegram, and replied to /help.")


if __name__ == "__main__":
    main()
