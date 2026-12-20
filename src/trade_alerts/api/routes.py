from fastapi import APIRouter

from trade_alerts.repositories.session import check_db_connection

router = APIRouter()


@router.get("/")
def health_check():
    check_db_connection()
    return {"status": "ok"}
