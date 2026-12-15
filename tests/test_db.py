import logging

import pytest
from sqlalchemy import text

from trade_alerts.models import Base, Subscription, Trade
from trade_alerts.repositories.session import engine, get_db_session


def test_http_logging_suppresses_token_bearing_urls():
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_trade_and_subscription_tables_are_retained():
    assert set(Base.metadata.tables) == {Trade.__tablename__, Subscription.__tablename__}


def test_db_session_rolls_back_on_error():
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS rollback_test (value INTEGER)"))

    with pytest.raises(RuntimeError), get_db_session() as db:
        db.execute(text("INSERT INTO rollback_test VALUES (1)"))
        raise RuntimeError("test rollback")

    with get_db_session() as db:
        assert db.execute(text("SELECT COUNT(*) FROM rollback_test")).scalar_one() == 0
