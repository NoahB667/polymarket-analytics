from sqlalchemy import Column, Float, Integer, String, UniqueConstraint

from trade_alerts.models.base import Base


class Subscription(Base):
    """Tracks active Telegram subscriptions by chat and market slug."""

    __tablename__ = "subscription"
    id = Column(Integer, primary_key=True)
    chat_id = Column(String(50), nullable=False)
    slug = Column(String(200), nullable=False)
    limit_usd = Column(Float, default=0.0)

    __table_args__ = (UniqueConstraint("chat_id", "slug", name="_chat_slug_uc"),)
