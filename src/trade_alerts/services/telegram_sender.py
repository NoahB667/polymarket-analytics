import logging

from telegram import Bot


def configure_telegram_logging() -> None:
    """Call before creating the Bot, which logs its token-bearing URL at DEBUG."""
    for name in ("telegram", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


class TelegramSender:
    def __init__(self, bot: Bot):
        configure_telegram_logging()
        self._bot = bot

    async def send_message(self, chat_id: str, text: str) -> None:
        await self._bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=None,
            connect_timeout=5,
            read_timeout=10,
            write_timeout=10,
            pool_timeout=5,
        )
