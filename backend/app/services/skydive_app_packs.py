"""Declarative repo-root JSON App Packs + API key onboarding for standalone VERITAS Skydive."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT, settings
from app.services import skydive_providers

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
    compat_cfg = skydive_providers.resolve_openai_compat_config()
    openai_base_url = settings.openai_base_url.strip()
    openai_model = settings.openai_model.strip()
    ollama_model = settings.ollama_model.strip()
    ai_provider = settings.ai_provider.strip() or "auto"
    overlay_hotkey = settings.overlay_hotkey.strip() or "alt+space"
    return {
        "env_path": str((PROJECT_ROOT / ".env").resolve()),
        "gemini_configured": gemini_set,
        "groq_or_openai_configured": groq_or_openai,
        "groq_detected": settings.openai_api_key.strip().startswith("gsk_"),
        "openai_compat_configured": bool(compat_cfg.get("configured")),
        "openai_base_url": openai_base_url,
        "openai_model": openai_model,
        "ollama_base_url": settings.ollama_base_url.strip(),
        "ollama_model": ollama_model,
        "ai_provider": ai_provider,
        "overlay_hotkey": overlay_hotkey,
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
                "label": "Groq (gsk_*), OpenAI, or Compatible API Key",
                "required": "Optional (Empty allowed for local servers)",
                "configured": groq_or_openai,
                "unlocks": "Fast UI planning and text composition via OpenAI, Groq, OpenRouter, or custom endpoints",
                "get_url": "https://console.groq.com/keys",
            },
            {
                "env_var": "OLLAMA_BASE_URL",
                "label": "Local Ollama (100% Free Offline)",
                "required": "Optional Zero-Key Offline",
                "configured": True,
                "value": settings.ollama_base_url,
                "unlocks": "Zero-cloud local intent routing, text composition & vision fallback (ollama serve)",
                "get_url": "https://ollama.com/download",
            },
            {
                "env_var": "OPENAI_BASE_URL",
                "label": "OpenAI-Compatible / Open-Source Endpoint URL",
                "required": "Optional (e.g. LM Studio, vLLM, OpenRouter)",
                "configured": bool(openai_base_url),
                "value": openai_base_url,
                "unlocks": "Connect OpenRouter, LM Studio, vLLM, llama.cpp, or custom OpenAI-compatible servers",
                "get_url": "https://lmstudio.ai/",
            },
            {
                "env_var": "OPENAI_MODEL",
                "label": "OpenAI-Compatible Model Override",
                "required": "Optional",
                "configured": bool(openai_model),
                "value": openai_model,
                "unlocks": "Explicit model ID for your OpenAI-compatible or open-source endpoint",
                "get_url": "",
            },
            {
                "env_var": "OLLAMA_MODEL",
                "label": "Preferred Local Ollama Model",
                "required": "Optional",
                "configured": bool(ollama_model),
                "value": ollama_model,
                "unlocks": "Preferred Ollama model for silent text composition and desktop planning",
                "get_url": "https://ollama.com/library",
            },
            {
                "env_var": "AI_PROVIDER",
                "label": "AI Routing Mode",
                "required": "Optional (default: auto)",
                "configured": True,
                "value": ai_provider,
                "unlocks": "Select auto (local-first), ollama (strict local-only), openai_compat, or gemini",
                "get_url": "",
            },
            {
                "env_var": "SKYDIVE_OVERLAY_HOTKEY",
                "label": "Global Floating Overlay Hotkey",
                "required": "Optional (default: alt+space)",
                "configured": True,
                "value": overlay_hotkey,
                "unlocks": "Summon or dismiss the silent floating Command & Compose overlay anywhere on Windows",
                "get_url": "",
            },
        ],
    }


def _reject_env_injection(field_name: str, raw_val: str) -> None:
    if any(ch in raw_val for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{field_name} must not contain newline or control characters.")


def save_api_keys_to_env(
    *,
    gemini_api_key: str | None = None,
    openai_api_key: str | None = None,
    ollama_base_url: str | None = None,
    openai_base_url: str | None = None,
    openai_model: str | None = None,
    ollama_model: str | None = None,
    ai_provider: str | None = None,
    overlay_hotkey: str | None = None,
    clear_openai_base_url: bool = False,
    clear_openai_model: bool = False,
    clear_ollama_model: bool = False,
) -> dict[str, Any]:
    env_file = PROJECT_ROOT / ".env"
    existing_lines: list[str] = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    updates: dict[str, str] = {}

    for fname, raw in (
        ("GEMINI_API_KEY", gemini_api_key),
        ("OPENAI_API_KEY", openai_api_key),
        ("OLLAMA_BASE_URL", ollama_base_url),
        ("OPENAI_BASE_URL", openai_base_url),
        ("OPENAI_MODEL", openai_model),
        ("OLLAMA_MODEL", ollama_model),
        ("AI_PROVIDER", ai_provider),
        ("SKYDIVE_OVERLAY_HOTKEY", overlay_hotkey),
    ):
        if raw is not None:
            _reject_env_injection(fname, raw)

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
        val = skydive_providers.validate_http_url(ollama_base_url)
        updates["OLLAMA_BASE_URL"] = val
        settings.ollama_base_url = val
        os.environ["OLLAMA_BASE_URL"] = val

    if clear_openai_base_url or (openai_base_url is not None and not openai_base_url.strip()):
        updates["OPENAI_BASE_URL"] = ""
        settings.openai_base_url = ""
        os.environ["OPENAI_BASE_URL"] = ""
    elif openai_base_url is not None:
        val = skydive_providers.validate_http_url(openai_base_url)
        updates["OPENAI_BASE_URL"] = val
        settings.openai_base_url = val
        os.environ["OPENAI_BASE_URL"] = val

    if clear_openai_model or (openai_model is not None and not openai_model.strip()):
        updates["OPENAI_MODEL"] = ""
        settings.openai_model = ""
        os.environ["OPENAI_MODEL"] = ""
    elif openai_model is not None:
        val = openai_model.strip()
        updates["OPENAI_MODEL"] = val
        settings.openai_model = val
        os.environ["OPENAI_MODEL"] = val

    if clear_ollama_model or (ollama_model is not None and not ollama_model.strip()):
        updates["OLLAMA_MODEL"] = ""
        settings.ollama_model = ""
        os.environ["OLLAMA_MODEL"] = ""
    elif ollama_model is not None:
        val = ollama_model.strip()
        updates["OLLAMA_MODEL"] = val
        settings.ollama_model = val
        os.environ["OLLAMA_MODEL"] = val

    if ai_provider is not None and ai_provider.strip():
        val = ai_provider.strip().lower()
        if val not in skydive_providers.VALID_AI_PROVIDERS:
            raise ValueError(
                f"Invalid AI_PROVIDER {val!r}; expected one of {skydive_providers.VALID_AI_PROVIDERS}."
            )
        updates["AI_PROVIDER"] = val
        settings.ai_provider = val
        os.environ["AI_PROVIDER"] = val

    if overlay_hotkey is not None and overlay_hotkey.strip():
        val = overlay_hotkey.strip().lower()
        updates["SKYDIVE_OVERLAY_HOTKEY"] = val
        settings.overlay_hotkey = val
        os.environ["SKYDIVE_OVERLAY_HOTKEY"] = val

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

    skydive_providers.invalidate_provider_cache()
    return get_api_key_setup_status()
