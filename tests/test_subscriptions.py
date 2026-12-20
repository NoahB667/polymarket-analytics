from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from trade_alerts.domain import MarketDetails, parse_limit
from trade_alerts.models import Market
from trade_alerts.repositories.subscriptions import (
    active_markets,
    list_subscriptions,
    remove_subscription,
    save_subscription,
    save_subscriptions,
    subscriptions_for_market,
)


@pytest.fixture
def markets():
    return (
        MarketDetails("june", "june-cut", "Will rates fall in June?", {"1": "Yes", "2": "No"}),
        MarketDetails("july", "july-cut", "Will rates fall in July?", {"3": "Yes", "4": "No"}),
    )


def test_updating_threshold_preserves_other_subscriptions(postgres_db, markets):
    june, july = markets
    save_subscription("1", june, parse_limit("5000"))
    save_subscription("1", july, parse_limit("10000.25"))
    save_subscription("2", june, parse_limit("2000"))
    save_subscription("1", june, parse_limit("7500.50"))

    postgres_db.dispose()

    assert [(row.market_slug, row.limit_usd) for row in list_subscriptions("1")] == [
        (july.slug, Decimal("10000.25")),
        (june.slug, Decimal("7500.50")),
    ]
    assert [(row.chat_id, row.limit_usd) for row in subscriptions_for_market(june.condition_id)] == [
        ("1", Decimal("7500.50")),
        ("2", Decimal("2000.00")),
    ]


def test_removal_is_scoped_to_chat_and_keeps_markets_with_subscribers(postgres_db, markets):
    june, july = markets
    save_subscription("1", june, parse_limit("5000"))
    save_subscription("1", july, parse_limit("7000"))
    save_subscription("2", june, parse_limit("2000"))

    assert active_markets() == [july, june]
    assert remove_subscription("1", june.condition_id)
    assert not remove_subscription("1", june.condition_id)
    assert [row.market_id for row in list_subscriptions("1")] == [july.condition_id]
    assert active_markets() == [july, june]

    assert remove_subscription("2", june.condition_id)
    assert active_markets() == [july]


def test_batch_updates_existing_subscriptions_and_saves_new_ones(postgres_db, markets):
    june, july = markets
    save_subscription("1", june, Decimal("20"))
    save_subscription("2", june, Decimal("100"))

    save_subscriptions("1", [june, july], Decimal("50"))

    assert {row.market_id: row.limit_usd for row in list_subscriptions("1")} == {
        june.condition_id: Decimal("50"), july.condition_id: Decimal("50"),
    }
    assert [row.limit_usd for row in list_subscriptions("2")] == [Decimal("100")]


def test_batch_rolls_back_all_market_metadata_when_save_fails(postgres_db, markets):
    with pytest.raises(IntegrityError):
        save_subscriptions("1", markets, Decimal("0"))

    assert not list_subscriptions("1")
    with postgres_db.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(Market)) == 0


@pytest.mark.parametrize("value", ["1", "5000.5", "0.01", "9999999999.99"])
def test_parse_limit_accepts_positive_decimal_values(value):
    assert parse_limit(value) == Decimal(value)


@pytest.mark.parametrize(
    "value",
    ["", "0", "0.00", "-1", "1.005", "NaN", "Infinity", "$5000", "5e3", "10000000000"],
)
def test_parse_limit_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        parse_limit(value)
