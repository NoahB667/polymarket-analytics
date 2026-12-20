import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram import Chat, Message, MessageEntity, Update, User
from telegram.constants import ChatType
from telegram.ext import CommandHandler

from trade_alerts.telegram import bot, commands, picker
from trade_alerts.domain import MarketDetails
from trade_alerts.repositories.subscriptions import list_subscriptions
from trade_alerts.services.markets import MarketLookupError


@pytest.fixture
def markets():
    return [
        MarketDetails(f"condition-{index}", f"market-{index}", f"Market {index}?", {"yes": "Yes", "no": "No"})
        for index in range(10)
    ]


def command(args=(), chat_id=11, chat_data=None):
    chat = Chat(chat_id, ChatType.PRIVATE)
    user = User(22, "Test", False)
    message = AsyncMock(spec=Message)
    update = SimpleNamespace(effective_chat=chat, effective_user=user, effective_message=message)
    context = SimpleNamespace(args=args, chat_data={} if chat_data is None else chat_data)
    return update, context


def callback(update, data, user=None):
    query = SimpleNamespace(
        message=update.effective_message,
        from_user=user or update.effective_user,
        data=data,
        answer=AsyncMock(),
        edit_message_reply_markup=AsyncMock(),
        edit_message_text=AsyncMock(),
    )
    return SimpleNamespace(effective_chat=update.effective_chat, callback_query=query)


def test_track_validates_limit_before_lookup(monkeypatch):
    lookup = Mock()
    monkeypatch.setattr(commands, "resolve_markets", lookup)
    update, context = command(["market-0", "0"])
    asyncio.run(commands.track(update, context))
    lookup.assert_not_called()
    assert "greater than zero" in update.effective_message.reply_text.await_args.args[0]


def test_track_saves_a_single_market_from_an_event_without_a_picker(monkeypatch, markets):
    monkeypatch.setattr(commands, "resolve_markets", Mock(return_value=markets[:1]))
    save = Mock()
    monkeypatch.setattr(commands, "save_subscription", save)
    changed = Mock(side_effect=lambda: save.assert_called_once())
    update, context = command(["https://polymarket.com/event/example", "5000"])

    asyncio.run(commands.track(update, context, on_subscription_change=changed))

    save.assert_called_once_with("11", markets[0], Decimal("5000"))
    changed.assert_called_once_with()
    update.effective_message.reply_text.assert_awaited_once_with("Tracking market-0 at $5,000.00.")
    assert "picker" not in context.chat_data


@pytest.mark.parametrize(
    ("failure", "message"),
    [(False, "No trackable markets"), (True, "temporarily unavailable")],
)
def test_track_distinguishes_missing_markets_from_outages(monkeypatch, failure, message):
    lookup = Mock(return_value=[], side_effect=MarketLookupError if failure else None)
    save = Mock()
    monkeypatch.setattr(commands, "resolve_markets", lookup)
    monkeypatch.setattr(commands, "save_subscription", save)
    update, context = command(["market-0", "5000"])
    asyncio.run(commands.track(update, context))
    assert message in update.effective_message.reply_text.await_args.args[0]
    save.assert_not_called()


