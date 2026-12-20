import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from time import monotonic
from uuid import uuid4

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatType
from telegram.ext import ContextTypes

from trade_alerts.domain import MarketDetails
from trade_alerts.repositories.subscriptions import save_subscriptions

PAGE_SIZE = 8
PICKER_TTL = 600
CALLBACK = re.compile(r"(pick|page|save):([a-f0-9]{12}):([0-9]{1,6})\Z")
EXPIRED = "This picker has expired. Run /track again."


@dataclass
class Picker:
    markets: tuple[MarketDetails, ...]
    limit: Decimal
    chat_id: int
    user_id: int
    request_id: str = field(default_factory=lambda: uuid4().hex[:12])
    expires_at: float = field(default_factory=lambda: monotonic() + PICKER_TTL)
    selected: set[int] = field(default_factory=set)

    @property
    def expired(self) -> bool:
        return monotonic() >= self.expires_at

    def keyboard(self, page: int) -> InlineKeyboardMarkup:
        start = page * PAGE_SIZE
        end = start + PAGE_SIZE
        buttons = [
            [InlineKeyboardButton(
                f"{'☑' if index in self.selected else '☐'} {market.question}",
                callback_data=f"pick:{self.request_id}:{index}",
            )]
            for index, market in enumerate(self.markets[start:end], start=start)
        ]
        navigation = []
        if page > 0:
            navigation.append(InlineKeyboardButton("Previous", callback_data=f"page:{self.request_id}:{page - 1}"))
        if end < len(self.markets):
            navigation.append(InlineKeyboardButton("Next", callback_data=f"page:{self.request_id}:{page + 1}"))
        if navigation:
            buttons.append(navigation)
        buttons.append([InlineKeyboardButton(
            f"Track selected ({len(self.selected)})", callback_data=f"save:{self.request_id}:0"
        )])
        return InlineKeyboardMarkup(buttons)


async def handle_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    on_subscription_change: Callable[[], None] | None = None,
) -> None:
    query = update.callback_query
    chat = update.effective_chat
    if chat is None or chat.type != ChatType.PRIVATE or not isinstance(query.message, Message):
        await query.answer()
        return

    callback = CALLBACK.fullmatch(query.data or "")
    picker = context.chat_data.get("picker")
    if callback is None or picker is None:
        await query.answer(EXPIRED, show_alert=True)
        return
    operation, request_id, position = callback.groups()
    if picker.chat_id != chat.id or picker.user_id != query.from_user.id or picker.request_id != request_id:
        await query.answer(EXPIRED, show_alert=True)
        return
    if picker.expired:
        context.chat_data.pop("picker")
        await query.answer(EXPIRED, show_alert=True)
        return

    index = int(position)
    if operation == "page":
        if index * PAGE_SIZE >= len(picker.markets):
            await query.answer(EXPIRED, show_alert=True)
            return
        await query.answer()
        await query.edit_message_reply_markup(reply_markup=picker.keyboard(index))
        return

    if operation == "pick":
        if index >= len(picker.markets):
            await query.answer(EXPIRED, show_alert=True)
            return
        await query.answer()
        if index in picker.selected:
            picker.selected.remove(index)
        else:
            picker.selected.add(index)
        await query.edit_message_reply_markup(reply_markup=picker.keyboard(index // PAGE_SIZE))
        return

    if not picker.selected:
        await query.answer("Select at least one market first.", show_alert=True)
        return

    await query.answer()
    markets = [picker.markets[index] for index in sorted(picker.selected)]
    await asyncio.to_thread(save_subscriptions, str(chat.id), markets, picker.limit)
    if on_subscription_change is not None:
        on_subscription_change()
    context.chat_data.pop("picker")
    if len(markets) == 1:
        confirmation = f"Tracking {markets[0].slug} at ${picker.limit:,.2f}."
    else:
        confirmation = f"Tracking {len(markets)} markets at ${picker.limit:,.2f} each. Use /tracked to see them."
    await query.edit_message_text(confirmation, reply_markup=None)
