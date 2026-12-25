"""Unified AI Provider Resolution, Probing, Text Composition, and OpenAI-Compatible Action Planning."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.config import settings
from app.services import skydive_grounding

logger = logging.getLogger(__name__)

VALID_AI_PROVIDERS: tuple[str, ...] = ("auto", "ollama", "openai_compat", "gemini")
GROQ_DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
LOCAL_NO_KEY_PLACEHOLDER = "local-no-key"

GROQ_DEFAULT_MODELS: tuple[str, ...] = (
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
)
OPENAI_DEFAULT_MODELS: tuple[str, ...] = ("gpt-4o-mini", "gpt-4.1-mini")
GEMINI_TEXT_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
)

_LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

_CACHE_TTL_OFFLINE_SEC = 20.0
_CACHE_TTL_ONLINE_SEC = 30.0

_probe_lock = threading.Lock()
_compat_probe_cache: tuple[float, tuple[str, str, str], dict[str, Any]] | None = None
_ollama_probe_cache: tuple[float, str, dict[str, Any]] | None = None

_cooldown_lock = threading.RLock()
_model_cooldowns: dict[str, float] = {}

_SECRET_TOKEN_RE = re.compile(
    r"(?:gsk_[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]+)",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Strip configured API keys and recognizable token patterns from messages/logs."""
    out = str(text or "")
    for secret in (settings.gemini_api_key.strip(), settings.openai_api_key.strip()):
        if secret and secret != LOCAL_NO_KEY_PLACEHOLDER and len(secret) >= 6:
            out = out.replace(secret, "[REDACTED]")
    out = _SECRET_TOKEN_RE.sub(
        lambda m: "Bearer [REDACTED]" if m.group(0).lower().startswith("bearer ") else "[REDACTED]",
        out,
    )
    return out


