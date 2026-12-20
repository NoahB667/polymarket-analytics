"""Convert Polymarket trade messages to trade values."""

from decimal import Decimal, InvalidOperation

from trade_alerts.domain import Trade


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