def test_picker_toggles_and_saves_markets_across_pages(monkeypatch, markets):
    save = Mock()
    changed = Mock(side_effect=lambda: save.assert_called_once())
    monkeypatch.setattr(commands, "resolve_markets", Mock(return_value=markets))
    monkeypatch.setattr(picker, "save_subscriptions", save)
    update, context = command(["event-slug", "5000"])

    async def tap(button):
        clicked = callback(update, button.callback_data)
        await picker.handle_callback(clicked, context, on_subscription_change=changed)
        return clicked.callback_query

    async def scenario():
        await commands.track(update, context)
        keyboard = update.effective_message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
        assert len(keyboard) == 10
        empty = await tap(keyboard[-1][0])
        empty.answer.assert_awaited_once_with("Select at least one market first.", show_alert=True)

        first = await tap(keyboard[0][0])
        first_page = first.edit_message_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        assert first_page[0][0].text == "☑ Market 0?"
        await tap(first_page[1][0])
        unchecked = await tap(first_page[1][0])
        unchecked_page = unchecked.edit_message_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        assert unchecked_page[1][0].text == "☐ Market 1?"

        navigate = await tap(first_page[-2][0])
        last_page = navigate.edit_message_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        assert last_page[-2][0].text == "Previous"
        assert last_page[-1][0].text == "Track selected (1)"
        selection = await tap(last_page[1][0])
        checked = selection.edit_message_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        assert checked[-1][0].text == "Track selected (2)"
        save.assert_not_called()
        changed.assert_not_called()

        confirmation = await tap(checked[-1][0])
        confirmation.edit_message_text.assert_awaited_once_with(
            "Tracking 2 markets at $5,000.00 each. Use /tracked to see them.", reply_markup=None
        )
        duplicate = await tap(checked[-1][0])
        duplicate.answer.assert_awaited_once_with(picker.EXPIRED, show_alert=True)

    asyncio.run(scenario())
    save.assert_called_once_with("11", [markets[0], markets[9]], Decimal("5000"))
    changed.assert_called_once_with()
    assert "picker" not in context.chat_data


@pytest.mark.parametrize("reason", ["expired", "different-chat", "different-user", "group", "replaced"])
def test_picker_rejects_stale_and_foreign_callbacks(monkeypatch, markets, reason):
    save = Mock()
    monkeypatch.setattr(commands, "resolve_markets", Mock(return_value=markets))
    monkeypatch.setattr(picker, "save_subscriptions", save)
    update, context = command(["event-slug", "5000"])

    async def scenario():
        await commands.track(update, context)
        current_picker = context.chat_data["picker"]
        current_picker.selected.add(0)
        data = current_picker.keyboard(0).inline_keyboard[-1][0].callback_data
        clicked = callback(update, data)
        if reason == "expired":
            monkeypatch.setattr("trade_alerts.telegram.picker.monotonic", lambda: current_picker.expires_at)
        elif reason == "different-chat":
            clicked.effective_chat = Chat(99, ChatType.PRIVATE)
        elif reason == "different-user":
            clicked.callback_query.from_user = User(99, "Other", False)
        elif reason == "group":
            clicked.effective_chat = Chat(11, ChatType.GROUP)
        else:
            await commands.track(update, context)
        await picker.handle_callback(clicked, context)
        if reason == "group":
            clicked.callback_query.answer.assert_awaited_once_with()
        else:
            clicked.callback_query.answer.assert_awaited_once_with(picker.EXPIRED, show_alert=True)

    asyncio.run(scenario())
    save.assert_not_called()


def test_group_commands_are_filtered_before_handlers_run():
    app = bot.build_application("123:FAKE_TEST_TOKEN")
    handlers = {
        name: handler
        for handler in app.handlers[0] if isinstance(handler, CommandHandler)
        for name in handler.commands
    }
    assert set(handlers) == {"start", "help", "track", "tracked", "untrack"}
    for name, handler in handlers.items():
        text = f"/{name}"
        for chat_type in (ChatType.PRIVATE, ChatType.GROUP):
            message = Message(
                1, datetime.now(timezone.utc), Chat(11, chat_type), text=text,
                entities=[MessageEntity(MessageEntity.BOT_COMMAND, 0, len(text))],
            )
            message.set_bot(SimpleNamespace(username="phase3_test_bot"))
            assert bool(handler.check_update(Update(1, message=message))) == (chat_type == ChatType.PRIVATE)