def validate_http_url(raw_url: str, *, allow_empty: bool = False) -> str:
    """Validate and normalize an http:// or https:// URL; reject unsafe schemes or newlines."""
    if any(ch in str(raw_url or "") for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL must not contain newline or control characters.")
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        if allow_empty:
            return ""
        raise ValueError("URL cannot be empty.")
    parts = urllib.parse.urlsplit(cleaned)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {scheme!r}; only http:// and https:// are allowed.")
    host = (parts.hostname or "").strip()
    if not host:
        raise ValueError("URL must include a valid hostname.")
    if parts.username or parts.password:
        raise ValueError("URL must not embed credentials.")
    normalized_path = parts.path.rstrip("/")
    return urllib.parse.urlunsplit((scheme, parts.netloc, normalized_path, parts.query, ""))


def is_local_host(url: str) -> bool:
    """Return True when the URL targets loopback / local machine."""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
    except Exception:
        return False
    return host in _LOCAL_HOSTNAMES or host.endswith(".local")


def invalidate_provider_cache() -> None:
    """Clear cached OpenAI-compatible and Ollama probe results."""
    global _compat_probe_cache, _ollama_probe_cache
    with _probe_lock:
        _compat_probe_cache = None
        _ollama_probe_cache = None


def resolve_openai_compat_config() -> dict[str, Any]:
    """Resolve OpenAI-compatible / Groq / local open-source server endpoint & key config."""
    raw_base = (settings.openai_base_url or "").strip()
    raw_key = (settings.openai_api_key or "").strip()
    model = (settings.openai_model or "").strip()

    if raw_base:
        try:
            base_url = validate_http_url(raw_base)
        except ValueError:
            return {
                "configured": False,
                "base_url": "",
                "api_key": "",
                "model": model,
                "is_local": False,
                "is_groq": False,
                "config_error": "Invalid OPENAI_BASE_URL (must be http:// or https:// with hostname).",
            }
        api_key = raw_key or LOCAL_NO_KEY_PLACEHOLDER
        is_groq = raw_key.startswith("gsk_") or "api.groq.com" in base_url.lower()
        return {
            "configured": True,
            "base_url": base_url,
            "api_key": api_key,
            "model": model,
            "is_local": is_local_host(base_url),
            "is_groq": is_groq,
        }

    if raw_key:
        is_groq = raw_key.startswith("gsk_")
        base_url = GROQ_DEFAULT_BASE_URL if is_groq else OPENAI_DEFAULT_BASE_URL
        return {
            "configured": True,
            "base_url": base_url,
            "api_key": raw_key,
            "model": model,
            "is_local": False,
            "is_groq": is_groq,
        }

    return {
        "configured": False,
        "base_url": "",
        "api_key": "",
        "model": model,
        "is_local": False,
        "is_groq": False,
    }


def is_openai_compat_configured() -> bool:
    """True when either an OpenAI/Groq key OR a valid OPENAI_BASE_URL is configured."""
    return bool(resolve_openai_compat_config().get("configured"))


def _classify_http_or_network_error(exc: Exception) -> tuple[str, str]:
    """Return (error_code, redacted_message) for HTTP/network/SDK exceptions."""
    status = getattr(exc, "status_code", None)
    if status is None and isinstance(exc, urllib.error.HTTPError):
        status = exc.code
    raw_msg = redact_secrets(f"{type(exc).__name__}: {exc}")
    low = raw_msg.lower()

    if status in (401, 403) or "401" in low or "unauthorized" in low or "invalid_api_key" in low:
        return "provider_error", f"Authentication failed (HTTP {status or 401}). Check your API key or endpoint settings."
    if status == 404 or "404" in low or "not found" in low:
        return "provider_error", f"Model or endpoint not found (HTTP 404). Verify OPENAI_BASE_URL and model name. ({raw_msg[:140]})"
    if status == 429 or "429" in low or "rate limit" in low or "quota" in low or "resource_exhausted" in low:
        return "provider_error", f"Provider rate limit exceeded (HTTP 429). Try again shortly or switch models. ({raw_msg[:140]})"

    if (
        isinstance(exc, (TimeoutError, ConnectionError, urllib.error.URLError))
        or any(tok in low for tok in ("timeout", "timed out", "connection", "connecterror", "refused", "unreachable", "name resolution"))
    ):
        return "provider_unreachable", f"Provider endpoint unreachable or timed out. ({raw_msg[:160]})"

    return "provider_error", f"Provider request failed: {raw_msg[:180]}"


def _default_model_for_cfg(cfg: dict[str, Any]) -> str:
    if cfg.get("model"):
        return str(cfg["model"])
    if cfg.get("is_groq"):
        return GROQ_DEFAULT_MODELS[0]
    if cfg.get("base_url") == OPENAI_DEFAULT_BASE_URL:
        return OPENAI_DEFAULT_MODELS[0]
    return ""


def probe_openai_compat_sync(force: bool = False) -> dict[str, Any]:
    """Cached GET {base_url}/models check for OpenAI-compatible & open-source endpoints."""
    global _compat_probe_cache
    cfg = resolve_openai_compat_config()
    if not cfg.get("configured"):
        return {
            "configured": False,
            "online": False,
            "base_url": "",
            "model": str(cfg.get("model") or ""),
            "models": [],
            "is_local": False,
            "latency_ms": 0,
            "error": str(cfg.get("config_error") or ""),
        }

    base_url = str(cfg["base_url"])
    api_key = str(cfg["api_key"])
    key_digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    cache_key = (base_url, key_digest, str(cfg.get("model") or ""))
    now_mono = time.monotonic()

    if not force:
        with _probe_lock:
            if _compat_probe_cache is not None:
                cached_at, cached_key, cached_val = _compat_probe_cache
                ttl = _CACHE_TTL_ONLINE_SEC if cached_val.get("online") else _CACHE_TTL_OFFLINE_SEC
                if cached_key == cache_key and (now_mono - cached_at) < ttl:
                    return dict(cached_val)

    headers = {"Accept": "application/json"}
    if api_key and api_key != LOCAL_NO_KEY_PLACEHOLDER:
        headers["Authorization"] = f"Bearer {api_key}"

    timeout_sec = 0.4 if cfg["is_local"] else 1.5
    req = urllib.request.Request(f"{base_url}/models", headers=headers, method="GET")
    t0 = time.perf_counter()

    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
        payload = json.loads(raw_body or "{}")
        models: list[str] = []
        raw_items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list) and isinstance(payload, dict):
            raw_items = payload.get("models")
        if isinstance(raw_items, list):
            for item in raw_items:
                if isinstance(item, str) and item.strip():
                    models.append(item.strip())
                elif isinstance(item, dict):
                    mid = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
                    if mid:
                        models.append(mid)
        models = list(dict.fromkeys(models))
        resolved_model = str(cfg.get("model") or (models[0] if models else _default_model_for_cfg(cfg)))
        result = {
            "configured": True,
            "online": True,
            "base_url": base_url,
            "model": resolved_model,
            "models": models,
            "is_local": bool(cfg["is_local"]),
            "latency_ms": latency_ms,
            "error": "",
        }
    except Exception as exc:
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
        _, err_msg = _classify_http_or_network_error(exc)
        result = {
            "configured": True,
            "online": False,
            "base_url": base_url,
            "model": _default_model_for_cfg(cfg),
            "models": [],
            "is_local": bool(cfg["is_local"]),
            "latency_ms": latency_ms,
            "error": err_msg,
        }

    with _probe_lock:
        _compat_probe_cache = (time.monotonic(), cache_key, result)
    return dict(result)


