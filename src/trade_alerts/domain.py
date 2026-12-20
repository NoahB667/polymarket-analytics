"""Shared market, subscription, and trade values."""

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class MarketDetails:
    condition_id: str
    slug: str
    question: str
    outcomes: dict[str, str]


@dataclass(frozen=True)
class SubscriptionDetails:
    chat_id: str
    market_id: str
    market_slug: str
    market_question: str
    limit_usd: Decimal


@dataclass(frozen=True)
class Trade:
    market_id: str
    asset_id: str
    price: Decimal
    size: Decimal

    @property
    def usd_value(self) -> Decimal:
        return self.price * self.size


def parse_limit(value: str) -> Decimal:
    """Parse a positive USD limit with up to two decimal places."""
    if re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value) is None:
        raise ValueError("Enter a USD limit up to 9999999999.99 with at most two decimal places.")

    limit = Decimal(value)
    if limit <= 0:
        raise ValueError("The USD limit must be greater than zero.")
    return limit
