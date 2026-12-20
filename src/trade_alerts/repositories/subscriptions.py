from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert

from trade_alerts.domain import MarketDetails, SubscriptionDetails
from trade_alerts.models import Market, Subscription
from trade_alerts.repositories import session as db


def save_subscription(chat_id: str, market: MarketDetails, limit_usd: Decimal) -> None:
    save_subscriptions(chat_id, [market], limit_usd)


def save_subscriptions(chat_id: str, markets: Sequence[MarketDetails], limit_usd: Decimal) -> None:
    """Save all selected markets and their shared threshold in one transaction."""
    if not markets:
        return
    by_id = {market.condition_id: market for market in markets}
    ordered_markets = [by_id[condition_id] for condition_id in sorted(by_id)]
    market_insert = insert(Market).values([
        {
            "condition_id": market.condition_id,
            "slug": market.slug,
            "question": market.question,
            "outcomes": market.outcomes,
        }
        for market in ordered_markets
    ])
    subscription_insert = insert(Subscription).values([
        {"chat_id": chat_id, "market_id": market.condition_id, "limit_usd": limit_usd}
        for market in ordered_markets
    ])

    with db.SessionLocal.begin() as session:
        session.execute(
            market_insert.on_conflict_do_update(
                index_elements=[Market.condition_id],
                set_={
                    "slug": market_insert.excluded.slug,
                    "question": market_insert.excluded.question,
                    "outcomes": market_insert.excluded.outcomes,
                },
            )
        )
        session.execute(
            subscription_insert.on_conflict_do_update(
                index_elements=[Subscription.chat_id, Subscription.market_id],
                set_={"limit_usd": subscription_insert.excluded.limit_usd},
            )
        )


def list_subscriptions(chat_id: str) -> list[SubscriptionDetails]:
    return _read_subscriptions(Subscription.chat_id == chat_id)


def remove_subscription(chat_id: str, market_id: str) -> bool:
    statement = (
        delete(Subscription)
        .where(Subscription.chat_id == chat_id, Subscription.market_id == market_id)
        .returning(Subscription.id)
    )
    with db.SessionLocal.begin() as session:
        return session.execute(statement).scalar_one_or_none() is not None


def active_markets() -> list[MarketDetails]:
    statement = select(Market).where(
        exists().where(Subscription.market_id == Market.condition_id)
    ).order_by(Market.condition_id)
    with db.SessionLocal() as session:
        return [
            MarketDetails(market.condition_id, market.slug, market.question, market.outcomes)
            for market in session.scalars(statement)
        ]


def subscriptions_for_market(market_id: str) -> list[SubscriptionDetails]:
    return _read_subscriptions(Subscription.market_id == market_id)


def _read_subscriptions(condition) -> list[SubscriptionDetails]:
    statement = (
        select(Subscription, Market)
        .join(Market)
        .where(condition)
        .order_by(Market.slug, Subscription.chat_id)
    )
    with db.SessionLocal() as session:
        return [
            SubscriptionDetails(
                chat_id=subscription.chat_id,
                market_id=market.condition_id,
                market_slug=market.slug,
                market_question=market.question,
                limit_usd=subscription.limit_usd,
            )
            for subscription, market in session.execute(statement)
        ]