def probe_ollama_sync(force_refresh: bool = False) -> dict[str, Any]:
    """Quick cached check for local Ollama models (vision & chat)."""
    global _ollama_probe_cache
    raw_base = (settings.ollama_base_url or "http://127.0.0.1:11434").strip()
    try:
        base = validate_http_url(raw_base)
    except ValueError:
        base = "http://127.0.0.1:11434"

    now_mono = time.monotonic()
    if not force_refresh:
        with _probe_lock:
            if _ollama_probe_cache is not None:
                cached_at, cached_base, cached_val = _ollama_probe_cache
                ttl = _CACHE_TTL_ONLINE_SEC if cached_val.get("available") else _CACHE_TTL_OFFLINE_SEC
                if cached_base == base and (now_mono - cached_at) < ttl:
                    return dict(cached_val)

    candidates: list[str] = []
    if "localhost" in base:
        candidates.append(base.replace("localhost", "127.0.0.1"))
    candidates.append(base)
    if "127.0.0.1" not in base:
        candidates.append("http://127.0.0.1:11434")

    for url_base in dict.fromkeys(candidates):
        try:
            req = urllib.request.Request(f"{url_base}/api/tags", method="GET")
            local_host = is_local_host(url_base)
            with urllib.request.urlopen(req, timeout=0.25 if local_host else 0.7) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw_models = data.get("models") or []
            names: list[str] = []
            vision_models: list[str] = []
            chat_models: list[str] = []
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("model") or "").strip()
                if not name:
                    continue
                names.append(name)
                caps = [str(c).lower() for c in (item.get("capabilities") or [])]
                low = name.lower()
                is_vision = "vision" in caps or any(
                    tok in low
                    for tok in (
                        "vision",
                        "vl",
                        "llava",
                        "moondream",
                        "minicpm-v",
                        "pixtral",
                        "bakllava",
                        "gemma3",
                    )
                )
                if is_vision:
                    vision_models.append(name)
                else:
                    chat_models.append(name)

            preferred = (settings.ollama_model or "").strip()
            if not preferred:
                preferred = next(
                    (m for m in chat_models if "qwen2.5" in m.lower()),
                    chat_models[0] if chat_models else (names[0] if names else ""),
                )
            result = {
                "available": True,
                "base_url": url_base,
                "models": names,
                "vision_models": vision_models,
                "chat_models": chat_models,
                "preferred_model": preferred,
            }
            with _probe_lock:
                _ollama_probe_cache = (time.monotonic(), base, result)
            return dict(result)
        except Exception:
            continue

    offline = {
        "available": False,
        "base_url": base,
        "models": [],
        "vision_models": [],
        "chat_models": [],
        "preferred_model": (settings.ollama_model or "").strip(),
    }
    with _probe_lock:
        _ollama_probe_cache = (time.monotonic(), base, offline)
    return dict(offline)


