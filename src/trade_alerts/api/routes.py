from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from trade_alerts.services import ingestion
from trade_alerts.models import Subscription
from trade_alerts.repositories.session import engine, get_db_session
from trade_alerts.services.markets import get_token_ids

router = APIRouter()


@router.get("/")
def health_check():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable.") from exc
    return {"status": "healthy", "database": "healthy", "active_streams": len(ingestion.market_streams)}


@router.get("/get-live-trades/{slug}")
def get_live_trades(slug: str, chat_id: int = Query(..., description="Telegram Chat ID")):
    with ingestion.streams_lock, get_db_session() as db:
        needs_stream = slug not in ingestion.market_streams
        if needs_stream:
            token_ids = get_token_ids(slug)
            if not token_ids:
                raise HTTPException(status_code=404, detail="No trades available for that slug.")

        sub = db.query(Subscription).filter_by(chat_id=str(chat_id), slug=slug).first()
        if sub is None:
            db.add(Subscription(chat_id=str(chat_id), slug=slug))
        if needs_stream:
            ingestion.start_market_stream(slug, token_ids)
        try:
            db.commit()
        except SQLAlchemyError:
            if needs_stream:
                ingestion.market_streams.pop(slug).close()
            raise
    return {"message": f"Collecting trades for {slug}", "recipient": chat_id}


@router.get("/untrack/{slug}")
def untrack_market(slug: str, chat_id: int = Query(..., description="Telegram Chat ID")):
    with ingestion.streams_lock, get_db_session() as db:
        sub = db.query(Subscription).filter_by(chat_id=str(chat_id), slug=slug).first()
        if sub is None:
            raise HTTPException(status_code=404, detail="Subscription not found.")
        db.delete(sub)
        db.commit()

        remaining = db.query(Subscription.id).filter_by(slug=slug).first()
        if remaining is None:
            stream = ingestion.market_streams.pop(slug, None)
            if stream is not None:
                stream.close()
    return {"message": f"Stopped tracking {slug} for this chat"}


@router.get("/metrics")
def get_ingestion_metrics():
    with ingestion.streams_lock:
        streams = {slug: stream.get_stats() for slug, stream in ingestion.market_streams.items()}
    return {
        "active_streams_count": len(streams),
        "database_write_queue_depth": ingestion.trade_write_queue.qsize(),
        "streams": streams,
    }
