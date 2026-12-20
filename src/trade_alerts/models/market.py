from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from trade_alerts.models.base import Base


class Market(Base):
    __tablename__ = "market"

    condition_id: Mapped[str] = mapped_column(String(66), primary_key=True)
    slug: Mapped[str] = mapped_column(String(200), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    outcomes: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