def _select_compat_candidates(cfg: dict[str, Any], explicit_model: str = "") -> list[str]:
    """Resolve ordered candidate model IDs for OpenAI-compatible requests."""
    if explicit_model.strip():
        return [explicit_model.strip()]
    if cfg.get("model"):
        pinned = str(cfg["model"]).strip()
        if cfg.get("is_groq"):
            return list(dict.fromkeys([pinned, *GROQ_DEFAULT_MODELS]))
        if cfg.get("base_url") == OPENAI_DEFAULT_BASE_URL:
            return list(dict.fromkeys([pinned, *OPENAI_DEFAULT_MODELS]))
        return [pinned]
    if cfg.get("is_groq"):
        return list(GROQ_DEFAULT_MODELS)
    if cfg.get("base_url") == OPENAI_DEFAULT_BASE_URL:
        return list(OPENAI_DEFAULT_MODELS)
    probe = probe_openai_compat_sync()
    discovered = [m for m in (probe.get("models") or []) if m]
    if discovered:
        return discovered[:6]
    return list(OPENAI_DEFAULT_MODELS[:1])


def _is_model_in_cooldown(model_id: str) -> bool:
    now = time.monotonic()
    with _cooldown_lock:
        return _model_cooldowns.get(model_id, 0.0) > now


def _filter_cooldown_candidates(all_candidates: list[str]) -> list[str]:
    now = time.monotonic()
    with _cooldown_lock:
        ready = [m for m in all_candidates if _model_cooldowns.get(m, 0.0) <= now]
        if ready:
            return ready
        non_daily = [m for m in all_candidates if (_model_cooldowns.get(m, 0.0) - now) <= 120.0]
        return non_daily or list(all_candidates)


def _record_model_cooldown(model_id: str, exc: Exception) -> None:
    status = getattr(exc, "status_code", None)
    low = f"{type(exc).__name__} {exc}".lower()
    if status == 429 or any(tok in low for tok in ("429", "resource_exhausted", "quota", "rate limit")):
        is_daily = any(tok in low for tok in ("perday", "per_day", "daily", "free_tier_requests"))
        secs = 900.0 if is_daily else 45.0
    elif status == 404 or "404" in low or "not found" in low:
        secs = 180.0
    elif status in (400, 422) or "400" in low or "422" in low:
        secs = 45.0
    elif status in (500, 502, 503, 504) or any(tok in low for tok in ("500", "502", "503", "504", "overloaded", "unavailable")):
        secs = 30.0
    elif "timeout" in low or "timed out" in low:
        secs = 20.0
    else:
        secs = 15.0
    with _cooldown_lock:
        _model_cooldowns[model_id] = time.monotonic() + secs