def test_start_welcomes_and_help_shows_the_same_guide():
    app = bot.build_application("123:FAKE_TEST_TOKEN")
    handlers = {
        name: handler.callback
        for handler in app.handlers[0] if isinstance(handler, CommandHandler)
        for name in handler.commands
    }
    start_update, context = command()
    help_update, _ = command()
    asyncio.run(handlers["start"](start_update, context))
    asyncio.run(handlers["help"](help_update, context))

    welcome = start_update.effective_message.reply_text.await_args.args[0]
    guide = help_update.effective_message.reply_text.await_args.args[0]
    assert welcome.startswith("Welcome to the Polymarket Live Trades Bot!")
    assert guide.startswith("/track ")
    assert welcome.endswith(guide)


def test_tracked_chunks_long_lists(monkeypatch):
    entries = [
        SimpleNamespace(market_question=f"{index} " + "🏀" * 300, market_slug=f"market-{index}", limit_usd=Decimal(5))
        for index in range(20)
    ]
    monkeypatch.setattr(commands, "list_subscriptions", Mock(return_value=entries))
    update, context = command()
    asyncio.run(commands.tracked(update, context))
    chunks = [call.args[0] for call in update.effective_message.reply_text.await_args_list]
    assert len(chunks) > 1
    assert all(len(chunk.encode("utf-16-le")) // 2 <= 4096 for chunk in chunks)
    assert all(f"{entry.market_slug} · $5.00" in "\n".join(chunks) for entry in entries)


@pytest.mark.parametrize("link", [
    "https://polymarket.com/event/market-0",
    "https://polymarket.com/event/example?marketSlug=market-0",
])
def test_track_update_list_and_remove_from_persisted_subscriptions(postgres_db, monkeypatch, markets, link):
    lookup = Mock(side_effect=lambda target: [markets[int(target.slug.rsplit("-", 1)[1])]])
    monkeypatch.setattr(commands, "resolve_markets", lookup)

    async def scenario():
        for slug, limit in [("market-0", "5000"), ("market-1", "100"), ("market-0", "6000")]:
            update, context = command([slug, limit])
            await commands.track(update, context)
        update, context = command(["market-0", "100"], chat_id=99)
        await commands.track(update, context)

        update, context = command()
        await commands.tracked(update, context)
        reply = update.effective_message.reply_text.await_args.args[0]
        assert "Market 0?\nmarket-0 · $6,000.00" in reply
        assert "Market 1?\nmarket-1 · $100.00" in reply

        lookup.reset_mock(side_effect=True)
        lookup.side_effect = MarketLookupError
        update, context = command([link])
        await commands.untrack(update, context)
        update.effective_message.reply_text.assert_awaited_once_with("Stopped tracking market-0.")
        lookup.assert_not_called()

    asyncio.run(scenario())
    assert [row.market_slug for row in list_subscriptions("11")] == ["market-1"]
    assert [row.market_slug for row in list_subscriptions("99")] == ["market-0"]


@pytest.mark.parametrize(("saved_slug", "should_remove"), [
    ("btc-updown-5m-1797727800", True),
    ("btc-updown-5m-1797727800-companion", False),
])
def test_untrack_event_link_matches_only_the_exact_saved_slug(monkeypatch, saved_slug, should_remove):
    lookup = Mock(side_effect=MarketLookupError)
    remove = Mock(return_value=True)
    changed = Mock(side_effect=lambda: remove.assert_called_once())
    monkeypatch.setattr(commands, "resolve_markets", lookup)
    monkeypatch.setattr(commands, "list_subscriptions", Mock(return_value=[
        SimpleNamespace(market_id="condition", market_slug=saved_slug),
    ]))
    monkeypatch.setattr(commands, "remove_subscription", remove)
    update, context = command(["https://polymarket.com/event/btc-updown-5m-1797727800"])

    asyncio.run(commands.untrack(update, context, on_subscription_change=changed))

    if should_remove:
        remove.assert_called_once_with("11", "condition")
        changed.assert_called_once_with()
        update.effective_message.reply_text.assert_awaited_once_with(f"Stopped tracking {saved_slug}.")
    else:
        remove.assert_not_called()
        changed.assert_not_called()
        assert "/tracked" in update.effective_message.reply_text.await_args.args[0]
    lookup.assert_not_called()
