import logging
import os
import httpx
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from core.log_sanitizer import redact_urls

# httpx logs full request URLs at INFO level, and Telegram's Bot API embeds
# the bot token directly in the URL path (not a header) -- this is the same
# leak fixed for the fastapi service's logging (see db.py); this process
# runs independently and never imports db.py, so it needs the same explicit
# suppression rather than inheriting it.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
FASTAPI_URL = os.getenv("FASTAPI_URL", "http://127.0.0.1:8000")

# Commands
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('Use /track <slug> to start collecting a market’s trade history. Unusual trade alerts are not active yet.')

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('Commands:\n/track <slug> - Start tracking\n/untrack <slug> - Stop tracking')

async def track_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) != 1:
        await update.message.reply_text("Usage: /track <slug>")
        return

    slug = context.args[0]
    chat_id = update.effective_chat.id

    try:
        url = f"{FASTAPI_URL}/get-live-trades/{slug}"

        params = {'chat_id': chat_id}
        
        async with httpx.AsyncClient() as client:
            response = await client.get(url, params=params, timeout=10.0)
            
        if response.status_code == 200:
            await update.message.reply_text(f"Tracking started. The market’s trade history is being collected.")
        else:
            await update.message.reply_text(f"Server error: {response.text}")
    except httpx.RequestError as exc:
        logging.warning("Bot could not reach the API: %s", redact_urls(exc))
        await update.message.reply_text("Failed to reach the API.")

async def untrack_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /untrack <slug>")
        return

    slug = context.args[0]
    chat_id = update.effective_chat.id

    url = f"{FASTAPI_URL}/untrack/{slug}"
    params = {'chat_id': chat_id}

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(url, params=params, timeout=10.0)
            
        if response.status_code == 200:
             await update.message.reply_text(f"Stopped tracking: {slug}")
        elif response.status_code == 404:
             await update.message.reply_text(f"You are not currently tracking: {slug}")
        else:
             await update.message.reply_text(f"Error: {response.text}")
    except httpx.RequestError as exc:
        logging.warning("Bot could not reach the API: %s", redact_urls(exc))
        await update.message.reply_text("Failed to reach the API.")

async def error(update: object, context: ContextTypes.DEFAULT_TYPE):
    logging.error("Telegram handler failed: %s", redact_urls(context.error))


def main():
    print('Starting bot')
    if not BOT_TOKEN:
        print("bot: BOT_TOKEN not set")
        return
    app = Application.builder().token(BOT_TOKEN).build()

    # Commands
    app.add_handler(CommandHandler('start', start_command))
    app.add_handler(CommandHandler('track', track_command))
    app.add_handler(CommandHandler('untrack', untrack_command))
    app.add_handler(CommandHandler('help', help_command))

    # Errors
    app.add_error_handler(error)

    # Polls the bot
    print('Polling')
    app.run_polling()

if __name__ == '__main__':
    main()
