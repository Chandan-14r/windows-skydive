"""VERITAS Desktop Skydive Engine: Gemini Computer Use (Desktop) + DPI-safe Windows actuation + Safety/WhatsApp Gate + Merkle Flight Recorder."""

from __future__ import annotations

import asyncio
import atexit
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import ctypes
from difflib import SequenceMatcher
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import threading
import subprocess
import sys
import time
from typing import Any, Literal
import urllib.error
import urllib.parse
import urllib.request
import uuid

import mss
from PIL import Image
import pyautogui
import pyperclip
from pynput import keyboard
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import BACKEND_DIR, settings
from app.db.database import SessionLocal
from app.db.models import SkydiveSession, SkydiveStep
from app.services import skydive_app_packs, skydive_grounding, skydive_opensky, skydive_os_skills, skydive_win32
from app.services.skydive_perception import (
    build_desktop_context_prompt,
    capture_uia_controls_sync,
    list_open_windows_sync,
    resolve_app_or_folder_target,
)
from app.services.truth_receipt import _hash_leaf, build_merkle_tree, verify_merkle_inclusion

logger = logging.getLogger(__name__)

# Keep PyAutoGUI corner failsafe active as hardware emergency brake
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.04

SKYDIVE_FRAMES_DIR = BACKEND_DIR / "data" / "skydive_frames"
SKYDIVE_FRAMES_DIR.mkdir(parents=True, exist_ok=True)

MODEL_POOLS: dict[str, tuple[str, ...]] = {
    "fast": ("gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-3.5-flash", "gemini-4-hydrogen", "gemini-3.8-flash"),
    "precision": ("gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-4-hydrogen", "gemini-3.8-flash"),
    "frontier": ("gemini-4-hydrogen", "gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash"),
}

_skydive_cooldown_lock = threading.RLock()
_skydive_model_cooldowns: dict[str, float] = {}


def _build_compacted_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (13, 16, 23)).save(buf, format="PNG")
    return buf.getvalue()


_COMPACTED_PNG_BYTES: bytes = _build_compacted_png_bytes()

_BROWSER_PROC_NAMES: set[str] = {
    "msedge.exe",
    "chrome.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
    "waterfox.exe",
}
_EXCLUDED_PROC_NAMES: set[str] = {
    "antigravity.exe",
    "code.exe",
    "cursor.exe",
    "pycharm64.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "pwsh.exe",
    "cmd.exe",
}

_WIN_KEY_MAP: dict[str, str] = {
    "return": "enter",
    "enter": "enter",
    "kp_enter": "enter",
    "control": "ctrl",
    "ctrl": "ctrl",
    "control_l": "ctrl",
    "control_r": "ctrlright",
    "ctrl_l": "ctrlleft",
    "ctrl_r": "ctrlright",
    "meta": "win",
    "super": "win",
    "super_l": "winleft",
    "super_r": "winright",
    "win_l": "winleft",
    "win_r": "winright",
    "lwin": "winleft",
    "rwin": "winright",
    "command": "win",
    "cmd": "win",
    "win": "win",
    "alt": "alt",
    "alt_l": "altleft",
    "alt_r": "altright",
    "option": "alt",
    "shift": "shift",
    "shift_l": "shiftleft",
    "shift_r": "shiftright",
    "escape": "esc",
    "esc": "esc",
    "backspace": "backspace",
    "tab": "tab",
    "space": "space",
    "spacebar": "space",
    "delete": "delete",
    "del": "delete",
    "arrowup": "up",
    "up": "up",
    "arrowdown": "down",
    "down": "down",
    "arrowleft": "left",
    "left": "left",
    "arrowright": "right",
    "right": "right",
    "pageup": "pageup",
    "page_up": "pageup",
    "prior": "pageup",
    "pagedown": "pagedown",
    "page_down": "pagedown",
    "next": "pagedown",
    "home": "home",
    "end": "end",
    "capslock": "capslock",
    "caps_lock": "capslock",
}

