"""Standalone FastAPI entrypoint for VERITAS Skydive (Windows OS Autopilot + Live Voice + Camera RPS)."""

from contextlib import asynccontextmanager
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.skydive import router as skydive_router
from app.config import settings
from app.db.database import init_db
from app.services.camera_rps import release_webcam_sync
from app.services.skydive_engine import (
    abort_all_active_sessions,
    overlay_controller,
    reconcile_interrupted_skydive_sessions,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("veritas_skydive")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    reconcile_interrupted_skydive_sessions()
    logger.info("VERITAS Skydive standalone backend ready.")
    yield
    abort_all_active_sessions("Server shutting down")
    overlay_controller.shutdown()
    release_webcam_sync()
    logger.info("VERITAS Skydive standalone backend stopped.")


app = FastAPI(
    title="VERITAS Skydive API",
    description="Open-Source Windows Desktop Autopilot with Live Voice, Rapid App Packs, Zero-Cheat Camera RPS & SHA-256 Merkle Flight Receipts.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(skydive_router)


@app.get("/")
def root():
    return {
        "name": "VERITAS Skydive",
        "docs": "/docs",
        "health": "/api/health",
        "skydive_status": "/api/skydive/status",
    }
