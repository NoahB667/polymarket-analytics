import logging
from traceback import format_exception

from telegram import Bot


class _RedactBotToken(logging.Filter):
    def __init__(self, token: str):
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if self._token in message:
            record.msg = message.replace(self._token, "[redacted]")
            record.args = ()
        if record.exc_info:
            traceback = "".join(format_exception(*record.exc_info))
            if self._token in traceback:
                record.exc_text = traceback.replace(self._token, "[redacted]").rstrip()
                record.exc_info = None
        return True


def configure_telegram_logging(token: str | None = None) -> None:
    """Call before creating the Bot, which logs its token-bearing URL at DEBUG."""
    for name in ("telegram", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if token:
        redact = _RedactBotToken(token)
        # Telegram's polling bootstrap can log exceptions containing the token.
        for name in ("telegram.ext", "telegram.ext.Application", "telegram.ext.Updater", "httpx"):
            logger = logging.getLogger(name)
            for existing in logger.filters[:]:
                if isinstance(existing, _RedactBotToken):
                    logger.removeFilter(existing)
            logger.addFilter(redact)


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
