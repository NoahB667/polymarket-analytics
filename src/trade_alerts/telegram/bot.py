import asyncio
import logging
import os

from sqlalchemy.exc import SQLAlchemyError
from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, filters

from trade_alerts.repositories.session import init_db
from trade_alerts.telegram import commands, picker
from trade_alerts.telegram.sender import configure_telegram_logging


logger = logging.getLogger(__name__)


async def _init_db(application: Application) -> None:
    await asyncio.to_thread(init_db)


async def _handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.warning("Bot update failed (%s)", type(context.error).__name__)
    if isinstance(context.error, SQLAlchemyError) and isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text("The subscription database is unavailable. Please try again.")


def build_application(token: str) -> Application:
    configure_telegram_logging()
    logging.getLogger("telegram.ext.Application").setLevel(logging.INFO)
    # Sequential updates keep picker validation and subscription writes ordered.
    application = Application.builder().token(token).concurrent_updates(False).post_init(_init_db).build()
    command_callbacks = {
        "start": commands.start,
        "help": commands.show_help,
        "track": commands.track,
        "tracked": commands.tracked,
        "untrack": commands.untrack,
    }
    for command, callback in command_callbacks.items():
        application.add_handler(CommandHandler(command, callback, filters=filters.ChatType.PRIVATE))
    application.add_handler(CallbackQueryHandler(picker.handle_callback, pattern=picker.CALLBACK))
    application.add_error_handler(_handle_error)
    return application


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    build_application(os.environ["BOT_TOKEN"]).run_polling(
        allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
        bootstrap_retries=0,
    )


if __name__ == "__main__":
    main()