_DESTRUCTIVE_HOTKEYS: set[tuple[str, ...]] = {
    ("alt", "f4"),
    ("ctrl", "alt", "delete"),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_dpi_awareness() -> None:
    skydive_win32.ensure_thread_dpi()


def _get_physical_cursor_pos() -> tuple[int, int]:
    """Read cursor coordinates in physical PerMonitorV2 screen space cleanly across worker threads."""
    try:
        return skydive_win32.get_cursor_pos()
    except Exception:
        pos = pyautogui.position()
        return int(pos.x), int(pos.y)


def get_primary_screen_size() -> tuple[int, int]:
    _ensure_dpi_awareness()
    try:
        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            return int(mon["width"]), int(mon["height"])
    except Exception:
        sz = pyautogui.size()
        return int(sz.width), int(sz.height)


@dataclass
class CapturedFrame:
    model_jpeg: bytes
    preview_jpeg: bytes
    png_bytes: bytes
    width: int
    height: int
    sha256: str


_capture_lock = threading.Lock()
_dxcam_lock = threading.Lock()
_dxcam_camera: Any = None
_dxcam_disabled = False
_dxcam_cooldown_until = 0.0
_tls_capture = threading.local()
_preview_cache_lock = threading.Lock()
_preview_cache: dict[tuple[int, int], tuple[float, bytes]] = {}


_last_valid_rgb_lock = threading.Lock()
_last_valid_rgb_img: Image.Image | None = None


def _grab_mss_rgb_fresh() -> Image.Image:
    """Guaranteed fresh grab via persistent thread-local mss handle with BitBlt UAC/sleep recovery."""
    global _last_valid_rgb_img
    _ensure_dpi_awareness()
    with _capture_lock:
        for attempt in range(2):
            sct = getattr(_tls_capture, "sct", None)
            try:
                if sct is None or attempt > 0:
                    try:
                        if sct is not None and hasattr(sct, "close"):
                            sct.close()
                    except Exception:
                        pass
                    sct = mss.MSS()
                    _tls_capture.sct = sct
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(mon)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                with _last_valid_rgb_lock:
                    _last_valid_rgb_img = img
                return img
            except Exception as exc:
                if attempt == 0:
                    _tls_capture.sct = None
                    time.sleep(0.03)
                    continue
                with _last_valid_rgb_lock:
                    if _last_valid_rgb_img is not None:
                        logger.debug("Desktop BitBlt transient (%s); serving last valid frame cleanly.", exc)
                        return _last_valid_rgb_img.copy()
                raise RuntimeError("Windows screen capture temporarily protected during lock/UAC/sleep transition.") from exc
        raise RuntimeError("Windows screen capture unavailable.")


def capture_preview_jpeg_fast(preview_width: int = 960, quality: int = 64) -> bytes:
    """Ultra-low-latency desktop JPEG capture for MJPEG viewport & Live Voice vision stream."""
    cache_key = (int(preview_width), int(quality))
    now = time.monotonic()

    global _dxcam_camera, _dxcam_disabled, _dxcam_cooldown_until
    _ensure_dpi_awareness()
    if sys.platform == "win32" and not _dxcam_disabled and now >= _dxcam_cooldown_until:
        try:
            with _dxcam_lock:
                if _dxcam_camera is None:
                    import dxcam  # type: ignore

                    logging.getLogger("dxcam").setLevel(logging.ERROR)
                    _dxcam_camera = dxcam.create(output_color="BGRA")
                t_grab = time.perf_counter()
                frame_arr = _dxcam_camera.grab() if _dxcam_camera is not None else None
                grab_dt = time.perf_counter() - t_grab
                if grab_dt > 0.14:
                    # Exit dxcam internal 0x80070005 / 0x887A0026 recovery retry loops immediately
                    try:
                        if _dxcam_camera is not None and hasattr(_dxcam_camera, "release"):
                            _dxcam_camera.release()
                    except Exception:
                        pass
                    _dxcam_camera = None
                    _dxcam_cooldown_until = now + 45.0
                    frame_arr = None
            if now < _dxcam_cooldown_until:
                pass
            elif frame_arr is None:
                with _preview_cache_lock:
                    cached = _preview_cache.get(cache_key)
                if cached and (now - cached[0]) < 1.2:
                    return cached[1]
            else:
                h, w = frame_arr.shape[:2]
                buf = frame_arr.data if frame_arr.flags.c_contiguous else frame_arr.tobytes()
                img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
                if w > preview_width:
                    ph = max(1, int(h * (preview_width / w)))
                    img = img.resize((preview_width, ph), Image.Resampling.BILINEAR)
                p_buf = io.BytesIO()
                img.save(p_buf, format="JPEG", quality=quality)
                jpeg_bytes = p_buf.getvalue()
                with _preview_cache_lock:
                    _preview_cache[cache_key] = (now, jpeg_bytes)
                return jpeg_bytes
        except Exception as exc:
            logger.debug("DXGI fast preview falling back to mss: %s", exc)
            _dxcam_cooldown_until = now + 45.0
            _dxcam_camera = None

    img = _grab_mss_rgb_fresh()
    full_w, full_h = img.size
    if full_w > preview_width:
        ph = max(1, int(full_h * (preview_width / full_w)))
        img = img.resize((preview_width, ph), Image.Resampling.BILINEAR)
    p_buf = io.BytesIO()
    img.save(p_buf, format="JPEG", quality=quality)
    jpeg_bytes = p_buf.getvalue()
    with _preview_cache_lock:
        _preview_cache[cache_key] = (now, jpeg_bytes)
    return jpeg_bytes


def capture_desktop_frame(
    max_model_width: int = 1280,
    preview_width: int = 1280,
    include_png: bool = True,
) -> CapturedFrame:
    """Capture primary Windows monitor cleanly via persistent mss (single resize/encode when widths match)."""
    img = _grab_mss_rgb_fresh()
    full_w, full_h = img.size

    if full_w > max_model_width:
        mh = max(1, int(full_h * (max_model_width / full_w)))
        model_img = img.resize((max_model_width, mh), Image.Resampling.BILINEAR)
    else:
        model_img = img

    m_buf = io.BytesIO()
    model_img.save(m_buf, format="JPEG", quality=72)
    model_jpeg = m_buf.getvalue()

    if preview_width == max_model_width:
        preview_jpeg = model_jpeg
    else:
        if full_w > preview_width:
            ph = max(1, int(full_h * (preview_width / full_w)))
            prev_img = img.resize((preview_width, ph), Image.Resampling.BILINEAR)
        else:
            prev_img = img
        p_buf = io.BytesIO()
        prev_img.save(p_buf, format="JPEG", quality=65)
        preview_jpeg = p_buf.getvalue()

    png_bytes = b""
    if include_png:
        png_buf = io.BytesIO()
        model_img.save(png_buf, format="PNG", compress_level=1)
        png_bytes = png_buf.getvalue()
    sha = hashlib.sha256(png_bytes or model_jpeg).hexdigest()
    return CapturedFrame(
        model_jpeg=model_jpeg,
        preview_jpeg=preview_jpeg,
        png_bytes=png_bytes,
        width=full_w,
        height=full_h,
        sha256=sha,
    )


def denormalize_x(norm_x: int | float, screen_width: int) -> int:
    px = int(round((float(norm_x) / 1000.0) * screen_width))
    # Clamp 4px inset away from extreme corner to avoid unintended FAILSAFE on normal clicks
    return max(4, min(max(5, screen_width - 5), px))


def denormalize_y(norm_y: int | float, screen_height: int) -> int:
    py = int(round((float(norm_y) / 1000.0) * screen_height))
    return max(4, min(max(5, screen_height - 5), py))


def _normalize_win_key(raw: str) -> str:
    cleaned = str(raw or "").strip().lower().replace("-", "_")
    if cleaned in _WIN_KEY_MAP:
        return _WIN_KEY_MAP[cleaned]
    return cleaned


class OverlayController:
    """Non-blocking lifecycle-managed subprocess bridge to `skydive_overlay.py`."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        self._worker: threading.Thread | None = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._worker_loop, name="skydive-overlay-io", daemon=True)
            self._worker.start()

    def _spawn_proc(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                [sys.executable, "-m", "app.services.skydive_overlay", "--parent-pid", str(os.getpid())],
                cwd=str(BACKEND_DIR),
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=creationflags,
            )
            return True
        except Exception as exc:
            logger.warning("Failed starting Windows Skydive overlay subprocess: %s", exc)
            self._proc = None
            return False

    def _close_proc(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    self._proc.stdin.flush()
            except Exception:
                pass
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None

    def _worker_loop(self) -> None:
        while True:
            payload = self._queue.get()
            try:
                cmd = payload.get("cmd")
                if cmd == "quit":
                    self._close_proc()
                    continue
                if not self._spawn_proc():
                    continue
                if self._proc and self._proc.stdin:
                    try:
                        self._proc.stdin.write(json.dumps(payload) + "\n")
                        self._proc.stdin.flush()
                    except Exception:
                        self._close_proc()
            except Exception:
                self._close_proc()
            finally:
                self._queue.task_done()

    def _send(self, payload: dict[str, Any]) -> None:
        self._ensure_worker()
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            # Never block caller (event loop or pynput hook); evict oldest message
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(payload)
            except queue.Full:
                pass

    def show_status(
        self,
        text: str,
        color: str = "#14b8a6",
        visible: bool = True,
        ttl_ms: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {"cmd": "status", "text": text, "color": color, "visible": visible}
        if ttl_ms is not None:
            payload["ttl_ms"] = int(ttl_ms)
        self._send(payload)

    def show_target(
        self,
        x: int,
        y: int,
        label: str,
        mode: str = "act",
        color: str = "#14b8a6",
        ttl_ms: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {"cmd": "target", "x": x, "y": y, "label": label, "mode": mode, "color": color}
        if ttl_ms is not None:
            payload["ttl_ms"] = int(ttl_ms)
        self._send(payload)

    def clear_target(self) -> None:
        self._send({"cmd": "clear_target"})

    def clear_all(self) -> None:
        self._send({"cmd": "clear_all"})

    def shutdown(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._send({"cmd": "quit"})
        else:
            self._close_proc()


overlay_controller = OverlayController()
atexit.register(overlay_controller.shutdown)


def reconcile_interrupted_skydive_sessions() -> int:
    """Clean up orphaned 'running' / 'awaiting_confirmation' DB sessions on backend startup."""
    now = _utcnow()
    cleaned = 0
    with _runtimes_lock:
        live_ids = {sid for sid, rt in _active_runtimes.items() if not rt.done}
    try:
        with SessionLocal() as db:
            stale = db.scalars(
                select(SkydiveSession).where(SkydiveSession.status.in_(["running", "awaiting_confirmation"]))
            ).all()
            for row in stale:
                if row.id in live_ids:
                    continue
                row.status = "aborted"
                if not row.final_summary:
                    row.final_summary = "Session ended when backend restarted."
                row.ended_at = row.ended_at or now
                cleaned += 1
            if cleaned:
                db.commit()
    except Exception as exc:
        logger.debug("Skipping orphaned Skydive session cleanup: %s", exc)
    return cleaned


def _get_hwnd_process_name(hwnd: int) -> str:
    try:
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_ulong(512)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def _is_veritas_browser_window(title: str, proc_name: str) -> bool:
    clean = (title or "").strip()
    if not clean:
        return False
    if proc_name in _EXCLUDED_PROC_NAMES:
        return False
    upper = clean.upper()
    if "VERITAS —" in clean or "VERITAS -" in clean or "TRUTH COMMAND CENTER" in upper:
        return True
    if any(tok in upper for tok in ("127.0.0.1:5173", "LOCALHOST:5173", "127.0.0.1:5300", "LOCALHOST:5300")):
        return True
    if proc_name in _BROWSER_PROC_NAMES and ("VERITAS" in upper or "127.0.0.1" in upper or "LOCALHOST" in upper):
        return True
    return False


def _minimize_veritas_browser_windows() -> list[tuple[int, bool]]:
    """Temporarily minimize foreground VERITAS browser windows so Act mode never clicks itself."""
    saved: list[tuple[int, bool]] = []
    try:
        import pygetwindow as gw

        for win in gw.getAllWindows():
            hwnd = int(getattr(win, "_hWnd", 0) or 0)
            if not hwnd or getattr(win, "isMinimized", False):
                continue
            proc_name = _get_hwnd_process_name(hwnd)
            if not _is_veritas_browser_window(getattr(win, "title", ""), proc_name):
                continue
            was_maximized = bool(ctypes.windll.user32.IsZoomed(hwnd))
            try:
                ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            except Exception:
                win.minimize()
            saved.append((hwnd, was_maximized))
    except Exception as exc:
        logger.debug("Skipping browser auto-minimize: %s", exc)
    return saved


def _restore_veritas_browser_windows(saved: list[tuple[int, bool]]) -> None:
    """Restore minimized VERITAS windows only if no newly opened/switched target app owns the foreground."""
    if not saved:
        return
    try:
        fg = skydive_win32.get_foreground_window_info()
        fg_hwnd = int(fg.get("hwnd") or 0)
        fg_title = str(fg.get("title") or "").strip().lower()
        fg_proc = str(fg.get("process_name") or "").strip().lower()
        if (
            fg_hwnd
            and fg_title
            and fg_title != "program manager"
            and fg_proc not in ("progman", "explorer.exe")
            and not _is_veritas_browser_window(fg_title, fg_proc)
        ):
            return
    except Exception:
        pass
    for hwnd, was_maximized in saved:
        try:
            if ctypes.windll.user32.IsWindow(hwnd):
                ctypes.windll.user32.ShowWindow(hwnd, 3 if was_maximized else 9)  # SW_SHOWMAXIMIZED / SW_RESTORE
        except Exception:
            pass


def probe_local_ollama() -> dict[str, Any]:
    """Quick non-blocking check for local Ollama models (vision & chat)."""
    base = (settings.ollama_base_url or "http://127.0.0.1:11434").rstrip("/")
    candidates: list[str] = []
    if "localhost" in base:
        candidates.append(base.replace("localhost", "127.0.0.1"))
    candidates.append(base)
    if "127.0.0.1" not in base:
        candidates.append("http://127.0.0.1:11434")

    for url_base in candidates:
        try:
            req = urllib.request.Request(f"{url_base}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=0.9) as resp:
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
            return {
                "available": True,
                "base_url": url_base,
                "models": names,
                "vision_models": vision_models,
                "chat_models": chat_models,
            }
        except Exception:
            continue

    return {
        "available": False,
        "base_url": base,
        "models": [],
        "vision_models": [],
        "chat_models": [],
    }


class ActiveSessionRuntime:
    """In-memory async control state (events, abort flags, pending confirmations) for a Skydive run."""

    def __init__(self, session_id: str, user_id: str | None, mode: str = "act") -> None:
        self.session_id = session_id
        self.user_id = user_id
        self.mode = mode
        self.abort_flag = threading.Event()
        self.abort_event = asyncio.Event()
        self.abort_reason: str = ""
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.confirm_event = asyncio.Event()
        self.confirm_decision: bool | None = None
        self.confirm_token: str = ""
        self.last_agent_cursor: tuple[int, int] | None = None
        self.done = False
        self.done_event = asyncio.Event()

    def mark_done(self) -> None:
        self.done = True
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.done_event.set)
        else:
            self.done_event.set()

    def emit(self, event_type: str, data: dict[str, Any]) -> None:
        payload = {"event": event_type, "data": data}
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.queue.put_nowait, payload)

    def trigger_abort(self, reason: str) -> None:
        if not self.abort_flag.is_set():
            self.abort_reason = reason
            self.abort_flag.set()
            self.confirm_decision = False
            if self.loop and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self.abort_event.set)
                self.loop.call_soon_threadsafe(self.confirm_event.set)
            else:
                self.abort_event.set()
                self.confirm_event.set()


_runtimes_lock = threading.Lock()
_active_runtimes: dict[str, ActiveSessionRuntime] = {}
_confirm_token_map: dict[str, str] = {}  # confirm_token -> session_id
_hotkey_listener: keyboard.Listener | None = None
_last_esc_ts: float = 0.0


def _on_global_key_press(key: Any) -> None:
    global _last_esc_ts
    try:
        if key == keyboard.Key.esc:
            now = time.monotonic()
            if now - _last_esc_ts <= 1.25:
                _last_esc_ts = 0.0
                # Dispatch off the WH_KEYBOARD_LL hook thread so Windows input never blocks
                threading.Thread(
                    target=abort_all_active_sessions,
                    args=("Hardware Double-Escape emergency override (ESC x2)",),
                    daemon=True,
                ).start()
            else:
                _last_esc_ts = now
    except Exception:
        pass


def ensure_global_escape_listener() -> None:
    global _hotkey_listener
    if _hotkey_listener is not None and _hotkey_listener.running:
        return
    try:
        _hotkey_listener = keyboard.Listener(on_press=_on_global_key_press, daemon=True)
        _hotkey_listener.start()
    except Exception as exc:
        logger.warning("Could not attach global ESC listener: %s", exc)


def abort_all_active_sessions(reason: str = "User requested abort") -> int:
    count = 0
    with _runtimes_lock:
        for rt in _active_runtimes.values():
            if not rt.done:
                rt.trigger_abort(reason)
                count += 1
    try:
        skydive_win32.release_all_held_inputs()
    except Exception:
        pass
    overlay_controller.clear_all()
    return count


def get_active_session_ids() -> list[str]:
    with _runtimes_lock:
        return [sid for sid, rt in _active_runtimes.items() if not rt.done]


def is_act_session_running() -> bool:
    with _runtimes_lock:
        return any((not rt.done and rt.mode == "act") for rt in _active_runtimes.values())


def get_session_runtime(session_id: str) -> ActiveSessionRuntime | None:
    with _runtimes_lock:
        return _active_runtimes.get(session_id)


def resolve_confirmation(session_id: str, approve: bool) -> bool:
    rt = get_session_runtime(session_id)
    if not rt or rt.done:
        return False
    rt.confirm_decision = bool(approve)
    if rt.loop and not rt.loop.is_closed():
        rt.loop.call_soon_threadsafe(rt.confirm_event.set)
    else:
        rt.confirm_event.set()
    return True


def resolve_confirmation_by_token(token: str, approve: bool) -> tuple[bool, str | None]:
    with _runtimes_lock:
        sid = _confirm_token_map.pop(token, None)
    if not sid:
        return False, None
    return resolve_confirmation(sid, approve), sid


def _build_skydive_system_instruction(mode: Literal["act", "guide"]) -> str:
    common = (
        "You are VERITAS Skydive v2.5, a fast, accurate Windows Desktop & Browser UI co-pilot running inside a live human-supervised session.\n"
        "You inspect real 1280px Windows desktop screenshots AND live [WINDOWS OS KNOWLEDGE] (open windows, taskbar pins, installed apps, and UIA control coordinates in 0-999 space) and pick exact coordinates with explicit `intent` text.\n\n"
        "RULES:\n"
        "1. Always populate a concise, clear `intent` describing WHY the action is taken (e.g. 'Type search query into Chrome address bar and press Enter').\n"
        "2. NEVER click inside the VERITAS web page itself — NEVER click its DEMOS quick-fill pills, live preview card, or red STOP/ABORT button unless the user explicitly asks to interact with VERITAS.\n"
        "3. USE [WINDOWS OS KNOWLEDGE], UIA COORDINATES & WINDOWS SHORTCUTS:\n"
        "   - Prefer exact UIA control coordinates (`@(norm_x,norm_y)`) and `[focused]`/`[editable]` hints when clicking inputs or taskbar buttons instead of guessing.\n"
        "   - Use native hotkeys cleanly when appropriate: close tab `['ctrl', 'w']`, new tab `['ctrl', 't']`, zoom in `['ctrl', 'add']`, zoom out `['ctrl', 'subtract']`, reset zoom `['ctrl', '0']`, fullscreen `f11`, minimize all `['win', 'd']`, snap left/right `['win', 'left']`/`['win', 'right']`.\n"
        "   - To open any visible folder, file, or desktop icon in File Explorer or on the Desktop, ALWAYS use `double_click` at its center (a single `click` only selects it without opening!).\n"
        "   - Alternatively, inside File Explorer call `hotkey` `['ctrl', 'l']` and `type` the folder path with `press_enter=true`.\n"
        "   - To open an app or folder when none is visible yet, prefer `hotkey` `['win', 'r']` + `type` executable (`'calc'`, `'notepad'`, `'explorer'`, `'ms-settings:display'`, `'shell:Downloads'`) with `press_enter=true`, OR `hotkey` `['win']` + `type` app name with `press_enter=true`.\n"
        "   - Use exact lowercase key names (`'win'`, `'ctrl'`, `'alt'`, `'shift'`, `'enter'`, `'esc'`, `'tab'`).\n"
        "4. MULTI-ACTION MACRO STEPS (ACT MODE):\n"
        "   - When multiple deterministic actions are already visible on the current screen (e.g. `click` an input box then `type` with `press_enter=true`, or `hotkey` `['ctrl', 'l']` then `type` URL with `press_enter=true`, or `click` a field then `drag_and_drop`), emit 2-3 sequential `function_call`s in a single turn so execution finishes fast without waiting for extra round-trips.\n"
        "   - Stop the macro sequence whenever you need to observe a newly opened window or dialog render before clicking inside it.\n"
        "5. Seek user confirmation (safety_decision=require_confirmation or ask explicitly) ONLY before sending external emails/messages/DMs, financial payments/transfers, deleting files, entering passwords/credentials, or accepting legal agreements.\n"
        "6. Never try to solve CAPTCHAs or bypass authentication gates.\n"
    )
    if mode == "guide":
        return common + (
            "\nGUIDE MODE IS ACTIVE:\n"
            "Do NOT execute destructive chains. Identify the SINGLE next real desktop/app UI element the human should click or type into to accomplish their goal (avoid clicking VERITAS DEMOS pills unless requested), "
            "emit ONE precise pointer/type function_call (`click` or `move` or `type`) with its coordinates and crystal-clear `intent`, "
            "or explain directly in text if no UI action is needed."
        )
    return common + (
        "\nACT MODE IS ACTIVE:\n"
        "Proactively execute single actions or crisp multi-action macro steps until the requested folder, app, typing, or UI goal is visibly complete on screen, then stop calling tools and reply clearly with a short summary of what you completed."
    )


def _check_vault_grounding(_db: Session, _text: str) -> str:
    return ""


_HIGH_RISK_TEXT_RE = re.compile(
    r"\b("
    r"delete\s+(?:the\s+|my\s+|all\s+)?(?:file|files|folder|directory|account|data|database)|"
    r"permanently\s+delete|rm\s+-rf|format\s+(?:drive|disk|c:)|wipe\s+(?:disk|drive)|factory\s+reset|"
    r"uninstall|shut\s*down|reboot|restart\s+(?:pc|computer|windows)|regedit|"
    r"confirm\s+payment|make\s+payment|pay\s+now|wire\s+transfer|bank\s+transfer|transfer\s+money|send\s+money|"
    r"submit\s+order|place\s+order|complete\s+purchase|checkout|credit\s+card|cvv|"
    r"send\s+(?:an\s+|the\s+)?(?:email|e-mail|message|dm|whatsapp|sms)|reply\s+all|"
    r"accept\s+(?:legal|terms)|sign\s+contract|"
    r"password|passcode|pin\s+code|api\s+key|secret\s+key|private\s+key"
    r")\b",
    re.IGNORECASE,
)

_HIGH_RISK_EXPLANATION_RE = re.compile(
    r"\b("
    r"payment|wire\s+transfer|bank\s+transfer|transfer\s+money|purchase|checkout|credit\s+card|billing|"
    r"delete|erase|wipe|format|uninstall|shutdown|shut\s+down|reboot|registry|admin|uac|privilege|"
    r"send\s+(?:email|message|dm|whatsapp)|email\s+send|password|passcode|credential|otp|2fa|secret|token|"
    r"legal|contract|sign\s+in|login|log\s+in|permission"
    r")\b",
    re.IGNORECASE,
)

_SAFE_INPUT_CONTEXT_RE = re.compile(
    r"\b(search|input|box|textbox|text\s+field|textarea|chat|prompt|ask|address\s+bar|notepad|calculator|query)\b",
    re.IGNORECASE,
)


def _has_high_risk_text(text: str) -> bool:
    return bool(text and _HIGH_RISK_TEXT_RE.search(text))


def _requires_strict_policy_confirmation(
    fname: str,
    args: dict[str, Any],
    goal: str = "",
) -> tuple[bool, str]:
    norm_fn = str(fname or "").strip().lower()
    if norm_fn == "hotkey":
        keys = tuple(_normalize_win_key(k) for k in (args.get("keys") or []))
        if keys in _DESTRUCTIVE_HOTKEYS:
            return True, f"Potentially disruptive hotkey {keys} requires confirmation."

    intent_text = str(args.get("intent") or "")
    typed_text = str(args.get("text") or "")
    combined_action = f"{intent_text} {typed_text}".strip()
    if _has_high_risk_text(combined_action):
        return True, f"High-impact action detected ({intent_text or norm_fn}). Human confirmation required."

    sd = args.get("safety_decision")
    if isinstance(sd, dict) and sd.get("decision") == "require_confirmation":
        explanation = str(sd.get("explanation") or "Model flagged this action for human approval.")
        if _HIGH_RISK_EXPLANATION_RE.search(explanation) or _has_high_risk_text(goal):
            return True, explanation
        # Do NOT freeze harmless user-requested search/chat/editor typing on conservative model warnings
        if norm_fn in ("type", "type_text_at"):
            logger.info("Allowing benign typing despite conservative safety_decision: %s", explanation[:120])
            return False, ""
        if norm_fn in ("click", "click_at", "press_key") and _SAFE_INPUT_CONTEXT_RE.search(f"{intent_text} {explanation}"):
            logger.info("Allowing benign input focus/submit despite conservative safety_decision: %s", explanation[:120])
            return False, ""
        return True, explanation

    return False, ""


def _execute_windows_action_sync(
    fname: str,
    args: dict[str, Any],
    screen_w: int,
    screen_h: int,
    runtime: ActiveSessionRuntime,
) -> tuple[dict[str, Any], int | None, int | None]:
    """Execute one ComputerUse action cleanly via native Win32 SendInput with physical failsafe guards."""
    _ensure_dpi_awareness()

    if runtime.abort_flag.is_set():
        return {"aborted": True, "reason": runtime.abort_reason}, None, None

    # Normalize occasional ComputerUse browser/model action name aliases
    alias_map = {
        "click_at": "click",
        "hover_at": "move",
        "type_text_at": "type",
        "key_combination": "hotkey",
        "scroll_at": "scroll",
        "scroll_document": "scroll",
        "drag": "drag_and_drop",
    }
    if fname == "wait_5_seconds":
        fname = "wait"
        args = {**args, "seconds": 5}
    else:
        fname = alias_map.get(fname, fname)

    # Physical corner failsafe & human mouse override detection
    if fname not in ("wait", "take_screenshot", "press_key", "hotkey", "key_down", "key_up", "scroll"):
        cur_x, cur_y = _get_physical_cursor_pos()
        if pyautogui.FAILSAFE and cur_x <= 2 and cur_y <= 2 and runtime.last_agent_cursor is not None:
            skydive_win32.release_all_held_inputs()
            runtime.trigger_abort("Hardware top-left corner failsafe triggered")
            return {"aborted": True, "reason": runtime.abort_reason}, None, None
        if runtime.last_agent_cursor is not None:
            dist = math.hypot(cur_x - runtime.last_agent_cursor[0], cur_y - runtime.last_agent_cursor[1])
            if dist > 320:
                skydive_win32.release_all_held_inputs()
                runtime.trigger_abort(f"Human mouse override detected ({int(dist)}px cursor displacement)")
                return {"aborted": True, "reason": runtime.abort_reason}, None, None

    actual_x: int | None = None
    actual_y: int | None = None
    if "x" in args and "y" in args and args["x"] is not None and args["y"] is not None:
        actual_x = denormalize_x(args["x"], screen_w)
        actual_y = denormalize_y(args["y"], screen_h)

    settle_delay = 0.14
    extra_meta: dict[str, Any] = {}

    if fname in ("click", "double_click", "triple_click", "right_click", "middle_click", "move", "mouse_down", "mouse_up"):
        if actual_x is None or actual_y is None:
            return {"error": f"Missing coordinates for {fname}"}, None, None
        if fname == "move":
            skydive_win32.move_mouse_smooth(actual_x, actual_y, duration=0.0, steps=1, abort_flag=runtime.abort_flag)
            settle_delay = 0.04
        elif fname == "click":
            skydive_win32.click_mouse(actual_x, actual_y, button="left", clicks=1, duration=0.0)
            settle_delay = 0.09
        elif fname == "double_click":
            skydive_win32.click_mouse(actual_x, actual_y, button="left", clicks=2, duration=0.0)
            settle_delay = 0.16
        elif fname == "triple_click":
            skydive_win32.click_mouse(actual_x, actual_y, button="left", clicks=3, duration=0.0)
            settle_delay = 0.14
        elif fname == "right_click":
            skydive_win32.click_mouse(actual_x, actual_y, button="right", clicks=1, duration=0.0)
            settle_delay = 0.10
        elif fname == "middle_click":
            skydive_win32.click_mouse(actual_x, actual_y, button="middle", clicks=1, duration=0.0)
            settle_delay = 0.10
        elif fname == "mouse_down":
            skydive_win32.mouse_down_at(actual_x, actual_y, button=str(args.get("button") or "left"))
            settle_delay = 0.05
        elif fname == "mouse_up":
            skydive_win32.mouse_up_at(actual_x, actual_y, button=str(args.get("button") or "left"))
            settle_delay = 0.05
        runtime.last_agent_cursor = _get_physical_cursor_pos()

    elif fname == "drag_and_drop":
        sx = denormalize_x(args["start_x"], screen_w)
        sy = denormalize_y(args["start_y"], screen_h)
        ex = denormalize_x(args["end_x"], screen_w)
        ey = denormalize_y(args["end_y"], screen_h)
        actual_x, actual_y = ex, ey
        skydive_win32.drag_mouse(sx, sy, ex, ey, duration=0.04, abort_flag=runtime.abort_flag)
        runtime.last_agent_cursor = _get_physical_cursor_pos()
        settle_delay = 0.10

    elif fname == "type":
        text = str(args.get("text") or "")
        press_enter = bool(args.get("press_enter", False))
        clear_before = bool(args.get("clear_before_typing", args.get("clear_before", False)))
        if actual_x is not None and actual_y is not None:
            skydive_win32.click_mouse(actual_x, actual_y, button="left", clicks=1, duration=0.0)
            runtime.last_agent_cursor = _get_physical_cursor_pos()
            time.sleep(0.05)
        extra_meta = skydive_win32.send_unicode_text(text, press_enter=press_enter, clear_before=clear_before)
        settle_delay = 0.22 if press_enter else 0.10

    elif fname == "press_key":
        key = _normalize_win_key(str(args.get("key") or ""))
        if not key:
            return {"error": f"Unsupported key '{args.get('key')}'"}, actual_x, actual_y
        try:
            skydive_win32.press_key(key)
        except ValueError:
            if key not in pyautogui.KEYBOARD_KEYS:
                return {"error": f"Unsupported key '{args.get('key')}'"}, actual_x, actual_y
            pyautogui.press(key)
        settle_delay = 0.25 if key in ("enter", "win", "winleft", "winright") else 0.10

    elif fname == "key_down":
        key = _normalize_win_key(str(args.get("key") or ""))
        if key:
            try:
                skydive_win32.key_down(key)
            except ValueError:
                if key in pyautogui.KEYBOARD_KEYS:
                    pyautogui.keyDown(key)
        settle_delay = 0.05

    elif fname == "key_up":
        key = _normalize_win_key(str(args.get("key") or ""))
        if key:
            try:
                skydive_win32.key_up(key)
            except ValueError:
                if key in pyautogui.KEYBOARD_KEYS:
                    pyautogui.keyUp(key)
        settle_delay = 0.05

    elif fname == "hotkey":
        raw_keys = args.get("keys")
        if isinstance(raw_keys, str):
            raw_keys = [part.strip() for part in raw_keys.split("+") if part.strip()]
        mapped = [_normalize_win_key(str(k)) for k in (raw_keys or []) if str(k).strip()]
        if not mapped:
            return {"error": f"Unsupported hotkey sequence: {raw_keys}"}, actual_x, actual_y
        try:
            for k in mapped:
                skydive_win32.resolve_vk(k)
            skydive_win32.send_hotkey(mapped)
        except ValueError:
            if not all(k in pyautogui.KEYBOARD_KEYS for k in mapped):
                return {"error": f"Unsupported hotkey sequence: {raw_keys}"}, actual_x, actual_y
            pyautogui.hotkey(*mapped, interval=0.04)
        settle_delay = 0.26

    elif fname == "scroll":
        direction = str(args.get("direction") or "down").lower()
        mag = int(args.get("magnitude_in_pixels") or args.get("magnitude") or 360)
        scroll_x = actual_x if (norm_x := args.get("x")) is not None and abs(int(norm_x) - 500) > 40 else None
        scroll_y = actual_y if (norm_y := args.get("y")) is not None and abs(int(norm_y) - 500) > 40 else None
        skydive_win32.scroll_mouse(
            scroll_x,
            scroll_y,
            direction,
            magnitude=mag,
            smooth=True,
            duration=0.16,
            abort_flag=runtime.abort_flag,
        )
        settle_delay = 0.06

    elif fname == "wait":
        secs = min(5.0, max(0.2, float(args.get("seconds", 1))))
        if runtime.abort_flag.wait(secs):
            return {"aborted": True, "reason": runtime.abort_reason}, actual_x, actual_y
        settle_delay = 0.05

    elif fname == "take_screenshot":
        ss_res = skydive_os_skills.execute_os_skill_sync(
            {"skill": "screenshot", "args": {"window_only": False}},
            capture_png_fn=lambda: capture_desktop_frame(1920, 1920, True).png_bytes,
        )
        extra_meta = {"screenshot_saved": bool(ss_res.get("ok")), **dict(ss_res.get("meta") or {})}
        settle_delay = 0.06

    else:
        return {"error": f"Unsupported desktop action '{fname}'"}, actual_x, actual_y

    # Interruptible brief settle window for OS animations / window launches
    if runtime.abort_flag.wait(settle_delay):
        return {"aborted": True, "reason": runtime.abort_reason}, actual_x, actual_y
    return {"executed": True, "action": fname, **extra_meta}, actual_x, actual_y


_FAST_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:hey\s+)?veritas[\s,]+)?(?:please\s+|now\s+)?(?:can\s+you\s+|could\s+you\s+|would\s+you\s+)?",
    re.IGNORECASE,
)
_FAST_CONVERSATIONAL_GLUE_RE = re.compile(
    r"^(?:no(?:,\s*it(?:'s|\s+is)\s+not)?[\s,]+)?(?:(?:okay|ok|alright|so|well|now|then|actually|basically)[\s,]+)+",
    re.IGNORECASE,
)
_FAST_OPEN_AND_TYPE_RE = re.compile(
    r"^(?:open|launch|start|run|click(?:\s+on)?|focus|switch\s+to)\s+(?:the\s+|my\s+)?(?P<app>[^,;\n]+?)\s*"
    r"(?:,?\s*(?:and|then)\s+|\s*;\s*)"
    r"(?:type|write|enter|input)(?:\s+(?:in(?:to)?|inside)\s+(?:it|the\s+(?:box|editor|window|notepad)|notepad))?\s*[:\-]?\s*(?P<body>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_FAST_CALC_EXPR_RE = re.compile(
    r"^(?:open|launch|start)\s+(?:the\s+)?(?:windows\s+)?(?:calculator|calc)\s*"
    r"(?:,?\s*(?:and|then)\s+|\s*;\s*)"
    r"(?:compute|calculate|evaluate|solve)\s+(?P<expr>[0-9+\-*/().\s×÷xX]+?)"
    r"(?:\s*,?\s*cleanly)?(?:\s*,?\s*(?:and|then)\s+stop)?[.!?]*$",
    re.IGNORECASE,
)
_FAST_OPEN_ONLY_RE = re.compile(
    r"^(?:open|launch|start|run|show|bring\s+up|switch\s+to)\s+(?:the\s+|my\s+)?(?P<target>.+?)[.!?]*$",
    re.IGNORECASE,
)
_FAST_DIRECT_TYPE_RE = re.compile(
    r"^(?P<verb>type|write|input|enter|ask)(?:\s+(?:the\s+)?(?:text|question))?\s*[:\-]?\s*(?P<body>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_FAST_TRAIL_ENTER_RE = re.compile(
    r"\s*(?:,?\s*(?:and|then)\s+)?(?:press|hit)\s+(?:the\s+)?enter(?:\s+key)?[.!?]*$",
    re.IGNORECASE,
)
_FAST_TRAIL_ACTIVE_BOX_RE = re.compile(
    r"\s+(?:in|into|inside|on)\s+(?:the\s+|this\s+|same\s+)?(?:(?:active|current|focused|same)\s+)?(?:(?:input|text|chat|search)\s+)?(?:box|field|control|area|window)(?:\s+itself)?(?:\s+asking\s+anything)?[.!?]*$|"
    r"\s+(?:right\s+)?here(?:\s+in\s+(?:this|the\s+current)\s+window)?[.!?]*$",
    re.IGNORECASE,
)
_FAST_CHAINED_EXTRA_RE = re.compile(
    r"\b(?:and|then)\s+(?:click|double[- ]click|right[- ]click|save|close|select|scroll|drag|copy|paste|open|launch|wait|compute|calculate)\b",
    re.IGNORECASE,
)


def _strip_matching_quotes(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _extract_typed_body(raw_body: str, *, allow_active_box_strip: bool) -> tuple[str, bool] | None:
    body = raw_body.strip()
    press_enter = False
    if _FAST_TRAIL_ENTER_RE.search(body):
        press_enter = True
        body = _FAST_TRAIL_ENTER_RE.sub("", body).strip()
    if allow_active_box_strip:
        body = _FAST_TRAIL_ACTIVE_BOX_RE.sub("", body).strip()
    body = _strip_matching_quotes(body)
    if not body or _FAST_CHAINED_EXTRA_RE.search(body):
        return None
    return body, press_enter


_ACTIVE_GENERIC_BOX_RE = re.compile(
    r"^(?:(?:active|current|this|same|focused|open)\s+)?(?:(?:input|text|chat|search)\s+)?(?:box|field|control|area|editor|window)(?:\s+itself)?$|^here$|^screen$",
    re.IGNORECASE,
)

_wa_draft_lock = threading.RLock()
_pending_wa_draft: dict[str, Any] | None = None
_WA_DRAFT_TTL_SEC = 180.0


def set_pending_whatsapp_draft(draft: dict[str, Any]) -> None:
    global _pending_wa_draft
    with _wa_draft_lock:
        _pending_wa_draft = {
            **draft,
            "created_mono": time.monotonic(),
        }


def get_pending_whatsapp_draft() -> dict[str, Any] | None:
    global _pending_wa_draft
    with _wa_draft_lock:
        if not _pending_wa_draft:
            return None
        if (time.monotonic() - float(_pending_wa_draft.get("created_mono") or 0.0)) > _WA_DRAFT_TTL_SEC:
            _pending_wa_draft = None
            return None
        return {
            "contact": str(_pending_wa_draft.get("contact") or ""),
            "recipient": str(_pending_wa_draft.get("recipient") or ""),
            "message": str(_pending_wa_draft.get("message") or ""),
            "target": dict(_pending_wa_draft.get("target") or {}),
            "hwnd": int(_pending_wa_draft.get("hwnd") or 0),
        }


def clear_pending_whatsapp_draft() -> None:
    global _pending_wa_draft
    with _wa_draft_lock:
        _pending_wa_draft = None


_FAST_WA_CONFIRM_RE = re.compile(
    r"^(?:(?:yes|ok|okay|yeah|yep|sure|alright|please)[\s,]+)?(?:confirm(?:\s+(?:and\s+)?send(?:\s+(?:it|now|the\s+message))?)?|send\s+(?:it|that|this|the\s+draft(?:ed)?\s+message|now|the\s+message)(?:\s+now)?|yes[\s,]+send(?:\s+it)?|go\s+ahead(?:\s+and\s+send(?:\s+it)?)?|approve(?:\s+(?:and\s+)?send)?)(?:\s+(?:in|on)\s+whatsapp(?:\s+beta)?)?[.!?]*$",
    re.IGNORECASE,
)
_FAST_WA_CANCEL_RE = re.compile(
    r"^(?:cancel(?:\s+(?:send|sending|the\s+message|draft|it))?|don'?t\s+send(?:\s+it)?|do\s+not\s+send(?:\s+it)?|clear\s+(?:the\s+|that\s+)?(?:draft|message|box|it)|discard(?:\s+(?:the\s+)?(?:draft|message))?)[.!?]*$",
    re.IGNORECASE,
)
_FAST_WA_EDIT_RE = re.compile(
    r"^(?:(?:no[\s,]+)?(?:change|edit|replace|update|rewrite|type|send)\s+(?:the\s+message\s+|that\s+|it\s+)?(?:to|with|as)\s+|instead\s+(?:type|send)\s+)(?P<new_msg>.+?)[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)


_WA_FAMILY_PREFIX_RE = re.compile(
    r"^my\s+(?=(?:mom|mother|mum|mummy|mama|dad|father|papa|sister|sis|brother|bro|wife|husband|son|daughter|boss|friend|family)\b)",
    re.IGNORECASE,
)
_WA_PLACEHOLDER_MSG_RE = re.compile(
    r"^(?:a\s+|the\s+|one\s+|this\s+|some\s+)?(?:msg|mesg|message|messages|text)$",
    re.IGNORECASE,
)
_WA_NON_WHATSAPP_APP_RE = re.compile(
    r"\b(?:email|e-mail|gmail|outlook|mail|teams|slack|discord|telegram|sms)\b",
    re.IGNORECASE,
)


def _normalize_whatsapp_contact(raw: str) -> str:
    s = _strip_matching_quotes((raw or "").strip()).rstrip(".!?").strip()
    correction = re.search(
        r"\b(?:change|replace|correct|fix)\s+(?:the\s+)?(?:contact\s+|name\s+|chat\s+)?(.+?)"
        r"\s+(?:to|with|as)\s+(?P<final>.+?)$",
        s,
        flags=re.IGNORECASE,
    )
    if correction:
        s = correction.group("final").strip()
    else:
        instead = re.search(
            r"\binstead\s+of\s+(.+?)(?:\s*,\s*|\s+use\s+|\s+try\s+)"
            r"(?:(?:use|try)\s+)?(?P<final>.+?)$",
            s,
            flags=re.IGNORECASE,
        )
        if instead:
            s = instead.group("final").strip()
    s = re.sub(r"^(?:the\s+)?(?:chat\s+(?:with|for|of)|contact)\s+", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"^(?:to|for)\s+", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s+(?:in|on)\s+(?:the\s+)?whatsapp(?:\s+beta)?$", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"'s\s+chat$", "", s, flags=re.IGNORECASE).strip()
    # Collapse ASR echo like "mom my mom" -> "mom"
    m_dup = re.match(r"^(.+?)\s+my\s+\1$", s, flags=re.IGNORECASE)
    if m_dup:
        s = m_dup.group(1).strip()
    s = _WA_FAMILY_PREFIX_RE.sub("", s).strip()
    return s


def _normalize_whatsapp_message(raw: str) -> tuple[str, bool]:
    s = (raw or "").strip()
    s = re.sub(
        r"(?:,?\s*\band\s+(?:send|submit|press\s+enter)(?:\s+it)?)+$",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()
    s = _strip_matching_quotes(re.sub(r"^(?:saying|that\s+says?)\s+", "", s, flags=re.IGNORECASE).strip())
    if _WA_PLACEHOLDER_MSG_RE.match(s):
        return "", True
    s = re.sub(
        r"^(?:a\s+(?:msg|mesg|message)(?:\s+saying)?\s+(?=\S)|(?:msg|mesg|message)\s+saying\s+(?=\S))",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()
    s = _strip_matching_quotes(s)
    return s, False


def _whatsapp_tokens(text: str) -> list[str]:
    stop = {"the", "chat", "with", "contact", "my", "to", "for", "whatsapp", "beta", "unread", "message", "messages"}
    return [tok for tok in re.findall(r"[a-z0-9]+", (text or "").lower()) if tok not in stop]


def _is_self_contact_query(contact: str) -> bool:
    low = (contact or "").strip().lower()
    return low in {"me", "myself", "you", "self"} or "(you)" in low


def _whatsapp_name_matches(candidate: str, contact: str, *, allow_self: bool = False) -> bool:
    cand_raw = (candidate or "").strip()
    cand_low = cand_raw.lower()
    if not cand_low:
        return False
    if not allow_self and "(you)" in cand_low:
        return False
    cand_clean = re.sub(r"^(?:contact\s+info|type\s+a\s+message\s+to)\s+", "", cand_low).strip()
    cand_clean = re.sub(r"^\d+\s+unread\s+messages?\s+", "", cand_clean).strip()
    contact_clean = _normalize_whatsapp_contact(contact).lower()
    if not contact_clean:
        return False
    if re.search(rf"(?<![a-z0-9]){re.escape(contact_clean)}(?![a-z0-9])", cand_clean):
        return True
    c_tokens = _whatsapp_tokens(contact_clean)
    if not c_tokens:
        return False
    cand_words = set(re.findall(r"[a-z0-9]+", cand_clean))
    return all(tok in cand_words for tok in c_tokens)


def _whatsapp_name_similarity(candidate: str, contact: str) -> float:
    cand = re.sub(r"[^a-z0-9]+", " ", (candidate or "").lower()).strip()
    want = re.sub(r"[^a-z0-9]+", " ", _normalize_whatsapp_contact(contact).lower()).strip()
    if not cand or not want:
        return 0.0
    return SequenceMatcher(None, cand, want).ratio()


def _has_whatsapp_uia_surface(uia_items: list[dict[str, Any]]) -> bool:
    for item in uia_items:
        if item.get("source") == "taskbar":
            continue
        low = str(item.get("name") or "").lower()
        if (
            "search or start a new chat" in low
            or low.startswith("contact info ")
            or low.startswith("type a message to ")
            or "voice message" in low
            or "whatsapp" in low
        ):
            return True
    return False


def _find_whatsapp_search_edit(uia_items: list[dict[str, Any]]) -> dict[str, Any] | None:
    has_wa = _has_whatsapp_uia_surface(uia_items)
    for item in uia_items:
        if item.get("source") == "taskbar" or not item.get("editable"):
            continue
        low = str(item.get("name") or "").lower()
        if "search or start a new chat" in low:
            return item
        if has_wa and "search" in low and int(item.get("norm_x") or 0) <= 380 and int(item.get("norm_y") or 0) <= 260:
            return item
    return None


def _find_whatsapp_compose_edit(uia_items: list[dict[str, Any]]) -> dict[str, Any] | None:
    has_wa = _has_whatsapp_uia_surface(uia_items)
    for item in uia_items:
        if item.get("source") == "taskbar" or not item.get("editable"):
            continue
        low = str(item.get("name") or "").lower()
        if low.startswith("type a message"):
            return item
        if has_wa and int(item.get("norm_x") or 0) >= 325 and int(item.get("norm_y") or 0) >= 740:
            return item
    return None


def _whatsapp_active_recipient(uia_items: list[dict[str, Any]]) -> str:
    for item in uia_items:
        if item.get("source") == "taskbar":
            continue
        name = str(item.get("name") or "").strip()
        low = name.lower()
        if low.startswith("contact info "):
            return name[len("contact info ") :].strip()
    for item in uia_items:
        if item.get("source") == "taskbar" or not item.get("editable"):
            continue
        name = str(item.get("name") or "").strip()
        low = name.lower()
        if low.startswith("type a message to "):
            return name[len("type a message to ") :].strip()
    # Header fallback when WhatsApp exposes active contact name in top header region without 'Contact info' prefix
    skip_hdr = {
        "search",
        "voice call",
        "video call",
        "close",
        "minimize",
        "maximize",
        "restore",
        "menu",
        "whatsapp beta",
        "whatsapp",
        "chats",
        "all",
        "unread",
        "favourites",
    }
    for item in uia_items:
        if item.get("source") == "taskbar":
            continue
        nx = int(item.get("norm_x") or 0)
        ny = int(item.get("norm_y") or 0)
        if not (340 <= nx <= 780 and 38 <= ny <= 145):
            continue
        name = str(item.get("name") or "").strip()
        low = name.lower()
        if name and len(name) <= 48 and low not in skip_hdr and "search" not in low:
            return name
    return ""


def _match_whatsapp_uia_row(uia_items: list[dict[str, Any]], contact: str) -> dict[str, Any] | None:
    allow_self = _is_self_contact_query(contact)
    has_wa = _has_whatsapp_uia_surface(uia_items)
    if not has_wa:
        return None
    contact_clean = _normalize_whatsapp_contact(contact).lower()
    noise_names = {"chats", "calls", "status", "settings", "profile", "new chat", "filter", "search", "archived"}
    best_score = -1
    best_item: dict[str, Any] | None = None
    for item in uia_items:
        if item.get("source") == "taskbar":
            continue
        ctype = str(item.get("control_type") or "").lower()
        if ctype not in ("dataitem", "listitem", "button"):
            continue
        nx = int(item.get("norm_x") or 0)
        ny = int(item.get("norm_y") or 0)
        if not (15 <= nx <= 350 and 190 <= ny <= 930):
            continue
        name = str(item.get("name") or "").strip()
        low = name.lower()
        if not low or low in noise_names or low.startswith("contact info "):
            continue
        exact_match = _whatsapp_name_matches(name, contact_clean, allow_self=allow_self)
        similarity = _whatsapp_name_similarity(name, contact_clean)
        if not exact_match and similarity < 0.88:
            continue
        stripped = re.sub(r"^\d+\s+unread\s+messages?\s+", "", low).strip()
        score = 1
        if stripped.startswith(contact_clean):
            score += 4
        if similarity >= 0.88:
            score += int(similarity * 2)
        if ctype == "dataitem":
            score += 2
        if score > best_score:
            best_score = score
            best_item = item
    return best_item


def _find_whatsapp_mic_button(uia_items: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    mic_btn: dict[str, Any] | None = None
    send_btn: dict[str, Any] | None = None
    for item in uia_items:
        if item.get("source") == "taskbar":
            continue
        ctype = str(item.get("control_type") or "").lower()
        if ctype not in ("button", "splitbutton", "menuitem"):
            continue
        nx = int(item.get("norm_x") or 0)
        ny = int(item.get("norm_y") or 0)
        if nx < 700 or ny < 700:
            continue
        low = str(item.get("name") or "").strip().lower()
        aid = str(item.get("automation_id") or "").strip().lower()
        if "voice message" in low or "voice note" in low or "microphone" in low or low == "mic" or "ptt" in aid or "voice" in aid:
            mic_btn = item
            break
        if low in ("send", "send message") or low.startswith("send ") or "send" in aid:
            send_btn = item
    return mic_btn, send_btn


_FAST_WHATSAPP_MIC_RE = re.compile(
    r"^(?:(?:open|launch|start|focus|switch\s+to|in|on)\s+(?:the\s+)?(?P<app1>whatsapp(?:\s+beta)?)\s*(?:[:,]\s*|\s*,?\s*(?:and|then)\s+|\s+))?"
    r"(?:to\s+)?(?:(?:turn\s+|switch\s+)?(?:on|enable|activate|start|open|click(?:\s+on)?|press|tap|hit|hold|record|unmute)\s+"
    r"(?:the\s+|my\s+)?(?:voice\s+(?:message|note|recording)|mic(?:rophone)?)(?:\s+(?:button|icon))?"
    r"|(?:mic(?:rophone)?|voice\s+(?:message|note|recording))\s+(?:on|start))"
    r"(?:\s+(?:in|on|for)\s+(?:the\s+)?(?P<ctx>whatsapp(?:\s+beta)?(?:\s+chat)?|chat(?:\s+(?:in|on)\s+(?:the\s+)?whatsapp(?:\s+beta)?)?))?"
    r"[.!?]*$",
    re.IGNORECASE,
)

_FAST_WHATSAPP_SEARCH_SEND_RE = re.compile(
    r"^(?:"
    r"(?:(?:open|launch|start|focus|switch\s+to|in|on)\s+(?:the\s+)?)(?P<app>whatsapp(?:\s+beta)?)"
    r"\s*(?:[:,]\s*|\s*,?\s*(?:and|then)\s+|\s+)"
    r"(?:search(?:\s+for)?|find|open(?:\s+(?:the\s+)?chat\s+(?:with|for))?|go\s+to|switch\s+to|select|click(?:\s+on)?)\s+"
    r"(?P<contact>.+?)\s*(?:,?\s*(?:and|then)\s+|\s*,\s*)\s*"
    r"(?:send|write|type|say|enter|message|dm)\s+(?:it\s+|a\s+message\s+)?(?P<msg>.+?)"
    r"|"
    r"(?:search(?:\s+for)?|find|open(?:\s+(?:the\s+)?chat\s+(?:with|for))?)\s+(?P<contact2>.+?)\s+"
    r"(?:in|on)\s+(?:the\s+)?(?P<app2>whatsapp(?:\s+beta)?)\s*(?:,?\s*(?:and|then)\s+|\s*,\s*)"
    r"(?:send|write|type|say|enter|message|dm)\s+(?:it\s+|a\s+message\s+)?(?P<msg2>.+?)"
    r"|"
    r"(?:search(?:\s+for)?|find|open(?:\s+(?:the\s+)?chat\s+(?:with|for))?)\s+(?P<contact3>.+?)\s*"
    r"(?:,?\s*(?:and|then)\s+|\s*,\s*)(?:send|write|type|say|enter|message|dm)\s+(?:it\s+|a\s+message\s+)?(?P<msg3>.+?)\s+"
    r"(?:in|on)\s+(?:the\s+)?(?P<app3>whatsapp(?:\s+beta)?)"
    r")[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)

_FAST_WHATSAPP_SEND_RE = re.compile(
    r"^(?:(?:open|launch|start|focus|switch\s+to)\s+(?:the\s+)?(?P<app>whatsapp(?:\s+beta)?)(?:,?\s*(?:and|then)\s+|\s*;\s*)"
    r"(?:(?:open|go\s+to|find)\s+(?:the\s+)?chat\s+(?:with\s+)?(?P<contact_c>.+?)\s+(?:and|then)\s+(?:send|write|type|say)\s+(?P<msg_c>.+?)|"
    r"(?:send|write|type|message|dm)\s+(?P<msg1>.+?)\s+to\s+(?P<contact1>.+?))|"
    r"(?:send|message|dm)\s+(?P<msg2>.+?)\s+to\s+(?P<contact2>.+?)\s+(?:on|in)\s+(?:the\s+)?(?P<app2>whatsapp(?:\s+beta)?)|"
    r"(?:message|dm)\s+(?P<contact3>.+?)\s+saying\s+(?P<msg3>.+?)\s+(?:on|in)\s+(?:the\s+)?(?P<app3>whatsapp(?:\s+beta)?))[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)

_FAST_WHATSAPP_CHAT_RE = re.compile(
    r"^(?:(?:open|launch|start|focus|switch\s+to)\s+(?:the\s+)?(?P<app>whatsapp(?:\s+beta)?)(?:,?\s*(?:and|then|to)\s+|\s*;\s*)"
    r"(?:open|find|search(?:\s+for)?|go\s+to|switch\s+to|view|start|chat\s+with|message|dm)\s+(?:(?:the\s+)?chat\s+(?:with|for|of)\s+|(?:contact\s+)?)?(?P<contact1>.+?)(?:'s\s+chat)?|"
    r"(?:(?:open|switch\s+to|go\s+to|find|search(?:\s+for)?)\s+(?:(?:the\s+)?chat\s+(?:with|for|of)\s+|(?:contact\s+)?)?|(?:message|dm)\s+)(?P<contact2>.+?)(?:'s\s+chat)?\s+(?:in|on)\s+(?:the\s+)?(?P<app2>whatsapp(?:\s+beta)?))[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)

_FAST_WHATSAPP_TYPE_ACTIVE_CHAT_RE = re.compile(
    r"^(?:type|write|draft|enter|send)\s+(?P<msg>.+?)\s+(?:in|into|on)\s+(?:the\s+|this\s+|current\s+)?"
    r"(?P<app>whatsapp(?:\s+beta)?)(?:\s+(?:chat|message|box|compose))?[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)

_FAST_WHATSAPP_IMPLICIT_MSG_RE = re.compile(
    r"^(?:send\s+(?:a\s+|the\s+)?(?:msg|mesg|message|text)\s+to|(?:open|start)\s+(?:a\s+|the\s+)?chat\s+with|chat\s+with)\s+(?P<contact>.+?)[.!?]*$",
    re.IGNORECASE,
)

_FAST_BROWSER_SEARCH_RE = re.compile(
    r"^(?:(?:in|on)\s+(?P<pre_browser>(?:microsoft\s+)?edge|(?:google\s+)?chrome|mozilla\s+firefox|firefox|brave|browser)\s*,?\s*)?"
    r"(?:open|launch|start|use|switch\s+to)\s+(?:a\s+|the\s+|my\s+)?"
    r"(?:(?:a\s+)?new\s+(?:browser\s+)?tab\s+(?:in|on)\s+(?:the\s+|my\s+)?)?"
    r"(?P<browser>(?:microsoft\s+)?edge|(?:google\s+)?chrome|mozilla\s+firefox|firefox|brave|(?:new\s+)?browser(?:\s+tab)?|new\s+tab)"
    r"\s*(?:,?\s*(?:and|then|to)\s+|\s*;\s*)"
    r"(?P<verb>search(?:\s+for)?|look\s+up|google|bing|find|go\s+to|navigate\s+to|visit|open|browse(?:\s+to)?)\s+"
    r"(?P<query>.+?)[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)

_FAST_BROWSER_SEARCH_REV_RE = re.compile(
    r"^(?P<verb>search(?:\s+for)?|look\s+up|google|bing|go\s+to|navigate\s+to|visit)\s+"
    r"(?P<query>.+?)\s+(?:in|on|using|via)\s+(?:the\s+|my\s+)?"
    r"(?P<browser>(?:microsoft\s+)?edge|(?:google\s+)?chrome|mozilla\s+firefox|firefox|brave|browser)[.!?]*$",
    re.IGNORECASE | re.DOTALL,
)

_PIXEL_VISION_GOAL_RE = re.compile(
    r"\b(?:drag|slider|seek|scrub|draw|paint|canvas|crop|highlight|circle|bounding|maze|captcha|scroll\s+bar)\b",
    re.IGNORECASE,
)


def _resolve_browser_launch(browser_hint: str) -> tuple[str, str]:
    """Return (display_name, executable_or_empty_for_default) for instant URL launching."""
    b = " ".join((browser_hint or "").lower().split()).strip()
    if "chrome" in b:
        tgt = resolve_app_or_folder_target("chrome")
        launch = str((tgt or {}).get("launch") or "")
        return "Google Chrome", launch if launch.lower().endswith(".exe") else "chrome.exe"
    if "firefox" in b:
        tgt = resolve_app_or_folder_target("firefox")
        launch = str((tgt or {}).get("launch") or "")
        return "Firefox", launch if launch.lower().endswith(".exe") else "firefox.exe"
    if "brave" in b:
        tgt = resolve_app_or_folder_target("brave")
        launch = str((tgt or {}).get("launch") or "")
        return "Brave", launch if launch.lower().endswith(".exe") else "brave.exe"
    if "edge" in b:
        tgt = resolve_app_or_folder_target("edge")
        launch = str((tgt or {}).get("launch") or "")
        return "Microsoft Edge", launch if launch.lower().endswith(".exe") else "msedge.exe"
    return "Browser", ""


def _build_browser_url(query: str, verb: str) -> str:
    """Turn a browser search query or domain/URL into a ready-to-launch HTTPS URL."""
    q = _strip_matching_quotes(" ".join((query or "").split()).strip())
    q = _FAST_TRAIL_ENTER_RE.sub("", q).strip()
    q = re.sub(r"\s+in\s+(?:a\s+)?new\s+tab$", "", q, flags=re.IGNORECASE).strip()
    if re.match(r"^https?://", q, re.IGNORECASE):
        return q
    is_nav = bool(re.match(r"^(?:go\s+to|navigate\s+to|visit|open|browse(?:\s+to)?)$", verb.strip(), re.I))
    if " " not in q and re.match(r"^[a-z0-9.-]+\.[a-z]{2,}(?:/.*)?$", q, re.I):
        return f"https://{q}"
    if is_nav and " " not in q and "." in q:
        return f"https://{q}"
    return f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"


def _find_open_hwnd_for_target(
    target: dict[str, Any],
    fg: dict[str, Any],
    windows: list[dict[str, Any]] | None = None,
) -> tuple[int, str]:
    """Return (hwnd, title) if a matching non-VERITAS window is already open so launch_target can focus in ~5ms."""
    name_low = str(target.get("name") or "").strip().lower()
    launch_str = str(target.get("launch") or "").strip()
    launch_stem = Path(launch_str).stem.lower() if launch_str and not launch_str.startswith(("ms-", "shell:")) else ""
    tokens: set[str] = set()
    if name_low:
        tokens.add(name_low)
        for part in name_low.split():
            if len(part) >= 4:
                tokens.add(part)
    if launch_stem and len(launch_stem) >= 3 and launch_stem not in ("applicationframehost", "explorer"):
        tokens.add(launch_stem)
    if "calc" in launch_stem or name_low == "calculator":
        tokens.update({"calculator", "calculatorapp"})
    if "notepad" in launch_stem or name_low == "notepad":
        tokens.add("notepad")

    allow_veritas = "veritas" in name_low
    cands: list[dict[str, Any]] = []
    if fg and fg.get("hwnd"):
        cands.append({"hwnd": fg.get("hwnd"), "title": fg.get("title"), "process": fg.get("process_name")})
    cands.extend(windows or [])
    for w in cands:
        hwnd = int(w.get("hwnd") or 0)
        if not hwnd:
            continue
        t_low = str(w.get("title") or "").lower()
        p_low = str(w.get("process") or w.get("process_name") or "").lower()
        if not allow_veritas and ("veritas" in t_low or "127.0.0.1:5173" in t_low or "localhost:5173" in t_low):
            continue
        if any(tok and (tok in t_low or tok in p_low) for tok in tokens):
            return hwnd, str(w.get("title") or w.get("process") or target.get("name") or "")
    return 0, ""


def _parse_fast_path_intent(goal: str) -> dict[str, Any] | None:
    """Parse deterministic zero-turn OpenSky & Windows v2.6 fast-paths cleanly."""
    cleaned = " ".join((goal or "").split()).strip()
    if not cleaned:
        return None

    os_skill = skydive_os_skills.parse_os_skill_intent(cleaned, allow_ollama_router=False)
    if os_skill is not None:
        skydive_opensky.local_router.reset()
        return {"kind": "os_skill", "os_skill": os_skill}

    core = _FAST_POLITE_PREFIX_RE.sub("", cleaned).strip()
    if not core:
        return None

    # 0a. Instant Confirm / Cancel / Edit for drafted WhatsApp messages (<200ms)
    pending_draft = get_pending_whatsapp_draft()
    if _FAST_WA_CONFIRM_RE.match(core) and (
        pending_draft is not None
        or re.search(r"\b(?:whatsapp|draft|confirm\s+and\s+send|send\s+the\s+draft(?:ed)?\s+message)\b", core, re.I)
        or skydive_os_skills._find_matching_window("whatsapp", exclude_veritas=True) is not None
    ):
        skydive_opensky.local_router.reset()
        return {"kind": "whatsapp_confirm", "action": "send"}

    if pending_draft is not None and _FAST_WA_CANCEL_RE.match(core):
        skydive_opensky.local_router.reset()
        return {"kind": "whatsapp_confirm", "action": "cancel"}

    if pending_draft is not None:
        m_edit = _FAST_WA_EDIT_RE.match(core)
        if m_edit:
            new_msg, _ = _normalize_whatsapp_message(m_edit.group("new_msg") or "")
            if new_msg and not _has_high_risk_text(new_msg):
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_send",
                    "target": pending_draft["target"] or resolve_app_or_folder_target("whatsapp beta") or resolve_app_or_folder_target("whatsapp"),
                    "contact": pending_draft["contact"],
                    "message": new_msg,
                }

    core = _FAST_CONVERSATIONAL_GLUE_RE.sub("", core).strip()
    core = _FAST_POLITE_PREFIX_RE.sub("", core).strip()
    if not core:
        return None

    # Instant WhatsApp Beta / WhatsApp Desktop Voice Message microphone click (<1s)
    m_wa_mic = _FAST_WHATSAPP_MIC_RE.match(core)
    if m_wa_mic:
        core_low = core.lower()
        if (
            "whatsapp" in core_low
            or "voice message" in core_low
            or "voice note" in core_low
            or "voice recording" in core_low
            or "chat" in core_low
        ):
            app_name = (m_wa_mic.group("app1") or "whatsapp beta").strip()
            wa_target = resolve_app_or_folder_target(app_name) or resolve_app_or_folder_target("whatsapp")
            if wa_target is not None:
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_mic",
                    "target": wa_target,
                }

    # Instant WhatsApp Beta / WhatsApp Desktop messaging OR open-chat workflow (<1.2s)
    m_wa_search = _FAST_WHATSAPP_SEARCH_SEND_RE.match(core)
    if m_wa_search:
        app_name = (m_wa_search.group("app") or m_wa_search.group("app2") or m_wa_search.group("app3") or "whatsapp beta").strip()
        raw_contact = _normalize_whatsapp_contact(
            m_wa_search.group("contact") or m_wa_search.group("contact2") or m_wa_search.group("contact3") or ""
        )
        raw_msg, was_placeholder = _normalize_whatsapp_message(
            m_wa_search.group("msg") or m_wa_search.group("msg2") or m_wa_search.group("msg3") or ""
        )
        if (raw_msg or was_placeholder) and raw_contact and not re.search(
            r"\b(?:password|passcode|otp|pin|credit card|cvv|wire transfer|delete all)\b",
            raw_msg,
            re.I,
        ):
            wa_target = resolve_app_or_folder_target(app_name) or resolve_app_or_folder_target("whatsapp")
            if wa_target is not None:
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_send",
                    "target": wa_target,
                    "contact": raw_contact,
                    "message": raw_msg,
                }

    m_wa = _FAST_WHATSAPP_SEND_RE.match(core)
    if m_wa:
        app_name = (m_wa.group("app") or m_wa.group("app2") or m_wa.group("app3") or "whatsapp beta").strip()
        raw_msg, was_placeholder = _normalize_whatsapp_message(
            m_wa.group("msg_c") or m_wa.group("msg1") or m_wa.group("msg2") or m_wa.group("msg3") or ""
        )
        raw_contact = _normalize_whatsapp_contact(
            m_wa.group("contact_c") or m_wa.group("contact1") or m_wa.group("contact2") or m_wa.group("contact3") or ""
        )
        if (raw_msg or was_placeholder) and raw_contact and not re.search(
            r"\b(?:password|passcode|otp|pin|credit card|cvv|wire transfer|delete all)\b",
            raw_msg,
            re.I,
        ):
            wa_target = resolve_app_or_folder_target(app_name) or resolve_app_or_folder_target("whatsapp")
            if wa_target is not None:
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_send",
                    "target": wa_target,
                    "contact": raw_contact,
                    "message": raw_msg,
                }

    m_wa_chat = _FAST_WHATSAPP_CHAT_RE.match(core)
    if m_wa_chat:
        app_name = (m_wa_chat.group("app") or m_wa_chat.group("app2") or "whatsapp beta").strip()
        raw_contact = _normalize_whatsapp_contact(m_wa_chat.group("contact1") or m_wa_chat.group("contact2") or "")
        if (
            raw_contact
            and not _FAST_CHAINED_EXTRA_RE.search(raw_contact)
            and not re.search(r"\b(?:and|then)\s+(?:send|write|type|message|call)\b", raw_contact, re.I)
        ):
            wa_target = resolve_app_or_folder_target(app_name) or resolve_app_or_folder_target("whatsapp")
            if wa_target is not None:
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_send",
                    "target": wa_target,
                    "contact": raw_contact,
                    "message": "",
                }

    m_wa_active_type = _FAST_WHATSAPP_TYPE_ACTIVE_CHAT_RE.match(core)
    if m_wa_active_type:
        raw_msg, _ = _normalize_whatsapp_message(m_wa_active_type.group("msg") or "")
        if raw_msg and not _has_high_risk_text(raw_msg):
            app_name = (m_wa_active_type.group("app") or "whatsapp beta").strip()
            wa_target = resolve_app_or_folder_target(app_name) or resolve_app_or_folder_target("whatsapp")
            if wa_target is not None:
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_type_active",
                    "target": wa_target,
                    "message": raw_msg,
                }

    m_wa_implicit = _FAST_WHATSAPP_IMPLICIT_MSG_RE.match(core)
    if m_wa_implicit and not _WA_NON_WHATSAPP_APP_RE.search(core):
        raw_contact = _normalize_whatsapp_contact(m_wa_implicit.group("contact") or "")
        if (
            raw_contact
            and not _FAST_CHAINED_EXTRA_RE.search(raw_contact)
            and not re.search(r"\b(?:and|then)\s+(?:send|write|type|message|call)\b", raw_contact, re.I)
        ):
            wa_target = resolve_app_or_folder_target("whatsapp beta") or resolve_app_or_folder_target("whatsapp")
            if wa_target is not None:
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_send",
                    "target": wa_target,
                    "contact": raw_contact,
                    "message": "",
                }

    if _has_high_risk_text(cleaned):
        return None

    # 0b. Live Camera Rock-Paper-Scissors Arena (Zero-Cheat / Zero-Hallucination)
    if re.match(
        r"^(?:(?:open|start|launch|play|lets\s+play|let's\s+play)\s+)?(?:the\s+|live\s+)?(?:camera\s+)?rock[\s,\-]+paper[\s,\-]+scissors?(?:\s+(?:with\s+me|live|on\s+camera|game))?[.!?]*$",
        core,
        re.IGNORECASE,
    ):
        skydive_opensky.local_router.reset()
        return {"kind": "camera_rps"}

    # 0c. Search Bar Clear 'X' button (WhatsApp Beta / Chrome / Google Search)
    m_clear_x = re.match(
        r"^(?:click(?:\s+on)?|tap|press|hit)\s+(?:the\s+)?(?:x|×|✕|clear|close|cancel)(?:\s+(?:button|icon))?\s+"
        r"(?:after|in|on|at|inside|next\s+to|of)\s+(?:the\s+)?search(?:\s+bar|\s+box)?"
        r"(?:\s+(?:in|on)\s+(?:the\s+)?(?P<app>whatsapp(?:\s+beta)?|chrome|edge|browser|google))?[.!?]*$",
        core,
        re.IGNORECASE,
    )
    if m_clear_x:
        app_q = (m_clear_x.group("app") or ("whatsapp beta" if "whatsapp" in core.lower() else "")).strip()
        skydive_opensky.local_router.reset()
        return {"kind": "search_clear_x", "app": app_q}

    # Instant Browser search or URL open (<400ms via direct URL launch — no VLM turns)
    m_bs = _FAST_BROWSER_SEARCH_RE.match(core) or _FAST_BROWSER_SEARCH_REV_RE.match(core)
    if m_bs:
        pre_browser = (m_bs.groupdict().get("pre_browser") or "").strip()
        main_browser = (m_bs.group("browser") or "").strip()
        browser_hint = pre_browser if (pre_browser and main_browser.lower() in ("new tab", "browser", "new browser tab")) else main_browser
        verb = (m_bs.group("verb") or "search").strip()
        raw_query = _strip_matching_quotes((m_bs.group("query") or "").strip())
        raw_query = _FAST_TRAIL_ENTER_RE.sub("", raw_query).strip()
        if raw_query and not _FAST_CHAINED_EXTRA_RE.search(raw_query) and not _has_high_risk_text(raw_query):
            browser_name, browser_launch = _resolve_browser_launch(browser_hint)
            url = _build_browser_url(raw_query, verb)
            skydive_opensky.local_router.reset()
            return {
                "kind": "browser_search",
                "browser_name": browser_name,
                "browser_launch": browser_launch,
                "query": raw_query,
                "url": url,
            }

    # 0d. Screen-First Smart Target Click (left/right/double click across UIA web/OS/popups + RapidOCR)
    if not re.search(r"\b(?:and|then)\s+(?:type|write|enter|input|delete|copy|paste|scroll|send|click|double[- ]?click|right[- ]?click)\b", core, re.IGNORECASE):
        m_sc = (
            re.match(
                r"^(?P<verb>right[- ]?click(?:\s+on)?|click\s+right(?:\s+on)?|double[- ]?click(?:\s+on)?|click(?:\s+on)?|tap(?:\s+on)?|hit|select|choose|follow|subscribe(?:\s+to)?)\s+(?P<target>.+?)[.!?]*$",
                core,
                re.IGNORECASE,
            )
            or re.match(r"^(?P<verb>click\s+on\s+)?(?P<target>scroll\s+to\s+choose)[.!?]*$", core, re.IGNORECASE)
        )
        if m_sc:
            verb = (m_sc.group("verb") or "click").strip().lower()
            mouse_btn = "right" if ("right" in verb) else "left"
            mouse_clicks = 2 if ("double" in verb) else 1
            raw_tgt = _strip_matching_quotes((m_sc.group("target") or "").strip())
            raw_tgt = re.sub(
                r"\s+(?:which\s+is\s+present\s+on\s+(?:the\s+)?(?:current\s+)?(?:screen|window)|on\s+(?:the\s+)?(?:current|this)\s+(?:window|screen)(?:\s+itself)?|on\s+(?:the\s+)?screen)$",
                "",
                raw_tgt,
                flags=re.IGNORECASE,
            ).strip()
            app_hint = ""
            m_in = re.search(
                r"\s+(?:in|inside|on)\s+(?:the\s+|this\s+|that\s+)?(?P<app>veritas|skydive|antigravity|whatsapp(?:\s+beta)?|chrome|edge|microsoft\s+edge|youtube|linkedin)$",
                raw_tgt,
                re.IGNORECASE,
            )
            if m_in:
                app_hint = m_in.group("app").strip()
                raw_tgt = raw_tgt[: m_in.start()].strip()
            else:
                # Strip arbitrary contextual popup/dialog/warning phrasing (e.g. 'Click Cancel on the harmful file warning popup')
                m_ctx = re.search(
                    r"\s+(?:on|in|inside|from|at)\s+(?:the\s+|this\s+|that\s+|a\s+)?(?:[a-z0-9._-]+\s+){0,6}(?:popup|pop-up|dialog|dialogue|modal|alert|banner|warning|prompt|overlay|window|tab|screen|bar|menu|dropdown|app|page)$",
                    raw_tgt,
                    re.IGNORECASE,
                )
                if m_ctx:
                    ctx_phrase = raw_tgt[m_ctx.start() :]
                    raw_tgt = raw_tgt[: m_ctx.start()].strip()
                    if "whatsapp" in ctx_phrase.lower():
                        app_hint = "whatsapp beta"
                    elif "youtube" in ctx_phrase.lower():
                        app_hint = "youtube"
                    elif "linkedin" in ctx_phrase.lower():
                        app_hint = "linkedin"
                    elif "veritas" in ctx_phrase.lower():
                        app_hint = "veritas"
            if not app_hint and "whatsapp" in core.lower():
                app_hint = "whatsapp beta"
            clean_tgt = re.sub(
                r"^(?:the\s+)?(?:youtube\s+video(?:\s+titled|\s+called)?|video(?:\s+titled)?|model\s+menu\s+item|button|link|option|tab|icon)\s+",
                "",
                raw_tgt,
                flags=re.IGNORECASE,
            ).strip()
            clean_tgt = re.sub(
                r"\s+(?:model\s+menu\s+item|menu\s+item|button|icon|link|option)(?:\s+which.*)?$",
                "",
                clean_tgt,
                flags=re.IGNORECASE,
            ).strip()
            clean_tgt = re.sub(r"^(?:on\s+|the\s+)", "", clean_tgt, flags=re.IGNORECASE).strip()
            if verb == "follow":
                app_hint = app_hint or ("linkedin" if "linkedin" in raw_tgt.lower() else "")
                clean_tgt = "Follow"
            elif verb.startswith("subscribe"):
                clean_tgt = "Subscribe"
            if (
                clean_tgt
                and len(clean_tgt) >= 2
                and not re.match(r"^(?:all|it|this|that|at\s+the\s+end)\b", clean_tgt, re.IGNORECASE)
            ):
                return {
                    "kind": "screen_click",
                    "target_text": clean_tgt,
                    "raw_target": raw_tgt,
                    "app_hint": app_hint,
                    "action_verb": verb,
                    "button": mouse_btn,
                    "clicks": mouse_clicks,
                }

    opensky_cmd = skydive_opensky.local_router.match(cleaned)
    if opensky_cmd is not None:
        return {"kind": "opensky_local", "opensky": opensky_cmd}
    skydive_opensky.local_router.reset()

    pack_hit = skydive_app_packs.match_app_pack_command(core)
    if pack_hit is not None:
        return {"kind": "app_pack", "pack": pack_hit["pack"], "pack_action": pack_hit["action"]}

    # 0. "open windows calculator and compute <expr>"
    m_calc = _FAST_CALC_EXPR_RE.match(core)
    if m_calc:
        raw_expr = m_calc.group("expr").replace("×", "*").replace("÷", "/")
        raw_expr = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", raw_expr)
        expr_clean = re.sub(r"\s+", "", raw_expr)
        if expr_clean and re.fullmatch(r"[0-9+\-*/().]{1,48}", expr_clean) and any(d.isdigit() for d in expr_clean):
            calc_target = resolve_app_or_folder_target("calculator")
            if calc_target is not None:
                return {"kind": "calc_compute", "target": calc_target, "expr": expr_clean}

    # 1. "open/focus/click <app window> and type/write <text>"
    m_ot = _FAST_OPEN_AND_TYPE_RE.match(core)
    if m_ot:
        app_query = re.sub(r"\s+window$", "", m_ot.group("app").strip(), flags=re.I).strip()
        parsed_body = _extract_typed_body(m_ot.group("body"), allow_active_box_strip=False)
        if parsed_body and "," not in app_query and not re.search(r"\b(?:and|then)\b", app_query, re.I):
            target = resolve_app_or_folder_target(app_query)
            if target is not None and not target.get("is_folder"):
                text_val, press_enter = parsed_body
                return {
                    "kind": "open_and_type",
                    "target": target,
                    "text": text_val,
                    "press_enter": press_enter,
                }

    # 2. Direct "open/launch/start <app or folder>"
    if not any(sep in core for sep in (",", ";", "\n")) and not re.search(r"\b(?:and|then)\b", core, re.I):
        m_open = _FAST_OPEN_ONLY_RE.match(core)
        if m_open:
            raw_target = m_open.group("target").strip()
            if raw_target and not re.match(r"^(?:this|that|it)\b", raw_target, re.I):
                target = resolve_app_or_folder_target(core) or resolve_app_or_folder_target(raw_target)
                if target is not None:
                    return {"kind": "open_target", "target": target}

    # 3. Direct "type/write/ask <text> [into <target>]" — NEVER dump destination clauses verbatim!
    m_type = _FAST_DIRECT_TYPE_RE.match(core)
    if m_type:
        verb = (m_type.group("verb") or "type").strip().lower()
        raw_type_body = m_type.group("body")
        had_active_box_strip = bool(_FAST_TRAIL_ACTIVE_BOX_RE.search(_FAST_TRAIL_ENTER_RE.sub("", raw_type_body.strip())))
        parsed_body = _extract_typed_body(raw_type_body, allow_active_box_strip=True)
        if parsed_body:
            text_val, press_enter = parsed_body
            if verb == "ask" and not re.search(r"\b(?:without|don'?t)\s+press\s+enter\b", core, re.I):
                press_enter = True
            dest_match = re.search(
                r"\s+(?:in|into|inside|on)\s+(?:the\s+)?(?P<dest>.{2,64}?)$",
                text_val,
                re.I,
            )
            if dest_match:
                cand_dest = re.sub(r"\s+asking\s+anything$", "", dest_match.group("dest").strip(), flags=re.I).strip()
                clean_text = _strip_matching_quotes(text_val[: dest_match.start()].strip())
                if not clean_text:
                    return None
                # Explicitly active/generic input box -> strip trailing noise cleanly
                if _ACTIVE_GENERIC_BOX_RE.match(cand_dest):
                    return {"kind": "direct_type", "text": clean_text, "press_enter": press_enter}
                # Named standalone app (e.g. "active Notepad window" or "Notepad") -> launch/focus & type
                if not re.search(r"\b(?:box|field|input|search|chat|prompt|bar|textarea|address|url|form|tab|page)\b", cand_dest, re.I):
                    cand_app = re.sub(r"^(?:active|current)\s+", "", cand_dest, flags=re.I)
                    cand_app = re.sub(r"\s+window$", "", cand_app, flags=re.I).strip()
                    target = resolve_app_or_folder_target(cand_app)
                    if target is not None and not target.get("is_folder"):
                        return {
                            "kind": "open_and_type",
                            "target": target,
                            "text": clean_text,
                            "press_enter": press_enter,
                        }
                    # Also check live open window (e.g. AntiGravity / Gemini / Edge) when not in Start Catalog
                    open_win = skydive_os_skills._find_matching_window(cand_app, exclude_veritas=True)
                    if open_win and open_win.get("hwnd"):
                        return {
                            "kind": "open_and_type",
                            "target": {
                                "name": str(open_win.get("title") or cand_app)[:48],
                                "launch": "",
                                "kind": "open_window",
                                "hwnd": int(open_win["hwnd"]),
                            },
                            "text": clean_text,
                            "press_enter": press_enter,
                        }
                # Any specific web/UI element target ("in the Gemini search bar") must go to Vision+UIA/OCR click+type!
                return None
            if verb != "ask" or had_active_box_strip:
                return {"kind": "direct_type", "text": text_val, "press_enter": press_enter}

    return None


def _window_matches_target(
    target: dict[str, Any],
    fg: dict[str, Any],
    windows: list[dict[str, Any]] | None = None,
) -> str | None:
    """Return matching window title if foreground or open windows match the launched catalog target."""
    name_low = str(target.get("name") or "").strip().lower()
    launch_str = str(target.get("launch") or "").strip()
    launch_stem = Path(launch_str).stem.lower() if launch_str and not launch_str.startswith(("ms-", "shell:")) else ""

    tokens: set[str] = set()
    if name_low:
        tokens.add(name_low)
        for part in name_low.split():
            if len(part) >= 4:
                tokens.add(part)
    if launch_stem and len(launch_stem) >= 3 and launch_stem not in ("applicationframehost", "explorer"):
        tokens.add(launch_stem)
    if "calc" in launch_stem or name_low == "calculator":
        tokens.update({"calculator", "calculatorapp"})
    if "notepad" in launch_stem or name_low == "notepad":
        tokens.add("notepad")
    if launch_str.lower().startswith("ms-settings:"):
        tokens.update({"settings", "systemsettings"})
    if target.get("is_folder"):
        tokens.add(Path(launch_str).name.lower())

    candidates: list[tuple[str, str]] = []
    if fg:
        candidates.append((str(fg.get("title") or ""), str(fg.get("process_name") or "")))
    for w in windows or []:
        if not w.get("minimized"):
            candidates.append((str(w.get("title") or ""), str(w.get("process") or "")))

    for title, proc in candidates:
        t_low = title.lower()
        p_low = proc.lower()
        if any(tok and (tok in t_low or tok in p_low) for tok in tokens):
            return title or proc
    return None


def _persist_skydive_step_record(
    *,
    session_id: str,
    step_index: int,
    phase: str,
    action_name: str,
    norm_x: int | None,
    norm_y: int | None,
    actual_x: int | None,
    actual_y: int | None,
    args_payload: dict[str, Any],
    intent: str,
    thought_text: str,
    safety_decision: dict[str, Any],
    safety_status: str,
    grounding_note: str,
    frame_sha256: str,
    frame_url: str,
    latency_ms: int,
    used_model: str,
) -> dict[str, Any]:
    def _op(db: Session) -> dict[str, Any]:
        db_sess = db.get(SkydiveSession, session_id)
        if db_sess:
            db_sess.step_count = step_index
            db_sess.model_used = used_model
        step_row = SkydiveStep(
            session_id=session_id,
            step_index=step_index,
            phase=phase,
            action_name=action_name,
            norm_x=norm_x,
            norm_y=norm_y,
            actual_x=actual_x,
            actual_y=actual_y,
            args_json=json.dumps(args_payload),
            intent=intent,
            thought_text=thought_text,
            safety_decision_json=json.dumps(safety_decision),
            safety_status=safety_status,
            grounding_note=grounding_note,
            frame_sha256=frame_sha256,
            frame_url=frame_url,
            latency_ms=latency_ms,
        )
        db.add(step_row)
        db.commit()
        db.refresh(step_row)
        return serialize_skydive_step(step_row)

    return _run_with_db_retry(_op)


async def _async_abortable_sleep(runtime: ActiveSessionRuntime, seconds: float) -> bool:
    """Sleep asynchronously while waking immediately if runtime.abort_event fires."""
    if runtime.abort_flag.is_set():
        return True
    try:
        await asyncio.wait_for(runtime.abort_event.wait(), timeout=max(0.01, float(seconds)))
        return True
    except asyncio.TimeoutError:
        return runtime.abort_flag.is_set()


async def _try_fast_path_v2(
    session_id: str,
    runtime: ActiveSessionRuntime,
    *,
    goal: str,
    mode: str,
    screen_w: int,
    screen_h: int,
    verify_against_vault: bool,
    require_safety_confirmations: bool,
    show_overlay: bool,
) -> dict[str, Any] | None:
    """Execute deterministic zero-turn OpenSky & Windows fast-paths cleanly."""
    if runtime.abort_flag.is_set():
        return None

    # OpenSky deterministic Guide pointing ('point at X', 'highlight X', 'where is X')
    if mode == "guide":
        point_label = skydive_opensky.parse_point_target(goal)
        if not point_label:
            return None
        t0 = time.perf_counter()
        frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
        grounded = await asyncio.to_thread(
            skydive_grounding.collect_grounded_screen_elements,
            screen_w,
            screen_h,
            image_bytes=frame.png_bytes,
            include_ocr_on_sparse=True,
        )
        matched = skydive_opensky.match_point_element(grounded.get("elements") or [], point_label)
        if not matched:
            return None
        nx, ny = int(matched["norm_x"]), int(matched["norm_y"])
        px_x, px_y = denormalize_x(nx, screen_w), denormalize_y(ny, screen_h)
        if show_overlay:
            overlay_controller.show_target(px_x, px_y, f"Spotlight: {matched['name']}", mode="guide", color="#38bdf8", ttl_ms=5500)
            overlay_controller.show_status("VERITAS SKYDIVE · OPENSKY GUIDE SPOTLIGHT", color="#38bdf8", visible=True, ttl_ms=5500)
        fname = f"{session_id}_1.png"
        await asyncio.to_thread((SKYDIVE_FRAMES_DIR / fname).write_bytes, frame.png_bytes)
        emitted = await asyncio.to_thread(
            _persist_skydive_step_record,
            session_id=session_id,
            step_index=1,
            phase="guide",
            action_name="move",
            norm_x=nx,
            norm_y=ny,
            actual_x=px_x,
            actual_y=px_y,
            args_payload={"label": matched["name"], "source": matched["source"]},
            intent=f"OpenSky Guide spotlight on {matched['name']!r}",
            thought_text="OpenSky zero-turn UIA/OCR Guide spotlight.",
            safety_decision={},
            safety_status="allowed",
            grounding_note="",
            frame_sha256=frame.sha256,
            frame_url=f"/api/skydive/frames/{fname}",
            latency_ms=int((time.perf_counter() - t0) * 1000),
            used_model="opensky-uia-guide",
        )
        runtime.emit("step", {"session_id": session_id, "model_used": "opensky-uia-guide", "step": emitted})
        return {
            "used_model": "opensky-uia-guide",
            "step_count": 1,
            "final_summary": f"Spotlighted {matched['name']!r} directly via OpenSky UIA/OCR.",
        }

    if mode != "act":
        return None

    parsed = await asyncio.to_thread(_parse_fast_path_intent, goal)
    if parsed is None:
        ollama_skill = await asyncio.to_thread(
            skydive_os_skills.parse_os_skill_intent,
            goal,
            allow_ollama_router=True,
        )
        if ollama_skill is not None:
            parsed = {"kind": "os_skill", "os_skill": ollama_skill}
    if parsed is None:
        return None

    if require_safety_confirmations and parsed["kind"] not in ("os_skill", "opensky_local", "whatsapp_send"):
        check_fn = "launch_target" if parsed["kind"] == "open_target" else "type"
        flagged, _ = _requires_strict_policy_confirmation(
            check_fn,
            {"text": parsed.get("text", ""), "intent": goal},
            goal=goal,
        )
        if flagged:
            return None

    if parsed["kind"] == "os_skill":
        used_model = str(parsed["os_skill"].get("routed_by") or "win32-os-skill")
    elif parsed["kind"] == "opensky_local":
        used_model = "opensky-local"
    else:
        used_model = "win32-fast-path"
    kind = parsed["kind"]

    async def _record_step(
        step_idx: int,
        action_name: str,
        args_payload: dict[str, Any],
        intent_str: str,
        latency_ms: int,
        *,
        norm_x: int | None = None,
        norm_y: int | None = None,
        actual_x: int | None = None,
        actual_y: int | None = None,
        grounding_note: str = "",
    ) -> None:
        frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
        fname = f"{session_id}_{step_idx}.png"
        fpath = SKYDIVE_FRAMES_DIR / fname
        await asyncio.to_thread(fpath.write_bytes, frame.png_bytes)
        emitted = await asyncio.to_thread(
            _persist_skydive_step_record,
            session_id=session_id,
            step_index=step_idx,
            phase="act",
            action_name=action_name,
            norm_x=norm_x,
            norm_y=norm_y,
            actual_x=actual_x,
            actual_y=actual_y,
            args_payload=args_payload,
            intent=intent_str,
            thought_text="Skydive v2.0 zero-turn OS fast-path.",
            safety_decision={},
            safety_status="allowed",
            grounding_note=grounding_note,
            frame_sha256=frame.sha256,
            frame_url=f"/api/skydive/frames/{fname}",
            latency_ms=latency_ms,
            used_model=used_model,
        )
        runtime.emit("step", {"session_id": session_id, "model_used": used_model, "step": emitted})

    if kind == "open_target":
        target = parsed["target"]
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE v2 · Launching {target['name']} · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=10000,
            )
        fg_now = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        wins_now = await asyncio.to_thread(list_open_windows_sync, 12)
        open_hwnd, open_title = _find_open_hwnd_for_target(target, fg_now, wins_now)
        if open_hwnd:
            launch_res = await asyncio.to_thread(skydive_win32.window_show_command, "focus", open_hwnd)
            verified_title: str | None = open_title
        else:
            launch_res = await asyncio.to_thread(skydive_win32.launch_target, target["launch"])
            verified_title = None
            for idx in range(12):
                if await _async_abortable_sleep(runtime, 0.07):
                    break
                fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
                wins = await asyncio.to_thread(list_open_windows_sync, 8) if (idx % 3 == 2) else []
                verified_title = _window_matches_target(target, fg, wins)
                if verified_title:
                    break

        latency_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "launch_target",
            {
                "target": target["launch"],
                "name": target["name"],
                "kind": target["kind"],
                "verified_window": verified_title or "",
                **launch_res,
            },
            f"Launch {target['name']} ({target['launch']})",
            latency_ms,
        )
        summary = (
            f"Opened {target['name']} directly ({verified_title})."
            if verified_title
            else f"Launched {target['name']} ({target['launch']})."
        )
        return {"used_model": used_model, "step_count": 1, "final_summary": summary}

    if kind == "browser_search":
        browser_name = str(parsed["browser_name"])
        browser_launch = str(parsed["browser_launch"])
        url = str(parsed["url"])
        q_label = str(parsed["query"])
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE · Searching in {browser_name} · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=8000,
            )
        if not browser_launch:
            wins_open = await asyncio.to_thread(list_open_windows_sync, 12)
            for w in wins_open:
                p_low = str(w.get("process") or "").lower()
                t_low = str(w.get("title") or "").lower()
                if p_low in _BROWSER_PROC_NAMES and "veritas" not in t_low and "127.0.0.1:5173" not in t_low:
                    browser_launch = p_low
                    browser_name = p_low.removesuffix(".exe").title()
                    break
        launch_res = (
            await asyncio.to_thread(skydive_win32.launch_target, browser_launch, url)
            if browser_launch
            else await asyncio.to_thread(skydive_win32.launch_target, url)
        )
        await _async_abortable_sleep(runtime, 0.20)
        fg_after = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        fg_title = str(fg_after.get("title") or "").lower()
        if "veritas" in fg_title or "127.0.0.1:5173" in fg_title:
            wins_after = await asyncio.to_thread(list_open_windows_sync, 8)
            for w in wins_after:
                p_low = str(w.get("process") or "").lower()
                t_low = str(w.get("title") or "").lower()
                if p_low in _BROWSER_PROC_NAMES and "veritas" not in t_low and w.get("hwnd"):
                    await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(w["hwnd"]))
                    break
        latency_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "browser_search",
            {"browser": browser_name, "query": q_label, "url": url, **launch_res},
            f"Open {browser_name} -> {url}",
            latency_ms,
        )
        return {
            "used_model": "win32-browser-fast",
            "step_count": 1,
            "final_summary": f"Opened {browser_name} directly to '{q_label}' ({url}).",
        }

    if kind == "camera_rps":
        t0 = time.perf_counter()
        await _record_step(
            1,
            "camera_rps",
            {"mode": "live_camera_rps"},
            "Open Camera Vision Rock-Paper-Scissors Arena (SHA-256 Zero-Cheat)",
            int((time.perf_counter() - t0) * 1000),
        )
        return {
            "used_model": "camera-rps-commit-reveal",
            "step_count": 1,
            "open_camera_rps": True,
            "final_summary": "Camera Rock-Paper-Scissors Arena opened! Enable your webcam and throw your move — VERITAS pre-commits via SHA-256 so it can never cheat.",
        }

    if kind == "search_clear_x":
        app_q = str(parsed.get("app") or "").strip()
        t0 = time.perf_counter()
        if app_q:
            win = await asyncio.to_thread(skydive_os_skills._find_matching_window, app_q, exclude_veritas=True)
            if win and win.get("hwnd"):
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(win["hwnd"]))
                await _async_abortable_sleep(runtime, 0.08)
        hit = await asyncio.to_thread(skydive_grounding.find_search_clear_x_sync, screen_w, screen_h)
        if hit is not None:
            px = denormalize_x(hit["norm_x"], screen_w)
            py = denormalize_y(hit["norm_y"], screen_h)
            runtime.last_agent_cursor = (px, py)
            await asyncio.to_thread(skydive_win32.click_mouse, px, py, "left", 1, 0.0)
            await _async_abortable_sleep(runtime, 0.14)
            step_ms = int((time.perf_counter() - t0) * 1000)
            await _record_step(
                1,
                "click",
                {"target": hit["name"], "source": hit["source"], "x": hit["norm_x"], "y": hit["norm_y"]},
                f"Click search clear 'X' ({hit['name']})",
                step_ms,
                norm_x=hit["norm_x"],
                norm_y=hit["norm_y"],
                actual_x=px,
                actual_y=py,
            )
            return {
                "used_model": "screen-first-uia",
                "step_count": 1,
                "final_summary": f"Clicked '{hit['name']}' at ({px}, {py}) cleanly.",
            }
        return None

    if kind == "app_pack":
        pack = parsed["pack"]
        pact = parsed["pack_action"]
        pkind = str(pact.get("kind") or "").lower()
        t0 = time.perf_counter()
        focus_app = str(pact.get("focus_app") or "").strip()
        if focus_app:
            win = await asyncio.to_thread(skydive_os_skills._find_matching_window, focus_app, exclude_veritas=True)
            if win and win.get("hwnd"):
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(win["hwnd"]))
                await _async_abortable_sleep(runtime, 0.06)
        if pkind == "launch":
            tgt = resolve_app_or_folder_target(str(pact.get("target") or pack["name"]))
            if tgt is None:
                return None
            await asyncio.to_thread(skydive_win32.launch_target, tgt["launch"])
            summary = f"Launched {tgt['name']} via {pack['name']} App Pack."
        elif pkind == "url":
            url = str(pact.get("url") or "").strip()
            if not url:
                return None
            await asyncio.to_thread(skydive_win32.launch_target, url)
            summary = f"Opened {url} via {pack['name']} App Pack."
        elif pkind == "hotkey":
            keys = [_normalize_win_key(str(k)) for k in (pact.get("keys") or [])]
            if not keys:
                return None
            await asyncio.to_thread(skydive_win32.send_hotkey, keys)
            summary = f"Ran {pact.get('label', 'hotkey')} ({'+'.join(keys)}) in {pack['name']}."
        elif pkind == "press_key":
            key = _normalize_win_key(str(pact.get("key") or ""))
            if not key:
                return None
            await asyncio.to_thread(skydive_win32.press_key, key)
            summary = f"Pressed {key} ({pact.get('label', pack['name'])})."
        else:
            return None
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(1, f"app_pack_{pkind}", {"pack": pack["id"], "action": pact}, summary, step_ms)
        return {"used_model": f"app-pack/{pack['id']}", "step_count": 1, "final_summary": summary}

    if kind == "screen_click":
        target_text = str(parsed["target_text"]).strip()
        app_hint = str(parsed.get("app_hint") or "").strip()
        action_verb = str(parsed.get("action_verb") or "click").strip()
        mouse_btn = str(parsed.get("button") or "left")
        mouse_clicks = int(parsed.get("clicks") or 1)
        t0 = time.perf_counter()
        if app_hint:
            win = await asyncio.to_thread(
                skydive_os_skills._find_matching_window,
                app_hint,
                exclude_veritas=("veritas" not in app_hint.lower() and "skydive" not in app_hint.lower()),
            )
            if win and win.get("hwnd"):
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(win["hwnd"]))
                await _async_abortable_sleep(runtime, 0.08)

        pre_frame = await asyncio.to_thread(capture_desktop_frame, 1920, 1080, True)
        hit = await asyncio.to_thread(
            skydive_grounding.find_screen_target_sync,
            target_text,
            pre_frame.png_bytes,
            screen_w,
            screen_h,
            allow_taskbar=("taskbar" in target_text.lower()),
            prefer_exact_button=(action_verb in ("follow", "subscribe", "press", "click", "tap", "hit", "cancel", "select")),
        )
        # If VERITAS was covering a background popup and nothing matched on top, bring top background window forward and rescan
        if hit is None and not app_hint:
            bg_win = await asyncio.to_thread(skydive_os_skills._pick_non_veritas_foreground_or_browser)
            if bg_win and bg_win.get("hwnd"):
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(bg_win["hwnd"]))
                await _async_abortable_sleep(runtime, 0.10)
                pre_frame = await asyncio.to_thread(capture_desktop_frame, 1920, 1080, True)
                hit = await asyncio.to_thread(
                    skydive_grounding.find_screen_target_sync,
                    target_text,
                    pre_frame.png_bytes,
                    screen_w,
                    screen_h,
                    allow_taskbar=False,
                    prefer_exact_button=True,
                )
        if hit is not None:
            px = denormalize_x(hit["norm_x"], screen_w)
            py = denormalize_y(hit["norm_y"], screen_h)
            runtime.last_agent_cursor = (px, py)
            await asyncio.to_thread(skydive_win32.click_mouse, px, py, mouse_btn, mouse_clicks, 0.0)
            await _async_abortable_sleep(runtime, 0.18)
            post_frame = await asyncio.to_thread(capture_desktop_frame, 1920, 1080, False)
            changed = post_frame.sha256 != pre_frame.sha256
            if not changed and mouse_btn == "left":
                # Retry click once carefully before concluding no visual change (first click may just have focused window)
                await asyncio.to_thread(skydive_win32.click_mouse, px, py, mouse_btn, mouse_clicks, 0.0)
                await _async_abortable_sleep(runtime, 0.18)
                post_frame = await asyncio.to_thread(capture_desktop_frame, 1920, 1080, False)
                changed = post_frame.sha256 != pre_frame.sha256
            step_ms = int((time.perf_counter() - t0) * 1000)
            step_action = "right_click" if mouse_btn == "right" else ("double_click" if mouse_clicks == 2 else "click")
            await _record_step(
                1,
                step_action,
                {
                    "query": target_text,
                    "matched": hit["name"],
                    "source": hit["source"],
                    "score": hit["score"],
                    "verified_change": changed,
                },
                f"Screen-First {step_action} '{hit['name']}'",
                step_ms,
                norm_x=hit["norm_x"],
                norm_y=hit["norm_y"],
                actual_x=px,
                actual_y=py,
            )
            if not changed:
                return {
                    "used_model": f"screen-first-{hit['source']}",
                    "step_count": 1,
                    "final_summary": (
                        f"Clicked '{hit['name']}' ({step_action}) at ({px}, {py}), but the screen did not visibly change — "
                        "check if the window or dialog responded."
                    ),
                }
            return {
                "used_model": f"screen-first-{hit['source']}",
                "step_count": 1,
                "final_summary": f"Executed {step_action} on '{hit['name']}' (verified screen update cleanly).",
            }
        return None

    if kind == "opensky_local":
        cmd = parsed["opensky"]
        act_name = str(cmd["action"])
        t0 = time.perf_counter()

        def _exec_opensky_local_sync() -> dict[str, Any]:
            if act_name == "scroll":
                direction = str(cmd.get("direction") or "down")
                mag = int(cmd.get("magnitude") or 540)
                skydive_win32.scroll_mouse(None, None, direction, magnitude=mag, smooth=True, duration=0.16, abort_flag=runtime.abort_flag)
                return {"action": "scroll", "direction": direction, "magnitude": mag}
            if act_name == "hotkey":
                keys = list(cmd.get("keys") or [])
                skydive_win32.send_hotkey(keys)
                return {"action": "hotkey", "keys": keys}
            if act_name == "press":
                keys = list(cmd.get("keys") or [])
                skydive_win32.press_key(keys[0])
                return {"action": "press_key", "key": keys[0]}
            if act_name == "click":
                skydive_win32.click_mouse(None, None, button=str(cmd.get("button") or "left"), clicks=int(cmd.get("clicks") or 1), duration=0.0)
                return {"action": "click", "button": cmd.get("button", "left"), "clicks": cmd.get("clicks", 1)}
            return {"action": act_name}

        res_local = await asyncio.to_thread(_exec_opensky_local_sync)
        step_ms = int((time.perf_counter() - t0) * 1000)
        summary = str(cmd.get("summary") or "Executed OpenSky local command.")
        await _record_step(1, str(res_local.get("action") or act_name), res_local, summary, step_ms)
        return {"used_model": used_model, "step_count": 1, "final_summary": summary}

    async def _focus_or_launch_whatsapp(wa_target: dict[str, Any]) -> int | None:
        fg_now = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        if "whatsapp" in str(fg_now.get("title") or "").lower() or "whatsapp" in str(fg_now.get("process_name") or "").lower():
            return int(fg_now.get("hwnd") or 0)
        wins = await asyncio.to_thread(list_open_windows_sync, 12)
        wa_hwnd_found = 0
        for w in wins:
            t_low = str(w.get("title") or "").lower()
            p_low = str(w.get("process") or "").lower()
            if ("whatsapp" in t_low or "whatsapp" in p_low) and "veritas" not in t_low:
                wa_hwnd_found = int(w.get("hwnd") or 0)
                break
        if wa_hwnd_found:
            await asyncio.to_thread(skydive_win32.window_show_command, "focus", wa_hwnd_found)
            await _async_abortable_sleep(runtime, 0.10)
        else:
            await asyncio.to_thread(skydive_win32.launch_target, wa_target["launch"])
            for _ in range(18):
                if await _async_abortable_sleep(runtime, 0.08):
                    break
                fg_poll = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
                if "whatsapp" in str(fg_poll.get("title") or "").lower() or "whatsapp" in str(fg_poll.get("process_name") or "").lower():
                    wa_hwnd_found = int(fg_poll.get("hwnd") or 0)
                    break
        fg_final = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        if runtime.abort_flag.is_set() or (
            "whatsapp" not in str(fg_final.get("title") or "").lower()
            and "whatsapp" not in str(fg_final.get("process_name") or "").lower()
        ):
            return None
        return int(fg_final.get("hwnd") or wa_hwnd_found or 0)

    async def _click_uia_item(item: dict[str, Any]) -> tuple[int, int]:
        px = denormalize_x(int(item["norm_x"]), screen_w)
        py = denormalize_y(int(item["norm_y"]), screen_h)
        runtime.last_agent_cursor = (px, py)
        await asyncio.to_thread(skydive_win32.click_mouse, px, py, "left", 1, 0.0)
        return px, py

    if kind == "whatsapp_mic":
        target = parsed["target"]
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE · Activating Voice Mic in {target['name']} · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=8000,
            )
        if await _focus_or_launch_whatsapp(target) is None:
            return None
        uia_mic = await asyncio.to_thread(capture_uia_controls_sync, 72, 0.7)
        mic_btn, send_btn = _find_whatsapp_mic_button(uia_mic)
        if mic_btn is not None:
            px, py = await _click_uia_item(mic_btn)
            await _async_abortable_sleep(runtime, 0.08)
            total_ms = int((time.perf_counter() - t0) * 1000)
            await _record_step(
                1,
                "whatsapp_mic",
                {"app": target["name"], "button": mic_btn["name"], "x": mic_btn["norm_x"], "y": mic_btn["norm_y"], "px": px, "py": py},
                f"Click '{mic_btn['name']}' mic button in {target['name']}",
                total_ms,
            )
            return {
                "used_model": "opensky-win32-fast",
                "step_count": 1,
                "final_summary": f"Turned on '{mic_btn['name']}' in {target['name']} cleanly.",
            }
        if send_btn is not None:
            total_ms = int((time.perf_counter() - t0) * 1000)
            msg_warn = (
                f"{target['name']} is showing the 'Send' button instead of 'Voice message' because the compose box has draft text."
            )
            await _record_step(1, "whatsapp_mic_blocked", {"app": target["name"], "reason": "draft_text_present"}, msg_warn, total_ms)
            return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": msg_warn}
        if _has_whatsapp_uia_surface(uia_mic):
            total_ms = int((time.perf_counter() - t0) * 1000)
            msg_no_chat = f"{target['name']} has no active chat open — open a chat first to activate the Voice message mic."
            await _record_step(1, "whatsapp_mic_blocked", {"app": target["name"], "reason": "no_active_chat"}, msg_no_chat, total_ms)
            return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": msg_no_chat}
        return None

    if kind == "whatsapp_confirm":
        action = str(parsed.get("action") or "send")
        draft = get_pending_whatsapp_draft()
        t0 = time.perf_counter()

        if draft is None and action == "send":
            wa_fallback_win = await asyncio.to_thread(skydive_os_skills._find_matching_window, "whatsapp", exclude_veritas=True)
            if wa_fallback_win and wa_fallback_win.get("hwnd"):
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(wa_fallback_win["hwnd"]))
                await _async_abortable_sleep(runtime, 0.06)
                uia_live = await asyncio.to_thread(capture_uia_controls_sync, 56, 0.45)
                _, live_send_btn = _find_whatsapp_mic_button(uia_live)
                live_comp = _find_whatsapp_compose_edit(uia_live)
                live_rec = _whatsapp_active_recipient(uia_live) or "active chat"
                if live_send_btn is not None:
                    pre_live = await asyncio.to_thread(capture_desktop_frame, 640, 360, False)
                    await _click_uia_item(live_send_btn)
                    await _async_abortable_sleep(runtime, 0.20)
                    post_live = await asyncio.to_thread(capture_desktop_frame, 640, 360, False)
                    uia_after_live = await asyncio.to_thread(capture_uia_controls_sync, 40, 0.35)
                    _, still_send = _find_whatsapp_mic_button(uia_after_live)
                    verified_sent = (still_send is None) or (post_live.sha256 != pre_live.sha256)
                    total_ms = int((time.perf_counter() - t0) * 1000)
                    summary_txt = (
                        f"Confirmed and clicked Send in WhatsApp Beta for {live_rec}."
                        if verified_sent
                        else f"Clicked Send in WhatsApp Beta for {live_rec}, but no visual change occurred (check if a popup or empty field blocked delivery)."
                    )
                    await _record_step(1, "whatsapp_confirm_send", {"recipient": live_rec, "verified_sent": verified_sent}, summary_txt, total_ms)
                    return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": summary_txt}
                if live_comp is not None:
                    summary_empty = f"No drafted message or Send button active in WhatsApp Beta ({live_rec}) — dictate or type a message first."
                    await _record_step(1, "whatsapp_confirm_empty", {"recipient": live_rec}, summary_empty, int((time.perf_counter() - t0) * 1000))
                    return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": summary_empty}

        if draft is None:
            await _record_step(
                1,
                "whatsapp_confirm_empty",
                {"action": action},
                "No pending WhatsApp draft to confirm or cancel.",
                int((time.perf_counter() - t0) * 1000),
            )
            return {
                "used_model": "opensky-win32-fast",
                "step_count": 1,
                "final_summary": "No pending WhatsApp draft is waiting right now.",
            }

        target = draft["target"] or resolve_app_or_folder_target("whatsapp beta") or resolve_app_or_folder_target("whatsapp") or {"name": "WhatsApp Beta", "launch": ""}
        recipient = draft["recipient"] or draft["contact"]
        allow_self = _is_self_contact_query(draft["contact"])
        draft_hwnd = int(draft.get("hwnd") or 0)
        if draft_hwnd:
            await asyncio.to_thread(skydive_win32.window_show_command, "focus", draft_hwnd)
            await _async_abortable_sleep(runtime, 0.04)
        else:
            if await _focus_or_launch_whatsapp(target) is None:
                return None

        if action == "cancel":
            uia_cancel = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.35)
            comp = _find_whatsapp_compose_edit(uia_cancel)
            if comp is not None and not comp.get("focused"):
                await _click_uia_item(comp)
                await _async_abortable_sleep(runtime, 0.04)
            await asyncio.to_thread(skydive_win32.send_hotkey, ["ctrl", "a"])
            await asyncio.to_thread(skydive_win32.press_key, "backspace")
            clear_pending_whatsapp_draft()
            total_ms = int((time.perf_counter() - t0) * 1000)
            await _record_step(
                1,
                "whatsapp_draft_cancelled",
                {"recipient": recipient, "message": draft["message"]},
                f"Cancelled and cleared draft for {recipient}",
                total_ms,
            )
            return {
                "used_model": "opensky-win32-fast",
                "step_count": 1,
                "final_summary": f"Cancelled and cleared draft '{draft['message']}' for {recipient}. Nothing was sent.",
            }

        uia_confirm = await asyncio.to_thread(capture_uia_controls_sync, 56, 0.4)
        rec_now = _whatsapp_active_recipient(uia_confirm)
        if rec_now and not _whatsapp_name_matches(rec_now, recipient, allow_self=allow_self):
            total_ms = int((time.perf_counter() - t0) * 1000)
            refuse_msg = (
                f"Aborted confirm before sending: WhatsApp Beta switched to '{rec_now}' instead of '{recipient}'."
            )
            await _record_step(
                1,
                "blocked_wrong_recipient",
                {"expected": recipient, "active_recipient": rec_now, "status": "blocked_wrong_recipient"},
                refuse_msg,
                total_ms,
            )
            return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": refuse_msg}

        pre_send_frame = await asyncio.to_thread(capture_desktop_frame, 640, 360, False)
        _, send_btn = _find_whatsapp_mic_button(uia_confirm)
        if send_btn is not None:
            await _click_uia_item(send_btn)
        else:
            comp = _find_whatsapp_compose_edit(uia_confirm)
            if comp is not None:
                if not comp.get("focused"):
                    await _click_uia_item(comp)
                    await _async_abortable_sleep(runtime, 0.05)
                await asyncio.to_thread(skydive_win32.press_key, "enter")
            else:
                await asyncio.to_thread(skydive_win32.press_key, "enter")

        await _async_abortable_sleep(runtime, 0.20)
        post_send_frame = await asyncio.to_thread(capture_desktop_frame, 640, 360, False)
        uia_after = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.35)
        _, send_btn_after = _find_whatsapp_mic_button(uia_after)
        verified_sent = (send_btn_after is None) or (post_send_frame.sha256 != pre_send_frame.sha256)
        if not verified_sent and send_btn_after is not None:
            await _click_uia_item(send_btn_after)
            await _async_abortable_sleep(runtime, 0.20)
            post_send_frame2 = await asyncio.to_thread(capture_desktop_frame, 640, 360, False)
            uia_after2 = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.35)
            _, send_btn_after2 = _find_whatsapp_mic_button(uia_after2)
            verified_sent = (send_btn_after2 is None) or (post_send_frame2.sha256 != pre_send_frame.sha256)

        total_ms = int((time.perf_counter() - t0) * 1000)
        if not verified_sent:
            warn_msg = (
                f"Tried sending '{draft['message']}' to {rec_now or recipient}, "
                "but WhatsApp Beta did not confirm delivery (no active compose/send change detected — check for popups)."
            )
            await _record_step(
                1,
                "whatsapp_send_unverified",
                {"recipient": rec_now or recipient, "message": draft["message"], "verified_sent": False},
                warn_msg,
                total_ms,
            )
            return {
                "used_model": "opensky-win32-fast",
                "step_count": 1,
                "awaiting_confirm": True,
                "draft": get_pending_whatsapp_draft(),
                "final_summary": warn_msg,
            }

        clear_pending_whatsapp_draft()
        await _record_step(
            1,
            "whatsapp_confirm_send",
            {"recipient": rec_now or recipient, "message": draft["message"], "verified_sent": True},
            f"Confirmed and sent '{draft['message']}' to {rec_now or recipient}",
            total_ms,
        )
        return {
            "used_model": "opensky-win32-fast",
            "step_count": 1,
            "final_summary": f"Confirmed and sent '{draft['message']}' to {rec_now or recipient} cleanly.",
        }

    if kind == "whatsapp_type_active":
        target = parsed["target"]
        message = str(parsed["message"]).strip()
        t0 = time.perf_counter()
        wa_hwnd = await _focus_or_launch_whatsapp(target)
        if wa_hwnd is None:
            return None
        uia_type = await asyncio.to_thread(capture_uia_controls_sync, 72, 0.65)
        comp = _find_whatsapp_compose_edit(uia_type)
        if comp is None:
            total_ms = int((time.perf_counter() - t0) * 1000)
            warn_msg = (
                f"{target['name']} has no active 'Type a message' input box right now "
                "(a warning popup may need dismissing or no chat is selected)."
            )
            await _record_step(1, "whatsapp_type_blocked", {"app": target["name"], "message": message}, warn_msg, total_ms)
            return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": warn_msg}
        if not comp.get("focused"):
            await _click_uia_item(comp)
            await _async_abortable_sleep(runtime, 0.06)
        typed_res = await asyncio.to_thread(
            skydive_win32.send_unicode_text,
            message,
            press_enter=False,
            clear_before=True,
        )
        await _async_abortable_sleep(runtime, 0.06)
        rec_name = _whatsapp_active_recipient(uia_type) or "active chat"
        set_pending_whatsapp_draft(
            {
                "contact": rec_name,
                "recipient": rec_name,
                "message": message,
                "target": target,
                "hwnd": wa_hwnd,
            }
        )
        total_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "whatsapp_draft",
            {"contact": rec_name, "message": message, "awaiting_confirm": True, **typed_res},
            f"Drafted '{message}' for {rec_name} in {target['name']} (awaiting confirmation)",
            total_ms,
        )
        return {
            "used_model": "opensky-win32-fast",
            "step_count": 1,
            "awaiting_confirm": True,
            "draft": get_pending_whatsapp_draft(),
            "final_summary": (
                f"Drafted '{message}' for {rec_name} in {target['name']} (NOT sent yet). "
                "Say 'confirm' to send immediately, or cancel/edit."
            ),
        }

    if kind == "whatsapp_send":
        target = parsed["target"]
        contact = _normalize_whatsapp_contact(str(parsed["contact"])) or str(parsed["contact"]).strip()
        message = str(parsed["message"]).strip()
        allow_self = _is_self_contact_query(contact)
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE · {('Drafting for' if message else 'Opening')} {contact} in {target['name']} · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=10000,
            )

        # 1. Focus open WhatsApp window or launch WhatsApp Beta cleanly
        wa_hwnd = await _focus_or_launch_whatsapp(target)
        if wa_hwnd is None:
            return None

        # 2. UIA-verified chat lookup & selection (prevents typing into wrong/self chat!)
        uia1 = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.28)
        active_now = _whatsapp_active_recipient(uia1)
        already_in_chat = bool(active_now and _whatsapp_name_matches(active_now, contact, allow_self=allow_self))

        if not already_in_chat:
            direct_row = _match_whatsapp_uia_row(uia1, contact)
            if direct_row is not None:
                await _click_uia_item(direct_row)
                await _async_abortable_sleep(runtime, 0.12)
            else:
                search_box = _find_whatsapp_search_edit(uia1)
                if search_box is not None:
                    await _click_uia_item(search_box)
                    await _async_abortable_sleep(runtime, 0.06)
                else:
                    await asyncio.to_thread(skydive_win32.send_hotkey, ["ctrl", "f"])
                    await _async_abortable_sleep(runtime, 0.04)

                await asyncio.to_thread(skydive_win32.send_unicode_text, contact, press_enter=False, clear_before=True)
                await _async_abortable_sleep(runtime, 0.18)

                if runtime.abort_flag.is_set():
                    return None

                uia2 = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.28)
                hit_row = _match_whatsapp_uia_row(uia2, contact)
                if hit_row is not None:
                    await _click_uia_item(hit_row)
                    await _async_abortable_sleep(runtime, 0.12)
                else:
                    # Do not press Enter blindly: a wrong suggestion can select the wrong chat.
                    # Verification below will ask the user to confirm the exact recipient.
                    pass

        if runtime.abort_flag.is_set():
            return None

        # 3. Verify active chat header/compose recipient before returning or typing
        uia3 = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.28)
        verified_rec = _whatsapp_active_recipient(uia3)
        if verified_rec and not _whatsapp_name_matches(verified_rec, contact, allow_self=allow_self):
            retry_row = _match_whatsapp_uia_row(uia3, contact)
            if retry_row is not None:
                await _click_uia_item(retry_row)
                await _async_abortable_sleep(runtime, 0.12)
                uia3 = await asyncio.to_thread(capture_uia_controls_sync, 48, 0.28)
                verified_rec = _whatsapp_active_recipient(uia3)

        if not message:
            total_ms = int((time.perf_counter() - t0) * 1000)
            if verified_rec and not _whatsapp_name_matches(verified_rec, contact, allow_self=allow_self):
                warn_summary = (
                    f"Opened {target['name']} and searched '{contact}', but active chat remained '{verified_rec}' — please verify the contact name."
                )
                await _record_step(
                    1,
                    "whatsapp_open_chat_unconfirmed",
                    {"contact": contact, "active_recipient": verified_rec, "app": target["name"]},
                    warn_summary,
                    total_ms,
                )
                return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": warn_summary}

            await _record_step(
                1,
                "whatsapp_open_chat",
                {"contact": contact, "active_recipient": verified_rec, "app": target["name"]},
                f"Open {target['name']} and switch to chat with {contact}",
                total_ms,
            )
            return {
                "used_model": "opensky-win32-fast",
                "step_count": 1,
                "final_summary": f"Opened {target['name']} and switched to {verified_rec or contact} cleanly.",
            }

        if verified_rec and not _whatsapp_name_matches(verified_rec, contact, allow_self=allow_self):
            total_ms = int((time.perf_counter() - t0) * 1000)
            refuse_msg = (
                f"Aborted before sending: WhatsApp Beta is currently open on '{verified_rec}' instead of '{contact}'."
            )
            await _record_step(
                1,
                "blocked_wrong_recipient",
                {"contact": contact, "active_recipient": verified_rec, "message": message, "status": "blocked_wrong_recipient"},
                refuse_msg,
                total_ms,
            )
            return {
                "used_model": "opensky-win32-fast",
                "step_count": 1,
                "final_summary": refuse_msg,
            }

        compose_box = _find_whatsapp_compose_edit(uia3)
        if compose_box is not None and not compose_box.get("focused"):
            await _click_uia_item(compose_box)
            await _async_abortable_sleep(runtime, 0.06)

        typed_res = await asyncio.to_thread(
            skydive_win32.send_unicode_text,
            message,
            press_enter=False,
            clear_before=True,
        )
        await _async_abortable_sleep(runtime, 0.06)
        recipient_name = verified_rec or contact
        set_pending_whatsapp_draft(
            {
                "contact": contact,
                "recipient": recipient_name,
                "message": message,
                "target": target,
                "hwnd": wa_hwnd,
            }
        )
        total_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "whatsapp_draft",
            {"contact": recipient_name, "message": message, "awaiting_confirm": True, **typed_res},
            f"Drafted '{message}' for {recipient_name} in {target['name']} (awaiting confirmation)",
            total_ms,
        )
        return {
            "used_model": "opensky-win32-fast",
            "step_count": 1,
            "awaiting_confirm": True,
            "draft": get_pending_whatsapp_draft(),
            "final_summary": (
                f"Drafted '{message}' for {recipient_name} in {target['name']} (NOT sent yet). "
                "Say 'confirm' to send immediately, or say cancel/edit."
            ),
        }

    if kind == "os_skill":
        os_skill = parsed["os_skill"]
        t0 = time.perf_counter()
        cap_w, cap_h = (1920, 1080) if os_skill.get("skill") == "screenshot" else (960, 960)
        res = await asyncio.to_thread(
            skydive_os_skills.execute_os_skill_sync,
            os_skill,
            capture_png_fn=lambda: capture_desktop_frame(cap_w, cap_h, True).png_bytes,
        )
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            str(res.get("action") or os_skill["skill"]),
            {"skill": os_skill["skill"], **res},
            str(res.get("summary") or f"Execute {os_skill['skill']}"),
            step_ms,
        )
        return {
            "used_model": used_model,
            "step_count": 1,
            "final_summary": str(res.get("summary") or "Executed Windows OS command."),
        }

    if kind == "calc_compute":
        target = parsed["target"]
        expr = str(parsed["expr"])
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE v2.5 · Computing {expr} in Calculator · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=10000,
            )
        launch_res = await asyncio.to_thread(skydive_win32.launch_target, target["launch"])
        verified_title = None
        for _ in range(16):
            if await _async_abortable_sleep(runtime, 0.15):
                break
            fg_info = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            wins = await asyncio.to_thread(list_open_windows_sync, 10)
            verified_title = _window_matches_target(target, fg_info, wins)
            if verified_title:
                for w in wins:
                    if w.get("hwnd") and ("calc" in str(w.get("title") or "").lower() or "calc" in str(w.get("process") or "").lower()):
                        await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(w["hwnd"]))
                        break
                break
        await _async_abortable_sleep(runtime, 0.28)
        step1_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "launch_target",
            {"target": target["launch"], "name": target["name"], "verified_window": verified_title or "", **launch_res},
            f"Launch {target['name']} ({target['launch']})",
            step1_ms,
        )
        if runtime.abort_flag.is_set():
            return {"used_model": used_model, "step_count": 1, "final_summary": "Aborted before calculation."}

        t1 = time.perf_counter()
        typed_res = await asyncio.to_thread(skydive_win32.send_unicode_text, expr, press_enter=True, clear_before=False)
        await _async_abortable_sleep(runtime, 0.25)
        step2_ms = int((time.perf_counter() - t1) * 1000)
        await _record_step(
            2,
            "type",
            {"text": expr, "press_enter": True, **typed_res},
            f"Compute '{expr}' inside {target['name']}",
            step2_ms,
        )
        return {
            "used_model": used_model,
            "step_count": 2,
            "final_summary": f"Opened Windows Calculator and computed {expr} cleanly.",
        }

    if kind == "open_and_type":
        target = parsed["target"]
        text_to_type = str(parsed["text"])
        press_enter = bool(parsed["press_enter"])

        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE v2 · Launching {target['name']} · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=12000,
            )
        wants_focus_existing = bool(re.search(r"\b(?:focus|switch\s+to|active|current)\b", goal, re.IGNORECASE))
        open_hwnd = int(target.get("hwnd") or 0)
        open_title = str(target.get("name") or "") if open_hwnd else ""
        if not open_hwnd and wants_focus_existing:
            fg_now = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            wins_now = await asyncio.to_thread(list_open_windows_sync, 12)
            open_hwnd, open_title = _find_open_hwnd_for_target(target, fg_now, wins_now)
        if open_hwnd:
            launch_res = await asyncio.to_thread(skydive_win32.window_show_command, "focus", open_hwnd)
            verified_title: str | None = open_title
            fg_info: dict[str, Any] = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        else:
            launch_res = await asyncio.to_thread(skydive_win32.launch_target, target["launch"])
            verified_title = None
            fg_info = {}
            for _ in range(16):
                if await _async_abortable_sleep(runtime, 0.07):
                    break
                fg_info = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
                verified_title = _window_matches_target(target, fg_info, [])
                if verified_title:
                    break

        if not runtime.abort_flag.is_set() and not open_hwnd:
            await _async_abortable_sleep(runtime, 0.22)

        focus_x: int | None = None
        focus_y: int | None = None
        focus_nx: int | None = None
        focus_ny: int | None = None
        if not runtime.abort_flag.is_set():
            uia = await asyncio.to_thread(capture_uia_controls_sync, 12, 0.45)
            fg_editable = [c for c in uia if c.get("source") == "foreground" and c.get("editable")]
            has_focused_edit = any(c.get("focused") for c in fg_editable)
            if not has_focused_edit:
                if fg_editable:
                    c0 = fg_editable[0]
                    focus_nx, focus_ny = int(c0["norm_x"]), int(c0["norm_y"])
                    focus_x = denormalize_x(focus_nx, screen_w)
                    focus_y = denormalize_y(focus_ny, screen_h)
                    await asyncio.to_thread(skydive_win32.click_mouse, focus_x, focus_y, "left", 1, 0.0)
                    runtime.last_agent_cursor = _get_physical_cursor_pos()
                    await _async_abortable_sleep(runtime, 0.14)
                elif "notepad" in str(fg_info.get("process_name") or "").lower():
                    rect = fg_info.get("rect") or {}
                    cx = (int(rect.get("left", 0)) + int(rect.get("right", 0))) // 2
                    cy = min(int(rect.get("bottom", 400)) - 60, int(rect.get("top", 100)) + 180)
                    if cx > 10 and cy > 10:
                        focus_x, focus_y = cx, cy
                        await asyncio.to_thread(skydive_win32.click_mouse, cx, cy, "left", 1, 0.0)
                        runtime.last_agent_cursor = _get_physical_cursor_pos()
                        await _async_abortable_sleep(runtime, 0.14)

        step1_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "launch_target",
            {
                "target": target["launch"],
                "name": target["name"],
                "verified_window": verified_title or "",
                **launch_res,
            },
            f"Launch {target['name']} and focus editor",
            step1_ms,
            norm_x=focus_nx,
            norm_y=focus_ny,
            actual_x=focus_x,
            actual_y=focus_y,
        )

        if runtime.abort_flag.is_set():
            return {"used_model": used_model, "step_count": 1, "final_summary": "Aborted after launch."}

        t1 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"VERITAS SKYDIVE v2 · Typing into {target['name']} · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=12000,
            )
        grounding_note = ""
        if verify_against_vault:
            with SessionLocal() as db:
                grounding_note = await asyncio.to_thread(_check_vault_grounding, db, text_to_type)

        typed_res = await asyncio.to_thread(
            skydive_win32.send_unicode_text,
            text_to_type,
            press_enter=press_enter,
            clear_before=False,
        )
        await _async_abortable_sleep(runtime, 0.25)
        step2_ms = int((time.perf_counter() - t1) * 1000)
        await _record_step(
            2,
            "type",
            {"text": text_to_type, "press_enter": press_enter, **typed_res},
            f"Type text into {target['name']}",
            step2_ms,
            grounding_note=grounding_note,
        )
        return {
            "used_model": used_model,
            "step_count": 2,
            "final_summary": f"Opened {target['name']} and typed {len(text_to_type)} characters cleanly.",
        }

    if kind == "direct_type":
        text_to_type = str(parsed["text"])
        press_enter = bool(parsed["press_enter"])
        fg_info = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        fg_title = str(fg_info.get("title") or "")
        fg_proc = str(fg_info.get("process_name") or "").lower()
        if _is_veritas_browser_window(fg_title, fg_proc) or fg_proc in _EXCLUDED_PROC_NAMES:
            return None

        uia = await asyncio.to_thread(capture_uia_controls_sync, 16, 0.9)
        fg_ctrls = [c for c in uia if c.get("source") == "foreground"]
        has_active_or_editable = any(c.get("focused") or c.get("editable") for c in fg_ctrls)
        if not fg_info.get("hwnd") or (not fg_title and not has_active_or_editable):
            return None

        if not any(c.get("focused") for c in fg_ctrls) and fg_proc == "notepad.exe":
            ed = [c for c in fg_ctrls if c.get("editable")]
            if ed:
                cx = denormalize_x(ed[0]["norm_x"], screen_w)
                cy = denormalize_y(ed[0]["norm_y"], screen_h)
                await asyncio.to_thread(skydive_win32.click_mouse, cx, cy, "left", 1, 0.0)
                runtime.last_agent_cursor = _get_physical_cursor_pos()
                await _async_abortable_sleep(runtime, 0.10)

        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                "VERITAS SKYDIVE v2 · Typing into active input · ESC x2 ABORT",
                color="#14b8a6",
                visible=True,
                ttl_ms=10000,
            )
        grounding_note = ""
        if verify_against_vault:
            with SessionLocal() as db:
                grounding_note = await asyncio.to_thread(_check_vault_grounding, db, text_to_type)

        typed_res = await asyncio.to_thread(
            skydive_win32.send_unicode_text,
            text_to_type,
            press_enter=press_enter,
            clear_before=False,
        )
        await _async_abortable_sleep(runtime, 0.35 if press_enter else 0.22)
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "type",
            {"text": text_to_type, "press_enter": press_enter, "window": fg_title[:80], **typed_res},
            f"Type text directly into {fg_title[:48] or fg_proc or 'active control'}",
            step_ms,
            grounding_note=grounding_note,
        )
        return {
            "used_model": used_model,
            "step_count": 1,
            "final_summary": f"Typed {len(text_to_type)} characters into {fg_title[:48] or 'active window'}.",
        }

    return None


class _SkydiveAbortedError(RuntimeError):
    """Internal signal raised when a Skydive run is aborted mid-model call."""


def _active_skydive_models(pool: tuple[str, ...]) -> list[str]:
    now = time.monotonic()
    with _skydive_cooldown_lock:
        ready = [m for m in pool if _skydive_model_cooldowns.get(m, 0.0) <= now]
        if ready:
            return ready
        # If every model is cooled down, prefer those with the shortest remaining cooldown
        # and avoid models with long daily quota lockouts (> 120s left) if any shorter option exists.
        non_daily = [m for m in pool if (_skydive_model_cooldowns.get(m, 0.0) - now) <= 120.0]
        return non_daily or list(pool)


def _record_skydive_model_cooldown(model_id: str, exc: Exception) -> None:
    low = f"{type(exc).__name__} {exc}".lower()
    if any(tok in low for tok in ("429", "resource_exhausted", "quota")):
        is_daily = any(
            tok in low
            for tok in ("perday", "per_day", "generaterequestsperday", "daily", "free_tier_requests")
        )
        secs = 900.0 if is_daily else 45.0
    elif any(tok in low for tok in ("404", "not found")):
        secs = 180.0
    elif any(tok in low for tok in ("500", "internal", "502", "504")):
        secs = 60.0
    elif any(tok in low for tok in ("503", "unavailable", "high demand", "overloaded")):
        secs = 25.0
    elif any(tok in low for tok in ("timeout", "timed out", "deadline")):
        secs = 20.0
    else:
        secs = 10.0
    with _skydive_cooldown_lock:
        _skydive_model_cooldowns[model_id] = time.monotonic() + secs


def _is_transient_skydive_error(exc: Exception) -> bool:
    low = f"{type(exc).__name__} {exc}".lower()
    return any(
        tok in low
        for tok in (
            "503",
            "429",
            "500",
            "504",
            "unavailable",
            "high demand",
            "overloaded",
            "resource_exhausted",
            "quota",
            "timeout",
            "timed out",
            "deadline",
            "not found",
            "404",
            "remoteprotocolerror",
            "connecterror",
        )
    )


def _is_retryable_503_spike(exc: Exception) -> bool:
    low = f"{type(exc).__name__} {exc}".lower()
    return any(tok in low for tok in ("503", "unavailable", "high demand", "overloaded"))


def _generate_ollama_vision_step_sync(
    vision_model: str,
    base_url: str,
    png_bytes: bytes,
    goal: str,
    mode: str,
    step_history: list[str],
    grounded_prompt: str = "",
) -> tuple[Any, str]:
    """Offline fallback when local Ollama vision model is pulled and cloud models fail."""
    b64 = base64.b64encode(png_bytes).decode("ascii")
    prompt = skydive_grounding.build_planner_prompt(goal, mode, step_history, grounded_prompt)
    payload = json.dumps(
        {
            "model": vision_model,
            "stream": False,
            "format": "json",
            "think": False,
            "keep_alive": "3m",
            "options": {"temperature": 0.0, "num_predict": 256},
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=35) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = str((data.get("message") or {}).get("content") or "{}").strip()
    parsed = skydive_grounding.extract_json_object(raw)
    return skydive_grounding.action_dict_to_genai_response(parsed, f"ollama/{vision_model}")


def _generate_ollama_uia_step_sync(
    chat_model: str,
    base_url: str,
    grounded_prompt: str,
    goal: str,
    mode: str,
    step_history: list[str],
) -> tuple[Any, str]:
    """100% offline UIA + RapidOCR action planner using local Ollama (e.g. qwen2.5:1.5b)."""
    prompt = skydive_grounding.build_planner_prompt(goal, mode, step_history, grounded_prompt)
    payload = json.dumps(
        {
            "model": chat_model,
            "stream": False,
            "format": "json",
            "think": False,
            "keep_alive": "3m",
            "options": {"temperature": 0.0, "num_predict": 192},
            "messages": [{"role": "user", "content": prompt}],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = str((data.get("message") or {}).get("content") or "{}").strip()
    parsed = skydive_grounding.extract_json_object(raw)
    return skydive_grounding.action_dict_to_genai_response(parsed, f"ollama-uia/{chat_model}")


_groq_cooldown_lock = threading.Lock()
_groq_model_cooldowns: dict[str, float] = {}


def _generate_openai_compat_uia_step_sync(
    api_key: str,
    grounded_prompt: str,
    goal: str,
    mode: str,
    step_history: list[str],
    png_bytes: bytes | None = None,
) -> tuple[Any, str]:
    """Hybrid UIA + RapidOCR failover via Groq (gsk_*) or OpenAI APIs when Gemini ComputerUse fails/429s."""
    from openai import OpenAI

    is_groq = api_key.startswith("gsk_")
    base_url = "https://api.groq.com/openai/v1" if is_groq else None
    all_candidates = (
        ("qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b")
        if is_groq
        else ("gpt-4o-mini", "gpt-4.1-mini")
    )
    now_mono = time.monotonic()
    with _groq_cooldown_lock:
        candidates = [m for m in all_candidates if _groq_model_cooldowns.get(m, 0.0) <= now_mono] or list(all_candidates)

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=7.0, max_retries=0)
    prompt = skydive_grounding.build_planner_prompt(goal, mode, step_history, grounded_prompt)
    last_err: Exception | None = None

    for cand_model in candidates:
        try:
            content: Any = prompt
            if not is_groq and png_bytes:
                b64 = base64.b64encode(png_bytes).decode("ascii")
                content = [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ]
            resp = client.chat.completions.create(
                model=cand_model,
                messages=[{"role": "user", "content": content}],
                response_format={"type": "json_object"},
                temperature=0.0,
                max_tokens=1024,
            )
            raw = str((resp.choices[0].message.content if resp.choices else "") or "{}").strip()
            parsed = skydive_grounding.extract_json_object(raw)
            label = f"groq-uia/{cand_model}" if is_groq else f"openai-uia/{cand_model}"
            return skydive_grounding.action_dict_to_genai_response(parsed, label)
        except Exception as exc:
            last_err = exc
            if is_groq and ("429" in str(exc) or "400" in str(exc)):
                with _groq_cooldown_lock:
                    _groq_model_cooldowns[cand_model] = time.monotonic() + 45.0
            logger.warning("Skydive UIA failover model %s skipped: %s", cand_model, str(exc)[:140])
    raise RuntimeError(f"OpenAI/Groq UIA failover failed: {last_err}")


def _generate_computer_use_step_sync(
    contents: list[Any],
    system_instruction: str,
    speed_tier: str,
    *,
    latest_png_bytes: bytes | None = None,
    goal: str = "",
    mode: str = "act",
    step_history: list[str] | None = None,
    abort_flag: threading.Event | None = None,
) -> tuple[Any, str]:
    """Call Gemini ComputerUse with disabled AFC, then fail over via UIA+RapidOCR (Groq/OpenAI -> Ollama)."""
    from google import genai
    from google.genai import types

    if abort_flag is not None and abort_flag.is_set():
        raise _SkydiveAbortedError("Aborted before model call")

    pool = MODEL_POOLS.get(speed_tier, MODEL_POOLS["fast"])
    last_exc: Exception | None = None
    cached_grounded_prompt: str | None = None

    # Fast-First Groq UIA+OCR planner (~0.7-1.1s vs ~7-17s Gemini Computer Use) for non-slider structured UI turns
    if (
        speed_tier == "fast"
        and goal.strip()
        and latest_png_bytes is not None
        and settings.openai_api_key.strip()
        and not _PIXEL_VISION_GOAL_RE.search(goal)
    ):
        try:
            sw, sh = get_primary_screen_size()
            grounded_fast = skydive_grounding.collect_grounded_screen_elements(
                sw,
                sh,
                image_bytes=latest_png_bytes,
                include_ocr_on_sparse=True,
            )
            cached_grounded_prompt = str(grounded_fast.get("prompt_text") or "")
            if grounded_fast.get("elements"):
                return _generate_openai_compat_uia_step_sync(
                    settings.openai_api_key.strip(),
                    cached_grounded_prompt,
                    goal,
                    mode,
                    step_history or [],
                    png_bytes=latest_png_bytes,
                )
        except Exception as fast_exc:
            logger.warning("Skydive Groq fast-first skipped cleanly: %s", str(fast_exc)[:140])

    if settings.gemini_api_key.strip():
        base_tools = [
            types.Tool(
                computer_use=types.ComputerUse(
                    environment=types.Environment.ENVIRONMENT_DESKTOP,
                    enable_prompt_injection_detection=True,
                )
            )
        ]
        # Skip models currently inside a long daily 429 lockout
        now_ts = time.monotonic()
        active_pool = _active_skydive_models(pool)
        with _skydive_cooldown_lock:
            candidates = [m for m in active_pool if (_skydive_model_cooldowns.get(m, 0.0) - now_ts) < 120.0]
        if not candidates:
            last_exc = RuntimeError("All Gemini Computer Use models are cooling down after quota/internal errors.")

        for model_id in candidates:
            if abort_flag is not None and abort_flag.is_set():
                raise _SkydiveAbortedError("Aborted during model rotation")

            is_hydrogen = "hydrogen" in model_id
            cfg_kwargs: dict[str, Any] = {
                "system_instruction": system_instruction,
                "tools": base_tools,
            }
            if hasattr(types, "AutomaticFunctionCallingConfig"):
                cfg_kwargs["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
            if is_hydrogen and hasattr(types, "ThinkingConfig") and hasattr(types, "ThinkingLevel"):
                cfg_kwargs["thinking_config"] = types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel.HIGH,
                    include_thoughts=True,
                )
            cfg = types.GenerateContentConfig(**cfg_kwargs)
            timeout_ms = 20000 if is_hydrogen else 14000
            client = genai.Client(
                api_key=settings.gemini_api_key.strip(),
                http_options=types.HttpOptions(
                    timeout=timeout_ms,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
            sanitized_contents = _sanitize_contents_for_gemini(contents)
            max_attempts = 2 if model_id in ("gemini-3.5-flash-lite", "gemini-3.5-flash") else 1
            for attempt in range(max_attempts):
                if abort_flag is not None and abort_flag.is_set():
                    raise _SkydiveAbortedError("Aborted before retry")
                try:
                    resp = client.models.generate_content(
                        model=model_id,
                        contents=sanitized_contents,
                        config=cfg,
                    )
                    return resp, model_id
                except Exception as exc:
                    last_exc = exc
                    if "thought_signature" in str(exc).lower():
                        logger.warning("Gemini model %s rejected unsigned history; failing over to Hybrid UIA+OCR.", model_id)
                        break
                    if not _is_transient_skydive_error(exc):
                        raise
                    if attempt + 1 < max_attempts and _is_retryable_503_spike(exc):
                        logger.warning("Skydive brief retry on %s after 503 spike: %s", model_id, str(exc)[:120])
                        if abort_flag is not None:
                            if abort_flag.wait(1.0):
                                raise _SkydiveAbortedError("Aborted during 503 backoff")
                        else:
                            time.sleep(1.0)
                        continue
                    _record_skydive_model_cooldown(model_id, exc)
                    logger.warning("Skydive rotating away from model %s due to: %s", model_id, str(exc)[:140])
                    break
    else:
        last_exc = RuntimeError("GEMINI_API_KEY is not configured in .env")

    if abort_flag is not None and abort_flag.is_set():
        raise _SkydiveAbortedError("Aborted before fallback")

    # Hybrid UIA + RapidOCR grounding bundle shared across cloud & local failovers
    if cached_grounded_prompt is not None:
        grounded_prompt = cached_grounded_prompt
    else:
        sw, sh = get_primary_screen_size()
        grounded = skydive_grounding.collect_grounded_screen_elements(
            sw,
            sh,
            image_bytes=latest_png_bytes,
            include_ocr_on_sparse=True,
        )
        grounded_prompt = str(grounded.get("prompt_text") or "")

    # Tier 2 Failover: Groq / OpenAI UIA + OCR Grounding
    oai_key = settings.openai_api_key.strip()
    if oai_key:
        try:
            logger.info("Failing over to Hybrid UIA+OCR planner (Groq/OpenAI) after Gemini unavailability")
            return _generate_openai_compat_uia_step_sync(
                oai_key,
                grounded_prompt,
                goal,
                mode,
                step_history or [],
                png_bytes=latest_png_bytes,
            )
        except Exception as oai_exc:
            logger.warning("Groq/OpenAI UIA failover failed cleanly: %s", str(oai_exc)[:160])

    # Tier 3 Offline Failover: Local Ollama Vision OR Local Ollama Text+UIA (qwen2.5:1.5b)
    ollama_info = probe_local_ollama()
    if ollama_info["available"]:
        if latest_png_bytes and ollama_info["vision_models"]:
            vmodel = ollama_info["vision_models"][0]
            logger.info("Falling back to local Ollama vision model %s", vmodel)
            return _generate_ollama_vision_step_sync(
                vmodel,
                ollama_info["base_url"],
                latest_png_bytes,
                goal,
                mode,
                step_history or [],
                grounded_prompt=grounded_prompt,
            )
        if ollama_info["chat_models"]:
            cmodel = next((m for m in ollama_info["chat_models"] if "qwen2.5" in m.lower()), ollama_info["chat_models"][0])
            logger.info("Falling back to offline local Ollama UIA+OCR planner %s", cmodel)
            return _generate_ollama_uia_step_sync(
                cmodel,
                ollama_info["base_url"],
                grounded_prompt,
                goal,
                mode,
                step_history or [],
            )

    raise RuntimeError(f"All Gemini Computer Use models unavailable: {last_exc}")


def _sanitize_contents_for_gemini(contents: list[Any]) -> list[Any]:
    """Rewrite synthetic Groq/OpenSky unsigned function_call turns into text so Gemini never throws 400 thought_signature."""
    from google.genai import types

    sanitized: list[Any] = []
    rewrite_next_user_fr = False
    for item in contents:
        role = getattr(item, "role", None)
        parts = list(getattr(item, "parts", None) or [])
        if role == "model":
            has_unsigned_fc = any(
                getattr(p, "function_call", None) is not None and not getattr(p, "thought_signature", None)
                for p in parts
            )
            if has_unsigned_fc:
                rewrite_next_user_fr = True
                desc = "; ".join(
                    f"{p.function_call.name}({dict(p.function_call.args or {}).get('intent', '')})"
                    for p in parts
                    if getattr(p, "function_call", None) is not None
                )
                sanitized.append(
                    types.Content(
                        role="model",
                        parts=[types.Part.from_text(text=f"[Previous desktop step: {desc}]")],
                    )
                )
                continue
            rewrite_next_user_fr = False
            sanitized.append(item)
        elif role == "user" and rewrite_next_user_fr:
            rewrite_next_user_fr = False
            new_parts: list[Any] = []
            for p in parts:
                fr = getattr(p, "function_response", None)
                if fr is not None:
                    resp_d = dict(fr.response or {})
                    new_parts.append(
                        types.Part.from_text(text=f"[Observed result of {fr.name}: ok={resp_d.get('executed', True)}]")
                    )
                    for sub in getattr(fr, "parts", None) or []:
                        inline = getattr(sub, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            new_parts.append(
                                types.Part.from_bytes(
                                    data=inline.data,
                                    mime_type=getattr(inline, "mime_type", "image/png"),
                                )
                            )
                else:
                    new_parts.append(p)
            sanitized.append(types.Content(role="user", parts=new_parts))
        else:
            sanitized.append(item)
    return sanitized


def _trim_old_screenshots(contents: list[Any], keep_latest: int = 3) -> list[Any]:
    """Compact older screenshot bytes into tiny valid image/png placeholders while preserving ComputerUse schema."""
    from google.genai import types

    # Find indices of user turns containing bytes
    img_turn_indices: list[int] = []
    for idx, item in enumerate(contents):
        if getattr(item, "role", None) != "user":
            continue
        has_img = False
        for part in getattr(item, "parts", None) or []:
            if getattr(part, "inline_data", None):
                has_img = True
            fr = getattr(part, "function_response", None)
            if fr and getattr(fr, "parts", None):
                has_img = True
        if has_img:
            img_turn_indices.append(idx)

    if len(img_turn_indices) <= keep_latest:
        return contents

    prune_set = set(img_turn_indices[:-keep_latest])
    trimmed: list[Any] = []
    for idx, item in enumerate(contents):
        if idx not in prune_set:
            trimmed.append(item)
            continue
        new_parts = []
        for part in getattr(item, "parts", None) or []:
            fr = getattr(part, "function_response", None)
            if fr is not None:
                resp_payload = dict(fr.response or {"url": "desktop://windows", "ok": True})
                resp_payload["frame_compacted"] = True
                new_parts.append(
                    types.Part.from_function_response(
                        name=fr.name,
                        response=resp_payload,
                        parts=[
                            types.FunctionResponsePart.from_bytes(
                                data=_COMPACTED_PNG_BYTES,
                                mime_type="image/png",
                            )
                        ],
                    )
                )
            elif getattr(part, "inline_data", None) is not None:
                new_parts.append(
                    types.Part.from_bytes(
                        data=_COMPACTED_PNG_BYTES,
                        mime_type="image/png",
                    )
                )
            elif getattr(part, "text", None):
                new_parts.append(part)
        if not new_parts:
            new_parts.append(types.Part.from_text(text="[Earlier desktop frame compacted]"))
        trimmed.append(types.Content(role="user", parts=new_parts))
    return trimmed


def build_skydive_merkle_receipt(db: Session, sess: SkydiveSession) -> dict[str, Any]:
    """Mint a cryptographic SHA-256 Merkle Flight Receipt for a SkydiveSession + all executed steps."""
    steps = db.scalars(
        select(SkydiveStep).where(SkydiveStep.session_id == sess.id).order_by(SkydiveStep.step_index.asc())
    ).all()

    raw_leaves: list[dict[str, Any]] = [
        {
            "leaf_type": "skydive_session",
            "session_id": sess.id,
            "goal": sess.goal,
            "mode": sess.mode,
            "execution_target": sess.execution_target,
            "model_used": sess.model_used,
            "status": sess.status,
            "screen_resolution": f"{sess.screen_width}x{sess.screen_height}",
            "started_at": sess.created_at.isoformat() if sess.created_at else "",
        }
    ]
    for st in steps:
        raw_leaves.append(
            {
                "leaf_type": "skydive_step",
                "step_index": st.step_index,
                "phase": st.phase,
                "action_name": st.action_name,
                "norm_coords": [st.norm_x, st.norm_y],
                "actual_coords": [st.actual_x, st.actual_y],
                "intent": st.intent,
                "safety_status": st.safety_status,
                "grounding_note": st.grounding_note,
                "frame_sha256": st.frame_sha256,
                "latency_ms": st.latency_ms,
                "timestamp": st.created_at.isoformat() if st.created_at else "",
            }
        )

    leaf_hashes = [_hash_leaf(p) for p in raw_leaves]
    merkle_root, proofs = build_merkle_tree(leaf_hashes)
    leaves = [
        {"index": i, "leaf_hash": leaf_hashes[i], "payload": payload}
        for i, payload in enumerate(raw_leaves)
    ]
    cert = {
        "receipt_id": f"SKY-{sess.id[:8].upper()}",
        "algorithm": "SHA-256-MERKLE-V1",
        "receipt_kind": "skydive_flight_recorder",
        "session_id": sess.id,
        "merkle_root": merkle_root,
        "issued_at": _utcnow().isoformat(),
        "summary": {
            "goal": sess.goal,
            "mode": sess.mode,
            "status": sess.status,
            "step_count": len(steps),
            "model_used": sess.model_used,
        },
        "leaves": leaves,
        "proofs": proofs,
    }
    sess.merkle_root = merkle_root
    sess.receipt_json = json.dumps(cert)
    db.commit()
    return cert


def verify_skydive_receipt(certificate: dict[str, Any]) -> dict[str, Any]:
    """Independently verify every Skydive flight step leaf hash & Merkle inclusion proof."""
    expected_root = str(certificate.get("merkle_root") or "").strip()
    leaves = certificate.get("leaves") or []
    proofs = certificate.get("proofs") or {}
    tampered_reasons: list[str] = []
    leaf_checks: list[dict[str, Any]] = []
    computed_hashes: list[str] = []

    if not expected_root or not isinstance(leaves, list) or not leaves:
        tampered_reasons.append("Missing merkle_root or leaves.")
    else:
        for idx, leaf in enumerate(leaves):
            payload = leaf.get("payload") if isinstance(leaf, dict) else None
            claimed = str(leaf.get("leaf_hash") or "") if isinstance(leaf, dict) else ""
            if not isinstance(payload, dict):
                tampered_reasons.append(f"Leaf #{idx} invalid payload.")
                computed_hashes.append("")
                continue
            recomputed = _hash_leaf(payload)
            computed_hashes.append(recomputed)
            proof = proofs.get(str(idx)) if isinstance(proofs, dict) else None
            proof_ok = verify_merkle_inclusion(recomputed, proof, expected_root) if isinstance(proof, list) else True
            hash_ok = (not claimed) or (recomputed == claimed)
            ok = proof_ok and hash_ok
            if not ok:
                tampered_reasons.append(f"Leaf #{idx} integrity check failed.")
            leaf_checks.append(
                {
                    "index": idx,
                    "leaf_type": payload.get("leaf_type"),
                    "action_name": payload.get("action_name", "session_header"),
                    "valid": ok,
                    "computed_hash": recomputed,
                }
            )

    recomputed_root, _ = build_merkle_tree(computed_hashes) if computed_hashes and all(computed_hashes) else ("", {})
    if expected_root and recomputed_root != expected_root:
        tampered_reasons.append("Recomputed Merkle root does not match sealed certificate root.")

    return {
        "valid": not tampered_reasons,
        "integrity_status": "VALID" if not tampered_reasons else "TAMPERED",
        "expected_merkle_root": expected_root,
        "recomputed_merkle_root": recomputed_root,
        "tamper_reasons": tampered_reasons,
        "leaf_checks": leaf_checks,
        "checked_at": _utcnow().isoformat(),
    }


def serialize_skydive_step(step: SkydiveStep) -> dict[str, Any]:
    return {
        "id": step.id,
        "session_id": step.session_id,
        "step_index": step.step_index,
        "phase": step.phase,
        "action_name": step.action_name,
        "norm_x": step.norm_x,
        "norm_y": step.norm_y,
        "actual_x": step.actual_x,
        "actual_y": step.actual_y,
        "args": json.loads(step.args_json or "{}"),
        "intent": step.intent,
        "thought_text": step.thought_text,
        "safety_decision": json.loads(step.safety_decision_json or "{}"),
        "safety_status": step.safety_status,
        "grounding_note": step.grounding_note,
        "frame_sha256": step.frame_sha256,
        "frame_url": step.frame_url,
        "latency_ms": step.latency_ms,
        "created_at": step.created_at.isoformat() if step.created_at else None,
    }


def serialize_skydive_session(sess: SkydiveSession, include_steps: bool = False) -> dict[str, Any]:
    out = {
        "id": sess.id,
        "user_id": sess.user_id,
        "goal": sess.goal,
        "mode": sess.mode,
        "execution_target": sess.execution_target,
        "model_used": sess.model_used,
        "status": sess.status,
        "screen_width": sess.screen_width,
        "screen_height": sess.screen_height,
        "verify_against_vault": sess.verify_against_vault,
        "notify_whatsapp": sess.notify_whatsapp,
        "step_count": sess.step_count,
        "merkle_root": sess.merkle_root,
        "receipt": json.loads(sess.receipt_json or "{}") if sess.receipt_json and sess.receipt_json != "{}" else None,
        "final_summary": sess.final_summary,
        "error_message": sess.error_message,
        "created_at": sess.created_at.isoformat() if sess.created_at else None,
        "ended_at": sess.ended_at.isoformat() if sess.ended_at else None,
    }
    if include_steps:
        ordered = sorted(sess.steps, key=lambda s: s.step_index)
        out["steps"] = [serialize_skydive_step(st) for st in ordered]
    return out


async def _send_whatsapp_safety_alert(
    _user_id: str | None,
    _session_id: str,
    _step_idx: int,
    _explanation: str,
    _frame_path: Path,
    _confirm_token: str,
) -> dict[str, Any]:
    return {"sent": False, "reason": "In-HUD safety confirmation active (standalone Skydive)."}


def _run_with_db_retry(fn: Any, *, max_attempts: int = 5) -> Any:
    """Execute a short SQLite SessionLocal transaction with busy_timeout and lock retry."""
    for attempt in range(max_attempts):
        try:
            with SessionLocal() as db:
                try:
                    db.execute(text("PRAGMA busy_timeout = 5000"))
                except Exception:
                    pass
                return fn(db)
        except OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt + 1 >= max_attempts:
                raise
            time.sleep(0.08 * (2**attempt))


async def _await_model_step_or_abort(
    runtime: ActiveSessionRuntime,
    trimmed_contents: list[Any],
    sys_instruction: str,
    speed_tier: str,
    *,
    latest_png_bytes: bytes | None,
    goal: str,
    mode: str,
    step_history: list[str],
) -> tuple[Any, str] | None:
    """Run model call in worker thread while waking immediately if abort_event fires."""
    gen_task = asyncio.create_task(
        asyncio.to_thread(
            _generate_computer_use_step_sync,
            trimmed_contents,
            sys_instruction,
            speed_tier,
            latest_png_bytes=latest_png_bytes,
            goal=goal,
            mode=mode,
            step_history=step_history,
            abort_flag=runtime.abort_flag,
        )
    )
    abort_wait = asyncio.create_task(runtime.abort_event.wait())
    done, pending = await asyncio.wait({gen_task, abort_wait}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    if runtime.abort_flag.is_set() or abort_wait in done:
        return None
    try:
        return await gen_task
    except _SkydiveAbortedError:
        return None


async def run_skydive_session_loop(
    session_id: str,
    runtime: ActiveSessionRuntime,
    *,
    goal: str,
    mode: Literal["act", "guide"] = "act",
    max_steps: int = 8,
    speed_tier: str = "fast",
    verify_against_vault: bool = True,
    require_safety_confirmations: bool = True,
    notify_whatsapp: bool = True,
    show_overlay: bool = True,
    auto_minimize_browser: bool = True,
) -> None:
    """Async background orchestrator running the Windows Skydive Computer Use loop."""
    from google.genai import types

    ensure_global_escape_listener()
    runtime.loop = asyncio.get_running_loop()

    screen_w, screen_h = await asyncio.to_thread(get_primary_screen_size)
    minimized_windows: list[tuple[int, bool]] = []
    try:
        runtime.emit(
            "session_started",
            {
                "session_id": session_id,
                "goal": goal,
                "mode": mode,
                "screen_width": screen_w,
                "screen_height": screen_h,
                "frame_sha256": "",
            },
        )

        step_index = 0
        final_summary = ""
        used_model = MODEL_POOLS.get(speed_tier, MODEL_POOLS["fast"])[0]

        # Skydive v2.5 Zero-Turn OS Skills & App Fast-Path (ACT mode: <200ms, no browser blink)
        fast_res = await _try_fast_path_v2(
            session_id,
            runtime,
            goal=goal,
            mode=mode,
            screen_w=screen_w,
            screen_h=screen_h,
            verify_against_vault=verify_against_vault,
            require_safety_confirmations=require_safety_confirmations,
            show_overlay=show_overlay,
        )
        if fast_res is not None:
            used_model = str(fast_res.get("used_model") or "win32-fast-path")
            step_index = int(fast_res.get("step_count") or 0)
            final_summary = str(fast_res.get("final_summary") or "Completed via Skydive v2.5 fast-path.")
        else:
            if show_overlay:
                overlay_controller.show_status(
                    f"VERITAS SKYDIVE [{mode.upper()}] · Press ESC x2 or mouse to corner to ABORT",
                    color="#14b8a6" if mode == "act" else "#38bdf8",
                    visible=True,
                )
            if mode == "act" and auto_minimize_browser:
                minimized_windows = await asyncio.to_thread(_minimize_veritas_browser_windows)
                if minimized_windows:
                    await asyncio.sleep(0.28)

            initial_frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
            latest_png_bytes = initial_frame.png_bytes
            step_history: list[str] = []
            had_pointer_action = False
            any_visual_change = False
            visual_guard = skydive_opensky.OpenSkyVisualGuard()
            sys_instruction = _build_skydive_system_instruction(mode)
            os_ctx = await asyncio.to_thread(build_desktop_context_prompt, screen_w, screen_h, speed_tier != "fast")
            os_prompt_block = str(os_ctx.get("prompt_block") or "").strip()
            init_text = f"Goal ({mode.upper()} mode, screen {screen_w}x{screen_h}): {goal}"
            if os_prompt_block:
                init_text = f"{init_text}\n\n{os_prompt_block}"

            contents: list[Any] = [
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(text=init_text),
                        types.Part.from_bytes(data=initial_frame.png_bytes, mime_type="image/png"),
                    ],
                )
            ]

            for turn in range(max_steps):
                if runtime.abort_flag.is_set():
                    break

                t0 = time.perf_counter()
                runtime.emit("observing", {"turn": turn + 1, "model_tier": speed_tier})

                trimmed_contents = _trim_old_screenshots(contents, keep_latest=2)
                model_res = await _await_model_step_or_abort(
                    runtime,
                    trimmed_contents,
                    sys_instruction,
                    speed_tier,
                    latest_png_bytes=latest_png_bytes,
                    goal=goal,
                    mode=mode,
                    step_history=step_history,
                )
                if model_res is None or runtime.abort_flag.is_set():
                    break
                resp, used_model = model_res
                step_latency = int((time.perf_counter() - t0) * 1000)

                cand = resp.candidates[0] if getattr(resp, "candidates", None) else None
                if not cand or not getattr(cand, "content", None):
                    final_summary = "Model returned empty desktop step."
                    break

                contents.append(cand.content)
                parts = cand.content.parts or []
                function_calls = [p.function_call for p in parts if getattr(p, "function_call", None) is not None]
                model_texts = [p.text.strip() for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)]
                thought_texts = [p.text.strip() for p in parts if getattr(p, "text", None) and getattr(p, "thought", False)]

                if not function_calls:
                    raw_summary = " ".join(model_texts).strip() or "Skydive task completed."
                    if mode == "act" and had_pointer_action and not any_visual_change and step_index > 0:
                        final_summary = (
                            f"Attempted {step_index} action(s), but the screen did not visibly change — "
                            f"could not verify completion for '{goal}'."
                        )
                    else:
                        final_summary = raw_summary
                    break

                fr_parts: list[Any] = []
                aborted_mid_turn = False
                duplicate_type_stop = False
                intent = ""

                for fc_idx, fc in enumerate(function_calls):
                    if runtime.abort_flag.is_set():
                        aborted_mid_turn = True
                        break

                    fname = str(fc.name or "")
                    args = dict(fc.args or {})
                    if (
                        mode == "act"
                        and fname in ("type", "type_text_at")
                        and visual_guard.has_already_typed(str(args.get("text") or ""), goal)
                    ):
                        final_summary = f"Completed: typed '{str(args.get('text') or '').strip()}' once cleanly."
                        duplicate_type_stop = True
                        break

                    step_index += 1
                    intent = str(args.get("intent") or f"Execute {fname}")
                    norm_x = int(args["x"]) if "x" in args and args["x"] is not None else None
                    norm_y = int(args["y"]) if "y" in args and args["y"] is not None else None
                    px_x = denormalize_x(norm_x, screen_w) if norm_x is not None else None
                    px_y = denormalize_y(norm_y, screen_h) if norm_y is not None else None

                    # Reuse latest turn frame cleanly on step 0 to avoid redundant PNG encoding overhead
                    pre_png_bytes = latest_png_bytes
                    frame_filename = f"{session_id}_{step_index}.png"
                    frame_disk_path = SKYDIVE_FRAMES_DIR / frame_filename
                    await asyncio.to_thread(frame_disk_path.write_bytes, pre_png_bytes)
                    pre_sha256 = hashlib.sha256(pre_png_bytes).hexdigest()
                    frame_url = f"/api/skydive/frames/{frame_filename}"

                    # Grounding check before typing factual text
                    grounding_note = ""
                    if verify_against_vault and fname in ("type", "type_text_at"):
                        with SessionLocal() as db:
                            grounding_note = await asyncio.to_thread(_check_vault_grounding, db, str(args.get("text") or ""))

                    safety_status = "allowed"
                    safety_decision = args.get("safety_decision") if isinstance(args.get("safety_decision"), dict) else {}
                    action_result: dict[str, Any] = {}

                    # Check safety confirmation policy (Act mode)
                    if mode == "act" and require_safety_confirmations:
                        needs_confirm, explanation = _requires_strict_policy_confirmation(fname, args, goal=goal)
                        if needs_confirm:
                            safety_status = "pending_user"
                            safety_decision = {"decision": "require_confirmation", "explanation": explanation}
                            token = uuid.uuid4().hex[:16]
                            runtime.confirm_token = token
                            runtime.confirm_decision = None
                            runtime.confirm_event.clear()
                            with _runtimes_lock:
                                _confirm_token_map[token] = session_id

                            if minimized_windows:
                                await asyncio.to_thread(_restore_veritas_browser_windows, minimized_windows)

                            if show_overlay and px_x is not None and px_y is not None:
                                overlay_controller.show_target(px_x, px_y, f"CONFIRM: {intent}", mode="confirm", color="#f59e0b")
                                overlay_controller.show_status("VERITAS SKYDIVE · AWAITING HUMAN CONFIRMATION", color="#f59e0b", visible=True)

                            # Persist pending step first
                            with SessionLocal() as db:
                                db_sess = db.get(SkydiveSession, session_id)
                                if db_sess:
                                    db_sess.status = "awaiting_confirmation"
                                    db_sess.model_used = used_model
                                db_step = SkydiveStep(
                                    session_id=session_id,
                                    step_index=step_index,
                                    phase="confirm",
                                    action_name=fname,
                                    norm_x=norm_x,
                                    norm_y=norm_y,
                                    actual_x=px_x,
                                    actual_y=px_y,
                                    args_json=json.dumps(args),
                                    intent=intent,
                                    thought_text=" ".join(thought_texts),
                                    safety_decision_json=json.dumps(safety_decision),
                                    safety_status="pending_user",
                                    grounding_note=grounding_note,
                                    frame_sha256=pre_sha256,
                                    frame_url=frame_url,
                                    latency_ms=step_latency,
                                )
                                db.add(db_step)
                                db.commit()
                                step_payload = serialize_skydive_step(db_step)

                            wa_res: dict[str, Any] = {"sent": False}
                            if notify_whatsapp:
                                wa_res = await _send_whatsapp_safety_alert(
                                    runtime.user_id, session_id, step_index, explanation, frame_disk_path, token
                                )

                            runtime.emit(
                                "confirmation_required",
                                {
                                    "session_id": session_id,
                                    "step": step_payload,
                                    "explanation": explanation,
                                    "whatsapp": wa_res,
                                },
                            )

                            # Wait up to 180s for human confirmation or abort
                            try:
                                await asyncio.wait_for(runtime.confirm_event.wait(), timeout=180.0)
                            except asyncio.TimeoutError:
                                runtime.confirm_decision = False

                            with _runtimes_lock:
                                _confirm_token_map.pop(token, None)

                            if not runtime.confirm_decision or runtime.abort_flag.is_set():
                                safety_status = "rejected"
                                with SessionLocal() as db:
                                    st_row = db.scalar(
                                        select(SkydiveStep).where(
                                            SkydiveStep.session_id == session_id,
                                            SkydiveStep.step_index == step_index,
                                        )
                                    )
                                    if st_row:
                                        st_row.safety_status = "rejected"
                                        db.commit()
                                runtime.trigger_abort(runtime.abort_reason or "Human rejected confirmation gate")
                                aborted_mid_turn = True
                                break

                            safety_status = "approved"
                            action_result["safety_acknowledgement"] = True
                            if auto_minimize_browser:
                                minimized_windows = await asyncio.to_thread(_minimize_veritas_browser_windows)
                                if minimized_windows:
                                    await asyncio.sleep(0.35)
                            with SessionLocal() as db:
                                db_sess = db.get(SkydiveSession, session_id)
                                if db_sess:
                                    db_sess.status = "running"
                                st_row = db.scalar(
                                    select(SkydiveStep).where(
                                        SkydiveStep.session_id == session_id,
                                        SkydiveStep.step_index == step_index,
                                    )
                                )
                                if st_row:
                                    st_row.safety_status = "approved"
                                db.commit()
                        elif safety_decision.get("decision") == "require_confirmation":
                            # Gemini ComputerUse requires explicit safety_acknowledgement whenever allowed cleanly
                            action_result["safety_acknowledgement"] = True

                    # Draw on-screen target spotlight
                    if show_overlay and px_x is not None and px_y is not None:
                        overlay_controller.show_target(
                            px_x,
                            px_y,
                            intent,
                            mode=mode,
                            color="#38bdf8" if mode == "guide" else "#14b8a6",
                            ttl_ms=5500 if mode == "guide" else 14000,
                        )
                        await asyncio.sleep(0.16)

                    if mode == "guide":
                        # Guide mode NEVER touches mouse/keyboard — only spotlights & instructs
                        action_result.update({"guide_highlighted": True, "x": px_x, "y": px_y, "intent": intent})
                        phase = "guide"
                    else:
                        if show_overlay:
                            overlay_controller.show_status(
                                f"VERITAS SKYDIVE · {fname.upper()} · ESC x2 ABORT",
                                color="#14b8a6",
                                visible=True,
                                ttl_ms=20000,
                            )
                        exec_res, ex_x, ex_y = await asyncio.to_thread(
                            _execute_windows_action_sync,
                            fname,
                            args,
                            screen_w,
                            screen_h,
                            runtime,
                        )
                        if ex_x is not None:
                            px_x = ex_x
                        if ex_y is not None:
                            px_y = ex_y
                        action_result.update(exec_res)
                        phase = "act"
                        if exec_res.get("aborted"):
                            aborted_mid_turn = True

                    # Clear target before taking post-action frame so banner/reticle never pollutes next turn's screenshot
                    if show_overlay and mode == "act":
                        overlay_controller.clear_target()
                        await asyncio.sleep(0.04)

                    post_frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
                    latest_png_bytes = post_frame.png_bytes
                    vg_changed, vg_note, vg_abort = (
                        visual_guard.inspect_transition(
                            fname,
                            args,
                            pre_png_bytes,
                            post_frame.png_bytes,
                            norm_x=norm_x,
                            norm_y=norm_y,
                        )
                        if mode == "act" and not aborted_mid_turn
                        else (True, "", False)
                    )
                    step_history.append(f"#{step_index} {fname}: {intent}" + (" [UNCHANGED]" if not vg_changed else ""))
                    if fname in ("click", "click_at", "double_click", "right_click", "drag_and_drop"):
                        had_pointer_action = True
                    if vg_changed:
                        any_visual_change = True
                    elif mode == "act" and fname in ("click", "click_at", "double_click"):
                        vg_note = (
                            (vg_note + " ") if vg_note else ""
                        ) + "CRITICAL: Screen pixels did NOT change after that click! Never claim success — re-locate exact coordinates or report failure honestly."
                    if mode == "act":
                        await asyncio.to_thread(frame_disk_path.write_bytes, post_frame.png_bytes)

                    # Save/Update step in DB if not already created during confirmation pause (with SQLite lock retry)
                    def _persist_step_db(db: Session) -> dict[str, Any]:
                        db_sess = db.get(SkydiveSession, session_id)
                        if db_sess:
                            db_sess.step_count = step_index
                            db_sess.model_used = used_model

                        existing_step = db.scalar(
                            select(SkydiveStep).where(
                                SkydiveStep.session_id == session_id,
                                SkydiveStep.step_index == step_index,
                            )
                        )
                        if existing_step:
                            existing_step.phase = phase
                            existing_step.safety_status = safety_status
                            existing_step.actual_x = px_x
                            existing_step.actual_y = px_y
                            existing_step.frame_sha256 = post_frame.sha256
                            step_row = existing_step
                        else:
                            step_row = SkydiveStep(
                                session_id=session_id,
                                step_index=step_index,
                                phase=phase,
                                action_name=fname,
                                norm_x=norm_x,
                                norm_y=norm_y,
                                actual_x=px_x,
                                actual_y=px_y,
                                args_json=json.dumps(args),
                                intent=intent,
                                thought_text=" ".join(thought_texts),
                                safety_decision_json=json.dumps(safety_decision),
                                safety_status=safety_status,
                                grounding_note=grounding_note,
                                frame_sha256=post_frame.sha256,
                                frame_url=frame_url,
                                latency_ms=step_latency,
                            )
                            db.add(step_row)
                        db.commit()
                        db.refresh(step_row)
                        return serialize_skydive_step(step_row)

                    emitted_step = await asyncio.to_thread(_run_with_db_retry, _persist_step_db)

                    runtime.emit(
                        "step",
                        {
                            "session_id": session_id,
                            "model_used": used_model,
                            "step": emitted_step,
                        },
                    )

                    fr_response_payload: dict[str, Any] = {"url": "desktop://windows", **action_result}
                    if vg_note:
                        fr_response_payload["visual_guard"] = vg_note
                    if mode == "act" and (fc_idx + 1 == len(function_calls)) and not aborted_mid_turn:
                        step_os_ctx = await asyncio.to_thread(build_desktop_context_prompt, screen_w, screen_h, speed_tier != "fast")
                        if step_os_ctx.get("prompt_block"):
                            fr_response_payload["os_context"] = step_os_ctx["prompt_block"]

                    fr_parts.append(
                        types.Part.from_function_response(
                            name=fname,
                            response=fr_response_payload,
                            parts=[
                                types.FunctionResponsePart.from_bytes(
                                    data=post_frame.png_bytes,
                                    mime_type="image/png",
                                )
                            ],
                        )
                    )

                    if vg_abort and not aborted_mid_turn:
                        runtime.trigger_abort(vg_note)
                        aborted_mid_turn = True
                        break

                    if aborted_mid_turn:
                        break

                if duplicate_type_stop:
                    break

                if aborted_mid_turn or runtime.abort_flag.is_set():
                    break

                if mode == "guide":
                    final_summary = " ".join(model_texts).strip() or (
                        f"Spotlighted target on Windows desktop: {intent}" if intent else "Guide spotlight completed."
                    )
                    break

                contents.append(types.Content(role="user", parts=fr_parts))
            else:
                if not final_summary:
                    final_summary = f"Reached step cap ({max_steps}) cleanly."

        # Finalize session & mint cryptographic Merkle Flight Receipt (with SQLite lock retry)
        def _finalize_session_db(db: Session) -> tuple[dict[str, Any], dict[str, Any]]:
            db_sess = db.get(SkydiveSession, session_id)
            if not db_sess:
                return {}, {"id": session_id, "status": "completed"}
            if runtime.abort_flag.is_set():
                db_sess.status = "aborted"
                db_sess.final_summary = runtime.abort_reason or "Aborted by user."
            else:
                db_sess.status = "completed"
                db_sess.final_summary = final_summary
            db_sess.model_used = used_model
            db_sess.ended_at = _utcnow()
            db.flush()
            cert_local = build_skydive_merkle_receipt(db, db_sess)
            payload_local = serialize_skydive_session(db_sess, include_steps=True)
            return cert_local, payload_local

        cert, payload_out = await asyncio.to_thread(_run_with_db_retry, _finalize_session_db)

        if show_overlay and mode == "act":
            overlay_controller.clear_all()
        elif show_overlay and mode == "guide":
            # Auto-hide Guide spotlight banner cleanly after 5.5s so desktop UI is never blocked
            overlay_controller.show_status(
                "VERITAS SKYDIVE · GUIDE SPOTLIGHT (auto-hides in 5s)",
                color="#38bdf8",
                visible=True,
                ttl_ms=5500,
            )

        runtime.emit(
            "completed" if not runtime.abort_flag.is_set() else "aborted",
            {
                "session": payload_out,
                "receipt": cert,
            },
        )

    except Exception as exc:
        logger.exception("Skydive session %s failed: %s", session_id, exc)
        overlay_controller.clear_all()
        err_payload_out: dict[str, Any] = {"id": session_id, "status": "error", "error_message": str(exc)}

        def _persist_error_db(db: Session) -> dict[str, Any]:
            db_sess = db.get(SkydiveSession, session_id)
            if not db_sess:
                return err_payload_out
            db_sess.status = "error"
            db_sess.error_message = str(exc)
            db_sess.ended_at = _utcnow()
            db.flush()
            build_skydive_merkle_receipt(db, db_sess)
            return serialize_skydive_session(db_sess, include_steps=True)

        try:
            err_payload_out = await asyncio.to_thread(_run_with_db_retry, _persist_error_db)
        except Exception as db_exc:
            logger.warning("Failed persisting error status for session %s: %s", session_id, db_exc)
        runtime.emit("error", {"session_id": session_id, "error": str(exc), "session": err_payload_out})
    finally:
        try:
            await asyncio.to_thread(skydive_win32.release_all_held_inputs)
        except Exception:
            pass
        if minimized_windows:
            await asyncio.to_thread(_restore_veritas_browser_windows, minimized_windows)
        runtime.mark_done()


def launch_skydive_session(
    db: Session,
    *,
    user: Any | None = None,
    goal: str,
    mode: Literal["act", "guide"] = "act",
    max_steps: int = 8,
    speed_tier: str = "fast",
    verify_against_vault: bool = True,
    require_safety_confirmations: bool = True,
    notify_whatsapp: bool = True,
    show_overlay: bool = True,
    auto_minimize_browser: bool = True,
) -> SkydiveSession:
    """Create a persistent SkydiveSession and schedule its async desktop execution loop."""
    screen_w, screen_h = get_primary_screen_size()
    sess = SkydiveSession(
        user_id=user.id if user else None,
        goal=goal.strip(),
        mode=mode,
        execution_target="desktop",
        model_used=MODEL_POOLS.get(speed_tier, MODEL_POOLS["precision"])[0],
        status="running",
        screen_width=screen_w,
        screen_height=screen_h,
        verify_against_vault=verify_against_vault,
        notify_whatsapp=notify_whatsapp,
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)

    rt = ActiveSessionRuntime(sess.id, user.id if user else None, mode=mode)
    with _runtimes_lock:
        _active_runtimes[sess.id] = rt

    asyncio.create_task(
        run_skydive_session_loop(
            sess.id,
            rt,
            goal=sess.goal,
            mode=mode,
            max_steps=max_steps,
            speed_tier=speed_tier,
            verify_against_vault=verify_against_vault,
            require_safety_confirmations=require_safety_confirmations,
            notify_whatsapp=notify_whatsapp,
            show_overlay=show_overlay,
            auto_minimize_browser=auto_minimize_browser,
        )
    )
    return sess
