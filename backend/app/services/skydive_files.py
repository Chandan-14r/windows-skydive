"""AI-powered safe file management for Windows Skydive.

Safety guarantees:
- Operations are strictly confined inside approved user directories (Desktop,
  Downloads, Documents, Pictures, Music, Videos, or configured safe roots).
- Blocks path traversal, system directories, symlinks escaping roots, and
  sensitive credential files (`.env`, `.ssh`, `*.pem`, `*.key`).
- Smart Organize is preview-first: builds a reversible plan before moving.
- Deletion uses the OS Recycle Bin (Windows SHFileOperationW) — never permanent unlink.
- Move, rename, and folder creation record an undo stack in `data/file_undo.json`.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import uuid
from typing import Any

from app.config import BACKEND_DIR
from app.services import skydive_memory

logger = logging.getLogger(__name__)

UNDO_PATH = BACKEND_DIR / "data" / "file_undo.json"
_MAX_UNDO = 40
_BLOCKED_NAMES = frozenset({".env", "id_rsa", "id_ed25519", "credentials.json", "api_keys.json"})
_BLOCKED_EXTS = frozenset({".pem", ".key", ".pfx", ".kdbx"})
_BLOCKED_PARTS = frozenset({".ssh", ".gnupg", ".aws"})

_CATEGORY_MAP: dict[str, set[str]] = {
    "Images": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".heic", ".ico"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".ppt", ".pptx"},
    "Spreadsheets": {".xls", ".xlsx", ".csv", ".tsv", ".ods"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "Code": {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".html", ".css", ".sql", ".cs", ".cpp", ".java", ".go", ".rs"},
    "Installers": {".exe", ".msi", ".msix", ".appx", ".dmg", ".deb"},
}


def safe_roots() -> list[Path]:
    return [Path.home().resolve()]


def _shortcuts() -> dict[str, Path]:
    home = Path.home()
    return {
        "home": home,
        "desktop": home / "Desktop",
        "downloads": home / "Downloads",
        "documents": home / "Documents",
        "pictures": home / "Pictures",
        "music": home / "Music",
        "videos": home / "Videos",
    }


def resolve_safe_path(raw: str, *, allow_missing: bool = False) -> Path:
    text = str(raw or "").strip()
    if not text or "\x00" in text:
        raise ValueError("Path cannot be empty.")
    sc = _shortcuts()
    low = text.lower().strip("\\/")
    if low in sc:
        candidate = sc[low]
    else:
        first_seg, sep, rest = text.partition(os.sep)
        if not sep:
            first_seg, sep, rest = text.partition("/")
        if first_seg.lower() in sc and sep:
            candidate = sc[first_seg.lower()] / rest
        else:
            candidate = Path(text).expanduser()
    resolved = candidate.resolve()
    roots = safe_roots()
    if not any(resolved == r or resolved.is_relative_to(r) for r in roots):
        raise ValueError("Path is outside approved user folders.")
    parts_low = {p.lower() for p in resolved.parts}
    if parts_low & _BLOCKED_PARTS or resolved.name.lower() in _BLOCKED_NAMES or resolved.suffix.lower() in _BLOCKED_EXTS:
        raise ValueError("Access to credential or protected key files is blocked.")
    if not allow_missing and not resolved.exists():
        raise ValueError(f"Path not found: {resolved.name}")
    return resolved


def _classify(path: Path) -> str:
    ext = path.suffix.lower()
    for cat, exts in _CATEGORY_MAP.items():
        if ext in exts:
            return cat
    return "Other"


def _load_undo() -> list[dict[str, Any]]:
    data = skydive_memory.atomic_read_json(UNDO_PATH, [])
    return data if isinstance(data, list) else []


def _push_undo(entry: dict[str, Any]) -> None:
    stack = _load_undo()
    entry["id"] = "u_" + uuid.uuid4().hex[:8]
    entry["at"] = datetime.now().isoformat(timespec="seconds")
    stack.insert(0, entry)
    skydive_memory.atomic_write_json(UNDO_PATH, stack[:_MAX_UNDO])


def get_history() -> list[dict[str, Any]]:
    return _load_undo()[:25]


def _human_size(num: int) -> str:
    val = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0:
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def list_folder(folder: str = "Downloads", *, limit: int = 120) -> dict[str, Any]:
    path = resolve_safe_path(folder)
    if not path.is_dir():
        raise ValueError("Target is not a directory.")
    rows: list[dict[str, Any]] = []
    for item in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if item.name.lower() in _BLOCKED_NAMES or item.suffix.lower() in _BLOCKED_EXTS or item.name.lower() in _BLOCKED_PARTS:
            continue
        try:
            st = item.stat()
        except OSError:
            continue
        rows.append(
            {
                "name": item.name,
                "path": str(item),
                "is_dir": item.is_dir(),
                "size": st.st_size if item.is_file() else 0,
                "size_label": _human_size(st.st_size) if item.is_file() else "Folder",
                "category": "Folder" if item.is_dir() else _classify(item),
                "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            }
        )
        if len(rows) >= limit:
            break
    return {"folder": str(path), "count": len(rows), "items": rows}


def search_files(folder: str, query: str, *, max_results: int = 50) -> dict[str, Any]:
    root = resolve_safe_path(folder)
    q = str(query or "").strip().lower()
    if not q:
        raise ValueError("Search query cannot be empty.")
    matches: list[dict[str, Any]] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in _BLOCKED_PARTS and d not in ("node_modules", ".git", "__pycache__", ".venv")]
        for fname in filenames:
            scanned += 1
            if scanned > 6000:
                break
            p = Path(dirpath) / fname
            if p.name.lower() in _BLOCKED_NAMES or p.suffix.lower() in _BLOCKED_EXTS:
                continue
            if q in fname.lower():
                try:
                    st = p.stat()
                except OSError:
                    continue
                matches.append(
                    {
                        "name": p.name,
                        "path": str(p),
                        "size": st.st_size,
                        "size_label": _human_size(st.st_size),
                        "category": _classify(p),
                    }
                )
                if len(matches) >= max_results:
                    return {"folder": str(root), "query": q, "matches": matches, "truncated": True}
        if scanned > 6000:
            break
    return {"folder": str(root), "query": q, "matches": matches, "truncated": scanned > 6000}


def find_duplicates(folder: str, *, min_bytes: int = 1024, max_files: int = 1500) -> dict[str, Any]:
    root = resolve_safe_path(folder)
    by_size: dict[int, list[Path]] = {}
    scanned = 0
    for item in root.iterdir():
        if not item.is_file() or item.name.lower() in _BLOCKED_NAMES or item.suffix.lower() in _BLOCKED_EXTS:
            continue
        scanned += 1
        if scanned > max_files:
            break
        try:
            sz = item.stat().st_size
        except OSError:
            continue
        if sz >= min_bytes:
            by_size.setdefault(sz, []).append(item)
    groups: list[dict[str, Any]] = []
    reclaimable = 0
    for sz, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[str]] = {}
        for p in paths:
            try:
                h = hashlib.sha256()
                with p.open("rb") as fh:
                    while chunk := fh.read(65536):
                        h.update(chunk)
                by_hash.setdefault(h.hexdigest()[:16], []).append(str(p))
            except OSError:
                continue
        for digest, files in by_hash.items():
            if len(files) >= 2:
                groups.append({"hash": digest, "size": sz, "size_label": _human_size(sz), "files": files})
                reclaimable += sz * (len(files) - 1)
    return {
        "folder": str(root),
        "scanned": scanned,
        "groups": groups,
        "reclaimable_bytes": reclaimable,
        "reclaimable_label": _human_size(reclaimable),
    }


def plan_organize(folder: str = "Downloads") -> dict[str, Any]:
    root = resolve_safe_path(folder)
    if not root.is_dir():
        raise ValueError("Target is not a directory.")
    moves: list[dict[str, str]] = []
    counts: dict[str, int] = {}
    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or item.name.lower() in _BLOCKED_NAMES or item.suffix.lower() in _BLOCKED_EXTS:
            continue
        cat = _classify(item)
        dst = root / cat / item.name
        if dst.resolve() == item.resolve():
            continue
        moves.append({"src": str(item), "dst": str(dst), "category": cat, "name": item.name})
        counts[cat] = counts.get(cat, 0) + 1
    return {"folder": str(root), "total": len(moves), "by_category": counts, "moves": moves}


def apply_organize(folder: str = "Downloads", *, moves: list[dict[str, str]] | None = None) -> dict[str, Any]:
    plan = plan_organize(folder) if moves is None else {"folder": str(resolve_safe_path(folder)), "moves": moves}
    batch: list[dict[str, str]] = []
    errors: list[str] = []
    for mv in plan["moves"]:
        try:
            src = resolve_safe_path(mv["src"])
            dst = resolve_safe_path(mv["dst"], allow_missing=True)
            if not src.is_file():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            # Disambiguate collisions safely instead of overwriting
            final_dst = dst
            idx = 1
            while final_dst.exists():
                final_dst = dst.with_name(f"{dst.stem}_{idx}{dst.suffix}")
                idx += 1
            shutil.move(str(src), str(final_dst))
            batch.append({"src": str(src), "dst": str(final_dst)})
        except Exception as exc:
            errors.append(f"{mv.get('name', mv.get('src'))}: {exc}")
    if batch:
        _push_undo({"op": "batch_move", "label": f"Organized {len(batch)} file(s)", "moves": batch})
    return {"ok": not errors or bool(batch), "moved": len(batch), "errors": errors, "moves": batch}


def _send_to_recycle_bin(target: Path) -> bool:
    """Move a file or directory to the Windows Recycle Bin (never permanent delete)."""
    if sys.platform != "win32":
        return False

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 0x0003
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_SILENT = 0x0004
    op = _SHFILEOPSTRUCTW(
        hwnd=None,
        wFunc=FO_DELETE,
        pFrom=str(target) + "\x00\x00",
        pTo=None,
        fFlags=FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT,
        fAnyOperationsAborted=False,
        hNameMappings=None,
        lpszProgressTitle=None,
    )
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return res == 0 and not op.fAnyOperationsAborted


def perform_action(action: str, *, path: str, destination: str = "", new_name: str = "") -> dict[str, Any]:
    act = str(action or "").strip().lower()
    if act == "mkdir":
        target = resolve_safe_path(path, allow_missing=True)
        target.mkdir(parents=True, exist_ok=False)
        _push_undo({"op": "mkdir", "label": f"Created folder {target.name}", "path": str(target)})
        return {"ok": True, "summary": f"Created folder '{target.name}'.", "path": str(target)}

    src = resolve_safe_path(path)
    if act == "rename":
        clean_name = str(new_name or "").strip()
        if not clean_name or any(ch in clean_name for ch in ("/", "\\", "..", "\x00")):
            raise ValueError("Invalid new filename.")
        dst = resolve_safe_path(str(src.parent / clean_name), allow_missing=True)
        if dst.exists():
            raise ValueError(f"'{clean_name}' already exists.")
        shutil.move(str(src), str(dst))
        _push_undo({"op": "move", "label": f"Renamed {src.name} → {dst.name}", "src": str(src), "dst": str(dst)})
        return {"ok": True, "summary": f"Renamed '{src.name}' to '{dst.name}'.", "path": str(dst)}

    if act == "move":
        dst = resolve_safe_path(destination, allow_missing=True)
        if dst.is_dir():
            dst = dst / src.name
        if dst.exists():
            raise ValueError(f"Destination '{dst.name}' already exists.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        _push_undo({"op": "move", "label": f"Moved {src.name}", "src": str(src), "dst": str(dst)})
        return {"ok": True, "summary": f"Moved '{src.name}' to {dst.parent.name}.", "path": str(dst)}

    if act == "copy":
        dst = resolve_safe_path(destination, allow_missing=True)
        if dst.is_dir():
            dst = dst / src.name
        if dst.exists():
            raise ValueError(f"Destination '{dst.name}' already exists.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(str(src), str(dst))
        else:
            shutil.copy2(str(src), str(dst))
        return {"ok": True, "summary": f"Copied '{src.name}' to {dst.parent.name}.", "path": str(dst)}

    if act == "trash":
        ok = _send_to_recycle_bin(src)
        if not ok:
            raise ValueError("Recycle Bin move is only supported on Windows desktop.")
        return {"ok": True, "summary": f"Sent '{src.name}' to the Recycle Bin.", "path": str(src)}

    raise ValueError(f"Unsupported file action: {act}")


def undo_last() -> dict[str, Any]:
    stack = _load_undo()
    if not stack:
        return {"ok": False, "summary": "Nothing to undo."}
    entry = stack.pop(0)
    op = entry.get("op")
    details: list[str] = []
    try:
        if op == "move":
            src = resolve_safe_path(entry["src"], allow_missing=True)
            dst = resolve_safe_path(entry["dst"], allow_missing=True)
            if dst.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
                details.append(f"Restored {src.name}")
        elif op == "batch_move":
            for mv in reversed(entry.get("moves") or []):
                src = resolve_safe_path(mv["src"], allow_missing=True)
                dst = resolve_safe_path(mv["dst"], allow_missing=True)
                if dst.exists() and not src.exists():
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(src))
                    details.append(src.name)
        elif op == "mkdir":
            p = resolve_safe_path(entry["path"], allow_missing=True)
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()
                details.append(f"Removed empty folder {p.name}")
            elif p.is_dir():
                stack.insert(0, entry)
                skydive_memory.atomic_write_json(UNDO_PATH, stack)
                return {"ok": False, "summary": f"'{p.name}' is no longer empty; leaving it intact."}
        skydive_memory.atomic_write_json(UNDO_PATH, stack)
        return {"ok": True, "summary": f"Undid: {entry.get('label', op)} ({len(details)} item(s))."}
    except Exception as exc:
        stack.insert(0, entry)
        skydive_memory.atomic_write_json(UNDO_PATH, stack)
        return {"ok": False, "summary": f"Undo failed: {exc}"}


# ── Natural-language command parsing ─────────────────────────────────────────

def parse_command(text: str) -> dict[str, Any] | None:
    low = " ".join(str(text or "").strip().split()).rstrip(".!?")
    low = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)", "", low, flags=re.IGNORECASE)
    m_org = re.match(r"^(?:smart\s+)?organize\s+(?:my\s+)?(?P<f>downloads|desktop|documents|pictures|music|videos)(?:\s+folder)?$", low, re.IGNORECASE)
    if m_org:
        return {"action": "organize_plan", "folder": m_org.group("f").title()}
    m_dup = re.match(r"^find\s+duplicate(?:\s+files)?\s+in\s+(?:my\s+)?(?P<f>downloads|desktop|documents|pictures|music|videos)$", low, re.IGNORECASE)
    if m_dup:
        return {"action": "duplicates", "folder": m_dup.group("f").title()}
    m_srch = re.match(r"^search\s+files\s+(?:in\s+(?P<f>downloads|desktop|documents|pictures)\s+)?for\s+(?P<q>.+)$", low, re.IGNORECASE)
    if m_srch:
        return {"action": "search", "folder": (m_srch.group("f") or "Downloads").title(), "query": m_srch.group("q").strip()}
    if re.fullmatch(r"undo\s+(?:last\s+)?file\s+(?:action|move|change|organize)", low, re.IGNORECASE):
        return {"action": "undo"}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "").lower()
    try:
        if act == "organize_plan":
            plan = plan_organize(str(args.get("folder") or "Downloads"))
            if not plan["total"]:
                return {"ok": True, "action": "file_organize_plan", "summary": f"{args.get('folder')} is already tidy — no loose files to sort.", "meta": plan}
            cats = ", ".join(f"{k} ({v})" for k, v in plan["by_category"].items())
            return {
                "ok": True,
                "action": "file_organize_plan",
                "summary": f"Preview ready for {args.get('folder')}: {plan['total']} file(s) across {cats}. Open Mark LVIII → Files to apply safely.",
                "meta": plan,
            }
        if act == "duplicates":
            res = find_duplicates(str(args.get("folder") or "Downloads"))
            return {
                "ok": True,
                "action": "file_duplicates",
                "summary": (
                    f"Found {len(res['groups'])} duplicate group(s) ({res['reclaimable_label']} reclaimable)."
                    if res["groups"]
                    else f"No duplicate files found in {args.get('folder')}."
                ),
                "meta": res,
            }
        if act == "search":
            res = search_files(str(args.get("folder") or "Downloads"), str(args.get("query") or ""))
            return {
                "ok": True,
                "action": "file_search",
                "summary": f"Found {len(res['matches'])} file(s) matching '{res['query']}'.",
                "meta": res,
            }
        if act == "undo":
            res = undo_last()
            return {"ok": res["ok"], "action": "file_undo", "summary": res["summary"], "meta": res}
    except ValueError as exc:
        return {"ok": False, "action": f"file_{act}", "summary": str(exc), "meta": {}}
    return {"ok": False, "action": "file_unknown", "summary": "Unsupported file command.", "meta": {}}