def _is_400_or_422(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status in (400, 422):
        return True
    low = str(exc).lower()
    return any(tok in low for tok in ("400", "422", "bad request", "unprocessable", "response_format", "image_url"))


def _build_compose_prompts(
    prompt: str,
    *,
    instruction: str,
    mode: str,
    tone: str,
    target_title: str,
    context_text: str,
) -> tuple[str, str]:
    mode_norm = (mode or "compose").strip().lower()
    tone_norm = (tone or "neutral").strip().lower()
    mode_guidance = {
        "compose": "Draft clear, ready-to-insert text matching the user's request.",
        "rewrite": "Rewrite the provided text cleanly while preserving the intended meaning.",
        "answer": "Provide a direct, accurate answer ready to paste or read.",
        "summarize": "Summarize the key points concisely and accurately.",
    }.get(mode_norm, "Draft clear, ready-to-insert text matching the user's request.")
    tone_guidance = {
        "neutral": "Use a clear, natural, neutral tone.",
        "concise": "Be concise, direct, and avoid filler.",
        "professional": "Use a polished, professional tone.",
        "friendly": "Use a warm, friendly, conversational tone.",
    }.get(tone_norm, "Use a clear, natural tone.")

    system_prompt = (
        "You are Windows Skydive's quiet desktop writing assistant. "
        f"{mode_guidance} {tone_guidance} "
        "Output ONLY the final text to insert—no preamble, no markdown code fences, and no meta-commentary."
    )

    parts: list[str] = []
    if target_title.strip():
        parts.append(f"Target window: {target_title.strip()[:120]}")
    if instruction.strip():
        parts.append(f"Instruction: {instruction.strip()}")
    if context_text.strip():
        parts.append(f"Context:\n{context_text.strip()[:4000]}")
    if prompt.strip():
        parts.append(f"Request:\n{prompt.strip()}")
    return system_prompt, "\n\n".join(parts)


def _compose_via_ollama(
    system_prompt: str,
    user_prompt: str,
    *,
    explicit_model: str = "",
) -> dict[str, Any]:
    t0 = time.perf_counter()
    info = probe_ollama_sync()
    if not info.get("available") or not info.get("models"):
        return {
            "ok": False,
            "text": "",
            "provider": "ollama",
            "model": explicit_model or (settings.ollama_model or "").strip(),
            "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
            "error_code": "provider_unreachable",
            "error": "Local Ollama is offline or has no installed models. Run `ollama serve` or pull a model.",
        }

    chosen_model = (
        explicit_model.strip()
        or (settings.ollama_model or "").strip()
        or str(info.get("preferred_model") or "")
        or str(info["models"][0])
    )
    base_url = str(info["base_url"]).rstrip("/")
    payload = json.dumps(
        {
            "model": chosen_model,
            "stream": False,
            "think": False,
            "options": {"temperature": 0.3, "num_predict": 768},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = str((data.get("message") or {}).get("content") or "").strip()
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
        if not text:
            return {
                "ok": False,
                "text": "",
                "provider": "ollama",
                "model": chosen_model,
                "latency_ms": latency_ms,
                "error_code": "provider_error",
                "error": f"Ollama model {chosen_model} returned an empty response.",
            }
        return {
            "ok": True,
            "text": text,
            "provider": "ollama",
            "model": chosen_model,
            "latency_ms": latency_ms,
            "error_code": "",
            "error": "",
        }
    except Exception as exc:
        err_code, err_msg = _classify_http_or_network_error(exc)
        return {
            "ok": False,
            "text": "",
            "provider": "ollama",
            "model": chosen_model,
            "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
            "error_code": err_code,
            "error": err_msg,
        }


def _compose_via_openai_compat(
    system_prompt: str,
    user_prompt: str,
    *,
    explicit_model: str = "",
) -> dict[str, Any]:
    t0 = time.perf_counter()
    cfg = resolve_openai_compat_config()
    if not cfg.get("configured"):
        return {
            "ok": False,
            "text": "",
            "provider": "openai_compat",
            "model": explicit_model.strip() or str(cfg.get("model") or ""),
            "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
            "error_code": "no_provider_configured",
            "error": str(cfg.get("config_error") or "No OpenAI-compatible API key or OPENAI_BASE_URL is configured."),
        }

    from openai import OpenAI

    all_candidates = _select_compat_candidates(cfg, explicit_model=explicit_model)
    candidates = _filter_cooldown_candidates(all_candidates)
    client = OpenAI(
        api_key=str(cfg["api_key"]),
        base_url=str(cfg["base_url"]),
        timeout=20.0,
        max_retries=0,
    )

    last_code = "provider_error"
    last_msg = "OpenAI-compatible request failed."
    last_model = candidates[0] if candidates else ""

    for cand_model in candidates:
        last_model = cand_model
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            resp = client.chat.completions.create(
                model=cand_model,
                messages=messages,
                temperature=0.3,
                max_tokens=768,
            )
            text = str((resp.choices[0].message.content if resp.choices else "") or "").strip()
            if not text:
                last_code, last_msg = "provider_error", f"Model {cand_model} returned an empty response."
                continue
            return {
                "ok": True,
                "text": text,
                "provider": "openai_compat",
                "model": cand_model,
                "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
                "error_code": "",
                "error": "",
            }
        except Exception as exc:
            # Retry once with merged user prompt if an open-source chat template rejects system role
            if _is_400_or_422(exc) and "system" in str(exc).lower():
                try:
                    resp = client.chat.completions.create(
                        model=cand_model,
                        messages=[{"role": "user", "content": f"{system_prompt}\n\n{user_prompt}"}],
                        temperature=0.3,
                        max_tokens=768,
                    )
                    text = str((resp.choices[0].message.content if resp.choices else "") or "").strip()
                    if text:
                        return {
                            "ok": True,
                            "text": text,
                            "provider": "openai_compat",
                            "model": cand_model,
                            "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
                            "error_code": "",
                            "error": "",
                        }
                except Exception as retry_exc:
                    exc = retry_exc
            _record_model_cooldown(cand_model, exc)
            last_code, last_msg = _classify_http_or_network_error(exc)

    return {
        "ok": False,
        "text": "",
        "provider": "openai_compat",
        "model": last_model,
        "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
        "error_code": last_code,
        "error": last_msg,
    }


def _compose_via_gemini(
    system_prompt: str,
    user_prompt: str,
    *,
    explicit_model: str = "",
) -> dict[str, Any]:
    t0 = time.perf_counter()
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        return {
            "ok": False,
            "text": "",
            "provider": "gemini",
            "model": explicit_model.strip() or GEMINI_TEXT_MODELS[0],
            "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
            "error_code": "no_provider_configured",
            "error": "GEMINI_API_KEY is not configured.",
        }

    from google import genai
    from google.genai import types

    all_candidates = [explicit_model.strip()] if explicit_model.strip() else list(GEMINI_TEXT_MODELS)
    candidates = _filter_cooldown_candidates(all_candidates)
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=20000, retry_options=types.HttpRetryOptions(attempts=1)),
    )

    last_code = "provider_error"
    last_msg = "Gemini text composition failed."
    last_model = candidates[0]

    for cand_model in candidates:
        last_model = cand_model
        try:
            resp = client.models.generate_content(
                model=cand_model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.3,
                    max_output_tokens=768,
                ),
            )
            text = str(getattr(resp, "text", "") or "").strip()
            if not text:
                last_code, last_msg = "provider_error", f"Gemini model {cand_model} returned an empty response."
                continue
            return {
                "ok": True,
                "text": text,
                "provider": "gemini",
                "model": cand_model,
                "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
                "error_code": "",
                "error": "",
            }
        except Exception as exc:
            _record_model_cooldown(cand_model, exc)
            last_code, last_msg = _classify_http_or_network_error(exc)

    return {
        "ok": False,
        "text": "",
        "provider": "gemini",
        "model": last_model,
        "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
        "error_code": last_code,
        "error": last_msg,
    }


