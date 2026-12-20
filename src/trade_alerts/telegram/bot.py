import asyncio
import logging
import os
from functools import partial

from sqlalchemy.exc import SQLAlchemyError
from telegram import Update
from telegram.error import InvalidToken, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, filters

from trade_alerts.repositories.session import init_db
from trade_alerts.services.trade_monitor import TradeMonitor
from trade_alerts.telegram import commands, picker
from trade_alerts.telegram.sender import TelegramSender, configure_telegram_logging


logger = logging.getLogger(__name__)


async def _start_monitor(monitor: TradeMonitor, application: Application) -> None:
    await asyncio.to_thread(init_db)
    await monitor.start(TelegramSender(application.bot))


async def _stop_monitor(monitor: TradeMonitor, application: Application) -> None:
    await monitor.stop()


async def _handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.warning("Bot update failed (%s)", type(context.error).__name__)
    if isinstance(context.error, SQLAlchemyError) and isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text("The subscription database is unavailable. Please try again.")


def build_application(token: str) -> Application:
    configure_telegram_logging(token)
    logging.getLogger("telegram.ext.Application").setLevel(logging.INFO)
    monitor = TradeMonitor()
    refresh = monitor.subscriptions_changed
    stop = partial(_stop_monitor, monitor)
    # Sequential updates keep picker validation and subscription writes ordered.
    application = (
        Application.builder().token(token).concurrent_updates(False)
        .post_init(partial(_start_monitor, monitor))
        .post_stop(stop).post_shutdown(stop).build()
    )
    command_callbacks = {
        "start": commands.start,
        "help": commands.show_help,
        "track": partial(commands.track, on_subscription_change=refresh),
        "tracked": commands.tracked,
        "untrack": partial(commands.untrack, on_subscription_change=refresh),
    }
    for command, callback in command_callbacks.items():
        application.add_handler(CommandHandler(command, callback, filters=filters.ChatType.PRIVATE))
    select_market = partial(picker.handle_callback, on_subscription_change=refresh)
    application.add_handler(CallbackQueryHandler(select_market, pattern=picker.CALLBACK))
    application.add_error_handler(_handle_error)
    return application


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    try:
        build_application(os.environ["BOT_TOKEN"]).run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
            bootstrap_retries=0,
        )
    except InvalidToken:
        logger.error("Telegram rejected BOT_TOKEN. Check the token in .env.")
        raise SystemExit(1) from None
    except TelegramError as error:
        logger.error("The bot could not start Telegram polling (%s).", type(error).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
