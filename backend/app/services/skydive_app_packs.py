"""Declarative repo-root JSON App Packs + API key onboarding for standalone VERITAS Skydive."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT, settings

APP_PACKS_DIR = PROJECT_ROOT / "app_packs"
APP_PACKS_DIR.mkdir(parents=True, exist_ok=True)


def list_app_packs() -> list[dict[str, Any]]:
    APP_PACKS_DIR.mkdir(parents=True, exist_ok=True)
    packs: list[dict[str, Any]] = []
    for f in sorted(APP_PACKS_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("id") and data.get("name"):
                data["_file"] = str(f.name)
                packs.append(data)
        except Exception:
            continue
    return packs


def save_app_pack(pack: dict[str, Any]) -> dict[str, Any]:
    APP_PACKS_DIR.mkdir(parents=True, exist_ok=True)
    raw_id = str(pack.get("id") or pack.get("name") or "custom-app").lower()
    safe_id = re.sub(r"[^a-z0-9_-]+", "-", raw_id).strip("-") or "custom-app"
    clean = {
        "id": safe_id,
        "name": str(pack.get("name") or safe_id).strip(),
        "category": str(pack.get("category") or "Custom").strip(),
        "icon": str(pack.get("icon") or "app-window").strip(),
        "process_hints": [str(x).strip() for x in (pack.get("process_hints") or []) if str(x).strip()],
        "window_keywords": [str(x).strip() for x in (pack.get("window_keywords") or []) if str(x).strip()],
        "description": str(pack.get("description") or "").strip(),
        "actions": list(pack.get("actions") or []),
    }
    path = APP_PACKS_DIR / f"{safe_id}.json"
    path.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


def delete_app_pack(pack_id: str) -> bool:
    safe_id = re.sub(r"[^a-z0-9_-]+", "-", (pack_id or "").lower()).strip("-")
    if not safe_id:
        return False
    p = APP_PACKS_DIR / f"{safe_id}.json"
    if p.exists():
        p.unlink()
        return True
    return False


def match_app_pack_command(goal: str) -> dict[str, Any] | None:
    q = " ".join((goal or "").split()).strip().lower()
    if not q:
        return None
    for pack in list_app_packs():
        for act in pack.get("actions") or []:
            kind = str(act.get("kind") or "").lower()
            if kind in ("builtin", ""):
                continue
            for pat in act.get("triggers") or []:
                try:
                    if re.match(pat, q, re.IGNORECASE):
                        return {"pack": pack, "action": act}
                except re.error:
                    if pat.strip().lower() == q:
                        return {"pack": pack, "action": act}
    return None


def get_api_key_setup_status() -> dict[str, Any]:
    gemini_set = bool(settings.gemini_api_key.strip())
    groq_or_openai = bool(settings.openai_api_key.strip())
    return {
        "env_path": str((PROJECT_ROOT / ".env").resolve()),
        "gemini_configured": gemini_set,
        "groq_or_openai_configured": groq_or_openai,
        "groq_detected": settings.openai_api_key.strip().startswith("gsk_"),
        "keys": [
            {
                "env_var": "GEMINI_API_KEY",
                "label": "Google Gemini API Key",
                "required": "Recommended (Free tier)",
                "configured": gemini_set,
                "unlocks": "Gemini 4 Live Voice Pilot, Computer Use Vision fallback, and Camera RPS Referee",
                "get_url": "https://aistudio.google.com/apikey",
            },
            {
                "env_var": "OPENAI_API_KEY",
                "label": "Groq (gsk_*) or OpenAI API Key",
                "required": "Optional Turbo Speedup",
                "configured": groq_or_openai,
                "unlocks": "Sub-second Turn-1 Fast UI Planning with Groq qwen/gpt-oss models",
                "get_url": "https://console.groq.com/keys",
            },
            {
                "env_var": "OLLAMA_BASE_URL",
                "label": "Local Ollama (100% Free Offline)",
                "required": "Optional Zero-Key Offline",
                "configured": True,
                "value": settings.ollama_base_url,
                "unlocks": "Zero-cloud local intent routing & vision fallback (ollama serve)",
                "get_url": "https://ollama.com/download",
            },
        ],
    }


def save_api_keys_to_env(
    *,
    gemini_api_key: str | None = None,
    openai_api_key: str | None = None,
    ollama_base_url: str | None = None,
) -> dict[str, Any]:
    env_file = PROJECT_ROOT / ".env"
    existing_lines: list[str] = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    updates: dict[str, str] = {}
    if gemini_api_key is not None and gemini_api_key.strip():
        val = gemini_api_key.strip()
        updates["GEMINI_API_KEY"] = val
        settings.gemini_api_key = val
        os.environ["GEMINI_API_KEY"] = val
    if openai_api_key is not None and openai_api_key.strip():
        val = openai_api_key.strip()
        updates["OPENAI_API_KEY"] = val
        settings.openai_api_key = val
        os.environ["OPENAI_API_KEY"] = val
    if ollama_base_url is not None and ollama_base_url.strip():
        val = ollama_base_url.strip()
        updates["OLLAMA_BASE_URL"] = val
        settings.ollama_base_url = val
        os.environ["OLLAMA_BASE_URL"] = val

    if updates:
        seen: set[str] = set()
        out_lines: list[str] = []
        for line in existing_lines:
            stripped = line.strip()
            matched_key = next((k for k in updates if stripped.startswith(f"{k}=")), None)
            if matched_key:
                out_lines.append(f"{matched_key}={updates[matched_key]}")
                seen.add(matched_key)
            else:
                out_lines.append(line)
        for k, v in updates.items():
            if k not in seen:
                out_lines.append(f"{k}={v}")
        env_file.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

    return get_api_key_setup_status()
