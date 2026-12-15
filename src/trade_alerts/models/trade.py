from sqlalchemy import Column, Float, Index, Integer, String

from trade_alerts.models.base import Base


class Trade(Base):
    """Raw trade data captured from the Polymarket websocket."""

    __tablename__ = "trade"
    id = Column(Integer, primary_key=True)
    slug = Column(String(200), nullable=False, index=True)
    market = Column(String(100))
    asset_id = Column(String(100))
    price = Column(Float)
    size = Column(Float)
    usd = Column(Float)
    side = Column(String(10))
    question = Column(String(500))
    outcome = Column(String(200))
    timestamp = Column(Float, index=True)

    __table_args__ = (Index("idx_trade_slug_timestamp", "slug", "timestamp"),)
