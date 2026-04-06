import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.services.ibkr_service import ibkr_client
import os

# Initialize logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Conexión persistente a IBKR en el startup
    # Puede ser puerto 7497 (Paper TWS), 7496 (Real TWS), 4001, 4002
    ibkr_port = int(os.getenv("IBKR_PORT", "7497"))
    try:
        ibkr_client.connect(host="127.0.0.1", port=ibkr_port, client_id=999)
    except Exception as e:
        logger.warning(f"No se pudo conectar a IBKR: {e}. La app funcionará solo con yfinance.")
    yield
    # Desconexión durante shutdown
    ibkr_client.disconnect()

app = FastAPI(
    title="OptionStrat API",
    description="Backend para el simulador inteligente de opciones financieras",
    version="1.0.0",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # Must be specific in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app.api.routers import option_chains, calculations, ai_insights, recommender, market

app.include_router(option_chains.router, prefix="/api")
app.include_router(calculations.router, prefix="/api")
app.include_router(ai_insights.router, prefix="/api")
app.include_router(recommender.router, prefix="/api")
app.include_router(market.router, prefix="/api")

@app.get("/")
def root_status():
    return {"status": "ok", "message": "OptionStrat Backend is running."}
