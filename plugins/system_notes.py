"""Built-in scratchpad notes plugin for Windows Skydive."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path

PLUGIN = {
    "name": "system_notes",
    "version": "1.0.0",
    "category": "Productivity",
    "description": "Save, list, or clear quick local scratchpad notes.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "add", "clear"]},
            "text": {"type": "STRING", "description": "Note text when action=add"},
        },
    },
}

PLUGIN_SETTINGS = {
    "namespace": "system_notes",
    "title": "Quick Notes",
    "fields": [
        {"key": "max_notes", "label": "Max notes kept", "type": "number", "default": 30},
    ],
}


def run(parameters: dict, context: dict | None = None) -> str:
    ctx = context or {}
    data_dir = Path(ctx.get("data_dir") or ".")
    notes_file = data_dir / "system_notes.json"
    max_notes = max(5, min(200, int((ctx.get("settings") or {}).get("max_notes") or 30)))
    try:
        rows = json.loads(notes_file.read_text(encoding="utf-8")) if notes_file.exists() else []
        if not isinstance(rows, list):
            rows = []
    except Exception:
        rows = []

    action = str(parameters.get("action") or "list").lower()
    if action == "add":
        txt = str(parameters.get("text") or "").strip()
        if not txt:
            return "Provide 'text' to add a note."
        rows.insert(0, {"at": datetime.now().strftime("%Y-%m-%d %H:%M"), "text": txt[:400]})
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        notes_file.write_text(json.dumps(rows[:max_notes], indent=2), encoding="utf-8")
        return f"Saved note ({len(rows[:max_notes])} total): {txt[:80]}"
    if action == "clear":
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        notes_file.write_text("[]", encoding="utf-8")
        return "Cleared all quick notes."
    if not rows:
        return "No quick notes saved yet."
    preview = "; ".join(f"[{r.get('at', '')}] {r.get('text', '')}" for r in rows[:5])
    return f"{len(rows)} note(s): {preview}"
