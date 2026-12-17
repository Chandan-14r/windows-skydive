"""Lightweight stdio MCP server exposing VERITAS Skydive Windows automation & App Packs."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db  # noqa: E402
from app.services import camera_rps, skydive_app_packs, skydive_engine  # noqa: E402


TOOLS = [
    {
        "name": "skydive_execute",
        "description": "Execute a natural-language Windows desktop or browser command (opens apps, clicks UIA/OCR labels, controls tabs, drafts WhatsApp, sets reminders).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "Action to perform on Windows."},
                "mode": {"type": "string", "enum": ["act", "guide"], "default": "act"},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "skydive_list_app_packs",
        "description": "List installed declarative JSON App Packs for rapid one-command integrations.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "skydive_abort",
        "description": "Emergency stop all active Skydive desktop actions.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _handle_request(req: dict) -> dict | None:
    rid = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "veritas-skydive-mcp", "version": "1.0.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if name == "skydive_list_app_packs":
            text = json.dumps(skydive_app_packs.list_app_packs(), indent=2)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}]}}
        if name == "skydive_abort":
            n = skydive_engine.abort_all_active_sessions("Aborted via MCP")
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"aborted": n})}]}}
        if name == "skydive_execute":
            init_db()
            goal = str(args.get("goal") or "").strip()
            mode = "guide" if str(args.get("mode", "")).lower() == "guide" else "act"

            async def _run() -> dict:
                with SessionLocal() as db:
                    sess = skydive_engine.launch_skydive_session(
                        db,
                        user=None,
                        goal=goal,
                        mode=mode,
                        max_steps=6,
                        speed_tier="fast",
                        verify_against_vault=False,
                        require_safety_confirmations=True,
                        notify_whatsapp=False,
                        show_overlay=True,
                        auto_minimize_browser=False,
                    )
                    sid = sess.id
                rt = skydive_engine.get_session_runtime(sid)
                if rt is not None:
                    await asyncio.wait_for(rt.done_event.wait(), timeout=45.0)
                with SessionLocal() as db2:
                    row = db2.get(skydive_engine.SkydiveSession, sid)
                    return skydive_engine.serialize_skydive_session(row, include_steps=True) if row else {"id": sid}

            res = asyncio.run(_run())
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}}

    if rid is not None:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
            resp = _handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": str(exc)}}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
