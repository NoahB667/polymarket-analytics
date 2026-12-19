from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from trade_alerts.models.base import Base


class Subscription(Base):
    __tablename__ = "subscription"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(50), nullable=False)
    market_id: Mapped[str] = mapped_column(ForeignKey("market.condition_id"), index=True)
    limit_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    __table_args__ = (
        UniqueConstraint("chat_id", "market_id", name="uq_subscription_chat_market"),
        CheckConstraint("limit_usd > 0", name="ck_subscription_positive_limit"),
    )
