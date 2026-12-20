from decimal import Decimal

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from trade_alerts.domain import MarketDetails
from trade_alerts.models import Market, Subscription
from trade_alerts.repositories import session as db
from trade_alerts.repositories.subscriptions import save_subscription


def test_init_db_creates_market_and_subscription_tables(postgres_db):
    db.init_db()
    schema = postgres_db.get_execution_options()["schema_translate_map"][None]

    assert set(inspect(postgres_db).get_table_names(schema=schema)) == {
        Market.__tablename__,
        Subscription.__tablename__,
    }


def test_failed_subscription_save_rolls_back_market_metadata(postgres_db):
    market = MarketDetails("condition-1", "market-1", "Will it rain?", {"1": "Yes", "2": "No"})

    with pytest.raises(IntegrityError):
        save_subscription("1", market, Decimal("0"))

    with db.SessionLocal() as session:
        assert session.get(Market, market.condition_id) is None
