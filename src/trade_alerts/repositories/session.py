import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from trade_alerts.models import Base

engine = create_engine(os.environ["DATABASE_URL"])

SessionLocal = sessionmaker(bind=engine)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
