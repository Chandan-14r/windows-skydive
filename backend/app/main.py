"""Standalone FastAPI entrypoint for Windows Skydive (Windows OS Autopilot + Live Voice + Camera RPS)."""

from contextlib import asynccontextmanager
import logging
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.pairing import DesktopBoundary, pairing, router as pairing_router
from app.api.health import router as health_router
from app.api.skydive import router as skydive_router
from app.config import PROJECT_ROOT, settings
from app.db.database import init_db
from app.services.camera_rps import release_webcam_sync
import os
from app.services import skydive_alarms, skydive_grounding, skydive_proactive, skydive_research, skydive_routines
from app.services.skydive_engine import (
    abort_all_active_sessions,
    overlay_controller,
    reconcile_interrupted_skydive_sessions,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("windows_skydive")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    pairing.clear()
    init_db()
    reconcile_interrupted_skydive_sessions()
    if "PYTEST_CURRENT_TEST" not in os.environ:
        skydive_alarms.start_alarm_scheduler()
        skydive_routines.register_host(
            start_research=lambda topic: skydive_research.start_task(topic, run_async=True)
        )
        skydive_proactive.start_scheduler()
        skydive_routines.start_scheduler()
        skydive_grounding.warm_rapidocr_async()
        overlay_controller.warm_up()
    logger.info("Windows Skydive backend ready.")
    yield
    skydive_routines.stop_scheduler()
    skydive_proactive.stop_scheduler()
    skydive_alarms.stop_alarm_scheduler()
    abort_all_active_sessions("Server shutting down")
    overlay_controller.shutdown()
    release_webcam_sync()
    logger.info("Windows Skydive backend stopped.")


app = FastAPI(
    title="Windows Skydive API",
    description="Open-Source Windows Desktop Autopilot with Live Voice, Rapid App Packs, Zero-Cheat Camera RPS & SHA-256 Merkle Flight Receipts.",
    version="1.2.2",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(DesktopBoundary)
app.include_router(pairing_router)
app.include_router(health_router)
app.include_router(skydive_router)

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/")
    def serve_spa_index():
        return FileResponse(str(FRONTEND_DIST / "index.html"))
else:
    @app.get("/")
    def root():
        return {
            "name": "Windows Skydive",
            "docs": "/docs",
            "health": "/api/health",
            "skydive_status": "/api/skydive/status",
        }