def compose_text_sync(
    prompt: str,
    *,
    instruction: str = "",
    mode: str = "compose",
    tone: str = "neutral",
    target_title: str = "",
    context_text: str = "",
    provider: str = "auto",
    model: str = "",
) -> dict[str, Any]:
    """Compose/rewrite/summarize text across Ollama, OpenAI-compatible, or Gemini providers."""
    t0 = time.perf_counter()
    if not (prompt or "").strip() and not (instruction or "").strip() and not (context_text or "").strip():
        return {
            "ok": False,
            "text": "",
            "provider": "",
            "model": "",
            "latency_ms": 0,
            "error_code": "provider_error",
            "error": "Prompt cannot be empty.",
        }

    cfg_provider = (settings.ai_provider or "auto").strip().lower()
    req_provider = (provider or "auto").strip().lower()
    if req_provider in ("openai", "groq"):
        req_provider = "openai_compat"
    if cfg_provider in ("openai", "groq"):
        cfg_provider = "openai_compat"

    if req_provider != "auto":
        effective_provider = req_provider
    else:
        effective_provider = cfg_provider if cfg_provider in VALID_AI_PROVIDERS else "auto"

    if effective_provider not in VALID_AI_PROVIDERS:
        return {
            "ok": False,
            "text": "",
            "provider": effective_provider,
            "model": "",
            "latency_ms": 0,
            "error_code": "provider_error",
            "error": f"Unsupported provider {effective_provider!r}. Expected one of {VALID_AI_PROVIDERS}.",
        }

    system_prompt, user_prompt = _build_compose_prompts(
        prompt,
        instruction=instruction,
        mode=mode,
        tone=tone,
        target_title=target_title,
        context_text=context_text,
    )

    # Strict local-only isolation when ai_provider == "ollama" (or explicit provider == "ollama")
    if effective_provider == "ollama":
        return _compose_via_ollama(system_prompt, user_prompt, explicit_model=model)

    if effective_provider == "openai_compat":
        return _compose_via_openai_compat(system_prompt, user_prompt, explicit_model=model)

    if effective_provider == "gemini":
        return _compose_via_gemini(system_prompt, user_prompt, explicit_model=model)

    # "auto" local-first precedence: Ollama -> OpenAI-compatible -> Gemini
    attempts: list[dict[str, Any]] = []
    ollama_info = probe_ollama_sync()
    if ollama_info.get("available") and ollama_info.get("models"):
        res = _compose_via_ollama(system_prompt, user_prompt, explicit_model=model)
        if res["ok"]:
            return res
        attempts.append(res)

    if is_openai_compat_configured():
        res = _compose_via_openai_compat(system_prompt, user_prompt, explicit_model=model)
        if res["ok"]:
            return res
        attempts.append(res)

    if (settings.gemini_api_key or "").strip():
        res = _compose_via_gemini(system_prompt, user_prompt, explicit_model=model)
        if res["ok"]:
            return res
        attempts.append(res)

    if not attempts:
        return {
            "ok": False,
            "text": "",
            "provider": "",
            "model": "",
            "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
            "error_code": "no_provider_configured",
            "error": "No AI provider is configured or running. Add an API key/endpoint in Setup or start local Ollama.",
        }

    last = attempts[-1]
    all_unreachable = all(a.get("error_code") == "provider_unreachable" for a in attempts)
    return {
        "ok": False,
        "text": "",
        "provider": str(last.get("provider") or ""),
        "model": str(last.get("model") or ""),
        "latency_ms": max(1, int((time.perf_counter() - t0) * 1000)),
        "error_code": "provider_unreachable" if all_unreachable else str(last.get("error_code") or "provider_error"),
        "error": redact_secrets(str(last.get("error") or "All configured providers failed.")),
    }


