from fastapi import FastAPI

from trade_alerts.api.routes import router

app = FastAPI()
app.include_router(router)
