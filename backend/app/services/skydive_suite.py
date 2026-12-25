"""Unified natural-language router for the 8-capability Windows Skydive Mark LVIII Suite."""

from __future__ import annotations

from typing import Any

from app.services import (
    skydive_files,
    skydive_memory,
    skydive_plugins,
    skydive_proactive,
    skydive_research,
    skydive_routines,
)

_MODULES: tuple[tuple[str, Any], ...] = (
    ("memory", skydive_memory),
    ("research", skydive_research),
    ("proactive", skydive_proactive),
    ("routines", skydive_routines),
    ("files", skydive_files),
    ("plugins", skydive_plugins),
)


def parse_command(text: str) -> dict[str, Any] | None:
    cleaned = str(text or "").strip()
    if not cleaned:
        return None
    for domain, mod in _MODULES:
        parsed = mod.parse_command(cleaned)
        if parsed is not None:
            return {"domain": domain, **parsed}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    domain = str(args.get("domain") or "").strip().lower()
    mapping = dict(_MODULES)
    mod = mapping.get(domain)
    if mod is None:
        return {"ok": False, "action": "suite_unknown", "summary": f"Unknown suite domain: {domain}", "meta": {}}
    return mod.execute_command(args)
