import logging
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from trade_alerts.repositories.subscriptions import SubscriptionDetails

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Trade:
    market_id: str
    asset_id: str
    price: Decimal
    size: Decimal

    @property
    def usd_value(self) -> Decimal:
        return self.price * self.size


class MessageSender(Protocol):
    async def send_message(self, chat_id: str, text: str) -> None: ...


def parse_limit(value: str) -> Decimal:
    """Parse a positive USD limit matching the database's numeric precision."""
    if re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value) is None:
        raise ValueError("Enter a USD limit up to 9999999999.99 with at most two decimal places.")

    limit = Decimal(value)
    if limit <= 0:
        raise ValueError("The USD limit must be greater than zero.")
    return limit


def parse_trade(market_id: str, message: dict) -> Trade | None:
    """Validate one last_trade_price event from the Polymarket market feed."""
    if message.get("event_type") != "last_trade_price":
        return None

    condition_id = message.get("market") or message.get("condition_id")
    asset_id = message.get("asset_id")
    price_value = message.get("price")
    size_value = message.get("size")
    if condition_id != market_id or not isinstance(asset_id, str) or not asset_id:
        return None

    try:
        price = Decimal(str(price_value))
        size = Decimal(str(size_value))
    except InvalidOperation:
        return None

    if not price.is_finite() or not size.is_finite() or not Decimal("0") < price <= Decimal("1") or size <= 0:
        return None

    return Trade(market_id, asset_id, price, size)


def format_alert(
    trade_usd: Decimal,
    subscription: "SubscriptionDetails",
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
    subscriptions: list["SubscriptionDetails"],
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
