"""VERITAS Desktop Skydive Engine: Gemini Computer Use (Desktop) + DPI-safe Windows actuation + Safety/WhatsApp Gate + Merkle Flight Recorder."""

from __future__ import annotations

import asyncio
import atexit
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import ctypes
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
from app.services import skydive_actions as actions
from app.services import (
    skydive_alarms,
    skydive_app_packs,
    skydive_browser,
    skydive_grounding,
    skydive_opensky,
    skydive_os_skills,
    skydive_smart_intent,
    skydive_social_poster,
    skydive_win32,
    skydive_writer,
)

try:
    from app.services import skydive_providers as _skydive_providers_mod  # type: ignore
except ImportError:
    _skydive_providers_mod = None  # type: ignore


def _get_providers_module():
    global _skydive_providers_mod
    if _skydive_providers_mod is None:
        try:
            from app.services import skydive_providers as mod  # type: ignore

            _skydive_providers_mod = mod
        except ImportError:
            return None
    return _skydive_providers_mod
from app.services.skydive_perception import (
    build_desktop_context_prompt,
    capture_uia_controls_sync,
    capture_whatsapp_controls_fast_sync,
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
                [sys.executable, *(["--overlay"] if getattr(sys, "frozen", False)
                                   else ["-m", "app.services.skydive_overlay"]), "--parent-pid", str(os.getpid())],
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
                if cmd == "warm":
                    continue
                if self._proc and self._proc.stdin:
                    try:
                        self._proc.stdin.write(json.dumps(payload) + "\n")
                        self._proc.stdin.flush()
                    except Exception:
                        self._close_proc()
                        if self._spawn_proc() and self._proc and self._proc.stdin:
                            try:
                                self._proc.stdin.write(json.dumps(payload) + "\n")
                                self._proc.stdin.flush()
                            except Exception:
                                self._close_proc()
            except Exception:
                self._close_proc()
            finally:
                self._queue.task_done()

    def warm_up(self) -> None:
        """Pre-spawn the withdrawn click-through HUD so the very first command renders in <20ms."""
        self._send({"cmd": "warm"})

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

    def show_answer(
        self,
        title: str,
        body: str,
        color: str = "#38bdf8",
        ttl_ms: int = 8000,
    ) -> None:
        payload: dict[str, Any] = {
            "cmd": "answer",
            "title": str(title or "").strip()[:90],
            "body": str(body or "").strip()[:560],
            "color": color,
            "ttl_ms": int(ttl_ms),
        }
        self._send(payload)

    def clear_answer(self) -> None:
        self._send({"cmd": "clear_answer"})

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

    def move_cursor(
        self,
        x: int,
        y: int,
        label: str = "",
        color: str = "#10b981",
        ttl_ms: int | None = 3600,
    ) -> None:
        payload: dict[str, Any] = {
            "cmd": "cursor_move",
            "x": int(x),
            "y": int(y),
            "label": label,
            "color": color,
        }
        if ttl_ms is not None:
            payload["ttl_ms"] = int(ttl_ms)
        self._send(payload)

    def pulse_click(
        self,
        x: int,
        y: int,
        button: str = "left",
        label: str = "",
        color: str = "#10b981",
        ttl_ms: int | None = 3200,
    ) -> None:
        payload: dict[str, Any] = {
            "cmd": "cursor_click",
            "x": int(x),
            "y": int(y),
            "button": button,
            "label": label,
            "color": color,
        }
        if ttl_ms is not None:
            payload["ttl_ms"] = int(ttl_ms)
        self._send(payload)

    def clear_cursor(self) -> None:
        self._send({"cmd": "cursor_clear"})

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
    if upper in ("WINDOWS SKYDIVE", "WINDOWS SKYDIVE OVERLAY") or upper.startswith("WINDOWS SKYDIVE OVERLAY"):
        return True
    if re.match(r"WINDOWS SKYDIVE [\u2014-] OPEN-SOURCE WINDOWS DESKTOP AUTOPILOT", upper):
        return True
    if "VERITAS —" in clean or "VERITAS -" in clean or "TRUTH COMMAND CENTER" in upper:
        return True
    if any(tok in upper for tok in ("127.0.0.1:5173", "LOCALHOST:5173", "127.0.0.1:5300", "LOCALHOST:5300")):
        return True
    if proc_name in _BROWSER_PROC_NAMES and (
        "VERITAS" in upper
        or "WINDOWS SKYDIVE" in upper
        or any(host in upper for host in (
            "127.0.0.1:8173", "LOCALHOST:8173",
            "127.0.0.1:5173", "LOCALHOST:5173",
            "127.0.0.1:5300", "LOCALHOST:5300",
        ))
    ):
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


_ollama_cache_lock = threading.Lock()
_ollama_cache: tuple[float, str, dict[str, Any]] | None = None
_OLLAMA_CACHE_TTL_OFFLINE_SEC = 20.0
_OLLAMA_CACHE_TTL_ONLINE_SEC = 30.0


def invalidate_ollama_cache() -> None:
    """Clear the cached Ollama probe result (e.g., after updating OLLAMA_BASE_URL)."""
    global _ollama_cache
    with _ollama_cache_lock:
        _ollama_cache = None


def probe_local_ollama(*, force_refresh: bool = False) -> dict[str, Any]:
    """Quick cached check for local Ollama models (vision & chat)."""
    global _ollama_cache
    base = (settings.ollama_base_url or "http://127.0.0.1:11434").rstrip("/")
    now_mono = time.monotonic()
    if not force_refresh:
        with _ollama_cache_lock:
            if _ollama_cache is not None:
                cached_at, cached_base, cached_val = _ollama_cache
                ttl = _OLLAMA_CACHE_TTL_ONLINE_SEC if cached_val.get("available") else _OLLAMA_CACHE_TTL_OFFLINE_SEC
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
            local_host = (urllib.parse.urlsplit(url_base).hostname or "") in ("localhost", "127.0.0.1", "::1")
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
            result = {
                "available": True,
                "base_url": url_base,
                "models": names,
                "vision_models": vision_models,
                "chat_models": chat_models,
            }
            with _ollama_cache_lock:
                _ollama_cache = (time.monotonic(), base, result)
            return dict(result)
        except Exception:
            continue

    offline = {
        "available": False,
        "base_url": base,
        "models": [],
        "vision_models": [],
        "chat_models": [],
    }
    with _ollama_cache_lock:
        _ollama_cache = (time.monotonic(), base, offline)
    return dict(offline)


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
        self.pending_action_id: str | None = None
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
        "   - For each new browser search or URL, start a fresh tab with Ctrl+T. Never reuse the active page. "
        "Use the official URL for named sites, github.com/repos for my repositories. Wait for results before selecting "
        "a matching hyperlink, not the query box or a tab title. Click visible posts, cards, buttons, and links directly in place with a normal left click (do NOT hold Ctrl+Shift or open a new tab unless explicitly asked).\n"
        "   - Use native hotkeys cleanly when appropriate: close tab `['ctrl', 'w']`, new tab `['ctrl', 't']`, zoom in `['ctrl', 'add']`, zoom out `['ctrl', 'subtract']`, reset zoom `['ctrl', '0']`, fullscreen `f11`, minimize all `['win', 'd']`, snap left/right `['win', 'left']`/`['win', 'right']`.\n"
        "   - To open any visible folder, file, or desktop icon in File Explorer or on the Desktop, ALWAYS use `double_click` at its center (a single `click` only selects it without opening!).\n"
        "   - Alternatively, inside File Explorer call `hotkey` `['ctrl', 'l']` and `type` the folder path with `press_enter=true`.\n"
        "   - To open an app or folder when none is visible yet, prefer `hotkey` `['win', 'r']` + `type` executable (`'calc'`, `'notepad'`, `'explorer'`, `'ms-settings:display'`, `'shell:Downloads'`) with `press_enter=true`, OR `hotkey` `['win']` + `type` app name with `press_enter=true`.\n"
        "   - Use exact lowercase key names (`'win'`, `'ctrl'`, `'alt'`, `'shift'`, `'enter'`, `'esc'`, `'tab'`).\n"
        "4. MULTI-ACTION MACRO STEPS (ACT MODE):\n"
        "   - When multiple deterministic actions are already visible on the current screen (e.g. `click` an input box then `type` with `press_enter=true`, or `hotkey` `['ctrl', 't']` then `type` URL with `press_enter=true`, or `click` a field then `drag_and_drop`), emit 2-3 sequential `function_call`s in a single turn so execution finishes fast without waiting for extra round-trips.\n"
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


def _is_whatsapp(info):
    proc = str(info.get("process_name") or info.get("process") or "").lower()
    return proc.startswith("whatsapp") or (proc == "applicationframehost.exe"
                                          and str(info.get("title", "")).lower().startswith("whatsapp"))


def _verify_planner_action(fname, args, goal, observed_window):
    """Check every provider's proposal again immediately before input."""
    if fname in ("wait", "take_screenshot", "key_up", "mouse_up"):
        return ""
    fg = skydive_win32.get_foreground_window_info()
    fg_hwnd = int(fg.get("hwnd") or 0)
    obs_hwnd = int(observed_window.get("hwnd") or 0)
    fg_proc = str(fg.get("process_name", "")).lower()
    obs_proc = str(observed_window.get("process_name", "")).lower()
    def _norm_title_for_guard(title_val: str, proc_val: str) -> str:
        t = str(title_val or "").strip()
        if proc_val in _BROWSER_PROC_NAMES:
            # Ignore live unread notification badges like "(1) YouTube" and transient audio/memory suffixes
            t = re.sub(r"^\(\d+\+?\)\s+", "", t)
            t = re.sub(r"\s+-\s+(?:Memory usage|Sleeping tab|Playing|Paused|Audio playing)\b.*$", "", t, flags=re.I)
        return t
    if (
        not fg_hwnd
        or fg_hwnd != obs_hwnd
        or fg_proc != obs_proc
        or _norm_title_for_guard(fg.get("title", ""), fg_proc) != _norm_title_for_guard(observed_window.get("title", ""), obs_proc)
    ):
        return "The active window changed during planning."
    proc = fg_proc
    if _is_whatsapp(fg) or (proc in _BROWSER_PROC_NAMES and re.search(r"\bWhatsApp\b", fg.get("title", ""), re.I)):
        return "Use a WhatsApp command with the exact contact and message or call type."
    if _is_veritas_browser_window(fg.get("title", ""), proc):
        return "Focus the intended app or page first."
    typing = fname == "type"
    if typing and (not args.get("text") or str(args["text"]) not in goal):
        return "Specify the exact text to type."
    if typing or fname in ("click", "double_click", "triple_click", "right_click", "middle_click", "mouse_down"):
        controls = capture_uia_controls_sync(max_items=160, timeout_sec=1.1)
        hit = skydive_grounding.verified_model_target(controls, args.get("x"), args.get("y"), typing=typing)
        if not hit or skydive_win32.get_foreground_window_info() != fg:
            return "Could not verify one visible control for this action."
        if re.fullmatch(r"Send(?: message)?|(?:Voice|Audio|Video) call|Post|Comment", hit["name"], re.I):
            return "Specify the exact message or call and confirm separately."
    return ""


def _execute_windows_action_sync(
    fname: str,
    args: dict[str, Any],
    screen_w: int,
    screen_h: int,
    runtime: ActiveSessionRuntime,
    goal: str,
    observed_window: dict,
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

    reason = _verify_planner_action(fname, args, goal, observed_window)
    if reason or runtime.abort_flag.is_set():
        return {"blocked": True, "reason": reason or runtime.abort_reason}, None, None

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
        elif fname in ("click", "double_click", "triple_click"):
            # Click directly in place on the current tab (posts, tweets, cards, buttons, links).
            # Never hijack a regular left-click into Ctrl+T / Ctrl+Shift+Click!
            clicks = {"click": 1, "double_click": 2, "triple_click": 3}[fname]
            skydive_win32.click_mouse(actual_x, actual_y, button="left", clicks=clicks, duration=0.0)
            runtime.last_agent_cursor = (actual_x, actual_y)
            settle_delay = 0.09 if clicks == 1 else 0.16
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
        fg = skydive_win32.get_foreground_window_info()
        proc = str(fg.get("process_name", "")).lower()
        if proc in _BROWSER_PROC_NAMES and press_enter:
            controls = capture_uia_controls_sync(max_items=16, timeout_sec=0.8)
            if runtime.abort_flag.is_set() or skydive_win32.get_foreground_window_info() != fg:
                return {"error": "Browser focus changed"}, None, None
            if _address_focused(controls) and not re.match(r"^new tab\b", fg.get("title", ""), re.I):
                dest = skydive_browser.browser_url(text, "search")
                result = _open_browser_tab(proc, dest, fg, runtime)
                return {"typed": result.get("launched", False)}, actual_x, actual_y
            if _is_veritas_browser_window(fg.get("title", ""), proc):
                return {"error": "Dashboard input protected"}, None, None
        extra_meta = skydive_win32.send_unicode_text(text, press_enter=press_enter, clear_before=clear_before,
                                                      abort_flag=runtime.abort_flag)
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
        if mapped in (["alt", "left"], ["alt", "right"]):
            fg = skydive_win32.get_foreground_window_info()
            if str(fg.get("process_name", "")).lower() in _BROWSER_PROC_NAMES:
                direction = "back" if mapped[1] == "left" else "forward"
                return _browser_history(direction, fg, screen_w, screen_h, runtime), None, None
        if mapped in (["ctrl", "l"], ["alt", "d"]):
            fg = skydive_win32.get_foreground_window_info()
            if str(fg.get("process_name", "")).lower() in _BROWSER_PROC_NAMES:
                mapped = ["ctrl", "t"]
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
    r"(?P<verb>type|write|enter|input)(?:\s+(?:in(?:to)?|inside)\s+(?:it|the\s+(?:box|editor|window|notepad)|notepad))?\s*(?P<delim>[:\-]?)\s*(?P<body>.+)$",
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
    r"^(?P<verb>type|write|input|enter|ask)(?:\s+(?:the\s+)?(?:text|question))?\s*(?P<delim>[:\-]?)\s*(?P<body>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_FAST_TRAIL_ENTER_RE = re.compile(
    r"\s*(?:,?\s*(?:and|then)\s+)?(?:press|hit)\s+(?:the\s+)?enter(?:\s+key)?[.!?]*$",
    re.IGNORECASE,
)
_FAST_TRAIL_ACTIVE_BOX_RE = re.compile(
    r"\s+(?:in|into|inside|on)\s+(?:the\s+|this\s+|same\s+)?(?:(?:active|current|focused|same)\s+)(?:(?:input|text|chat|search)\s+)?(?:box|field|control|area|window)(?:\s+itself)?(?:\s+asking\s+anything)?[.!?]*$|"
    r"\s+(?:in|into|inside|on)\s+(?:this|the\s+same)\s+(?:box|field|control|area|window)(?:\s+itself)?[.!?]*$|"
    r"\s+(?:right\s+)?here(?:\s+in\s+(?:this|the\s+current)\s+window)?[.!?]*$",
    re.IGNORECASE,
)
_FAST_CHAINED_EXTRA_RE = re.compile(
    r"\b(?:and|then)\s+(?:click|double[- ]click|right[- ]click|save|close|select|scroll|drag|copy|paste|open|launch|wait|compute|calculate)\b",
    re.IGNORECASE,
)


def _strip_matching_quotes(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'") or (s[0] == "“" and s[-1] == "”")):
        return s[1:-1]
    return s


def _has_quoted_literal(raw_body: str) -> bool:
    s = raw_body.strip()
    return len(s) >= 2 and (
        (s[0] == '"' and '"' in s[1:])
        or (s[0] == "'" and "'" in s[1:])
        or (s[0] == "“" and "”" in s[1:])
    )


def _is_literal_write_payload(verb: str, delim: str, raw_body: str, *, allow_active_box_strip: bool) -> bool:
    if str(verb or "").strip().lower() != "write":
        return True
    if delim.strip() in (":", "-"):
        return True
    body = _FAST_TRAIL_ENTER_RE.sub("", raw_body.strip()).strip()
    if allow_active_box_strip:
        body = _FAST_TRAIL_ACTIVE_BOX_RE.sub("", body).strip()
    return _has_quoted_literal(body)


def _split_field_and_app_hint(cand_dest: str) -> tuple[str, str]:
    m_app = re.search(r"\s+(?:in|inside|on)\s+(?:the\s+)?(?P<app>[^,;\n]{2,40})$", cand_dest.strip(), re.I)
    if m_app:
        field_part = cand_dest[: m_app.start()].strip()
        app_part = re.sub(r"\s+window$", "", m_app.group("app").strip(), flags=re.I).strip()
        if field_part and app_part:
            return field_part, app_part
    return cand_dest.strip(), ""


def _extract_typed_body(
    raw_body: str,
    *,
    allow_active_box_strip: bool,
    strip_quotes: bool = True,
) -> tuple[str, bool] | None:
    body = raw_body.strip()
    press_enter = False
    if _FAST_TRAIL_ENTER_RE.search(body):
        press_enter = True
        body = _FAST_TRAIL_ENTER_RE.sub("", body).strip()
    if allow_active_box_strip:
        body = _FAST_TRAIL_ACTIVE_BOX_RE.sub("", body).strip()
    if strip_quotes:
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
_social_action_lock = asyncio.Lock()


def set_pending_whatsapp_draft(draft: dict[str, Any]) -> None:
    global _pending_wa_draft
    with _wa_draft_lock:
        _pending_wa_draft = {
            **draft,
            "id": uuid.uuid4().hex,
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
            "id": _pending_wa_draft["id"],
            "action": _pending_wa_draft.get("action", "message"),
            "video": _pending_wa_draft.get("video", ""),
            "contact": str(_pending_wa_draft.get("contact") or ""),
            "recipient": str(_pending_wa_draft.get("recipient") or ""),
            "message": str(_pending_wa_draft.get("message") or ""),
            "target": dict(_pending_wa_draft.get("target") or {}),
            "hwnd": int(_pending_wa_draft.get("hwnd") or 0),
        }


def _claim_pending_action(action_id: str):
    # Claim once before any await. A duplicate confirmation cannot send twice.
    with _wa_draft_lock:
        draft = get_pending_whatsapp_draft()
        if not draft or draft["id"] != action_id:
            return None
        clear_pending_whatsapp_draft()
        return draft


def clear_pending_whatsapp_draft() -> None:
    global _pending_wa_draft
    with _wa_draft_lock:
        _pending_wa_draft = None


_FAST_WA_CONFIRM_RE = re.compile(
    r"^(?:(?:yes|ok|okay|yeah|yep|sure|alright|please)[\s,]+)?(?:confirm\s+(?:whatsapp send|call|post|now)|confirm(?:\s+(?:and\s+)?send(?:\s+(?:it|now|the\s+message))?)?|send\s+(?:it|that|this|the\s+draft(?:ed)?\s+message|now|the\s+message)(?:\s+now)?|yes[\s,]+send(?:\s+it)?|go\s+ahead(?:\s+and\s+send(?:\s+it)?)?|approve(?:\s+(?:and\s+)?send)?)(?:\s+(?:in|on)\s+whatsapp(?:\s+beta)?)?[.!?]*$",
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
    if len(s) >= 2 and (s[0], s[-1]) in (('"', '"'), ("'", "'"), ("“", "”")):
        return s[1:-1], False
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


def _find_whatsapp_mic_button(uia_items: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    roles = ("button", "splitbutton", "menuitem")
    send_btn = actions.unique(uia_items, r"Send(?: message)?", roles)
    mic_btn = actions.unique(uia_items, r"(?:Record (?:a )?)?(?:voice message|voice note|microphone|mic)", roles)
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


_last_screen_click_lock = threading.Lock()
_last_screen_click: dict[str, Any] | None = None


def _record_last_screen_click(target_text: str, app_hint: str = "", button: str = "left", clicks: int = 1, hwnd: int = 0) -> None:
    global _last_screen_click
    if not target_text:
        return
    with _last_screen_click_lock:
        _last_screen_click = {
            "target_text": target_text,
            "app_hint": app_hint,
            "button": button,
            "clicks": clicks,
            "hwnd": hwnd,
            "at": time.monotonic(),
        }


def _get_last_screen_click(max_age_sec: float = 300.0) -> dict[str, Any] | None:
    with _last_screen_click_lock:
        if not _last_screen_click:
            return None
        if (time.monotonic() - float(_last_screen_click.get("at") or 0.0)) > max_age_sec:
            return None
        return dict(_last_screen_click)


def _parse_fast_path_intent(goal: str) -> dict[str, Any] | None:
    """Parse deterministic zero-turn OpenSky & Windows v2.6 fast-paths cleanly."""
    cleaned = " ".join((goal or "").split()).strip()
    if not cleaned:
        return None

    _fg_cache: dict[str, Any] | None = None
    def _fg_info() -> dict[str, Any]:
        nonlocal _fg_cache
        if _fg_cache is None:
            _fg_cache = skydive_win32.get_foreground_window_info()
        return _fg_cache

    cleaned = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+|(?:can|could|would) you )+", "", cleaned, flags=re.I)

    # Multi-platform social post organizer ("post to reddit, instagram and twitter about ... with pics")
    social_post_hit = skydive_social_poster.parse_social_post_command(cleaned)
    if social_post_hit is not None:
        return social_post_hit

    # Smart persistent alarms, timers & reminders ("schedule an alarm for 7 am", "5 minute timer", etc.)
    alarm_hit = skydive_alarms.parse_alarm_or_reminder(cleaned)
    if alarm_hit is not None:
        return {"kind": "alarm_skill", "alarm_skill": alarm_hit}

    # Repeat last verified screen click (conversational context: "click the same button again")
    if re.fullmatch(
        r"(?:(?:click|tap|press|hit)(?: on)? (?:the )?same (?:button|icon|link|item|control|option)|(?:click|tap|press|hit) it|repeat(?: (?:that|the last|last) (?:click|action))?) again[.!?]*|"
        r"(?:click|tap|press|hit)(?: on)? (?:the )?same (?:button|icon|link|item|control|option)[.!?]*",
        cleaned, re.I,
    ):
        prev_click = _get_last_screen_click()
        if prev_click:
            return {
                "kind": "screen_click",
                "target_text": prev_click["target_text"],
                "raw_target": prev_click["target_text"],
                "app_hint": prev_click["app_hint"],
                "action_verb": "click",
                "button": prev_click["button"],
                "clicks": prev_click["clicks"],
            }

    if re.fullmatch(
        r"(?:(?:click|tap|press|hit) (?:the )?(?:x|close button)|close (?:it|this|the (?:photo|picture|image|pdf|document|attachment|media|viewer|preview)))\s*[.!?]*",
        cleaned, re.I,
    ):
        foreground = _fg_info()
        if str(foreground.get("process_name") or "").lower().startswith("whatsapp"):
            return {"kind": "whatsapp_close_media"}
    if (re.search(r"\bwhats[ '’]?app\b", cleaned, re.I)
            and re.match(r"^(?:click|tap|press|hit|close|dismiss)\b", cleaned, re.I)
            and re.search(r"\b(?:photo|picture|image|video|pdf|document|attachment|media|viewer|preview)\b", cleaned, re.I)
            and re.search(r"\b(?:close|dismiss|x)\b", cleaned, re.I)):
        return {"kind": "whatsapp_close_media"}
    # Preserve spaces inside quoted drafts when normalizing spoken command syntax.
    literal = re.search(r'"([^"\r\n]+)"|“([^”\r\n]+)”', goal)
    if literal:
        cleaned = cleaned.replace(" ".join(literal[0].split()), literal[0], 1)
    implicit_wa = (re.match(r"^(?:(?:now|and|then|next|also)[, ]+)*(?:send|type|message|text|write|draft|enter|dm|open (?:the )?chat|(?:click|tap)(?: on)? (?:the )?chat)\b", cleaned, re.I)
                   and not _WA_NON_WHATSAPP_APP_RE.search(cleaned)
                   and not re.search(r"\bwhats[ '’]?app\b", cleaned, re.I)
                   and (_is_whatsapp(_fg_info())
                        or (get_pending_whatsapp_draft() or {}).get("action") == "message"))
    social = actions.parse_social(cleaned, whatsapp_active=bool(implicit_wa))
    if social:
        if _has_high_risk_text(social.get("message", "")) or re.search(r"\b(?:otp|pin)\b", social.get("message", ""), re.I):
            return {"kind": "social_unclear", "reason": "Please enter sensitive text directly in the app."}
        if social["kind"].startswith("whatsapp"):
            social["contact"] = _normalize_whatsapp_contact(social["contact"])
            if re.fullmatch(r"(?:it|that|the same(?: message| text| msg)?|that message)", social["message"], re.I):
                return {"kind": "social_unclear", "reason": "Please give the exact text for the new contact."}
            social["message"], _ = _normalize_whatsapp_message(social["message"])
            if not social["contact"] or re.search(r"\b(?:and|then|someone|somebody|another person|him|her|them)\b", social["contact"], re.I):
                return {"kind": "social_unclear", "reason": "Please give one full contact name."}
            social["target"] = {"name": "whatsapp beta"}
        return social
    # "Find on this page" remains a desktop skill. Explicit providers take precedence.
    prefer_web = re.match(r"^(?:find|bring up) ", cleaned, re.I) and skydive_browser.parse_browser(cleaned)
    os_skill = None if prefer_web else skydive_os_skills.parse_os_skill_intent(cleaned, allow_ollama_router=False)
    if os_skill is not None:
        if os_skill["skill"] == "scroll":
            skydive_opensky.local_router.record_scroll(os_skill["args"]["direction"])
        else:
            skydive_opensky.local_router.reset()
        return {"kind": "os_skill", "os_skill": os_skill}

    core = _FAST_POLITE_PREFIX_RE.sub("", cleaned).strip()
    if not core:
        return None

    # 0a. Instant Confirm / Cancel / Edit for drafted WhatsApp messages (<200ms)
    pending_draft = get_pending_whatsapp_draft()
    if _FAST_WA_CONFIRM_RE.fullmatch(core):
        action = (pending_draft or {}).get("action")
        if action:
            if (re.search(r"\bcall\b", core, re.I) and action not in ("voice", "video")
                    or re.search(r"\bpost\b", core, re.I) and action != "comment"
                    or re.search(r"\bsend\b", core, re.I) and action in ("voice", "video")
                    or re.search(r"\b(?:whatsapp|message)\b", core, re.I) and action == "comment"):
                return {"kind": "social_unclear", "reason": "That confirmation does not match the pending action."}
        return {"kind": "whatsapp_confirm", "action": "send", "id": (pending_draft or {}).get("id", "")}

    if _FAST_WA_CANCEL_RE.match(core) and (pending_draft or core.lower() == "cancel draft"):
        return {"kind": "whatsapp_confirm", "action": "cancel", "id": (pending_draft or {}).get("id", "")}

    if pending_draft is not None and pending_draft["action"] == "message":
        m_edit = _FAST_WA_EDIT_RE.match(core)
        if m_edit:
            new_msg, _ = _normalize_whatsapp_message(m_edit.group("new_msg") or "")
            if new_msg and not _has_high_risk_text(new_msg):
                skydive_opensky.local_router.reset()
                return {
                    "kind": "whatsapp_send",
                    "target": pending_draft["target"],
                    "contact": pending_draft["contact"],
                    "message": new_msg,
                    "editing": pending_draft,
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
            skydive_opensky.local_router.reset()
            return {
                "kind": "whatsapp_mic",
                "target": {"name": app_name},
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
            skydive_opensky.local_router.reset()
            return {
                "kind": "whatsapp_send",
                "target": {"name": app_name},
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
            skydive_opensky.local_router.reset()
            return {
                "kind": "whatsapp_send",
                "target": {"name": app_name},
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
            skydive_opensky.local_router.reset()
            return {
                "kind": "whatsapp_send",
                "target": {"name": app_name},
                "contact": raw_contact,
                "message": "",
            }

    m_wa_active_type = _FAST_WHATSAPP_TYPE_ACTIVE_CHAT_RE.match(core)
    if m_wa_active_type:
        raw_msg, _ = _normalize_whatsapp_message(m_wa_active_type.group("msg") or "")
        if raw_msg and not _has_high_risk_text(raw_msg):
            app_name = (m_wa_active_type.group("app") or "whatsapp beta").strip()
            skydive_opensky.local_router.reset()
            return {
                "kind": "whatsapp_type_active",
                "target": {"name": app_name},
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
            skydive_opensky.local_router.reset()
            return {
                "kind": "whatsapp_send",
                "target": {"name": "whatsapp beta"},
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

    # 0c1. Deterministic playback speed / explicit app-tab selection BEFORE youtube_play or screen_click!
    _pre_skill = skydive_os_skills._parse_rules_os_skill(core)
    if _pre_skill and _pre_skill.get("skill") in ("playback_speed", "focus_window"):
        skydive_opensky.local_router.reset()
        _pre_skill["routed_by"] = "win32-rules"
        return {"kind": "os_skill", "os_skill": _pre_skill}

    youtube_play = skydive_browser.parse_youtube_play(core)
    if youtube_play and (re.search(r"you\s*tube", core, re.I) or re.search(
        r"(?:^|\s|[-|])YouTube(?:\s|$)",
        str(_fg_info().get("title", "")), re.I)):
        skydive_opensky.local_router.reset()
        return youtube_play

    web = skydive_browser.parse_browser(_FAST_TRAIL_ENTER_RE.sub("", core))
    if web:
        if web["kind"] == "browser_search":
            web["browser_name"], web["browser_launch"] = _resolve_browser_launch(web.pop("browser"))
        skydive_opensky.local_router.reset()
        return web

    # 0c1b. Conversational destination follow-up (e.g. "Search for Virat Kohli." -> "in ChatGPT")
    followup_dest = skydive_browser.parse_followup_destination(core)
    if followup_dest is not None:
        recent_q = _get_recent_query()
        if recent_q:
            r_term = str(recent_q.get("search_term") or "").strip()
            r_url = str(recent_q.get("url") or "").strip()
            if followup_dest["kind"] == "search_site" and r_term:
                target_site = followup_dest["target"]
                dest_url = skydive_browser._SEARCH[target_site] + urllib.parse.quote_plus(r_term)
                if skydive_browser.safe_destination(dest_url):
                    skydive_opensky.local_router.reset()
                    return {
                        "kind": "browser_search",
                        "browser_name": "Browser",
                        "browser_launch": "",
                        "query": f"{r_term} on {target_site}",
                        "url": dest_url,
                        "follow": None,
                        "search_term": r_term,
                    }
            elif followup_dest["kind"] == "browser" and r_url and skydive_browser.safe_destination(r_url):
                b_name, b_launch = _resolve_browser_launch(followup_dest["target"])
                skydive_opensky.local_router.reset()
                return {
                    "kind": "browser_search",
                    "browser_name": b_name,
                    "browser_launch": b_launch,
                    "query": r_term or r_url,
                    "url": r_url,
                    "follow": None,
                    "search_term": r_term,
                }
            elif followup_dest["kind"] == "site" and skydive_browser.safe_destination(followup_dest["url"]):
                skydive_opensky.local_router.reset()
                return {
                    "kind": "browser_search",
                    "browser_name": "Browser",
                    "browser_launch": "",
                    "query": followup_dest["target"],
                    "url": followup_dest["url"],
                    "follow": None,
                    "search_term": "",
                }

    # 0c2. Close/dismiss popup/dialog/modal via visible Close button
    if re.fullmatch(
        r"(?:close|dismiss)(?: (?:this|the|that))? (?:popup|pop-up|dialog|dialogue|modal|banner|alert|overlay|prompt)[.!?]*",
        core, re.I,
    ):
        return {
            "kind": "screen_click",
            "target_text": "Close",
            "raw_target": "Close",
            "app_hint": "",
            "action_verb": "click",
            "button": "left",
            "clicks": 1,
            "avoid_window_close": True,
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
            clean_tgt = re.sub(r"^(?:the )?(?:button|option|icon) (?:called |labeled |labelled )?", "", clean_tgt, flags=re.I)
            clean_tgt = re.sub(r"^(?:that says|called|labeled|labelled|named) ", "", clean_tgt, flags=re.I)
            clean_tgt = _strip_matching_quotes(clean_tgt)
            if (
                clean_tgt
                and len(clean_tgt) >= 1
                and not re.match(r"^(?:all|it|at\s+the\s+end)\b", clean_tgt, re.IGNORECASE)
                and not (
                    re.match(r"^(?:this|that)\b", clean_tgt, re.IGNORECASE)
                    and not re.fullmatch(
                        r"(?:this|that)\s+(?:post|tweet|article|thread|status)(?:\s+(?:one|link))?",
                        clean_tgt,
                        re.IGNORECASE,
                    )
                )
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
        ot_verb = (m_ot.group("verb") or "type").strip().lower()
        ot_delim = m_ot.group("delim") or ""
        ot_raw_body = m_ot.group("body")
        if _is_literal_write_payload(ot_verb, ot_delim, ot_raw_body, allow_active_box_strip=False):
            parsed_body = _extract_typed_body(ot_raw_body, allow_active_box_strip=False)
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
        delim = m_type.group("delim") or ""
        raw_type_body = m_type.group("body")
        if _is_literal_write_payload(verb, delim, raw_type_body, allow_active_box_strip=True):
            had_active_box_strip = bool(_FAST_TRAIL_ACTIVE_BOX_RE.search(_FAST_TRAIL_ENTER_RE.sub("", raw_type_body.strip())))
            parsed_body = _extract_typed_body(raw_type_body, allow_active_box_strip=True, strip_quotes=False)
            if parsed_body:
                text_val, press_enter = parsed_body
                if verb == "ask" and not re.search(r"\b(?:without|don'?t)\s+press\s+enter\b", core, re.I):
                    press_enter = True
                m_quoted_dest = re.match(
                    r'^(?:"(?P<dq>[^"\r\n]+)"|\'(?P<sq>[^\'\r\n]+)\'|“(?P<uq>[^”\r\n]+)”)'
                    r'(?:\s+(?P<prep>in|into|inside|on)\s+(?:the\s+)?(?P<dest>.{2,64}?))?$',
                    text_val,
                    re.DOTALL | re.IGNORECASE,
                )
                if m_quoted_dest:
                    clean_q_text = (m_quoted_dest.group("dq") or m_quoted_dest.group("sq") or m_quoted_dest.group("uq") or "")
                    q_dest = (m_quoted_dest.group("dest") or "").strip()
                    q_prep = (m_quoted_dest.group("prep") or "").lower()
                    if not q_dest:
                        if verb != "ask" or had_active_box_strip:
                            return {"kind": "direct_type", "text": clean_q_text, "press_enter": press_enter}
                        return None
                    dest_match_info = (clean_q_text, q_dest, q_prep)
                else:
                    dest_match = re.search(
                        r"\s+(?P<prep>in|into|inside|on)\s+(?:the\s+)?(?P<dest>.{2,64}?)$",
                        text_val,
                        re.I,
                    )
                    if dest_match:
                        cand_dest_raw = re.sub(r"\s+asking\s+anything$", "", dest_match.group("dest").strip(), flags=re.I).strip()
                        clean_text_raw = _strip_matching_quotes(text_val[: dest_match.start()].strip())
                        dest_match_info = (clean_text_raw, cand_dest_raw, dest_match.group("prep").lower())
                    else:
                        dest_match_info = None

                if dest_match_info is not None:
                    clean_text, cand_dest, prep = dest_match_info
                    if not clean_text:
                        return None
                    # Explicitly active/generic input box -> strip trailing noise cleanly
                    if _ACTIVE_GENERIC_BOX_RE.match(cand_dest):
                        return {"kind": "direct_type", "text": clean_text, "press_enter": press_enter}
                    field_hint, app_hint = _split_field_and_app_hint(cand_dest)
                    has_field_word = bool(
                        re.search(
                            r"\b(?:box|field|input|search|chat|prompt|bar|textarea|address|url|form|tab|page|editor|subject|body|title|email|comment|reply)\b",
                            cand_dest,
                            re.I,
                        )
                    )
                    if has_field_word or app_hint:
                        return {
                            "kind": "target_field_write",
                            "text": clean_text,
                            "field_hint": field_hint,
                            "app_hint": app_hint,
                            "press_enter": press_enter,
                        }
                    # Named standalone app (e.g. "active Notepad window" or "Notepad") -> launch/focus & type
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
                    if prep == "into":
                        return {
                            "kind": "target_field_write",
                            "text": clean_text,
                            "field_hint": cand_dest,
                            "app_hint": "",
                            "press_enter": press_enter,
                        }
                    return None
                if verb != "ask" or had_active_box_strip:
                    return {"kind": "direct_type", "text": _strip_matching_quotes(text_val), "press_enter": press_enter}

    # Check smart local intent (instant time/date/battery/math, Windows URIs, Indian English & rapidfuzz typos)
    smart_hit = skydive_smart_intent.match_smart_local_intent(cleaned)
    if smart_hit is not None:
        if smart_hit["skill"] in ("instant_reply", "battery_status", "open_uri"):
            return {"kind": "smart_intent", "smart_intent": smart_hit}
        return {"kind": "os_skill", "os_skill": smart_hit}

    # Universal site fallback: "Open <any website>" (e.g. Internshala, Zerodha, NPTEL, any site on Earth)
    # Runs strictly AFTER local apps, folders, open windows, OS skills, and smart intents.
    univ_site = skydive_browser.parse_universal_site_request(core)
    if univ_site is not None:
        return {"kind": "universal_site", "query": univ_site}

    # Direct AI Q&A intelligence (ChatGPT Desktop / OpenAI Skydive style):
    # Answer general questions, explanations, summaries & quick drafts cleanly on screen
    # WITHOUT hijacking mouse/keyboard clicks on the user's browser!
    if re.match(
        r"^(?:what(?:'s| is| are| was| were| does| do| can)\b|"
        r"who(?:'s| is| are| was| were)\b|"
        r"why(?:'s| is| are| do| does| did)\b|"
        r"how(?:'s| to| do| does| can| should| much| many)\b|"
        r"when(?:'s| is| was| did| does)\b|"
        r"where(?:'s| is| are| was)\b|"
        r"explain\b|define\b|compare\b|difference\s+between\b|tell\s+me\s+(?:about|a|the)\b|"
        r"give\s+me\s+(?:an?\s+|some\s+)?(?:idea|summary|list|tips|steps|example)|"
        r"translate\b|summarize\b|summarise\b)",
        core,
        re.IGNORECASE,
    ) and not re.search(
        r"\b(?:on\s+(?:the|this|my)\s+screen|on\s+whatsapp|in\s+notepad|in\s+vs\s*code|in\s+edge|in\s+chrome|click|scroll|close|open\s+tab|active\s+(?:window|box|input)|cursor)\b",
        core,
        re.IGNORECASE,
    ):
        return {"kind": "direct_answer", "question": core}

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


def _address_focused(controls: list[dict]) -> bool:
    return any(c.get("focused") and c.get("editable") and c.get("control_type") != "document"
               and re.search(r"address|search or enter|omnibox", c.get("name", ""), re.I)
               for c in controls)


def _open_browser_tab(launch: str, url: str, fg: dict, runtime: ActiveSessionRuntime) -> dict:
    """Keep the active browser profile. Only type after observing a newly focused address bar."""
    if runtime.abort_flag.is_set() or not skydive_browser.safe_destination(url):
        return {"launched": False}
    proc = str(fg.get("process_name", "")).lower()
    if (proc in _BROWSER_PROC_NAMES and Path(launch).name.lower() == proc and fg.get("hwnd")
            and skydive_win32.get_foreground_window_info().get("hwnd") == fg["hwnd"]):
        skydive_win32.send_hotkey(["ctrl", "t"])
        for _ in range(4):
            if runtime.abort_flag.wait(0.12):
                return {"aborted": True}
            now = skydive_win32.get_foreground_window_info()
            if now.get("hwnd") != fg["hwnd"]:
                break
            if now == fg or not re.match(r"^(?:new tab|start page|speed dial|new private tab)\b", now.get("title", ""), re.I):
                continue
            controls = capture_uia_controls_sync(max_items=12, timeout_sec=0.65)
            if _address_focused(controls):
                if not runtime.abort_flag.is_set() and skydive_win32.get_foreground_window_info() == now:
                    sent = skydive_win32.send_unicode_text(
                        url, press_enter=True, clear_before=True, abort_flag=runtime.abort_flag)
                    return {"method": "new_tab", "launched": sent.get("typed", False)}
                break
    # OS URL handoff preserves existing pages even if browser UIA is unavailable.
    if runtime.abort_flag.is_set():
        return {"aborted": True}
    if launch:
        return skydive_win32.launch_target(launch, url)
    return skydive_win32.launch_target(url)


def _browser_history(direction: str, fg: dict, w: int, h: int, runtime: ActiveSessionRuntime) -> dict:
    """Open a toolbar history destination in another tab, leaving the active tab intact."""
    stopped = {"ok": False, "summary": "No available browser history destination. Kept the current tab."}
    if _is_veritas_browser_window(fg.get("title", ""), fg["process_name"].lower()):
        return stopped
    controls = capture_uia_controls_sync(max_items=140, timeout_sec=1.1)
    bars = [c for c in controls if c.get("source") == "foreground" and c.get("editable")
            and "address" in c.get("name", "").lower()]
    buttons = [c for c in controls if c.get("source") == "foreground" and c.get("enabled", True)
               and c.get("control_type") == "button" and re.match(rf"^{direction}\b", c["name"], re.I)
               and any(abs(c["norm_y"]-bar["norm_y"]) < 16 and c["norm_x"] < bar["norm_x"] for bar in bars)]
    if len(buttons) != 1 or runtime.abort_flag.is_set() or skydive_win32.get_foreground_window_info() != fg:
        return stopped
    x = denormalize_x(buttons[0]["norm_x"], w)
    y = denormalize_y(buttons[0]["norm_y"], h)
    _activate_link(x, y)
    return {"ok": True, "action": "click", "summary": f"Requested {direction} in a new tab."}


def _activate_link(x: int, y: int) -> None:
    try:
        skydive_win32.key_down("ctrl")
        skydive_win32.key_down("shift")
        skydive_win32.click_mouse(x, y)
    finally:
        try:
            skydive_win32.key_up("shift")
        finally:
            skydive_win32.key_up("ctrl")


_SEARCH_TITLE = re.compile(r"google search| - (?:microsoft )?bing|duckduckgo|search results|^repositories\b", re.I)
# A short-lived hint helps distinguish several open results tabs without storing browser history.
_recent_search: tuple[float, int, str] | None = None
_recent_query_lock = threading.Lock()
_recent_query_ctx: dict[str, Any] | None = None


def _record_recent_query(search_term: str = "", url: str = "", browser_launch: str = "") -> None:
    global _recent_query_ctx
    clean_term = " ".join((search_term or "").split()).strip()
    clean_url = str(url or "").strip()
    if not clean_term and not clean_url:
        return
    with _recent_query_lock:
        prev = dict(_recent_query_ctx) if _recent_query_ctx else {}
        _recent_query_ctx = {
            "search_term": clean_term or str(prev.get("search_term") or ""),
            "url": clean_url or str(prev.get("url") or ""),
            "browser_launch": str(browser_launch or prev.get("browser_launch") or ""),
            "at": time.monotonic(),
        }


def _get_recent_query(max_age_sec: float = 180.0) -> dict[str, Any] | None:
    with _recent_query_lock:
        if not _recent_query_ctx:
            return None
        if (time.monotonic() - float(_recent_query_ctx.get("at") or 0.0)) > max_age_sec:
            return None
        return dict(_recent_query_ctx)


async def _focus_browser_window_after_open(
    launch: str,
    prev_fg: dict[str, Any],
    runtime: ActiveSessionRuntime,
    expected_hint: str = "",
) -> int:
    """Bring the target browser window in front of Windows Skydive after opening a URL/tab."""
    if os.name != "nt" or os.environ.get("PYTEST_CURRENT_TEST"):
        return 0
    prev_hwnd = int(prev_fg.get("hwnd") or 0)
    prev_proc = str(prev_fg.get("process_name") or "").lower()
    want_proc = Path(launch).name.lower() if launch else ""
    if prev_proc in _BROWSER_PROC_NAMES and (not want_proc or want_proc == prev_proc) and not _is_veritas_browser_window(str(prev_fg.get("title") or ""), prev_proc):
        return prev_hwnd
    hint_low = (expected_hint or "").strip().lower()
    for attempt in range(10):
        if await _async_abortable_sleep(runtime, 0.08):
            return 0
        fg_now = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        fg_proc = str(fg_now.get("process_name") or "").lower()
        fg_hwnd = int(fg_now.get("hwnd") or 0)
        if fg_hwnd and fg_proc in _BROWSER_PROC_NAMES and not _is_veritas_browser_window(str(fg_now.get("title") or ""), fg_proc):
            if not want_proc or fg_proc == want_proc:
                return fg_hwnd
        if attempt in (0, 2, 5, 8):
            wins = await asyncio.to_thread(list_open_windows_sync, 16)
            candidates = []
            for w in wins:
                whwnd = int(w.get("hwnd") or 0)
                wproc = str(w.get("process") or "").lower()
                wtitle = str(w.get("title") or "")
                if not whwnd or wproc not in _BROWSER_PROC_NAMES:
                    continue
                if _is_veritas_browser_window(wtitle, wproc):
                    continue
                if want_proc and wproc != want_proc:
                    continue
                score = 2 if (hint_low and hint_low in wtitle.lower()) else 1
                candidates.append((score, whwnd))
            if candidates:
                candidates.sort(key=lambda item: item[0], reverse=True)
                target_hwnd = candidates[0][1]
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", target_hwnd)
                return target_hwnd
    return 0


def _matches_page(title: str, expected: str) -> bool:
    return " ".join(expected.casefold().split()) in " ".join(title.casefold().split())


async def _focus_search_page(runtime: ActiveSessionRuntime, fg: dict, w: int, h: int) -> str | None:
    """A typed follow-up may come from Skydive itself. Only switch to one unambiguous result tab."""
    items = await asyncio.to_thread(capture_uia_controls_sync, max_items=168, timeout_sec=1.1)
    tabs = [i for i in items if i.get("control_type") in ("tab", "tabitem")
            and i.get("source") == "foreground" and _SEARCH_TITLE.search(i.get("name", ""))]
    recent = _recent_search
    if recent and recent[1] == fg.get("hwnd") and time.monotonic() - recent[0] < 180:
        tabs = [i for i in items if i.get("control_type") in ("tab", "tabitem")
                and i.get("source") == "foreground" and _matches_page(i.get("name", ""), recent[2])]
    if len(tabs) != 1 or runtime.abort_flag.is_set() or skydive_win32.get_foreground_window_info() != fg:
        return None
    tab = tabs[0]
    x, y = denormalize_x(tab["norm_x"], w), denormalize_y(tab["norm_y"], h)
    runtime.last_agent_cursor = (x, y)
    await asyncio.to_thread(skydive_win32.click_mouse, x, y)
    return tab["name"]


async def _open_result_link(runtime: ActiveSessionRuntime, label: str, expected: str,
                            screen_w: int, screen_h: int) -> dict | None:
    """Require two consistent observations of the link and the same foreground page."""
    deadline = time.monotonic() + (7 if expected else 3)
    previous = None
    switched = False
    target_page = None
    initial = True
    while time.monotonic() < deadline:
        if runtime.abort_flag.is_set() or (not initial and await _async_abortable_sleep(runtime, .025 if previous and previous[1] else .12)):
            break
        initial = False
        fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        proc = str(fg.get("process_name", "")).lower()
        title = str(fg.get("title", ""))
        if target_page and target_page != (fg.get("hwnd"), title):
            break
        if proc not in _BROWSER_PROC_NAMES:
            if expected:
                continue
            break
        if _is_veritas_browser_window(title, proc):
            if not expected and not switched:
                switched = await _focus_search_page(runtime, fg, screen_w, screen_h)
                if not switched:
                    break
            continue
        if switched and not _matches_page(title, re.split(r" - (?:Memory usage|Sleeping tab)|, tab ", switched)[0]):
            continue
        if expected and not _matches_page(title, expected):
            continue
        target_page = (fg.get("hwnd"), title)
        items = await asyncio.to_thread(capture_uia_controls_sync, max_items=168, timeout_sec=1.1, browser_links=True)
        if expected == "Repositories" and re.fullmatch(r"[\w.-]+", label):
            hit = skydive_browser.repository_link(items, label)
        else:
            hit = skydive_browser.choose_link(items, label, search_page=bool(
                _SEARCH_TITLE.search(title) or expected))
        current = (fg, hit)
        if hit and previous == current:
            x, y = denormalize_x(hit["norm_x"], screen_w), denormalize_y(hit["norm_y"], screen_h)
            if runtime.abort_flag.is_set() or skydive_win32.get_foreground_window_info() != fg:
                break
            if hit.get("href"):
                result = await asyncio.to_thread(_open_browser_tab, proc, hit["href"], fg, runtime)
                if not result.get("launched"):
                    return None
                # Redirects and signed links can contain private parameters. Keep them out of receipts.
                hit = {k: v for k, v in hit.items() if k != "href"}
            else:
                runtime.last_agent_cursor = (x, y)
                await asyncio.to_thread(_activate_link, x, y)
            return hit
        previous = current
    return None


async def _play_visible_youtube_video(runtime: ActiveSessionRuntime, ordinal: str, title: str,
                                      screen_w: int, screen_h: int) -> dict | None:
    """Click a verified video in the current YouTube tab without opening its URL."""
    fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
    proc = str(fg.get("process_name", "")).lower()
    if proc not in _BROWSER_PROC_NAMES or runtime.abort_flag.is_set():
        return None
    if _is_veritas_browser_window(str(fg.get("title", "")), proc):
        tabs = await asyncio.to_thread(capture_uia_controls_sync, 160, .65)
        tab = actions.unique(tabs, r"(?:.+ - )?YouTube(?:[, ].*)?", ("tab", "tabitem"))
        if not tab or runtime.abort_flag.is_set() or skydive_win32.get_foreground_window_info() != fg:
            return None
        await asyncio.to_thread(skydive_win32.click_mouse, denormalize_x(tab["norm_x"], screen_w),
                                denormalize_y(tab["norm_y"], screen_h), "left", 1, 0.0)
        for _ in range(10):
            if await _async_abortable_sleep(runtime, .035):
                return None
            active = skydive_win32.get_foreground_window_info()
            if active.get("hwnd") != fg.get("hwnd"):
                return None
            if active != fg:
                fg = active
                break
    if (_is_veritas_browser_window(str(fg.get("title", "")), proc)
            or not re.search(r"(?:^|\s|[-|])YouTube(?:\s|$)", str(fg.get("title", "")), re.I)):
        return None
    for attempt in range(2):
        if runtime.abort_flag.is_set():
            return None
        items = await asyncio.to_thread(capture_uia_controls_sync, max_items=240,
                                        timeout_sec=1.15, browser_links=True)
        hit = skydive_browser.choose_youtube_video(items, ordinal, title)
        if not hit and not items and not attempt:
            continue
        if not hit and not title and ordinal in ("first", "top"):
            buttons = await asyncio.to_thread(capture_uia_controls_sync, max_items=80, timeout_sec=0.5,
                                              foreground_only=True)
            play = [item for item in buttons if item.get("source") == "foreground"
                    and item.get("control_type") == "button" and item.get("enabled", True)
                    and re.fullmatch(r"play(?: video)?", str(item.get("name", "")), re.I)
                    and 0 < item.get("norm_x", 0) < 999 and 0 < item.get("norm_y", 0) < 999]
            hit = play[0] if len(play) == 1 else None
        if hit:
            if runtime.abort_flag.is_set() or skydive_win32.get_foreground_window_info() != fg:
                return None
            x, y = denormalize_x(hit["norm_x"], screen_w), denormalize_y(hit["norm_y"], screen_h)
            runtime.last_agent_cursor = (x, y)
            await asyncio.to_thread(skydive_win32.click_mouse, x, y, "left", 1, 0.0)
            return {k: v for k, v in hit.items() if k != "href"}
        break
    return None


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
    confirm_whatsapp: bool = False,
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
            overlay_controller.show_status("Skydive · Guide spotlight", color="#38bdf8", visible=True, ttl_ms=5500)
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
    if parsed and parsed["kind"] == "whatsapp_confirm" and runtime.pending_action_id is not None:
        parsed["id"] = runtime.pending_action_id
    pending = get_pending_whatsapp_draft()
    if (not parsed or parsed["kind"] != "whatsapp_confirm") and re.fullmatch(
        r"(?:please )?(?:(?:click|tap|press|hit)(?: on)? (?:the )?)?(?:send(?: message)?|post|comment|enter|(?:voice |video |audio )?call)(?: now)?(?: button)?(?: (?:in|on) whatsapp(?: beta)?)?[.!?]*",
        goal.strip(), re.I,
    ) and (pending or re.search(r"whatsapp", goal, re.I) or _is_whatsapp(skydive_win32.get_foreground_window_info())):
        return {"used_model": "screen-first", "step_count": 0,
                "final_summary": "Review the pending action and say 'confirm' or 'cancel'." if pending else
                "Specify the WhatsApp contact and message or call type first, then confirm separately."}
    if parsed and (parsed["kind"] == "direct_type" and _is_whatsapp(skydive_win32.get_foreground_window_info())
                   or parsed["kind"] == "open_and_type" and "whatsapp" in parsed["target"]["name"].lower()):
        parsed = {"kind": "whatsapp_type_active", "message": parsed["text"], "target": parsed.get("target")}
    if parsed is None:
        if (re.search(r"\bwhats[ '’]?app\b", goal, re.I) or
                _is_whatsapp(skydive_win32.get_foreground_window_info())) and re.search(
            r"\b(?:delete|unsend|remove)\b.*\b(?:last\s+)?message\b", goal, re.I
        ):
            return {
                "used_model": "screen-first",
                "step_count": 0,
                "ok": False,
                "final_summary": (
                    "WhatsApp WebView2 does not safely expose sent-message delete menus for unattended deletion. "
                    "Hover your last message in WhatsApp, click the down arrow, and choose Delete → Delete for everyone."
                ),
            }
        if (re.search(r"\bwhats[ '’]?app\b", goal, re.I) or
                _is_whatsapp(skydive_win32.get_foreground_window_info())) and re.search(
            r"\b(?:contact|chat|message|msg|text|send|call|photo|picture|pdf|media|viewer)\b", goal, re.I):
            return {"used_model": "screen-first", "step_count": 0, "ok": False,
                    "final_summary": "I could not verify that WhatsApp action. Say the exact contact and message or call type."}
        ollama_skill = await asyncio.to_thread(
            skydive_os_skills.parse_os_skill_intent,
            goal,
            allow_ollama_router=True,
        )
        if ollama_skill is not None:
            parsed = {"kind": "os_skill", "os_skill": ollama_skill}
    if parsed is None:
        return None

    if require_safety_confirmations and parsed["kind"] not in ("os_skill", "opensky_local", "alarm_skill", "smart_intent", "social_post", "whatsapp_send", "whatsapp_confirm", "whatsapp_call", "whatsapp_close_media", "youtube_comment", "social_unclear"):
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
        # Mark verifies state through Windows. Its receipts need no desktop image.
        frame_hash = frame_url = ""
        if used_model not in ("mark-lviii", "mark-lviii-suite"):
            frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
            fname = f"{session_id}_{step_idx}.png"
            fpath = SKYDIVE_FRAMES_DIR / fname
            await asyncio.to_thread(fpath.write_bytes, frame.png_bytes)
            frame_hash, frame_url = frame.sha256, f"/api/skydive/frames/{fname}"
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
            frame_sha256=frame_hash,
            frame_url=frame_url,
            latency_ms=latency_ms,
            used_model=used_model,
        )
        runtime.emit("step", {"session_id": session_id, "model_used": used_model, "step": emitted})

    if kind == "social_post":
        t0 = time.perf_counter()
        org = await asyncio.to_thread(
            skydive_social_poster.organize_social_posts,
            str(parsed["topic"]),
            list(parsed["platforms"]),
            subreddit=str(parsed.get("subreddit") or ""),
            media_wanted=bool(parsed.get("media_wanted")),
            media_kind=str(parsed.get("media_kind") or "any"),
            folder_hint=str(parsed.get("folder_hint") or ""),
            media_query=str(parsed.get("media_query") or ""),
            media_count=int(parsed.get("media_count") or 1),
        )
        drafts = org.get("drafts") or []
        media_items = org.get("selected_media") or []
        prepared = []
        for idx, d in enumerate(drafts):
            prep = await asyncio.to_thread(
                skydive_social_poster.stage_and_open_social_post,
                d["platform"],
                d["title"],
                d["body"],
                subreddit=d.get("subreddit", ""),
                media_paths=[m["path"] for m in media_items] if idx == 0 else None,
                open_browser=True,
                copy_mode="media" if (idx == 0 and media_items) else "text",
            )
            prepared.append(prep)
        plat_names = ", ".join(d["display_name"] for d in drafts)
        media_msg = f" Attached/staged {len(media_items)} file(s): {', '.join(m['name'] for m in media_items)}." if media_items else ""
        summary = (
            f"Organized post for {plat_names} via {org.get('provider', 'local')}.{media_msg} "
            f"Opened composer tab(s) — review, press Ctrl+V if media is staged, and click Post when ready."
        )
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(1, "social_post", {"platforms": parsed["platforms"], "media_count": len(media_items), "provider": org.get("provider")}, summary, step_ms)
        return {"used_model": f"social-poster/{org.get('provider', 'local')}", "step_count": 1, "ok": True, "final_summary": summary}

    if kind == "alarm_skill":
        t0 = time.perf_counter()
        askill = parsed["alarm_skill"]
        skill_name = askill["skill"]
        args = askill.get("args") or {}
        if skill_name == "set_alarm":
            due_dt = datetime.fromtimestamp(float(args["due_ts"]))
            res_al = await asyncio.to_thread(
                skydive_alarms.create_alarm,
                due_dt,
                str(args.get("label") or ""),
                kind=str(args.get("kind") or "alarm"),
            )
            summary = res_al["summary"]
        elif skill_name == "list_alarms":
            active = await asyncio.to_thread(skydive_alarms.list_alarms)
            if not active:
                summary = "You have no active alarms or reminders."
            else:
                lines = [f"• {a['label']} ({a['due_local']})" for a in active[:8]]
                summary = f"Active alarms ({len(active)}): " + "; ".join(lines)
        elif skill_name == "cancel_alarm":
            removed = await asyncio.to_thread(skydive_alarms.cancel_matching_alarms, str(args.get("query") or ""))
            summary = f"Cancelled {removed} alarm(s)." if removed else "No matching active alarm found."
        else:
            return None
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(1, skill_name, args, summary, step_ms)
        return {"used_model": "skydive-alarms", "step_count": 1, "ok": True, "final_summary": summary}

    if kind == "smart_intent":
        t0 = time.perf_counter()
        si = parsed["smart_intent"]
        s_name = si["skill"]
        s_args = si.get("args") or {}
        if s_name == "instant_reply":
            summary = str(s_args.get("summary") or "")
        elif s_name == "battery_status":
            res_bat = await asyncio.to_thread(skydive_smart_intent.get_battery_status)
            summary = res_bat["summary"]
        elif s_name == "open_uri":
            res_uri = await asyncio.to_thread(
                skydive_smart_intent.execute_smart_uri,
                str(s_args.get("uri") or ""),
                str(s_args.get("label") or "App"),
            )
            summary = res_uri["summary"]
        else:
            return None
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(1, s_name, s_args, summary, step_ms)
        return {"used_model": str(si.get("routed_by") or "local-smart-intent"), "step_count": 1, "ok": True, "final_summary": summary}

    if kind == "open_target":
        target = parsed["target"]
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"Skydive · Opening {target['name']}…",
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
                    # If Skydive still holds foreground, actively bring the newly launched app in front.
                    if _is_veritas_browser_window(str(fg.get("title") or ""), str(fg.get("process_name") or "").lower()):
                        found_hwnd, _ = _find_open_hwnd_for_target(target, {}, wins or await asyncio.to_thread(list_open_windows_sync, 12))
                        if found_hwnd:
                            await asyncio.to_thread(skydive_win32.window_show_command, "focus", found_hwnd)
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

    if kind == "youtube_play":
        t0 = time.perf_counter()
        hit = await _play_visible_youtube_video(runtime, parsed["ordinal"], parsed["title"], screen_w, screen_h)
        if not hit:
            return {"used_model": "youtube-uia", "step_count": 0, "ok": False,
                    "final_summary": "Could not uniquely identify a visible video in the active YouTube tab. No click was made."}
        if show_overlay:
            ypx = denormalize_x(hit["norm_x"], screen_w)
            ypy = denormalize_y(hit["norm_y"], screen_h)
            overlay_controller.pulse_click(ypx, ypy, button="left", label=hit["name"][:40], color="#10b981", ttl_ms=2800)
            overlay_controller.show_status(f"Skydive · Playing '{hit['name'][:42]}'", color="#10b981", visible=True, ttl_ms=2800)
        await _record_step(1, "click", {"target": hit["name"], "source": "youtube-uia", "same_tab": True},
                           f"Click visible YouTube video: {hit['name']}",
                           int((time.perf_counter() - t0) * 1000),
                           norm_x=hit["norm_x"], norm_y=hit["norm_y"])
        return {"used_model": "youtube-uia", "step_count": 1,
                "final_summary": f"Clicked '{hit['name']}' in the current YouTube tab. Playback response not verified."}

    if (kind == "screen_click" and parsed["button"] == "left" and parsed["clicks"] == 1
            and not parsed.get("app_hint") and not re.search(r"\b(button|menu|icon|tab|field|box)\b", goal, re.I)):
        fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        if (str(fg.get("process_name", "")).lower() in _BROWSER_PROC_NAMES
                and _SEARCH_TITLE.search(str(fg.get("title", "")))):
            kind = "browser_link"
            parsed["label"] = parsed["target_text"]
    if kind == "direct_type" and parsed.get("press_enter"):
        fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        proc = str(fg.get("process_name", "")).lower()
        if proc in _BROWSER_PROC_NAMES:
            controls = await asyncio.to_thread(capture_uia_controls_sync, max_items=16, timeout_sec=0.8)
            if _address_focused(controls):
                query = parsed["text"]
                parsed = {"url": skydive_browser.browser_url(query, "search"), "browser_launch": proc,
                          "search_term": "", "query": query}
                kind = "browser_search"
    if kind == "direct_answer":
        question = str(parsed.get("question") or goal).strip()
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(f"Skydive · Thinking…", color="#38bdf8", visible=True, ttl_ms=10000)
        prov = _get_providers_module()
        if prov is None:
            return {"used_model": "local-answer", "step_count": 0, "ok": False,
                    "final_summary": "No AI provider module loaded. Add a Gemini, Groq, OpenAI, or Ollama setup in Settings."}
        ans_res = await asyncio.to_thread(
            prov.compose_text_sync,
            question,
            instruction=(
                "Answer clearly, directly, and concisely like ChatGPT Desktop (2–5 short sentences or tight bullets). "
                "Skip filler intros like 'Sure! Here is'."
            ),
            mode="answer",
            tone="concise",
            provider="auto",
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if not ans_res.get("ok"):
            err_txt = str(ans_res.get("error") or "Configure an AI key or local Ollama model in Settings to answer questions.")
            if show_overlay:
                overlay_controller.show_answer(question[:64], err_txt, color="#f59e0b", ttl_ms=6500)
            return {
                "used_model": str(ans_res.get("model") or "ai-answer"),
                "step_count": 0,
                "ok": False,
                "final_summary": err_txt,
            }
        answer_text = str(ans_res.get("text") or "").strip()
        model_tag = f"{ans_res.get('provider') or 'ai'}/{ans_res.get('model') or 'chat'}"
        if show_overlay:
            overlay_controller.show_answer(question[:64], answer_text, color="#38bdf8", ttl_ms=9000)
            overlay_controller.show_status(f"Skydive · Answered in {elapsed_ms}ms", color="#10b981", visible=True, ttl_ms=2600)
        await _record_step(
            1,
            "answer",
            {"question": question, "provider": ans_res.get("provider"), "model": ans_res.get("model"), "latency_ms": elapsed_ms},
            answer_text[:280],
            elapsed_ms,
        )
        return {
            "used_model": model_tag,
            "step_count": 1,
            "ok": True,
            "answer_card_shown": True,
            "final_summary": answer_text,
        }

    if kind == "universal_site":
        query = str(parsed.get("query") or "").strip()
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(f"Skydive · Finding {query}…", color="#38bdf8", visible=True, ttl_ms=3400)
        resolved_url, source = await asyncio.to_thread(skydive_browser.resolve_official_site_url, query)
        dest_url = resolved_url or skydive_browser.browser_url(query, "search")
        fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        proc = str(fg.get("process_name", "")).lower()
        launch = proc if proc in _BROWSER_PROC_NAMES else ""
        if runtime.abort_flag.is_set():
            return None
        result = await asyncio.to_thread(_open_browser_tab, launch, dest_url, fg, runtime)
        host_lbl = urllib.parse.urlsplit(dest_url).hostname or dest_url
        if result.get("launched") and result.get("method") != "new_tab":
            await _focus_browser_window_after_open(launch, fg, runtime, expected_hint=host_lbl.removeprefix("www."))
        _record_recent_query(search_term="", url=dest_url, browser_launch=launch)
        step_ms = int((time.perf_counter() - t0) * 1000)
        await _record_step(
            1,
            "browser_search",
            {"query": query, "url": dest_url, "source": source, **result},
            f"Open {dest_url} ({source})",
            step_ms,
        )
        if not result.get("launched"):
            return {"used_model": "win32-browser-fast", "step_count": 1, "ok": False,
                    "final_summary": f"Could not open browser for {query}."}
        if resolved_url:
            if show_overlay:
                overlay_controller.show_status(f"Skydive · Opened {host_lbl}", color="#10b981", visible=True, ttl_ms=2600)
            return {
                "used_model": f"universal-site-{source}",
                "step_count": 1,
                "ok": True,
                "final_summary": f"Opened {resolved_url} in a new tab ({source}).",
            }
        if show_overlay:
            overlay_controller.show_status(f"Skydive · Searched Google for {query}", color="#38bdf8", visible=True, ttl_ms=2800)
        return {
            "used_model": "universal-site-search",
            "step_count": 1,
            "ok": True,
            "final_summary": f"Could not verify an exact domain for '{query}'; opened Google Search so you can choose the official site.",
        }

    if kind in ("browser_search", "browser_link"):
        steps = 0
        summary = ""
        expected = ""
        if kind == "browser_search":
            url = parsed["url"]
            t0 = time.perf_counter()
            explicit_new_tab = bool(re.search(r"\b(?:new\s+tab|in\s+(?:the\s+)?(?:browser|edge|chrome|firefox|brave))\b", goal, re.I))
            if (
                url.rstrip("/") == "https://www.youtube.com"
                and not parsed.get("search_term")
                and not parsed.get("follow")
                and not explicit_new_tab
            ):
                yt_app = await asyncio.to_thread(skydive_os_skills._find_standalone_app_window, "youtube")
                if yt_app and yt_app.get("hwnd"):
                    await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(yt_app["hwnd"]))
                    if show_overlay:
                        overlay_controller.show_status(
                            f"Skydive · Focused desktop YouTube ({str(yt_app.get('title') or 'YouTube')[:30]})",
                            color="#10b981", visible=True, ttl_ms=2600,
                        )
                    await _record_step(1, "window_focus", {"hwnd": yt_app["hwnd"], "title": yt_app.get("title", "YouTube")},
                                       "Focus existing standalone YouTube desktop window", int((time.perf_counter() - t0) * 1000))
                    return {"used_model": "win32-browser-fast", "step_count": 1, "ok": True,
                            "final_summary": f"Focused your desktop YouTube window ({yt_app.get('title', 'YouTube')})."}
            fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            proc = str(fg.get("process_name", "")).lower()
            launch = parsed["browser_launch"] or (proc if proc in _BROWSER_PROC_NAMES else "")
            if show_overlay:
                host_lbl = urllib.parse.urlsplit(url).hostname or url
                overlay_controller.show_status(f"Skydive · Opening {host_lbl}…", color="#38bdf8", visible=True, ttl_ms=3200)
            if runtime.abort_flag.is_set():
                return None
            result = await asyncio.to_thread(_open_browser_tab, launch, url, fg, runtime)
            if runtime.abort_flag.is_set():
                return None
            if result.get("launched") and result.get("method") != "new_tab":
                host_hint = (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.").split(".")[0]
                await _focus_browser_window_after_open(launch, fg, runtime, expected_hint=parsed.get("search_term") or host_hint)
            await _async_abortable_sleep(runtime, 0.2)
            steps = 1
            await _record_step(1, "browser_search", {"url": url, "browser": launch, **result},
                               f"Open {url} in a new tab", int((time.perf_counter() - t0) * 1000))
            if not result.get("launched"):
                return {"used_model": "win32-browser-fast", "step_count": steps, "ok": False,
                        "final_summary": "Navigation stopped before the URL was submitted."}
            summary = f"Requested a new tab for {url}."
            _record_recent_query(
                search_term=str(parsed.get("search_term") or ""),
                url=url,
                browser_launch=launch,
            )
            global _recent_search
            repo_list = url.startswith("https://github.com/repos?") or url == "https://github.com/repos"
            expected = "Repositories" if repo_list else parsed["search_term"] or parsed["query"]
            site_hint = (urllib.parse.urlsplit(url).hostname or "").lower().split(".")
            site_hint = site_hint[-2] if len(site_hint) > 1 else ""
            if not parsed["search_term"] and not repo_list and site_hint:
                expected = site_hint
            if expected:
                current = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
                _recent_search = (time.monotonic(), current.get("hwnd"), expected)
            else:
                _recent_search = None
        label = parsed.get("follow") or parsed.get("label")
        if label:
            t0 = time.perf_counter()
            hit = await _open_result_link(runtime, label, expected, screen_w, screen_h)
            if hit:
                steps += 1
                if show_overlay:
                    bpx = denormalize_x(hit["norm_x"], screen_w)
                    bpy = denormalize_y(hit["norm_y"], screen_h)
                    overlay_controller.pulse_click(bpx, bpy, button="left", label=hit["name"][:40], color="#10b981", ttl_ms=2600)
                    overlay_controller.show_status(f"Skydive · Opened '{hit['name'][:42]}'", color="#10b981", visible=True, ttl_ms=2600)
                await _record_step(steps, "click", hit, f"Open link: {hit['name']}",
                                   int((time.perf_counter() - t0) * 1000),
                                   norm_x=hit["norm_x"], norm_y=hit["norm_y"])
                summary += f" Requested the link '{hit['name']}' in a new tab."
            else:
                summary += f" Could not identify '{label}' on the active page. No result was clicked."
        return {"used_model": "win32-browser-fast", "step_count": steps, "ok": not label or bool(hit), "final_summary": summary.strip()}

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
            fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            proc = str(fg.get("process_name", "")).lower()
            if url.lower().startswith(("http://", "https://")):
                result = await asyncio.to_thread(_open_browser_tab, proc if proc in _BROWSER_PROC_NAMES else "", url, fg, runtime)
                if not result.get("launched"):
                    return {"used_model": used_model, "step_count": 0, "final_summary": "Navigation stopped."}
            else:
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
        mouse_btn = str(parsed.get("button") or "left")
        mouse_clicks = int(parsed.get("clicks") or 1)
        t0 = time.perf_counter()
        original = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        if app_hint and app_hint.casefold() not in (
            str(original.get("title", "")) + " " + str(original.get("process_name", ""))
        ).casefold():
            win = await asyncio.to_thread(
                skydive_os_skills._find_matching_window,
                app_hint,
                exclude_veritas=("veritas" not in app_hint.lower() and "skydive" not in app_hint.lower()),
            )
            if win and win.get("hwnd"):
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", int(win["hwnd"]))
                original = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            if not win or original.get("hwnd") != win.get("hwnd"):
                return {"used_model": "screen-first", "step_count": 0,
                        "final_summary": f"Could not focus {app_hint}. No click was made."}

        def missed(reason):
            return {"used_model": "screen-first", "step_count": 0, "final_summary": reason}

        # Social feed helper: "click on the post" / "open the tweet" targets the in-feed post hyperlink,
        # NEVER the sidebar "Post" compose button and NEVER opens a new tab!
        _is_social_post_ref = bool(
            str(original.get("process_name", "")).lower() in _BROWSER_PROC_NAMES
            and re.fullmatch(
                r"(?:(?:the|this|that|first|top|latest|second|third)\s+)?(?:post|tweet|article|thread|status)(?:\s+(?:one|link))?",
                target_text.strip(),
                re.I,
            )
        )
        if _is_social_post_ref:
            feed_controls = await asyncio.to_thread(
                capture_uia_controls_sync, 168, 1.1, browser_links=True
            )
            _permalink_re = re.compile(r"/status/\d+|/comments/|/p/|/reel/", re.I)
            post_links = [
                c for c in feed_controls
                if c.get("source") == "foreground"
                and c.get("enabled", True)
                and c.get("control_type") == "hyperlink"
                and 200 <= int(c.get("norm_x") or 0) <= 780
                and 120 <= int(c.get("norm_y") or 0) <= 920
                and (
                    _permalink_re.search(str(c.get("href") or ""))
                    or len(str(c.get("name") or "").strip()) >= 12
                )
            ]
            # Group links sharing roughly the same vertical slot (~70 units) and pick the permalink
            # or longest descriptive link inside each post (never the sidebar "Post" compose button).
            deduped_posts: list[dict[str, Any]] = []
            for pl in sorted(post_links, key=lambda c: int(c.get("norm_y") or 0)):
                pl_y = int(pl.get("norm_y") or 0)
                if not deduped_posts or abs(pl_y - int(deduped_posts[-1].get("norm_y") or 0)) > 70:
                    deduped_posts.append(pl)
                else:
                    prev = deduped_posts[-1]
                    pl_is_perm = bool(_permalink_re.search(str(pl.get("href") or "")))
                    prev_is_perm = bool(_permalink_re.search(str(prev.get("href") or "")))
                    if (pl_is_perm and not prev_is_perm) or (
                        pl_is_perm == prev_is_perm
                        and len(str(pl.get("name") or "")) > len(str(prev.get("name") or ""))
                    ):
                        deduped_posts[-1] = pl
            ord_idx = 0
            low_tgt = target_text.lower()
            if "second" in low_tgt:
                ord_idx = 1
            elif "third" in low_tgt:
                ord_idx = 2
            if ord_idx < len(deduped_posts):
                chosen_post = deduped_posts[ord_idx]
                hit = {
                    "name": str(chosen_post.get("name") or target_text)[:80],
                    "control_type": "hyperlink",
                    "norm_x": int(chosen_post["norm_x"]),
                    "norm_y": int(chosen_post["norm_y"]),
                    "source": "uia_feed",
                    "score": 1.0,
                }
            else:
                hit = None
        else:
            hit = None

        taskbar = "taskbar" in target_text.lower()
        if hit is not None:
            pass
        elif _is_whatsapp(original) and not taskbar:
            controls = await asyncio.to_thread(capture_whatsapp_controls_fast_sync,
                                                original["hwnd"], "named", target_text)
            hit = skydive_grounding.choose_screen_target(
                [c for c in controls if c["control_type"] not in ("text", "group")], target_text)
        else:
            hit = await asyncio.to_thread(skydive_grounding.find_screen_target_sync,
                                          target_text, b"", screen_w, screen_h, allow_taskbar=taskbar)
        if hit is None and not runtime.abort_flag.is_set():
            frame = await asyncio.to_thread(capture_desktop_frame, 1440, 900, False)
            try:
                hit = await asyncio.wait_for(asyncio.to_thread(
                    skydive_grounding.find_screen_target_sync, target_text, frame.png_bytes,
                    screen_w, screen_h, allow_taskbar=taskbar), timeout=2.5)
            except asyncio.TimeoutError:
                return missed("Text recognition timed out. No click was made.")
        if not hit or hit.get("ambiguous"):
            # SYSTEMIC FIX: If literal UIA/OCR misses (e.g. "any news article", "sponsored ads",
            # "Reels icon on the left sidebar", partial headlines), hand off to the AI Vision/UIA
            # planner when a provider is configured — instead of hard-failing with "No click was made."!
            can_ai_plan = (
                not _is_whatsapp(original)
                and not _is_veritas_browser_window(original.get("title", ""), original.get("process_name", ""))
                and not taskbar
                and not parsed.get("avoid_window_close")
                and (
                    _is_openai_compat_configured()
                    or bool(str(getattr(settings, "gemini_api_key", "") or "").strip())
                )
            )
            if can_ai_plan:
                if show_overlay:
                    overlay_controller.show_status(
                        f"Skydive · Looking visually for '{target_text[:36]}'…",
                        color="#38bdf8", visible=True, ttl_ms=5000,
                    )
                return None
            return missed(f"Could not uniquely identify '{target_text}' in the active window. No click was made.")
        if parsed.get("avoid_window_close") and int(hit.get("norm_y") or 0) < 55 and int(hit.get("norm_x") or 0) > 940:
            return missed("Only the main window Close button was found, not a popup Close button. No click was made.")
        if _is_whatsapp(original) and re.match(
            r"^(?:send|(?:start )?(?:(?:voice|audio|video) )?call)\b", hit["name"], re.I
        ):
            return missed("Use the WhatsApp draft or call command and confirm it separately.")
        if re.search(r"\bYouTube\b", original.get("title", ""), re.I) and re.fullmatch(
            r"(?:post|comment|submit)(?: comment)?", hit["name"], re.I
        ):
            return missed("Use the YouTube comment command and confirm it separately.")
        if hit is not None:
            px = denormalize_x(hit["norm_x"], screen_w)
            py = denormalize_y(hit["norm_y"], screen_h)
            runtime.last_agent_cursor = (px, py)
            fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            if runtime.abort_flag.is_set() or fg != original:
                return missed("The window changed. No click was made.")
            if show_overlay:
                overlay_controller.move_cursor(px, py, label=hit["name"][:40], color="#38bdf8", ttl_ms=3200)
                overlay_controller.show_status(f"Skydive · Clicking '{hit['name'][:42]}'…", color="#38bdf8", visible=True, ttl_ms=3200)
            if (mouse_btn == "left" and hit.get("control_type") == "hyperlink"
                    and str(fg.get("process_name", "")).lower() in _BROWSER_PROC_NAMES
                    and re.search(r"\bYouTube\b", fg.get("title", ""), re.I)):
                confirmed = await _play_visible_youtube_video(runtime, "", hit["name"], screen_w, screen_h)
                if not confirmed:
                    # Fall back to direct in-place left click instead of opening a new tab
                    await asyncio.to_thread(skydive_win32.click_mouse, px, py, mouse_btn, mouse_clicks, 0.0)
            else:
                # Click directly in place on the current tab (posts, tweets, buttons, links)!
                await asyncio.to_thread(skydive_win32.click_mouse, px, py, mouse_btn, mouse_clicks, 0.0)
            if show_overlay:
                btn_lbl = "double" if mouse_clicks == 2 else mouse_btn
                # Snap ripple to actual physical Win32 cursor coordinate if it landed cleanly near target
                try:
                    cur_px, cur_py = _get_physical_cursor_pos()
                    rx, ry = (cur_px, cur_py) if (abs(cur_px - px) <= 24 and abs(cur_py - py) <= 24) else (px, py)
                except Exception:
                    rx, ry = px, py
                overlay_controller.pulse_click(rx, ry, button=btn_lbl, label=hit["name"][:40], color="#10b981", ttl_ms=2600)
                overlay_controller.show_status(f"Skydive · Clicked '{hit['name'][:42]}'", color="#10b981", visible=True, ttl_ms=2600)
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
                    "input_dispatched": True,
                },
                f"Screen-First {step_action} '{hit['name']}'",
                step_ms,
                norm_x=hit["norm_x"],
                norm_y=hit["norm_y"],
                actual_x=px,
                actual_y=py,
            )
            _record_last_screen_click(
                str(hit["name"]),
                app_hint=str(parsed.get("app_hint") or ""),
                button=mouse_btn,
                clicks=mouse_clicks,
                hwnd=int(fg.get("hwnd") or 0),
            )
            return {"used_model": f"screen-first-{hit['source']}", "step_count": 1,
                    "final_summary": f"Requested {step_action} on '{hit['name']}'. App response not verified."}

    if kind == "opensky_local" and parsed["opensky"]["action"] == "scroll":
        kind = "os_skill"
        parsed["os_skill"] = {"skill": "scroll", "args": {"direction": parsed["opensky"]["direction"], "magnitude": 90}}
    if kind == "opensky_local":
        cmd = parsed["opensky"]
        act_name = str(cmd["action"])
        t0 = time.perf_counter()

        def _exec_opensky_local_sync() -> dict[str, Any]:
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
        if _is_whatsapp(fg_now):
            return fg_now.get("hwnd")
        wins = await asyncio.to_thread(list_open_windows_sync, 36)
        matches = [w for w in wins if _is_whatsapp(w)]
        if len(matches) == 1:
            await asyncio.to_thread(skydive_win32.window_show_command, "focus", matches[0]["hwnd"])
        elif not matches:
            if not wa_target.get("launch"):
                requested = wa_target.get("name", "whatsapp beta")
                alternative = "whatsapp beta" if requested.lower() == "whatsapp" else "whatsapp"
                wa_target = (await asyncio.to_thread(resolve_app_or_folder_target, requested)
                             or await asyncio.to_thread(resolve_app_or_folder_target, alternative))
            if not wa_target or not wa_target.get("launch"):
                return None
            await asyncio.to_thread(skydive_win32.launch_target, wa_target["launch"])
        else:
            return None
        for _ in range(32):
            if await _async_abortable_sleep(runtime, .06):
                break
            fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            if _is_whatsapp(fg):
                return fg.get("hwnd")
        return None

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
                f"Skydive · Activating mic in {target['name']}…",
                color="#14b8a6",
                visible=True,
                ttl_ms=8000,
            )
        hwnd = await _focus_or_launch_whatsapp(target)
        uia_mic = await asyncio.to_thread(capture_whatsapp_controls_fast_sync, hwnd, "mic") if hwnd else []
        mic_btn, send_btn = _find_whatsapp_mic_button(uia_mic)
        if (mic_btn and not send_btn and not runtime.abort_flag.is_set()
                and skydive_win32.get_foreground_window_info().get("hwnd") == hwnd):
            px, py = await _click_uia_item(mic_btn)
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
                "final_summary": f"Clicked '{mic_btn['name']}' in {target['name']}. Recording not verified.",
            }
        if send_btn is not None:
            total_ms = int((time.perf_counter() - t0) * 1000)
            msg_warn = (
                f"{target['name']} is showing the 'Send' button instead of 'Voice message' because the compose box has draft text."
            )
            await _record_step(1, "whatsapp_mic_blocked", {"app": target["name"], "reason": "draft_text_present"}, msg_warn, total_ms)
            return {"used_model": "opensky-win32-fast", "step_count": 1, "final_summary": msg_warn}
        return {"used_model": "screen-first", "step_count": 0,
                "final_summary": "Could not verify one WhatsApp voice message button. No click was made."}

    if kind == "social_unclear":
        return {"used_model": "screen-first", "step_count": 0, "final_summary": parsed["reason"]}

    async def perform_social_action():
        t0 = time.perf_counter()
        previous_notice = ""
        def stopped(reason):
            return {"used_model": "screen-first", "step_count": 0, "final_summary": previous_notice + reason}

        draft = None
        editing = parsed.get("editing")
        if kind == "whatsapp_confirm":
            draft = _claim_pending_action(parsed["id"])
            if not draft:
                return stopped("No matching pending action. Nothing submitted.")
        elif not editing and kind != "whatsapp_close_media" and (previous := get_pending_whatsapp_draft()):
            if (kind != "whatsapp_send" or not parsed.get("contact") or not parsed.get("message")
                    or previous["action"] != "message"
                    or actions.same_name(previous["recipient"], parsed["contact"])):
                return stopped("Confirm or cancel the previous action first.")
            # Retire the old approval before changing chats. Never clear or send its text.
            if (runtime.pending_action_id not in (None, previous["id"])
                    or not _claim_pending_action(previous["id"])):
                return stopped("The pending action changed. Please repeat your request.")
            previous_notice = f"Left the draft for {previous['recipient']} unsent. "
        data = draft or parsed
        action = draft["action"] if draft else parsed.get("call", "comment" if kind == "youtube_comment" else "message")
        youtube = action == "comment"
        call = action in ("voice", "video")
        message = data.get("message", "")
        contact = data.get("contact", "")
        target = data.get("target") or {}
        cancel = draft and parsed["action"] == "cancel"
        if cancel and call:
            return {"used_model": "screen-first", "step_count": 0, "ok": True,
                    "final_summary": "Cancelled. No call was placed."}
        if draft:
            hwnd = draft["hwnd"]
            if skydive_win32.get_foreground_window_info().get("hwnd") != hwnd:
                await asyncio.to_thread(skydive_win32.window_show_command, "focus", hwnd)
                await _async_abortable_sleep(runtime, .05)
        if youtube:
            fg = skydive_win32.get_foreground_window_info()
            if draft and fg.get("hwnd") != hwnd:
                return stopped("Could not return to the video window. Nothing submitted.")
            if not parsed.get("active_only") and _is_veritas_browser_window(fg["title"], fg["process_name"]):
                tabs = await asyncio.to_thread(capture_uia_controls_sync, 160, .65)
                title = re.escape(draft["recipient"]) if draft else r".+"
                tab = actions.unique(tabs, title + r" - YouTube(?:[, ].*)?", ("tab", "tabitem"))
                if tab and not runtime.abort_flag.is_set() and skydive_win32.get_foreground_window_info() == fg:
                    await _click_uia_item(tab)
                    await _async_abortable_sleep(runtime, .12)
            hwnd = fg.get("hwnd")
        elif not draft:
            hwnd = await _focus_or_launch_whatsapp(target)
        if not hwnd:
            return stopped("Could not focus the app. Open it and try again.")

        def on_target():
            now = skydive_win32.get_foreground_window_info()
            app_ok = now.get("process_name", "").lower() in _BROWSER_PROC_NAMES if youtube else _is_whatsapp(now)
            return app_ok and now.get("hwnd") == hwnd and not runtime.abort_flag.is_set()

        viewer_clicked = False

        async def observe(check, seconds=1.5, stage="basic"):
            nonlocal viewer_clicked
            deadline = time.monotonic() + seconds
            while on_target() and time.monotonic() < deadline:
                if youtube:
                    rows = await asyncio.to_thread(capture_uia_controls_sync, 160, .75, action_fields=True)
                else:
                    rows = await asyncio.to_thread(
                        capture_whatsapp_controls_fast_sync, hwnd, stage, contact, action,
                        timeout_sec=deadline - time.monotonic()
                    )
                    if actions.possible_viewer(rows):
                        if not viewer_clicked:
                            if not await close_media_viewer(rows):
                                return []
                            viewer_clicked = True
                            deadline = time.monotonic() + seconds
                        if await _async_abortable_sleep(runtime, .03):
                            break
                        continue
                if on_target() and check(rows):
                    return rows
                if time.monotonic() >= deadline or await _async_abortable_sleep(runtime, .025):
                    break
            return []

        async def type_checked(text, replace):
            if not on_target() or "\n" in text or "\r" in text:
                return False
            result = await asyncio.to_thread(skydive_win32.send_unicode_text, text, press_enter=False,
                                              clear_before=replace, abort_flag=runtime.abort_flag, expected_hwnd=hwnd)
            return result.get("typed") and on_target()

        async def recorded(name, summary):
            summary = previous_notice + summary
            await _record_step(1, name, {"recipient": recipient, "action": action}, summary,
                               int((time.perf_counter()-t0)*1000))
            return {"used_model": "screen-first", "step_count": 1, "final_summary": summary}

        async def close_media_viewer(controls):
            if not on_target() or youtube:
                return False
            button = actions.viewer_close(controls)
            if not button and any(c.get("in_document") for c in controls):
                # A plain X must be accompanied by viewer tools in the same document.
                details = await asyncio.to_thread(capture_whatsapp_controls_fast_sync, hwnd, "viewer")
                button = actions.viewer_close(details)
            if not button or not on_target():
                return False
            await _click_uia_item(button)
            return True

        if kind == "whatsapp_close_media":
            recipient = ""
            action = "close_media"
            controls = await asyncio.to_thread(capture_whatsapp_controls_fast_sync, hwnd, "viewer")
            viewer_clicked = await close_media_viewer(controls)
            if not viewer_clicked:
                return stopped("No WhatsApp media viewer was safely closed.")
            if not await observe(lambda rows: actions.compose(rows) or actions.search_edit(rows)):
                return stopped("Clicked Close but could not verify the WhatsApp chat view.")
            return await recorded("whatsapp_close_media", "Closed the WhatsApp media viewer.")

        video = ""
        if draft:
            video = draft["video"]
            recipient = draft["recipient"]
        elif youtube:
            items = await observe(actions.video_id)
            video = actions.video_id(items)
            if not video:
                return stopped("Open a YouTube video. I could not verify the active video address.")
            recipient = skydive_win32.get_foreground_window_info()["title"].split(" - YouTube")[0]
        else:
            items = await observe(lambda rows: actions.in_contact_picker(rows) or actions.recipient(rows)
                                  or (contact and actions.unique(rows, r"New chat")))
            if contact and (actions.in_contact_picker(items) or not actions.same_name(actions.recipient(items), contact)):
                new_chat = actions.unique(items, r"New chat")
                if not on_target():
                    return stopped("WhatsApp lost focus. Nothing typed.")
                if actions.in_contact_picker(items):
                    opened = items
                elif new_chat:
                    await _click_uia_item(new_chat)
                    opened = await observe(
                        lambda rows: actions.unique(rows, r"Back") and actions.search_edit(rows),
                        3.5, stage="new_chat"
                    )
                else:
                    return stopped("Could not verify WhatsApp's New chat button.")
                search = actions.search_edit(opened)
                if not search or not on_target():
                    return stopped("New chat search did not open. No message was typed.")
                if not search.get("focused"):
                    await _click_uia_item(search)
                    focused_search = await observe(lambda r: (actions.search_edit(r) or {}).get("focused"),
                                                   stage="search")
                    if not focused_search:
                        return stopped("Could not verify the WhatsApp search focus. Nothing typed.")
                    search = actions.search_edit(focused_search)
                if not await type_checked(contact, bool(search.get("value"))):
                    return stopped("New chat search lost focus. No message was typed.")
                prior = None

                def stable(rows):
                    nonlocal prior
                    search_box = actions.verified_search(rows, search, contact)
                    row = actions.contact_row(rows, contact, search_box) if search_box else None
                    matched = row and prior and abs(row["norm_y"] - prior["norm_y"]) <= 4
                    prior = row
                    return matched

                rows = await observe(stable, 2, stage="new_row")
                row = prior if rows else None
                if not row or not on_target():
                    return stopped(f"No unique WhatsApp contact matched '{contact}'. Try the full saved name.")
                await _click_uia_item(row)
                items = await observe(lambda rows: actions.same_name(actions.recipient(rows), contact), 2, stage="recipient")
            recipient = actions.recipient(items)
            if not recipient or (contact and not actions.same_name(recipient, contact)):
                return stopped("WhatsApp recipient not verified. Nothing sent or called.")
            if not message and not call:
                return await recorded("whatsapp_open_chat", f"Opened the WhatsApp chat with {recipient}.")

        def same_target(rows):
            return actions.video_id(rows) == video if youtube else actions.recipient(rows) == recipient

        def editor_for(rows):
            return actions.compose(rows, youtube) if same_target(rows) else None

        if call:
            def call_button(rows):
                return actions.unique(rows, "(?:Voice|Audio) call" if action == "voice" else "Video call")
            rows = await observe(lambda rows: same_target(rows) and call_button(rows), stage="call")
            if not rows or not on_target():
                return stopped("Could not verify that contact and call button. No call was placed.")
            if draft:
                await _click_uia_item(call_button(rows))
                return await recorded("whatsapp_call", f"Pressed {action} call for {recipient}. Connection not verified.")
            summary = f"WhatsApp {action} call to {recipient}. Say 'confirm' to call or 'cancel'."
        else:
            if youtube and not draft:
                for attempt in range(5):
                    if not same_target(items) or not on_target():
                        return stopped("Video changed. No comment was posted.")
                    if actions.compose(items, True):
                        break
                    placeholder = actions.unique(items, r"Add a (?:public )?comment(?:…|\.\.\.)?")
                    if placeholder:
                        await _click_uia_item(placeholder)
                        break
                    if attempt == 4:
                        return stopped("Could not find an editable comment box. Check if comments are enabled.")
                    rect = skydive_win32.get_foreground_window_info()["rect"]
                    x = int(rect["left"] + (rect["right"]-rect["left"])*.4)
                    y = int(rect["top"] + (rect["bottom"]-rect["top"])*.78)
                    await asyncio.to_thread(skydive_win32.scroll_mouse, x, y, "down", 450, False,
                                            abort_flag=runtime.abort_flag)
                    await _async_abortable_sleep(runtime, .18)
                    items = await observe(same_target, .5)
            def editor_ready(rows):
                editor = editor_for(rows)
                if not editor or not draft or cancel or editor.get("value") != message:
                    return editor
                return actions.submit_button(rows, editor, youtube)

            if not draft and not youtube and editor_ready(items):
                rows = items
            else:
                rows = await observe(editor_ready, stage="submit" if draft and not cancel else "editor")
            editor = editor_for(rows)
            if not editor or not on_target():
                return stopped("Could not verify the destination and text box. Nothing submitted.")
            if draft and not cancel:
                if editor.get("value") != message:
                    return stopped("The draft changed or could not be read. Nothing submitted.")
                button = actions.submit_button(rows, editor, youtube)
                if not button or not on_target():
                    return stopped("Could not verify the submit button. Nothing submitted.")
                await _click_uia_item(button)
                cleared = await observe(lambda r: (editor_for(r) or {}).get("value") == "", .5, stage="editor")
                verb = "Comment" if youtube else "Send"
                result = "The editor cleared." if cleared else "The editor did not visibly clear."
                return await recorded("youtube_post" if youtube else "whatsapp_confirm_send",
                                      f"Pressed {verb} for {recipient}. {result} Delivery not verified.")
            if not editor.get("focused"):
                await _click_uia_item(editor)
                rows = await observe(lambda r: (editor_for(r) or {}).get("focused"), stage="editor")
                editor = editor_for(rows)
            before = draft or editing
            if not editor or editor.get("value") != (before["message"] if before else ""):
                return stopped("The editor contains other text or is unreadable. I left it untouched.")
            if editing and not _claim_pending_action(editing["id"]):
                return stopped("The draft has expired or changed.")
            expected = "" if cancel else message
            if not await type_checked(expected, bool(before)):
                return stopped("Input interrupted. Nothing submitted.")
            if not await observe(lambda r: (editor_for(r) or {}).get("value") == expected, stage="editor"):
                return stopped("Could not verify the editor contents. Nothing submitted.")
            if cancel:
                return await recorded("cancel_draft", "Draft cleared. Nothing submitted.")
            # Instant direct WhatsApp send when confirm_whatsapp is disabled (default on local desktop).
            # Always keeps exact recipient verification, compose-box verification & viewer close active!
            if not confirm_whatsapp and not youtube and not call:
                send_rows = await observe(
                    lambda r: (editor_for(r) or {}).get("value") == message and actions.submit_button(r, editor_for(r), False),
                    1.2,
                    stage="submit",
                )
                send_editor = editor_for(send_rows)
                send_btn = actions.submit_button(send_rows, send_editor, False) if send_editor else None
                if send_btn and send_editor and send_editor.get("value") == message and on_target():
                    if show_overlay and send_btn.get("norm_x") is not None and send_btn.get("norm_y") is not None:
                        spx = denormalize_x(send_btn["norm_x"], screen_w)
                        spy = denormalize_y(send_btn["norm_y"], screen_h)
                        overlay_controller.pulse_click(spx, spy, button="left", label=f"Send to {recipient}", color="#10b981", ttl_ms=2600)
                    await _click_uia_item(send_btn)
                    cleared = await observe(lambda r: (editor_for(r) or {}).get("value") == "", .9, stage="editor")
                    if not cleared and on_target():
                        # WhatsApp WebView2 sometimes swallows the icon click; retry once with Enter ONLY if exact message is still present
                        recheck = await observe(lambda r: (editor_for(r) or {}).get("value") == message, 0.35, stage="editor")
                        re_ed = editor_for(recheck)
                        if re_ed and re_ed.get("value") == message and on_target():
                            if not re_ed.get("focused"):
                                await _click_uia_item(re_ed)
                                await _async_abortable_sleep(runtime, 0.06)
                            await asyncio.to_thread(skydive_win32.press_key, "enter")
                            cleared = await observe(lambda r: (editor_for(r) or {}).get("value") == "", .85, stage="editor")
                    result = "The editor cleared." if cleared else "The editor did not visibly clear."
                    if show_overlay:
                        overlay_controller.show_status(
                            f"Skydive · {'Sent to ' + recipient if cleared else 'Verify send to ' + recipient}",
                            color="#10b981" if cleared else "#f59e0b", visible=True, ttl_ms=2800,
                        )
                    return await recorded("whatsapp_direct_send", f"Sent to {recipient}: {message}. {result}")
                # WebView2 / WhatsApp Beta fallback: if Send icon isn't exposed by UIA, press Enter on the verified focused composer
                if not on_target():
                    return stopped("WhatsApp lost focus before sending. Nothing submitted.")
                verify_rows = await observe(lambda r: (editor_for(r) or {}).get("value") == message, 0.5, stage="editor")
                verified_ed = editor_for(verify_rows)
                if not verified_ed or verified_ed.get("value") != message or not on_target():
                    return stopped("Could not verify recipient and message text. Nothing submitted.")
                if not verified_ed.get("focused"):
                    await _click_uia_item(verified_ed)
                    await _async_abortable_sleep(runtime, 0.06)
                await asyncio.to_thread(skydive_win32.press_key, "enter")
                cleared = await observe(lambda r: (editor_for(r) or {}).get("value") == "", .55, stage="editor")
                result = "The editor cleared." if cleared else "Pressed Enter; editor did not visibly clear."
                return await recorded("whatsapp_direct_send", f"Sent to {recipient}: {message}. {result}")
            summary = (f"Drafted public YouTube comment on {recipient}" if youtube else f"Drafted WhatsApp message for {recipient}")
            summary += f" — {message}. Say 'confirm' to submit or 'cancel'."
        set_pending_whatsapp_draft({"contact": contact, "recipient": recipient, "message": message,
                                    "target": target, "hwnd": hwnd, "action": action, "video": video})
        return await recorded("pending_" + action, summary)

    if kind in ("whatsapp_send", "whatsapp_type_active", "whatsapp_call", "youtube_comment", "whatsapp_confirm", "whatsapp_close_media"):
        # A second request must not move focus while the first one is checking
        # the composer or submitting. Confirmations retain their launch-time ID.
        async with _social_action_lock:
            if runtime.abort_flag.is_set():
                return {"used_model": "screen-first", "step_count": 0, "final_summary": "Action stopped."}
            return await perform_social_action()

    if kind == "os_skill":
        os_skill = parsed["os_skill"]
        t0 = time.perf_counter()
        cap_w, cap_h = (1920, 1080) if os_skill.get("skill") == "screenshot" else (960, 960)
        if os_skill["skill"] in ("scroll", "scroll_top", "scroll_bottom", "page_down", "page_up"):
            active = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            if _is_veritas_browser_window(active.get("title", ""), active.get("process_name", "").lower()):
                if not await _focus_search_page(runtime, active, screen_w, screen_h):
                    return {"used_model": used_model, "step_count": 0,
                            "final_summary": "Focus the page to scroll. No unique result tab was found."}
                if await _async_abortable_sleep(runtime, 0.09):
                    return None
        history = os_skill["skill"] in ("go_back", "go_forward")
        fg = await asyncio.to_thread(skydive_win32.get_foreground_window_info) if history else {}
        if str(fg.get("process_name", "")).lower() in _BROWSER_PROC_NAMES:
            res = await asyncio.to_thread(_browser_history, os_skill["skill"][3:], fg, screen_w, screen_h, runtime)
        else:
            res = await asyncio.to_thread(
                skydive_os_skills.execute_os_skill_sync,
                os_skill,
                abort_flag=runtime.abort_flag,
                capture_png_fn=lambda: capture_desktop_frame(cap_w, cap_h, True).png_bytes,
            )
        step_ms = int((time.perf_counter() - t0) * 1000)
        os_sum = str(res.get("summary") or f"Execute {os_skill['skill']}")
        if show_overlay:
            overlay_controller.show_status(
                f"Skydive · {os_sum[:64]}",
                color="#10b981" if res.get("ok", True) else "#f59e0b",
                visible=True,
                ttl_ms=2400,
            )
        await _record_step(
            1,
            str(res.get("action") or os_skill["skill"]),
            {"skill": os_skill["skill"], **res},
            os_sum,
            step_ms,
        )
        return {
            "used_model": used_model,
            "step_count": 1,
            "ok": res.get("ok", True),
            "final_summary": str(res.get("summary") or "Executed Windows OS command."),
        }

    if kind == "calc_compute":
        target = parsed["target"]
        expr = str(parsed["expr"])
        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"Skydive · Computing {expr}…",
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
                f"Skydive · Opening {target['name']}…",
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
                f"Skydive · Typing into {target['name']}…",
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

    if kind == "target_field_write":
        text_to_type = str(parsed["text"])
        field_hint = str(parsed.get("field_hint") or "").strip()
        app_hint = str(parsed.get("app_hint") or "").strip()
        press_enter = bool(parsed.get("press_enter"))
        target_hwnd = 0
        if app_hint:
            win = await asyncio.to_thread(skydive_os_skills._find_matching_window, app_hint, exclude_veritas=True)
            if not win or not win.get("hwnd"):
                return {
                    "used_model": "skydive-writer",
                    "step_count": 0,
                    "ok": False,
                    "final_summary": f"Could not find open window for '{app_hint}'.",
                }
            target_hwnd = int(win["hwnd"])

        t0 = time.perf_counter()
        if show_overlay:
            overlay_controller.show_status(
                f"Skydive · Writing into {field_hint or 'target field'}…",
                color="#14b8a6",
                visible=True,
                ttl_ms=10000,
            )
        write_res = await asyncio.to_thread(
            skydive_writer.insert_text_anywhere,
            text=text_to_type,
            mode="target_field",
            target_hwnd=target_hwnd,
            target_hint=field_hint,
            press_enter=press_enter,
            hide_overlay_first=False,
            confirm_whatsapp=confirm_whatsapp,
            require_safety_confirmations=require_safety_confirmations,
        )
        step_ms = int((time.perf_counter() - t0) * 1000)
        if not write_res.get("inserted"):
            return {
                "used_model": "skydive-writer",
                "step_count": 0,
                "ok": False,
                "final_summary": str(write_res.get("reason") or "Could not insert into target field."),
            }
        await _record_step(
            1,
            "write_field",
            {"text": text_to_type, "field_hint": field_hint, "app_hint": app_hint, **write_res},
            f"Write text into {write_res.get('field_name') or field_hint}",
            step_ms,
        )
        return {
            "used_model": "skydive-writer",
            "step_count": 1,
            "ok": True,
            "final_summary": str(write_res.get("summary") or f"Inserted {len(text_to_type)} characters into {field_hint}."),
        }

    if kind == "direct_type":
        text_to_type = str(parsed["text"])
        press_enter = bool(parsed["press_enter"])
        fg_info = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
        fg_title = str(fg_info.get("title") or "")
        fg_proc = str(fg_info.get("process_name") or "").lower()
        if _is_veritas_browser_window(fg_title, fg_proc):
            return None

        uia = await asyncio.to_thread(capture_uia_controls_sync, 16, 0.9)
        fg_ctrls = [c for c in uia if c.get("source") == "foreground"]
        if any(c.get("focused") and (c.get("is_password") or skydive_writer.is_password_control(c)) for c in fg_ctrls):
            return {
                "used_model": used_model,
                "step_count": 0,
                "ok": False,
                "final_summary": "Password fields are protected; please type directly in the app.",
            }
        has_active_or_editable = any(c.get("focused") or c.get("editable") for c in fg_ctrls)
        gui_focus_raw = await asyncio.to_thread(skydive_win32.get_gui_focus_info, int(fg_info.get("hwnd") or 0))
        gui_focus = gui_focus_raw if isinstance(gui_focus_raw, dict) else {}
        has_gui_focus = bool(gui_focus.get("caret_active") or gui_focus.get("hwnd_focus"))
        if not fg_info.get("hwnd") or (not fg_title and not has_active_or_editable and not has_gui_focus):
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
                "Skydive · Typing…",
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


def _is_openai_compat_configured() -> bool:
    prov = _get_providers_module()
    if prov is not None:
        try:
            return bool(prov.is_openai_compat_configured())
        except Exception:
            pass
    return bool(
        str(getattr(settings, "openai_api_key", "") or "").strip()
        or str(getattr(settings, "openai_base_url", "") or "").strip()
    )


def _resolve_openai_compat_key_for_engine() -> str:
    prov = _get_providers_module()
    if prov is not None:
        try:
            cfg = prov.resolve_openai_compat_config()
            return str(cfg.get("api_key") or "")
        except Exception:
            pass
    raw_key = str(getattr(settings, "openai_api_key", "") or "").strip()
    if raw_key:
        return raw_key
    if str(getattr(settings, "openai_base_url", "") or "").strip():
        return "local-no-key"
    return ""


def _generate_openai_compat_uia_step_sync(
    api_key: str,
    grounded_prompt: str,
    goal: str,
    mode: str,
    step_history: list[str],
    png_bytes: bytes | None = None,
) -> tuple[Any, str]:
    """Hybrid UIA + RapidOCR failover via unified providers service or direct OpenAI/Groq fallback."""
    prov = _get_providers_module()
    if prov is not None:
        return prov.plan_openai_compat_step_sync(
            grounded_prompt,
            goal,
            mode,
            step_history,
            png_bytes=png_bytes,
            api_key=api_key or None,
        )

    from openai import OpenAI

    base_url_cfg = str(getattr(settings, "openai_base_url", "") or "").strip() or None
    model_cfg = str(getattr(settings, "openai_model", "") or "").strip()
    is_groq = (not base_url_cfg) and api_key.startswith("gsk_")
    base_url = base_url_cfg or ("https://api.groq.com/openai/v1" if is_groq else None)
    all_candidates = (
        (model_cfg,)
        if model_cfg
        else (
            ("qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b")
            if is_groq
            else ("gpt-4o-mini", "gpt-4.1-mini")
        )
    )
    now_mono = time.monotonic()
    with _groq_cooldown_lock:
        candidates = [m for m in all_candidates if _groq_model_cooldowns.get(m, 0.0) <= now_mono] or list(all_candidates)

    client = OpenAI(api_key=api_key or "local-no-key", base_url=base_url, timeout=7.0, max_retries=0)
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
    """Interpret unresolved commands locally or via configured providers respecting settings.ai_provider."""
    from google import genai
    from google.genai import types

    if abort_flag is not None and abort_flag.is_set():
        raise _SkydiveAbortedError("Aborted before model call")

    ai_provider = str(getattr(settings, "ai_provider", "auto") or "auto").strip().lower()
    if ai_provider not in ("auto", "ollama", "openai_compat", "gemini"):
        ai_provider = "auto"

    pool = MODEL_POOLS.get(speed_tier, MODEL_POOLS["fast"])
    last_exc: Exception | None = None
    cached_grounded_prompt: str | None = None
    preferred_ollama_model = str(getattr(settings, "ollama_model", "") or "").strip()

    # 1. Local Ollama (first in "auto", and strictly isolated when ai_provider == "ollama")
    if ai_provider in ("auto", "ollama"):
        ollama_info = probe_local_ollama() if (goal.strip() or ai_provider == "ollama") else {"available": False}
        if ollama_info.get("available") and goal.strip():
            try:
                sw, sh = get_primary_screen_size()
                grounded = skydive_grounding.collect_grounded_screen_elements(
                    sw, sh, image_bytes=latest_png_bytes, include_ocr_on_sparse=True,
                )
                cached_grounded_prompt = str(grounded.get("prompt_text") or "")
                vision_models = list(ollama_info.get("vision_models") or [])
                chat_models = list(ollama_info.get("chat_models") or [])
                if latest_png_bytes and vision_models:
                    model = (
                        preferred_ollama_model
                        if preferred_ollama_model and preferred_ollama_model in vision_models
                        else vision_models[0]
                    )
                    return _generate_ollama_vision_step_sync(
                        model, ollama_info["base_url"], latest_png_bytes, goal, mode,
                        step_history or [], grounded_prompt=cached_grounded_prompt,
                    )
                if chat_models:
                    model = (
                        preferred_ollama_model
                        if preferred_ollama_model and preferred_ollama_model in chat_models
                        else next((m for m in chat_models if "qwen2.5" in m.lower()), chat_models[0])
                    )
                    return _generate_ollama_uia_step_sync(
                        model, ollama_info["base_url"], cached_grounded_prompt, goal,
                        mode, step_history or [],
                    )
                if ai_provider == "ollama":
                    raise RuntimeError("Local Ollama is running, but no models are installed.")
            except Exception as local_exc:
                last_exc = local_exc
                if ai_provider == "ollama":
                    raise RuntimeError(f"Local Ollama planner failed (AI_PROVIDER=ollama): {local_exc}") from local_exc
                logger.warning("Local Ollama planner unavailable; trying configured providers: %s", type(local_exc).__name__)
        elif ai_provider == "ollama":
            raise RuntimeError("Local Ollama provider is selected (AI_PROVIDER=ollama), but Ollama is offline or unavailable.")

    # 2. Fast-tier OpenAI-compat (or explicit ai_provider == "openai_compat")
    if ai_provider == "openai_compat" or (
        ai_provider == "auto"
        and speed_tier == "fast"
        and goal.strip()
        and latest_png_bytes is not None
        and _is_openai_compat_configured()
        and not _PIXEL_VISION_GOAL_RE.search(goal)
    ):
        if ai_provider == "openai_compat" and not _is_openai_compat_configured():
            raise RuntimeError("OpenAI-compatible provider selected, but neither OPENAI_API_KEY nor OPENAI_BASE_URL is configured.")
        try:
            sw, sh = get_primary_screen_size()
            grounded_fast = skydive_grounding.collect_grounded_screen_elements(
                sw,
                sh,
                image_bytes=latest_png_bytes,
                include_ocr_on_sparse=True,
            )
            cached_grounded_prompt = str(grounded_fast.get("prompt_text") or "")
            if ai_provider == "openai_compat" or grounded_fast.get("elements"):
                return _generate_openai_compat_uia_step_sync(
                    _resolve_openai_compat_key_for_engine(),
                    cached_grounded_prompt,
                    goal,
                    mode,
                    step_history or [],
                    png_bytes=latest_png_bytes,
                )
        except Exception as fast_exc:
            if ai_provider == "openai_compat":
                raise RuntimeError(f"OpenAI-compatible planner failed: {fast_exc}") from fast_exc
            logger.warning("Skydive OpenAI-compat fast-first skipped cleanly: %s", str(fast_exc)[:140])

    # 3. Gemini Computer Use (when ai_provider in ("auto", "gemini"))
    if ai_provider in ("auto", "gemini"):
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
            if ai_provider == "gemini":
                raise last_exc

    if ai_provider == "gemini":
        raise RuntimeError("Gemini planner could not interpret this command.") from last_exc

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

    # Tier 2 Failover: OpenAI-compat / Groq / OpenAI UIA + OCR Grounding
    if ai_provider == "auto" and _is_openai_compat_configured():
        try:
            logger.info("Failing over to Hybrid UIA+OCR planner (OpenAI-compat/Groq) after Gemini unavailability")
            return _generate_openai_compat_uia_step_sync(
                _resolve_openai_compat_key_for_engine(),
                grounded_prompt,
                goal,
                mode,
                step_history or [],
                png_bytes=latest_png_bytes,
            )
        except Exception as oai_exc:
            logger.warning("OpenAI-compat/Groq UIA failover failed cleanly: %s", str(oai_exc)[:160])

    raise RuntimeError("No planner could interpret this command. Try a specific app or visible control.") from last_exc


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
    confirm_whatsapp: bool = False,
    notify_whatsapp: bool = True,
    show_overlay: bool = True,
    auto_minimize_browser: bool = True,
) -> None:
    """Async background orchestrator running the Windows Skydive Computer Use loop."""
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
        if show_overlay and mode == "act" and not re.match(r"^(?:scroll|volume|mute|unmute|pause|resume)\b", goal.strip(), re.I):
            overlay_controller.show_status(
                f"Skydive · {goal.strip()[:64]}",
                color="#38bdf8",
                visible=True,
                ttl_ms=8000,
            )
        fast_res = await _try_fast_path_v2(
            session_id,
            runtime,
            goal=goal,
            mode=mode,
            screen_w=screen_w,
            screen_h=screen_h,
            verify_against_vault=verify_against_vault,
            require_safety_confirmations=require_safety_confirmations,
            confirm_whatsapp=confirm_whatsapp,
            show_overlay=show_overlay,
        )
        blocked = False
        if fast_res is not None:
            blocked = not fast_res.get("ok", fast_res.get("step_count") != 0)
            used_model = str(fast_res.get("used_model") or "win32-fast-path")
            step_index = int(fast_res.get("step_count") or 0)
            final_summary = str(fast_res.get("final_summary") or "Completed via Skydive v2.5 fast-path.")
        else:
            if show_overlay:
                overlay_controller.show_status(
                    f"Skydive · {'Working… (Esc ×2 stop)' if mode == 'act' else 'Guide mode…'}",
                    color="#14b8a6" if mode == "act" else "#38bdf8",
                    visible=True,
                )
            fg_pre = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
            fg_is_skydive = _is_veritas_browser_window(
                str(fg_pre.get("title") or ""),
                str(fg_pre.get("process_name") or "").lower(),
            )
            goal_mentions_skydive = bool(re.search(r"\b(?:skydive|veritas)\b", goal, re.I))
            if mode == "act" and (auto_minimize_browser or (fg_is_skydive and not goal_mentions_skydive)):
                minimized_windows = await asyncio.to_thread(_minimize_veritas_browser_windows)
                if minimized_windows:
                    await asyncio.sleep(0.28)

            initial_frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
            latest_png_bytes = initial_frame.png_bytes
            step_history: list[str] = []
            had_pointer_action = False
            any_visual_change = False
            transient_window_retries = 0
            visual_guard = skydive_opensky.OpenSkyVisualGuard()
            sys_instruction = _build_skydive_system_instruction(mode)
            os_ctx = await asyncio.to_thread(build_desktop_context_prompt, screen_w, screen_h, speed_tier != "fast")
            os_prompt_block = str(os_ctx.get("prompt_block") or "").strip()
            init_text = f"Goal ({mode.upper()} mode, screen {screen_w}x{screen_h}): {goal}"
            if os_prompt_block:
                init_text = f"{init_text}\n\n{os_prompt_block}"

            from google.genai import types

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
                observed_window = await asyncio.to_thread(skydive_win32.get_foreground_window_info)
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
                                overlay_controller.show_status("Skydive · Confirm required", color="#f59e0b", visible=True)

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
                                f"Skydive · {intent[:52] if intent else fname}",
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
                            goal,
                            observed_window,
                        )
                        if exec_res.get("blocked"):
                            reason_txt = str(exec_res.get("reason") or "")
                            if (
                                reason_txt == "The active window changed during planning."
                                and transient_window_retries < 2
                                and not runtime.abort_flag.is_set()
                            ):
                                transient_window_retries += 1
                                step_index = max(0, step_index - 1)
                                try:
                                    frame_disk_path.unlink(missing_ok=True)
                                except Exception:
                                    pass
                                if show_overlay:
                                    overlay_controller.clear_target()
                                    overlay_controller.show_status(
                                        "Skydive · Window updated, re-checking…",
                                        color="#38bdf8",
                                        visible=True,
                                        ttl_ms=5000,
                                    )
                                fresh_frame = await asyncio.to_thread(capture_desktop_frame, 960, 960, True)
                                latest_png_bytes = fresh_frame.png_bytes
                                contents.append(
                                    types.Content(
                                        role="user",
                                        parts=[
                                            types.Part.from_text(
                                                text=(
                                                    "The active window changed while you were planning the last step. "
                                                    "Re-observe this fresh screenshot and continue the user's goal accurately."
                                                )
                                            ),
                                            types.Part.from_bytes(data=fresh_frame.png_bytes, mime_type="image/png"),
                                        ],
                                    )
                                )
                                aborted_mid_turn = False
                                duplicate_type_stop = True
                                break
                            final_summary = reason_txt
                            blocked = aborted_mid_turn = True
                            break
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
                    # Always drive the Ghost Cursor + click ripple feedback after pointer/type actions
                    # (emerald on verified visual change, amber if click had no visible pixel diff)
                    if (
                        show_overlay
                        and mode == "act"
                        and not aborted_mid_turn
                        and not action_result.get("error")
                        and px_x is not None
                        and px_y is not None
                        and fname in ("click", "click_at", "double_click", "right_click", "move", "hover_at", "drag_and_drop", "type", "type_text_at")
                    ):
                        btn = "double" if fname == "double_click" else "right" if fname == "right_click" else "left"
                        if fname in ("click", "click_at", "double_click", "right_click"):
                            pulse_color = "#10b981" if (vg_changed and action_result.get("ok") is not False) else "#f59e0b"
                            overlay_controller.pulse_click(px_x, px_y, button=btn, label=intent[:44], color=pulse_color, ttl_ms=3400)
                        else:
                            overlay_controller.move_cursor(px_x, px_y, label=intent[:44], color="#38bdf8", ttl_ms=3200)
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
                    if transient_window_retries > 0 and not final_summary:
                        duplicate_type_stop = False
                        continue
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
                db_sess.status = "error" if blocked else "completed"
                if blocked:
                    db_sess.error_message = final_summary
                db_sess.final_summary = final_summary
            db_sess.model_used = used_model
            db_sess.ended_at = _utcnow()
            db.flush()
            cert_local = build_skydive_merkle_receipt(db, db_sess)
            payload_local = serialize_skydive_session(db_sess, include_steps=True)
            return cert_local, payload_local

        cert, payload_out = await asyncio.to_thread(_run_with_db_retry, _finalize_session_db)

        if show_overlay and mode == "act":
            overlay_controller.clear_target()
            quiet_micro_skill = bool(
                re.match(r"^(?:scroll|volume|mute|unmute|pause|resume)\b", goal.strip(), re.I)
                and not blocked
            )
            if blocked:
                overlay_controller.show_status(
                    "Skydive · Needs attention",
                    color="#f43f5e",
                    visible=True,
                    ttl_ms=7000,
                )
                if final_summary:
                    overlay_controller.show_answer(
                        goal.strip()[:64] or "Action failed",
                        final_summary,
                        color="#f43f5e",
                        ttl_ms=7500,
                    )
            elif final_summary:
                overlay_controller.show_status(
                    f"Skydive · {final_summary[:82]}",
                    color="#10b981",
                    visible=True,
                    ttl_ms=5200,
                )
                # Write full result / current situation onto the floating on-screen card
                # (direct_answer already wrote its rich formatted card; skip cards for rapid scroll/volume tweaks)
                already_showed_card = bool(fast_res and fast_res.get("answer_card_shown"))
                if not quiet_micro_skill and not already_showed_card:
                    overlay_controller.show_answer(
                        goal.strip()[:64] or "Done",
                        final_summary,
                        color="#10b981",
                        ttl_ms=6000,
                    )
        elif show_overlay and mode == "guide":
            # Auto-hide Guide spotlight banner cleanly after 5.5s so desktop UI is never blocked
            overlay_controller.show_status(
                "Skydive · Guide spotlight",
                color="#38bdf8",
                visible=True,
                ttl_ms=5500,
            )

        runtime.emit(
            payload_out["status"],
            {
                **({"error": final_summary} if payload_out["status"] == "error" else {}),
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
    confirm_whatsapp: bool = False,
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
    rt.pending_action_id = (get_pending_whatsapp_draft() or {}).get("id", "")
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
            confirm_whatsapp=confirm_whatsapp,
            notify_whatsapp=notify_whatsapp,
            show_overlay=show_overlay,
            auto_minimize_browser=auto_minimize_browser,
        )
    )
    return sess
