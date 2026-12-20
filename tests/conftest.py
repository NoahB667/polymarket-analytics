import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

# Keep test data and credentials isolated from any local application setup.
test_directory = TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{Path(test_directory.name) / 'tests.db'}"
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["BOT_TOKEN"] = "123456:FAKE_TEST_TOKEN"


@pytest.fixture
def postgres_db(monkeypatch):
    from trade_alerts.repositories import session as db

    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run the PostgreSQL integration tests.")

    schema = f"trade_alerts_test_{uuid4().hex}"
    engine = create_engine(database_url)
    if engine.dialect.name != "postgresql":
        engine.dispose()
        pytest.fail("TEST_DATABASE_URL must point to PostgreSQL.")

    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        try:
            test_engine = engine.execution_options(schema_translate_map={None: schema})
            monkeypatch.setattr(db, "engine", test_engine)
            monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=test_engine))
            db.init_db()
            yield test_engine
        finally:
            with engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()
