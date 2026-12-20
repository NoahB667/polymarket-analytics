import asyncio
from collections.abc import Callable, Iterator

from telegram import Update
from telegram.constants import MessageLimit
from telegram.ext import ContextTypes

from trade_alerts.domain import parse_limit
from trade_alerts.repositories.subscriptions import (
    list_subscriptions,
    remove_subscription,
    save_subscription,
)
from trade_alerts.services.market_target import parse_target
from trade_alerts.services.markets import MarketLookupError, resolve_markets
from trade_alerts.telegram.picker import Picker

TRACK_USAGE = "Usage: /track <Polymarket link or slug> <USD limit>"
UNTRACK_USAGE = "Usage: /untrack <market link or slug from /tracked>"
COMMAND_GUIDE = (
    "/track <link-or-slug> <limit> — track a market or change its threshold\n"
    "/tracked — list your saved markets\n"
    "/untrack <market-link-or-slug> — stop tracking a market\n"
    "/help — show this guide\n\n"
    "Example: /track <market-slug> 5000"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Welcome to the Polymarket Live Trades Bot!\n\n"
        "Follow the markets you care about and set a minimum trade size in USD. "
        "I’ll notify you when a live trade meets or exceeds your threshold.\n\n"
        + COMMAND_GUIDE
    )


async def show_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(COMMAND_GUIDE)


async def track(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    on_subscription_change: Callable[[], None] | None = None,
) -> None:
    message = update.effective_message
    if len(context.args) != 2:
        await message.reply_text(TRACK_USAGE)
        return

    try:
        limit = parse_limit(context.args[1])
        target = parse_target(context.args[0])
    except ValueError as exc:
        await message.reply_text(str(exc))
        return

    try:
        markets = await asyncio.to_thread(resolve_markets, target)
    except MarketLookupError:
        await message.reply_text("Polymarket is temporarily unavailable. Try /track again later.")
        return

    if not markets:
        await message.reply_text("No trackable markets were found for that link or slug.")
        return

    chat_id = update.effective_chat.id
    if len(markets) == 1:
        market = markets[0]
        await asyncio.to_thread(save_subscription, str(chat_id), market, limit)
        if on_subscription_change is not None:
            on_subscription_change()
        context.chat_data.pop("picker", None)
        await message.reply_text(f"Tracking {market.slug} at ${limit:,.2f}.")
        return

    picker = Picker(tuple(markets), limit, chat_id, update.effective_user.id)
    await message.reply_text(
        f"Select one or more markets to track at ${limit:,.2f} each, then tap Track selected.",
        reply_markup=picker.keyboard(0),
    )
    context.chat_data["picker"] = picker


def _message_chunks(text: str) -> Iterator[str]:
    # A Unicode character can take two UTF-16 units.
    limit = MessageLimit.MAX_TEXT_LENGTH // 2
    while len(text) > limit:
        split = text.rfind("\n", 0, limit + 1)
        if split < 1:
            split = limit
        yield text[:split]
        text = text[split:].lstrip("\n")
    if text:
        yield text


async def tracked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    subscriptions = await asyncio.to_thread(list_subscriptions, str(update.effective_chat.id))
    if not subscriptions:
        await update.effective_message.reply_text("You have no tracked markets. Use /track to add one.")
        return
    entries = "\n\n".join(
        f"{item.market_question}\n{item.market_slug} · ${item.limit_usd:,.2f}"
        for item in subscriptions
    )
    for chunk in _message_chunks(entries):
        await update.effective_message.reply_text(chunk)


async def untrack(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    on_subscription_change: Callable[[], None] | None = None,
) -> None:
    message = update.effective_message
    if len(context.args) != 1:
        await message.reply_text(UNTRACK_USAGE)
        return
    try:
        target = parse_target(context.args[0])
    except ValueError:
        await message.reply_text(UNTRACK_USAGE)
        return
    chat_id = str(update.effective_chat.id)
    subscriptions = await asyncio.to_thread(list_subscriptions, chat_id)
    market = next((item for item in subscriptions if item.market_slug == target.slug), None)
    if market is None and target.kind == "event":
        await message.reply_text(
            "This event link doesn’t match a market you track. Use /tracked to find the market slug."
        )
        return
    if market is None or not await asyncio.to_thread(remove_subscription, chat_id, market.market_id):
        await message.reply_text("You are not tracking that market.")
        return
    if on_subscription_change is not None:
        on_subscription_change()
    await message.reply_text(f"Stopped tracking {market.market_slug}.")
