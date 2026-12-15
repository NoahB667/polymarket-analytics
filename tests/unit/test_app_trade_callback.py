from queue import Queue
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app
from core import db
from models.orm import Subscription, Trade


@pytest.fixture
def runtime(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(app, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(app, "market_streams", {})
    monkeypatch.setattr(app, "trade_write_queue", Queue())
    monkeypatch.setattr(app, "get_token_ids", Mock(return_value=["1", "2"]))
    monkeypatch.setattr(app, "WebSocketOrderBook", Mock(side_effect=lambda **kwargs: Mock(**kwargs)))
    yield
    engine.dispose()


def test_tracks_only_requested_slugs_and_closes_after_last_subscriber(runtime):
    with TestClient(app.app) as client:
        assert app.market_streams == {}
        for chat_id in ("-1001234567890", "42"):
            assert client.get("/get-live-trades/test", params={"chat_id": chat_id}).status_code == 200
        assert app.WebSocketOrderBook.call_count == 1
        stream = app.market_streams["test"]

        assert client.get("/untrack/test", params={"chat_id": "-1001234567890"}).status_code == 200
        stream.close.assert_not_called()
        assert client.get("/untrack/test", params={"chat_id": "42"}).status_code == 200
        stream.close.assert_called_once()
        assert app.market_streams == {}


def test_restores_subscriptions_and_stores_a_trade(runtime):
    db.Base.metadata.create_all(app.engine)
    with db.get_db_session() as session:
        session.add_all([Subscription(chat_id="1", slug="test"), Subscription(chat_id="2", slug="test")])
        session.commit()

    with TestClient(app.app):
        assert app.WebSocketOrderBook.call_count == 1
        app.market_streams["test"].message_callback({
            "market": "0xmarket", "asset_id": "1", "price": 0.5, "size": 10, "usd": 5, "side": "BUY",
        })

    with db.get_db_session() as session:
        trade = session.query(Trade).one()
        assert (trade.slug, trade.market, trade.usd) == ("test", "0xmarket", 5)


def test_unknown_slug_is_never_saved(runtime):
    app.get_token_ids.return_value = []
    with TestClient(app.app) as client:
        assert client.get("/get-live-trades/unknown", params={"chat_id": "1"}).status_code == 404
    with db.get_db_session() as session:
        assert session.query(Subscription).count() == 0
