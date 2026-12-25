"""Drop-in plugin ecosystem with schema validation, live toggling & timeout guards.

Contract (compatible with Mark-LVIII's drop-in plugin convention):
- `PLUGIN` dict with `name` (^[a-zA-Z_][a-zA-Z0-9_]{0,63}$), `description`,
  and `parameters` (`{"type": "OBJECT", "properties": {...}}`).
- Optional `PLUGIN_SETTINGS` dict with `namespace`, `title`, and `fields`.
- Callable `run(parameters, context=None) -> str | dict`.

Safety:
- Newly installed user plugins start DISABLED until explicitly enabled.
- Files starting with `_` (such as `_template.py`) are ignored.
- Execution runs inside a worker thread with a bounded timeout so a broken
  plugin cannot freeze Skydive.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
import importlib.util
import inspect
import logging
from pathlib import Path
import re
import threading
from typing import Any, Callable

from app.config import BACKEND_DIR, PROJECT_ROOT
from app.services import skydive_memory

logger = logging.getLogger(__name__)

BUNDLED_PLUGINS_DIR = PROJECT_ROOT / "plugins"
USER_PLUGINS_DIR = BACKEND_DIR / "data" / "plugins"
PLUGIN_CONFIG_PATH = BACKEND_DIR / "data" / "plugins_config.json"

_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_DEFAULT_PARAMS = {"type": "OBJECT", "properties": {}}
_lock = threading.RLock()


@dataclass
class PluginRecord:
    name: str
    description: str = ""
    version: str = "1.0.0"
    category: str = "General"
    parameters: dict[str, Any] = field(default_factory=lambda: dict(_DEFAULT_PARAMS))
    settings: dict[str, Any] | None = None
    run: Callable[..., Any] | None = None
    file: str = ""
    source: str = "bundled"  # bundled | user
    valid: bool = False
    error: str = ""


_records: list[PluginRecord] = []
_by_name: dict[str, PluginRecord] = {}
_loaded_once = False


def _load_cfg() -> dict[str, Any]:
    raw = skydive_memory.atomic_read_json(PLUGIN_CONFIG_PATH, None)
    if isinstance(raw, dict):
        raw.setdefault("enabled", {})
        raw.setdefault("settings", {})
        return raw
    return {"enabled": {}, "settings": {}}


def _save_cfg(cfg: dict[str, Any]) -> None:
    skydive_memory.atomic_write_json(PLUGIN_CONFIG_PATH, cfg)


def is_enabled(name: str, *, source: str = "bundled") -> bool:
    cfg = _load_cfg()
    enabled_map = cfg.get("enabled") or {}
    if name in enabled_map:
        return bool(enabled_map[name])
    # Bundled MIT sample plugins default ON; third-party user plugins default OFF for safety.
    return source == "bundled"


def set_enabled(name: str, enabled: bool) -> dict[str, Any]:
    ensure_loaded()
    rec = _by_name.get(name)
    if rec is None or not rec.valid:
        raise ValueError(f"Plugin '{name}' is not installed or is invalid.")
    with _lock:
        cfg = _load_cfg()
        cfg["enabled"][name] = bool(enabled)
        _save_cfg(cfg)
    return {"name": name, "enabled": bool(enabled)}


def update_settings(name: str, values: dict[str, Any]) -> dict[str, Any]:
    ensure_loaded()
    rec = _by_name.get(name)
    if rec is None or not rec.valid:
        raise ValueError(f"Plugin '{name}' not found.")
    ns = str((rec.settings or {}).get("namespace") or name)
    with _lock:
        cfg = _load_cfg()
        bucket = dict((cfg.get("settings") or {}).get(ns) or {})
        for k, v in (values or {}).items():
            if isinstance(k, str) and len(k) <= 64:
                bucket[k] = v
        cfg["settings"][ns] = bucket
        _save_cfg(cfg)
    return {"name": name, "namespace": ns, "values": bucket}


def _validate_module(module: Any, filename: str, source: str) -> PluginRecord:
    meta = getattr(module, "PLUGIN", None)
    if not isinstance(meta, dict):
        return PluginRecord(name=Path(filename).stem, file=filename, source=source, error="Missing PLUGIN dict constant.")
    name = meta.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        return PluginRecord(
            name=str(name or Path(filename).stem),
            file=filename,
            source=source,
            error="PLUGIN['name'] must match ^[a-zA-Z_][a-zA-Z0-9_]{0,63}$.",
        )
    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return PluginRecord(name=name, file=filename, source=source, error="PLUGIN['description'] is required.")
    params = meta.get("parameters", _DEFAULT_PARAMS)
    if not isinstance(params, dict) or params.get("type") != "OBJECT":
        return PluginRecord(name=name, file=filename, source=source, error="PLUGIN['parameters'] must be a dict with type='OBJECT'.")
    run_fn = getattr(module, "run", None)
    if not callable(run_fn):
        return PluginRecord(name=name, file=filename, source=source, error="Missing callable run(parameters, ...).")
    settings = getattr(module, "PLUGIN_SETTINGS", None)
    if not (isinstance(settings, dict) and isinstance(settings.get("fields"), list)):
        settings = None
    return PluginRecord(
        name=name,
        description=desc.strip(),
        version=str(meta.get("version") or "1.0.0")[:24],
        category=str(meta.get("category") or "General")[:32],
        parameters=params,
        settings=settings,
        run=run_fn,
        file=filename,
        source=source,
        valid=True,
    )


def reload_plugins() -> list[dict[str, Any]]:
    global _records, _by_name, _loaded_once
    found: list[PluginRecord] = []
    valid_map: dict[str, PluginRecord] = {}
    for source, folder in (("bundled", BUNDLED_PLUGINS_DIR), ("user", USER_PLUGINS_DIR)):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.py")):
            if path.name.startswith(("_", ".")):
                continue
            try:
                spec = importlib.util.spec_from_file_location(f"skydive_plugin_{source}_{path.stem}", path)
                if spec is None or spec.loader is None:
                    raise ImportError("Could not build import spec.")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                rec = _validate_module(mod, path.name, source)
            except Exception as exc:
                rec = PluginRecord(name=path.stem, file=path.name, source=source, valid=False, error=str(exc)[:220])
            if rec.valid and rec.name in valid_map:
                rec.valid = False
                rec.error = f"Name collision with already-loaded plugin '{rec.name}'."
            found.append(rec)
            if rec.valid:
                valid_map[rec.name] = rec
    with _lock:
        _records = found
        _by_name = valid_map
        _loaded_once = True
    return list_plugins()


def ensure_loaded() -> None:
    if not _loaded_once:
        reload_plugins()


def list_plugins() -> list[dict[str, Any]]:
    ensure_loaded()
    cfg = _load_cfg()
    settings_map = cfg.get("settings") or {}
    out: list[dict[str, Any]] = []
    for rec in _records:
        ns = str((rec.settings or {}).get("namespace") or rec.name)
        out.append(
            {
                "name": rec.name,
                "description": rec.description,
                "version": rec.version,
                "category": rec.category,
                "parameters": rec.parameters,
                "settings": rec.settings,
                "settings_values": settings_map.get(ns, {}),
                "file": rec.file,
                "source": rec.source,
                "valid": rec.valid,
                "error": rec.error,
                "enabled": is_enabled(rec.name, source=rec.source) if rec.valid else False,
            }
        )
    return out


def _invoke(run_fn: Callable[..., Any], params: dict[str, Any], ctx: dict[str, Any]) -> Any:
    sig = inspect.signature(run_fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs: dict[str, Any] = {}
    if has_var_kw or "context" in sig.parameters:
        kwargs["context"] = ctx
    return run_fn(params, **kwargs)


def run_plugin(name: str, parameters: dict[str, Any] | None = None, *, timeout_sec: float = 8.0) -> dict[str, Any]:
    ensure_loaded()
    rec = _by_name.get(name)
    if rec is None or not rec.valid or rec.run is None:
        return {"ok": False, "name": name, "summary": f"Plugin '{name}' is not available.", "result": None}
    if not is_enabled(rec.name, source=rec.source):
        return {"ok": False, "name": name, "summary": f"Plugin '{name}' is disabled. Enable it in Plugins first.", "result": None}
    cfg = _load_cfg()
    ns = str((rec.settings or {}).get("namespace") or rec.name)
    ctx = {
        "data_dir": str(BACKEND_DIR / "data" / "plugin_data"),
        "settings": dict((cfg.get("settings") or {}).get(ns) or {}),
    }
    Path(ctx["data_dir"]).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(_invoke, rec.run, dict(parameters or {}), ctx)
        try:
            raw = fut.result(timeout=max(0.5, min(30.0, timeout_sec)))
        except FutureTimeout:
            return {"ok": False, "name": name, "summary": f"Plugin '{name}' timed out after {timeout_sec:.0f}s.", "result": None}
        except Exception as exc:
            return {"ok": False, "name": name, "summary": f"Plugin '{name}' error: {exc}", "result": None}
    summary = raw if isinstance(raw, str) else str(raw.get("summary") if isinstance(raw, dict) and "summary" in raw else raw)
    return {"ok": True, "name": name, "summary": summary[:600], "result": raw}


def install_plugin(filename: str, code: str) -> dict[str, Any]:
    """Save a user plugin file into data/plugins/ (disabled by default until reviewed)."""
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(str(filename or "custom_plugin")).stem).strip("_")[:48]
    if not stem or stem.startswith("_"):
        raise ValueError("Plugin filename must start with a letter or digit.")
    if not str(code or "").strip() or len(code) > 64_000:
        raise ValueError("Plugin code must be non-empty and under 64 KB.")
    # Static check before writing to disk
    compile(code, f"{stem}.py", "exec")
    USER_PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    target = USER_PLUGINS_DIR / f"{stem}.py"
    target.write_text(code, encoding="utf-8")
    reload_plugins()
    rec = next((r for r in _records if r.source == "user" and r.file == f"{stem}.py"), None)
    if rec and rec.valid:
        with _lock:
            cfg = _load_cfg()
            cfg["enabled"][rec.name] = False
            _save_cfg(cfg)
    return {
        "ok": bool(rec and rec.valid),
        "file": target.name,
        "name": rec.name if rec else stem,
        "error": rec.error if rec else "",
        "enabled": False,
    }


def get_template() -> str:
    tpl = BUNDLED_PLUGINS_DIR / "_template.py"
    if tpl.is_file():
        return tpl.read_text(encoding="utf-8")
    return '''PLUGIN = {
    "name": "hello_plugin",
    "version": "1.0.0",
    "category": "Utility",
    "description": "Greets the user by name.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "name": {"type": "STRING", "description": "Person to greet"}
        }
    }
}

def run(parameters: dict, context: dict | None = None) -> str:
    who = parameters.get("name") or "there"
    return f"Hello, {who}! Plugin executed cleanly."
'''


# ── Natural-language command parsing ─────────────────────────────────────────

def parse_command(text: str) -> dict[str, Any] | None:
    low = " ".join(str(text or "").strip().split()).rstrip(".!?")
    low = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)", "", low, flags=re.IGNORECASE)
    if re.fullmatch(r"(?:list|show)\s+(?:my\s+)?plugins", low, re.IGNORECASE):
        return {"action": "list"}
    m_tog = re.match(r"^(enable|disable)\s+plugin\s+(?P<n>[a-zA-Z_][a-zA-Z0-9_]*)$", low, re.IGNORECASE)
    if m_tog:
        return {"action": "toggle", "name": m_tog.group("n"), "enabled": m_tog.group(1).lower() == "enable"}
    m_run = re.match(r"^run\s+plugin\s+(?P<n>[a-zA-Z_][a-zA-Z0-9_]*)$", low, re.IGNORECASE)
    if m_run:
        return {"action": "run", "name": m_run.group("n")}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "").lower()
    if act == "list":
        rows = list_plugins()
        summary = (
            "Plugins: " + ", ".join(f"{r['name']} ({'on' if r['enabled'] else 'off'})" for r in rows) + "."
            if rows
            else "No plugins installed."
        )
        return {"ok": True, "action": "plugin_list", "summary": summary, "meta": {"plugins": rows}}
    if act == "toggle":
        try:
            res = set_enabled(str(args.get("name") or ""), bool(args.get("enabled")))
            state = "enabled" if res["enabled"] else "disabled"
            return {"ok": True, "action": "plugin_toggle", "summary": f"Plugin '{res['name']}' {state}.", "meta": res}
        except ValueError as exc:
            return {"ok": False, "action": "plugin_toggle", "summary": str(exc), "meta": {}}
    if act == "run":
        res = run_plugin(str(args.get("name") or ""), {})
        return {"ok": res["ok"], "action": "plugin_run", "summary": res["summary"], "meta": res}
    return {"ok": False, "action": "plugin_unknown", "summary": "Unsupported plugin command.", "meta": {}}
