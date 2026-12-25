"""Persistent AI memory and personalization store for Windows Skydive.

Separates durable storage (200k chars runaway guard) from the compact system-prompt
budget (900 chars core + 420 chars index, capped per category) so sessions stay
fast even as long-term memory grows. Writes are atomic for Windows file safety.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from app.config import BACKEND_DIR

logger = logging.getLogger(__name__)

CATEGORIES: tuple[str, ...] = (
    "identity",
    "preferences",
    "projects",
    "relationships",
    "wishes",
    "notes",
)

MEMORY_MAX_CHARS = 200_000
PROMPT_CORE_CHARS = 900
PROMPT_INDEX_CHARS = 420
PROMPT_MAX_PER_CATEGORY = 6
MAX_VALUE_LENGTH = 380

MEMORY_PATH = BACKEND_DIR / "data" / "memory.json"
_lock = threading.RLock()

_DEFAULT_PERSONA: dict[str, Any] = {
    "assistant_name": "Skydive",
    "user_call_name": "",
    "tone": "warm_concise",
    "preferred_language": "auto",
    "verbosity": "balanced",
    "custom_instructions": "",
    "proactive_greetings": True,
}

_ALLOWED_TONES = frozenset({"warm_concise", "jarvis_formal", "friendly_casual", "direct_technical"})
_ALLOWED_VERBOSITY = frozenset({"brief", "balanced", "detailed"})


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON via temporary sibling + retryable replace (Windows AV/indexer safe)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            time.sleep(0.05 * (attempt + 1))


def atomic_read_json(path: Path, default: Any) -> Any:
    try:
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _empty_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "persona": dict(_DEFAULT_PERSONA),
        **{cat: {} for cat in CATEGORIES},
    }


def _slug_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(raw or "").strip().lower()).strip("_")
    return cleaned[:64] or "entry"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_doc(raw: Any) -> dict[str, Any]:
    doc = _empty_doc()
    if not isinstance(raw, dict):
        return doc
    persona = raw.get("persona")
    if isinstance(persona, dict):
        merged = dict(_DEFAULT_PERSONA)
        for k in merged:
            if k in persona and persona[k] is not None:
                merged[k] = persona[k]
        doc["persona"] = merged
    for cat in CATEGORIES:
        bucket = raw.get(cat)
        if isinstance(bucket, dict):
            doc[cat] = dict(bucket)
    return doc


def _all_entries(doc: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    entries: list[tuple[str, str, dict[str, Any]]] = []
    for cat in CATEGORIES:
        bucket = doc.get(cat)
        if not isinstance(bucket, dict):
            continue
        for key, entry in bucket.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append((cat, key, entry))
    return entries


def _trim_to_limit(doc: dict[str, Any]) -> list[str]:
    dropped: list[str] = []
    if len(json.dumps(doc, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
        return dropped
    entries = _all_entries(doc)
    entries.sort(key=lambda item: str(item[2].get("updated") or "0000-00-00"))
    for cat, key, _ in entries:
        if len(json.dumps(doc, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
            break
        doc[cat].pop(key, None)
        dropped.append(f"{cat}/{key}")
    if dropped:
        logger.info("Memory runaway guard trimmed %d oldest entries: %s", len(dropped), dropped[:5])
    return dropped


def load_memory() -> dict[str, Any]:
    with _lock:
        return _normalize_doc(atomic_read_json(MEMORY_PATH, None))


def save_memory(doc: dict[str, Any]) -> list[str]:
    normalized = _normalize_doc(doc)
    dropped = _trim_to_limit(normalized)
    with _lock:
        atomic_write_json(MEMORY_PATH, normalized)
    return dropped


def remember(
    category: str,
    key: str,
    value: str,
    *,
    tags: list[str] | None = None,
    source: str = "user",
) -> dict[str, Any]:
    cat = str(category or "notes").strip().lower()
    if cat not in CATEGORIES:
        raise ValueError(f"Category must be one of: {', '.join(CATEGORIES)}")
    val = str(value or "").strip()
    if not val:
        raise ValueError("Memory value cannot be empty.")
    if len(val) > MAX_VALUE_LENGTH:
        val = val[:MAX_VALUE_LENGTH].rstrip() + "…"
    norm_key = _slug_key(key or val[:40])
    clean_tags = [str(t).strip().lower()[:24] for t in (tags or []) if str(t).strip()][:8]
    entry = {
        "value": val,
        "tags": clean_tags,
        "source": str(source or "user")[:32],
        "updated": _now_iso(),
    }
    with _lock:
        doc = load_memory()
        doc[cat][norm_key] = entry
        dropped = save_memory(doc)
    return {"category": cat, "key": norm_key, "entry": entry, "trimmed": dropped}


def forget(category: str, key: str) -> bool:
    cat = str(category or "").strip().lower()
    norm_key = _slug_key(key)
    with _lock:
        doc = load_memory()
        if cat in CATEGORIES and norm_key in doc[cat]:
            del doc[cat][norm_key]
            save_memory(doc)
            return True
        # Allow fuzzy removal by key or value snippet when category is omitted or "any"
        if cat in ("", "any", "all"):
            target = str(key or "").strip().lower()
            for c in CATEGORIES:
                if norm_key in doc[c]:
                    del doc[c][norm_key]
                    save_memory(doc)
                    return True
                for k, entry in list(doc[c].items()):
                    if target and (target in k.lower() or target in str(entry.get("value", "")).lower()):
                        del doc[c][k]
                        save_memory(doc)
                        return True
    return False


def get_persona() -> dict[str, Any]:
    return dict(load_memory()["persona"])


def update_persona(updates: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        doc = load_memory()
        persona = dict(doc["persona"])
        if "assistant_name" in updates and updates["assistant_name"] is not None:
            persona["assistant_name"] = str(updates["assistant_name"]).strip()[:40] or "Skydive"
        if "user_call_name" in updates and updates["user_call_name"] is not None:
            persona["user_call_name"] = str(updates["user_call_name"]).strip()[:40]
        if "tone" in updates and updates["tone"] is not None:
            tone = str(updates["tone"]).strip().lower()
            if tone not in _ALLOWED_TONES:
                raise ValueError(f"Tone must be one of: {', '.join(sorted(_ALLOWED_TONES))}")
            persona["tone"] = tone
        if "preferred_language" in updates and updates["preferred_language"] is not None:
            persona["preferred_language"] = str(updates["preferred_language"]).strip()[:32] or "auto"
        if "verbosity" in updates and updates["verbosity"] is not None:
            verb = str(updates["verbosity"]).strip().lower()
            if verb not in _ALLOWED_VERBOSITY:
                raise ValueError(f"Verbosity must be one of: {', '.join(sorted(_ALLOWED_VERBOSITY))}")
            persona["verbosity"] = verb
        if "custom_instructions" in updates and updates["custom_instructions"] is not None:
            persona["custom_instructions"] = str(updates["custom_instructions"]).strip()[:600]
        if "proactive_greetings" in updates and updates["proactive_greetings"] is not None:
            persona["proactive_greetings"] = bool(updates["proactive_greetings"])
        doc["persona"] = persona
        save_memory(doc)
        return persona


def search_memory(
    query: str,
    *,
    category: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    doc = load_memory()
    q_tokens = [tok for tok in re.findall(r"\w+", str(query or "").lower()) if len(tok) >= 2 or tok.isdigit()]
    cats = [category.lower()] if category and category.lower() in CATEGORIES else list(CATEGORIES)
    scored: list[tuple[float, str, str, dict[str, Any]]] = []
    for cat in cats:
        for key, entry in doc[cat].items():
            if not isinstance(entry, dict) or "value" not in entry:
                continue
            val = str(entry.get("value") or "")
            tags = " ".join(str(t) for t in entry.get("tags") or [])
            hay = f"{cat} {key} {val} {tags}".lower()
            if not q_tokens:
                score = 1.0
            else:
                hits = sum(1 for tok in q_tokens if tok in hay)
                if not hits:
                    continue
                score = hits / len(q_tokens)
                if key.replace("_", " ") in str(query or "").lower():
                    score += 0.5
            scored.append((score, cat, key, entry))
    scored.sort(key=lambda item: (-item[0], str(item[3].get("updated") or "")), reverse=False)
    scored.sort(key=lambda item: item[0], reverse=True)
    return [
        {
            "category": cat,
            "key": key,
            "value": entry.get("value", ""),
            "tags": entry.get("tags", []),
            "source": entry.get("source", "user"),
            "updated": entry.get("updated", ""),
            "score": round(score, 2),
        }
        for score, cat, key, entry in scored[: max(1, min(limit, 50))]
    ]


def snapshot() -> dict[str, Any]:
    doc = load_memory()
    entries: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for cat in CATEGORIES:
        bucket = doc[cat]
        counts[cat] = len(bucket)
        for key, entry in bucket.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append(
                    {
                        "category": cat,
                        "key": key,
                        "value": entry.get("value", ""),
                        "tags": entry.get("tags", []),
                        "source": entry.get("source", "user"),
                        "updated": entry.get("updated", ""),
                    }
                )
    entries.sort(key=lambda item: str(item.get("updated") or ""), reverse=True)
    size_chars = len(json.dumps(doc, ensure_ascii=False))
    return {
        "persona": doc["persona"],
        "categories": list(CATEGORIES),
        "counts": counts,
        "total": len(entries),
        "entries": entries,
        "storage_chars": size_chars,
        "storage_max_chars": MEMORY_MAX_CHARS,
        "prompt_preview": format_memory_for_prompt(doc),
    }


def format_memory_for_prompt(doc: dict[str, Any] | None = None) -> str:
    """Build a bounded persona + core memory block safe to prepend to AI prompts."""
    data = _normalize_doc(doc) if doc is not None else load_memory()
    persona = data["persona"]
    lines: list[str] = []

    tone_desc = {
        "warm_concise": "warm and concise",
        "jarvis_formal": "calm, crisp, and butler-like (JARVIS-inspired)",
        "friendly_casual": "relaxed, upbeat, and approachable",
        "direct_technical": "concise, precise, and technically rigorous",
    }.get(str(persona.get("tone") or "warm_concise"), "warm and concise")

    name = str(persona.get("assistant_name") or "Skydive")
    call_name = str(persona.get("user_call_name") or "").strip()
    lang = str(persona.get("preferred_language") or "auto").strip()
    verb = str(persona.get("verbosity") or "balanced").strip()

    p_bits = [f"Assistant name: {name}", f"Tone: {tone_desc}", f"Detail level: {verb}"]
    if call_name:
        p_bits.append(f"Address the user as: {call_name}")
    if lang and lang.lower() != "auto":
        p_bits.append(f"Preferred language: {lang}")
    lines.append("Personalization: " + "; ".join(p_bits) + ".")
    custom = str(persona.get("custom_instructions") or "").strip()
    if custom:
        lines.append(f"User instructions: {custom[:300]}")

    core_lines: list[str] = []
    overflow_keys: list[str] = []
    used_chars = 0
    for cat in CATEGORIES:
        items = list(data[cat].items())
        items.sort(key=lambda kv: str((kv[1] or {}).get("updated") or ""), reverse=True)
        for idx, (k, entry) in enumerate(items):
            if not isinstance(entry, dict) or "value" not in entry:
                continue
            row = f"- [{cat}] {k.replace('_', ' ')}: {str(entry.get('value') or '').strip()}"
            if idx < PROMPT_MAX_PER_CATEGORY and used_chars + len(row) <= PROMPT_CORE_CHARS:
                core_lines.append(row)
                used_chars += len(row)
            else:
                overflow_keys.append(f"{cat}/{k}")

    if core_lines:
        lines.append("Remembered user context:")
        lines.extend(core_lines)
    if overflow_keys:
        idx_str = ", ".join(overflow_keys)[:PROMPT_INDEX_CHARS]
        lines.append(f"Additional memories stored (search if relevant): {idx_str}")

    return "\n".join(lines).strip()


# ── Natural-language command parsing ─────────────────────────────────────────

_REMEMBER_RE = re.compile(
    r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)?remember(?:\s+that)?\s+(?P<body>.+)$",
    re.IGNORECASE,
)
_RECALL_RE = re.compile(
    r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)?"
    r"(?:what\s+do\s+you\s+remember(?:\s+about)?|recall(?:\s+memory)?|search\s+memory\s+for|list\s+(?:my\s+)?memories)"
    r"(?:\s+(?P<query>.+))?$",
    re.IGNORECASE,
)
_FORGET_RE = re.compile(
    r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)?forget(?:\s+that)?\s+(?:my\s+|the\s+)?(?P<target>.+)$",
    re.IGNORECASE,
)


def _infer_category_and_key(body: str) -> tuple[str, str, str]:
    low = body.lower()
    m_named = re.match(r"^(?:my\s+)?(?P<k>[a-z][a-z0-9 _-]{1,32})\s+is\s+(?P<v>.+)$", body, re.IGNORECASE)
    if m_named:
        raw_k = m_named.group("k").strip()
        val = m_named.group("v").strip()
        if any(w in raw_k.lower() for w in ("name", "role", "job", "email", "city", "birthday", "timezone")):
            return "identity", raw_k, val
        if any(w in raw_k.lower() for w in ("favorite", "fav", "preference", "theme", "language", "voice")):
            return "preferences", raw_k, val
        if any(w in raw_k.lower() for w in ("sister", "brother", "mom", "dad", "wife", "husband", "friend", "boss")):
            return "relationships", raw_k, val
        return "notes", raw_k, body
    if any(w in low for w in ("i prefer", "i like", "i love", "i hate", "favorite ", "dark mode", "light mode")):
        return "preferences", body[:32], body
    if any(w in low for w in ("working on", "project", "building ", "deadline", "repo")):
        return "projects", body[:32], body
    if any(w in low for w in ("i want to", "i wish", "my goal", "someday")):
        return "wishes", body[:32], body
    if any(w in low for w in ("my name", "i am ", "i'm ", "i live in")):
        return "identity", body[:32], body
    return "notes", body[:32], body


def parse_command(text: str) -> dict[str, Any] | None:
    cleaned = " ".join(str(text or "").strip().split()).rstrip(".!?")
    if not cleaned:
        return None
    m_rem = _REMEMBER_RE.match(cleaned)
    if m_rem:
        body = m_rem.group("body").strip()
        if body and len(body) >= 2:
            cat, key, val = _infer_category_and_key(body)
            return {"action": "remember", "category": cat, "key": key, "value": val}
    m_rec = _RECALL_RE.match(cleaned)
    if m_rec:
        return {"action": "search", "query": (m_rec.group("query") or "").strip()}
    m_for = _FORGET_RE.match(cleaned)
    if m_for:
        tgt = m_for.group("target").strip()
        if tgt and tgt.lower() not in ("it", "that", "this"):
            return {"action": "forget", "key": tgt}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "").lower()
    if act == "remember":
        saved = remember(
            str(args.get("category") or "notes"),
            str(args.get("key") or "note"),
            str(args.get("value") or ""),
            source="voice",
        )
        return {
            "ok": True,
            "action": "memory_remember",
            "summary": f"Remembered under {saved['category']}: {saved['entry']['value']}",
            "meta": saved,
        }
    if act == "search":
        q = str(args.get("query") or "").strip()
        hits = search_memory(q, limit=6)
        if not hits:
            return {
                "ok": True,
                "action": "memory_search",
                "summary": f"No saved memories matched '{q}'." if q else "No saved memories yet.",
                "meta": {"results": []},
            }
        preview = "; ".join(f"{h['key'].replace('_', ' ')}: {h['value']}" for h in hits[:3])
        return {
            "ok": True,
            "action": "memory_search",
            "summary": f"Found {len(hits)} memory item(s): {preview}",
            "meta": {"results": hits},
        }
    if act == "forget":
        key = str(args.get("key") or "").strip()
        removed = forget("any", key)
        return {
            "ok": removed,
            "action": "memory_forget",
            "summary": f"Forgot '{key}'." if removed else f"Could not find a memory matching '{key}'.",
            "meta": {"removed": removed, "key": key},
        }
    return {"ok": False, "action": "memory_unknown", "summary": "Unsupported memory command.", "meta": {}}
