"""Match trades to subscriptions and deliver alerts through an injected sender."""

import logging
from decimal import Decimal
from typing import Protocol

from trade_alerts.domain import SubscriptionDetails, Trade

logger = logging.getLogger(__name__)


class MessageSender(Protocol):
    async def send_message(self, chat_id: str, text: str) -> None: ...


def format_alert(
    trade_usd: Decimal,
    subscription: SubscriptionDetails,
    outcome: str,
) -> str:
    """Format a qualifying trade with enough context to identify its market and outcome."""
    return (
        f"{subscription.market_question} · {outcome}\n"
        f"Trade value: ${trade_usd:,.2f}\n"
        f"Your alert limit: ${subscription.limit_usd:,.2f}"
    )


async def deliver_alerts(
    trade: Trade,
    subscriptions: list[SubscriptionDetails],
    outcomes: dict[str, str],
    sender: MessageSender,
) -> list[str]:
    """Deliver one message to each chat whose market threshold the trade meets."""
    outcome = outcomes.get(trade.asset_id)
    if not outcome:
        return []

    trade_usd = trade.usd_value
    delivered: list[str] = []
    for subscription in subscriptions:
        if subscription.market_id != trade.market_id or trade_usd < subscription.limit_usd:
            continue

        text = format_alert(trade_usd, subscription, outcome)
        try:
            await sender.send_message(chat_id=subscription.chat_id, text=text)
        except Exception as error:
            logger.warning(
                "Alert delivery failed for chat %s (%s)", subscription.chat_id, type(error).__name__
            )
            continue
        delivered.append(subscription.chat_id)

    return delivered