def plan_openai_compat_step_sync(
    grounded_prompt: str,
    goal: str,
    mode: str,
    step_history: list[str],
    *,
    png_bytes: bytes | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 10.0,
) -> tuple[Any, str]:
    """Plan next desktop action via OpenAI-compatible / Groq / local open-source endpoint.

    Supports multimodal image_url when png_bytes is supplied, automatic text-only UIA+OCR
    failover on HTTP 400/422, automatic response_format removal on HTTP 400/422, and
    per-model cooldown rotation.
    """
    from openai import OpenAI

    cfg = resolve_openai_compat_config()
    eff_base = (base_url or "").strip()
    if eff_base:
        eff_base = validate_http_url(eff_base)
    else:
        eff_base = str(cfg.get("base_url") or "")

    eff_key = (api_key if api_key is not None else str(cfg.get("api_key") or "")).strip()
    if eff_base and not eff_key:
        eff_key = LOCAL_NO_KEY_PLACEHOLDER

    if not eff_key or not eff_base:
        if eff_key and not eff_base:
            eff_base = GROQ_DEFAULT_BASE_URL if eff_key.startswith("gsk_") else OPENAI_DEFAULT_BASE_URL
        else:
            raise RuntimeError(str(cfg.get("config_error") or "OpenAI-compatible provider is not configured."))

    is_groq = eff_key.startswith("gsk_") or "api.groq.com" in eff_base.lower()
    eff_cfg = {
        "configured": True,
        "base_url": eff_base,
        "api_key": eff_key,
        "model": (model or cfg.get("model") or "").strip(),
        "is_local": is_local_host(eff_base),
        "is_groq": is_groq,
    }
    all_candidates = _select_compat_candidates(eff_cfg, explicit_model=(model or "").strip())
    candidates = _filter_cooldown_candidates(all_candidates)

    client = OpenAI(api_key=eff_key, base_url=eff_base, timeout=timeout, max_retries=0)
    prompt = skydive_grounding.build_planner_prompt(goal, mode, step_history, grounded_prompt)
    last_err: Exception | None = None

    for cand_model in candidates:
        # Built-in Groq text defaults do not accept image_url; user-specified models or non-Groq endpoints try vision first
        allow_vision_first = bool(png_bytes) and not (is_groq and not eff_cfg["model"])
        attempts: list[tuple[bool, bool]] = []
        if allow_vision_first:
            attempts.append((True, True))
        attempts.append((False, True))
        attempts.append((False, False))

        for use_image, use_response_format in attempts:
            try:
                content: Any = prompt
                if use_image and png_bytes:
                    b64 = base64.b64encode(png_bytes).decode("ascii")
                    content = [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    ]
                kwargs: dict[str, Any] = {
                    "model": cand_model,
                    "messages": [{"role": "user", "content": content}],
                    "temperature": 0.0,
                    "max_tokens": 1024,
                }
                if use_response_format:
                    kwargs["response_format"] = {"type": "json_object"}
                resp = client.chat.completions.create(**kwargs)
                raw = str((resp.choices[0].message.content if resp.choices else "") or "{}").strip()
                parsed = skydive_grounding.extract_json_object(raw)
                if is_groq:
                    label = f"groq-uia/{cand_model}"
                elif eff_base == OPENAI_DEFAULT_BASE_URL:
                    label = f"openai-uia/{cand_model}"
                else:
                    label = f"openai-compat/{cand_model}"
                return skydive_grounding.action_dict_to_genai_response(parsed, label)
            except Exception as exc:
                last_err = exc
                if _is_400_or_422(exc):
                    # Try the next compatible fallback mode on the same model (drop image_url or response_format)
                    continue
                _record_model_cooldown(cand_model, exc)
                logger.warning("OpenAI-compat planner model %s skipped: %s", cand_model, redact_secrets(str(exc))[:140])
                break
        else:
            # All fallback modes for this model failed with 400/422
            if last_err is not None:
                _record_model_cooldown(cand_model, last_err)
                logger.warning(
                    "OpenAI-compat planner model %s exhausted 400/422 fallbacks: %s",
                    cand_model,
                    redact_secrets(str(last_err))[:140],
                )

    raise RuntimeError(f"OpenAI-compatible planner failed: {redact_secrets(str(last_err or 'unknown error'))}")
