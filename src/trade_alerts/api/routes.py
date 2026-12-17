from fastapi import APIRouter 
from sqlalchemy import text

from trade_alerts.repositories.session import engine

router = APIRouter()

@router.get("/")
def health_check():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    return {"status": "ok"}