import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from trade_alerts.services import ingestion
from trade_alerts.api.routes import router
from trade_alerts.models import Base, Subscription
from trade_alerts.repositories.session import engine, get_db_session
from trade_alerts.services.markets import get_token_ids

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    stop_writer = threading.Event()
    writer = threading.Thread(target=ingestion.db_writer_worker, args=(stop_writer,), daemon=True)
    writer.start()
    try:
        with get_db_session() as db:
            slugs = db.query(Subscription.slug).distinct().all()
        for (slug,) in slugs:
            try:
                token_ids = get_token_ids(slug)
                if token_ids:
                    with ingestion.streams_lock:
                        ingestion.start_market_stream(slug, token_ids)
                else:
                    logger.warning("No tokens available to restore %s", slug)
            except HTTPException:
                logger.warning("Could not restore subscription for %s", slug)
        yield
    finally:
        with ingestion.streams_lock:
            for stream in ingestion.market_streams.values():
                stream.close()
            ingestion.market_streams.clear()
        stop_writer.set()
        writer.join(timeout=5)


app = FastAPI(lifespan=lifespan)
app.include_router(router)
