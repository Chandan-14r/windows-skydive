"""Standalone health check endpoint for VERITAS Skydive."""

from datetime import datetime, timezone
from fastapi import APIRouter

from app.config import settings
from app.services import skydive_overlay_bridge, skydive_providers
from app.services.skydive_app_packs import list_app_packs
from app.services.skydive_engine import get_primary_screen_size, probe_local_ollama
from app.services.skydive_perception import get_indexed_apps_count_fast

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
def get_health():
    ollama_info = probe_local_ollama()
    compat = skydive_providers.probe_openai_compat_sync()
    w, h = get_primary_screen_size()
    return {
        "status": "healthy",
        "service": "Windows Skydive Standalone API",
        "version": "1.2.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "providers": {
            "gemini_configured": bool(settings.gemini_api_key.strip()),
            "groq_or_openai_configured": bool(settings.openai_api_key.strip()),
            "openai_compat_configured": bool(compat.get("configured")),
            "openai_compat_online": bool(compat.get("online")),
            "ai_provider": (settings.ai_provider or "auto").strip() or "auto",
            "overlay_hotkey": skydive_overlay_bridge.get_active_hotkey(),
            "ollama_available": bool(ollama_info.get("available")),
            "ollama_models": list(ollama_info.get("models") or []),
        },
        "screen": {"width": w, "height": h},
        "indexed_apps_count": get_indexed_apps_count_fast(),
        "app_packs_count": len(list_app_packs()),
    }
