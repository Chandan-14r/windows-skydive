"""Global Win32 hotkey listener, pre-focus context cache, and desktop overlay bridge."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import sys
import threading
from typing import Any, Callable

from app.config import settings
from app.services import skydive_win32, skydive_writer

logger = logging.getLogger(__name__)

# Win32 RegisterHotKey constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_QUIT = 0x0012
WM_HOTKEY = 0x0312

_HOTKEY_ID = 0x534B  # "SK"
_MIN_OVERLAY_WIDTH = 520
_MAX_OVERLAY_WIDTH = 960
_MIN_OVERLAY_HEIGHT = 150
_MAX_OVERLAY_HEIGHT = 620

_MODIFIER_MAP: dict[str, int] = {
    "alt": MOD_ALT,
    "lalt": MOD_ALT,
    "ralt": MOD_ALT,
    "option": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "lctrl": MOD_CONTROL,
    "rctrl": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "lshift": MOD_SHIFT,
    "rshift": MOD_SHIFT,
    "win": MOD_WIN,
    "lwin": MOD_WIN,
    "rwin": MOD_WIN,
    "meta": MOD_WIN,
    "super": MOD_WIN,
}

_MODIFIER_ORDER: tuple[tuple[int, str], ...] = (
    (MOD_CONTROL, "ctrl"),
    (MOD_ALT, "alt"),
    (MOD_SHIFT, "shift"),
    (MOD_WIN, "win"),
)

_KEY_ALIASES: dict[str, tuple[int, str]] = {
    "space": (0x20, "space"),
    "spacebar": (0x20, "space"),
    "enter": (0x0D, "enter"),
    "return": (0x0D, "enter"),
    "tab": (0x09, "tab"),
    "esc": (0x1B, "esc"),
    "escape": (0x1B, "esc"),
    "backslash": (0xDC, "backslash"),
    "grave": (0xC0, "grave"),
    "backtick": (0xC0, "grave"),
    "`": (0xC0, "grave"),
}

_state_lock = threading.RLock()
_show_cb: Callable[[], Any] | None = None
_hide_cb: Callable[[], Any] | None = None
_resize_cb: Callable[[int, int], Any] | None = None
_visible: bool = False
_captured_ctx: dict[str, Any] | None = None

_hotkey_lock = threading.RLock()
_hotkey_thread: threading.Thread | None = None
_hotkey_tid: int = 0
_hotkey_stop_event = threading.Event()
_hotkey_active: bool = False
_hotkey_label: str = ""
_hotkey_error: str = ""


def parse_hotkey_spec(hotkey_str: str | None) -> tuple[int, int, str] | None:
    """Parse a hotkey spec like 'alt+space' or 'ctrl+shift+space' into (mods, vk, canonical_label).

    Returns None when disabled ('none', 'off', 'disabled', or empty).
    Raises ValueError on invalid syntax.
    """
    raw = str(hotkey_str or "").strip().lower()
    if not raw or raw in ("none", "off", "disabled"):
        return None

    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    keys: list[tuple[int, str]] = []
    for part in parts:
        if part in _MODIFIER_MAP:
            mods |= _MODIFIER_MAP[part]
            continue
        if part in _KEY_ALIASES:
            keys.append(_KEY_ALIASES[part])
            continue
        if len(part) == 1 and ("a" <= part <= "z" or "0" <= part <= "9"):
            keys.append((ord(part.upper()), part))
            continue
        if part.startswith("f") and part[1:].isdigit():
            fn = int(part[1:])
            if 1 <= fn <= 24:
                keys.append((0x6F + fn, f"f{fn}"))
                continue
        raise ValueError(f"Unsupported hotkey token {part!r} in {hotkey_str!r}.")

    if len(keys) != 1:
        raise ValueError(f"Hotkey {hotkey_str!r} must include exactly one primary key.")

    vk, key_label = keys[0]
    is_fn_key = 0x70 <= vk <= 0x87
    if mods == 0 and not is_fn_key:
        raise ValueError(f"Hotkey {hotkey_str!r} must include at least one modifier (ctrl, alt, shift, win).")

    mod_labels = [name for mask, name in _MODIFIER_ORDER if mods & mask]
    canonical = "+".join([*mod_labels, key_label])
    return (mods | MOD_NOREPEAT, vk, canonical)


def _normalize_target_dict(ctx: dict[str, Any] | None) -> dict[str, Any]:
    if not ctx:
        return {
            "hwnd": 0,
            "title": "",
            "process_name": "",
            "has_caret": False,
            "is_whatsapp": False,
            "is_youtube": False,
            "text_fields": [],
            "captured_at": "",
        }
    return {
        "hwnd": int(ctx.get("hwnd") or ctx.get("target_hwnd") or 0),
        "title": str(ctx.get("title") or ""),
        "process_name": str(ctx.get("process_name") or ""),
        "has_caret": bool(ctx.get("has_caret")),
        "is_whatsapp": bool(ctx.get("is_whatsapp")),
        "is_youtube": bool(ctx.get("is_youtube")),
        "text_fields": list(ctx.get("text_fields") or []),
        "captured_at": str(ctx.get("captured_at") or ""),
    }


def register_desktop_overlay(
    show_cb: Callable[[], Any],
    hide_cb: Callable[[], Any],
    resize_cb: Callable[[int, int], Any] | None = None,
) -> None:
    """Register PyWebView desktop overlay callbacks."""
    global _show_cb, _hide_cb, _resize_cb
    with _state_lock:
        _show_cb = show_cb
        _hide_cb = hide_cb
        _resize_cb = resize_cb


def unregister_desktop_overlay() -> None:
    """Clear PyWebView desktop overlay callbacks and reset visibility."""
    global _show_cb, _hide_cb, _resize_cb, _visible
    with _state_lock:
        _show_cb = None
        _hide_cb = None
        _resize_cb = None
        _visible = False


def get_captured_hwnd() -> int:
    """Return the last captured non-Skydive target HWND if still valid, else 0."""
    with _state_lock:
        ctx = _captured_ctx
    if not ctx:
        return 0
    hwnd = int(ctx.get("hwnd") or ctx.get("target_hwnd") or 0)
    if hwnd and skydive_writer._is_valid_window(hwnd):
        return hwnd
    return 0


def is_overlay_visible() -> bool:
    with _state_lock:
        return bool(_visible)


def get_active_hotkey() -> str:
    with _hotkey_lock:
        if _hotkey_active and _hotkey_label:
            return _hotkey_label
        if _hotkey_label:
            return _hotkey_label
    raw = (settings.overlay_hotkey or "alt+space").strip().lower()
    return raw or "alt+space"


def capture_pre_focus_context(force: bool = False, target_hwnd: int = 0) -> dict[str, Any]:
    """Capture target window context BEFORE overlay activation.

    If current foreground is non-Skydive, capture & cache it.
    If foreground IS Skydive/overlay, preserve previously captured non-Skydive HWND if valid
    (re-scanning it when force=True), or fall back to capture_target_context(0).
    """
    global _captured_ctx

    explicit_hwnd = int(target_hwnd or 0)
    if explicit_hwnd and skydive_writer._is_valid_window(explicit_hwnd):
        info = skydive_writer._get_window_info_for_hwnd(explicit_hwnd)
        if not skydive_writer._is_skydive_window(str(info.get("title") or ""), str(info.get("process_name") or "")):
            ctx = skydive_writer.capture_target_context(explicit_hwnd)
            with _state_lock:
                _captured_ctx = dict(ctx)
            return _normalize_target_dict(ctx)

    fg = skydive_win32.get_foreground_window_info()
    fg_hwnd = int(fg.get("hwnd") or 0)
    fg_title = str(fg.get("title") or "")
    fg_proc = str(fg.get("process_name") or "")

    if fg_hwnd and not skydive_writer._is_skydive_window(fg_title, fg_proc):
        ctx = skydive_writer.capture_target_context(fg_hwnd)
        with _state_lock:
            _captured_ctx = dict(ctx)
        return _normalize_target_dict(ctx)

    with _state_lock:
        prev_ctx = dict(_captured_ctx) if _captured_ctx else None

    prev_hwnd = int((prev_ctx or {}).get("hwnd") or (prev_ctx or {}).get("target_hwnd") or 0)
    if prev_hwnd and skydive_writer._is_valid_window(prev_hwnd):
        prev_title = str((prev_ctx or {}).get("title") or "")
        prev_proc = str((prev_ctx or {}).get("process_name") or "")
        if not skydive_writer._is_skydive_window(prev_title, prev_proc):
            if force:
                refreshed = skydive_writer.capture_target_context(prev_hwnd)
                if int(refreshed.get("hwnd") or refreshed.get("target_hwnd") or 0) > 0:
                    with _state_lock:
                        _captured_ctx = dict(refreshed)
                    return _normalize_target_dict(refreshed)
            return _normalize_target_dict(prev_ctx)

    fallback = skydive_writer.capture_target_context(0)
    fb_hwnd = int(fallback.get("hwnd") or fallback.get("target_hwnd") or 0)
    with _state_lock:
        _captured_ctx = dict(fallback) if fb_hwnd > 0 else None
    return _normalize_target_dict(fallback)


def get_overlay_context(refresh: bool = False) -> dict[str, Any]:
    """Return current overlay shell state, hotkey status, and captured target context."""
    with _state_lock:
        has_cache = _captured_ctx is not None
        prev_hwnd = int((_captured_ctx or {}).get("hwnd") or (_captured_ctx or {}).get("target_hwnd") or 0)
        desktop_shell = "pywebview" if (_show_cb is not None or _hide_cb is not None) else "browser"
        visible = bool(_visible)
        cached_copy = dict(_captured_ctx) if _captured_ctx else None

    if refresh or not has_cache or (prev_hwnd and not skydive_writer._is_valid_window(prev_hwnd)):
        target = capture_pre_focus_context(force=refresh)
    else:
        target = _normalize_target_dict(cached_copy)

    with _hotkey_lock:
        hotkey = get_active_hotkey()
        hotkey_active = bool(_hotkey_active)
        hotkey_error = str(_hotkey_error)

    return {
        "desktop_shell": desktop_shell,
        "hotkey": hotkey,
        "hotkey_active": hotkey_active,
        "hotkey_error": hotkey_error,
        "visible": visible,
        "target": target,
    }


def show_overlay_window(target_hwnd: int = 0) -> dict[str, Any]:
    """Capture target context BEFORE activating overlay, unstick modifiers, and show overlay."""
    global _visible
    capture_pre_focus_context(force=True, target_hwnd=target_hwnd)
    skydive_win32._release_stuck_modifiers_before_typing()

    with _state_lock:
        cb = _show_cb
        _visible = True
        mode = "pywebview" if cb is not None else "inline"

    if cb is not None:
        try:
            cb()
        except Exception as exc:
            logger.debug("Desktop overlay show callback failed: %s", exc)

    return {
        "shown": True,
        "mode": mode,
        "context": get_overlay_context(refresh=False),
    }


def hide_overlay_window(restore_focus: bool = True) -> dict[str, Any]:
    """Hide desktop overlay window and optionally restore foreground focus to captured target HWND."""
    global _visible
    with _state_lock:
        cb = _hide_cb
        _visible = False
    target_hwnd = get_captured_hwnd()

    if cb is not None:
        try:
            cb()
        except Exception as exc:
            logger.debug("Desktop overlay hide callback failed: %s", exc)

    restored = False
    if restore_focus and target_hwnd:
        try:
            restored = bool(skydive_win32.restore_foreground_window(target_hwnd))
        except Exception as exc:
            logger.debug("Failed to restore foreground window %s: %s", target_hwnd, exc)
            restored = False

    return {
        "hidden": True,
        "restored": restored,
        "target_hwnd": target_hwnd,
    }


def resize_overlay_window(width: int, height: int) -> dict[str, Any]:
    """Clamp overlay dimensions safely and invoke PyWebView resize callback if registered."""
    w = max(_MIN_OVERLAY_WIDTH, min(_MAX_OVERLAY_WIDTH, int(width)))
    h = max(_MIN_OVERLAY_HEIGHT, min(_MAX_OVERLAY_HEIGHT, int(height)))

    with _state_lock:
        cb = _resize_cb

    resized = False
    if cb is not None:
        try:
            cb(w, h)
            resized = True
        except Exception as exc:
            logger.debug("Desktop overlay resize callback failed: %s", exc)
            resized = False

    return {
        "resized": resized,
        "width": w,
        "height": h,
    }


def toggle_overlay_from_hotkey() -> dict[str, Any]:
    """Toggle overlay visibility on global hotkey: hide+restore if visible, else capture+show."""
    if is_overlay_visible():
        return hide_overlay_window(restore_focus=True)
    return show_overlay_window()


def _register_hotkey_with_fallback(user32: Any, hotkey_str: str) -> tuple[bool, str, str]:
    """Register requested hotkey via Win32 RegisterHotKey, falling back from alt+space to ctrl+shift+space."""
    parsed = parse_hotkey_spec(hotkey_str)
    if parsed is None:
        return (False, "none", "")

    mods, vk, canonical = parsed
    if user32.RegisterHotKey(None, _HOTKEY_ID, mods, vk):
        return (True, canonical, "")

    if canonical == "alt+space":
        fb_mods, fb_vk, fb_label = parse_hotkey_spec("ctrl+shift+space")  # type: ignore[misc]
        if user32.RegisterHotKey(None, _HOTKEY_ID, fb_mods, fb_vk):
            return (True, fb_label, "")
        return (
            False,
            canonical,
            "Could not register Alt+Space or fallback Ctrl+Shift+Space (already claimed by another app).",
        )

    return (
        False,
        canonical,
        f"Could not register global hotkey '{canonical}' (already claimed by another app).",
    )


def _get_win32_user32_kernel32() -> tuple[Any, Any]:
    user32 = skydive_win32._user32
    kernel32 = skydive_win32._kernel32
    if user32 is not None:
        for fn, argtypes, restype in (
            ("RegisterHotKey", [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT], wintypes.BOOL),
            ("UnregisterHotKey", [wintypes.HWND, ctypes.c_int], wintypes.BOOL),
            ("GetMessageW", [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT], ctypes.c_int),
            ("TranslateMessage", [ctypes.POINTER(wintypes.MSG)], wintypes.BOOL),
            ("DispatchMessageW", [ctypes.POINTER(wintypes.MSG)], ctypes.c_ssize_t),
            ("PostThreadMessageW", [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
        ):
            try:
                func = getattr(user32, fn, None)
                if func is not None and not getattr(func, "argtypes", None):
                    func.argtypes = argtypes
                    func.restype = restype
            except Exception:
                pass
    if kernel32 is not None:
        try:
            gtid = getattr(kernel32, "GetCurrentThreadId", None)
            if gtid is not None and not getattr(gtid, "argtypes", None):
                gtid.argtypes = []
                gtid.restype = wintypes.DWORD
        except Exception:
            pass
    return user32, kernel32


def start_global_hotkey(
    hotkey_str: str | None = None,
    *,
    _allow_in_test: bool = False,
) -> dict[str, Any]:
    """Start daemon Win32 RegisterHotKey message-pump thread (safe no-op during pytest or non-Windows)."""
    global _hotkey_thread, _hotkey_tid, _hotkey_active, _hotkey_label, _hotkey_error

    raw_spec = hotkey_str if hotkey_str is not None else settings.overlay_hotkey
    try:
        parsed = parse_hotkey_spec(raw_spec)
    except ValueError as exc:
        with _hotkey_lock:
            _hotkey_active = False
            _hotkey_label = str(raw_spec or "alt+space").strip().lower()
            _hotkey_error = str(exc)
            return {"hotkey": _hotkey_label, "hotkey_active": False, "hotkey_error": _hotkey_error}

    canonical = parsed[2] if parsed is not None else "none"

    if sys.platform != "win32" or (os.environ.get("PYTEST_CURRENT_TEST") and not _allow_in_test):
        with _hotkey_lock:
            _hotkey_active = False
            _hotkey_label = canonical
            _hotkey_error = ""
            return {"hotkey": canonical, "hotkey_active": False, "hotkey_error": ""}

    stop_global_hotkey()

    if parsed is None:
        with _hotkey_lock:
            _hotkey_active = False
            _hotkey_label = "none"
            _hotkey_error = ""
            return {"hotkey": "none", "hotkey_active": False, "hotkey_error": ""}

    user32, kernel32 = _get_win32_user32_kernel32()
    if user32 is None or kernel32 is None:
        with _hotkey_lock:
            _hotkey_active = False
            _hotkey_label = canonical
            _hotkey_error = "Win32 user32/kernel32 unavailable."
            return {"hotkey": canonical, "hotkey_active": False, "hotkey_error": _hotkey_error}

    ready_evt = threading.Event()
    _hotkey_stop_event.clear()

    def _pump_loop() -> None:
        global _hotkey_tid, _hotkey_active, _hotkey_label, _hotkey_error
        tid = int(kernel32.GetCurrentThreadId() or 0)
        ok, active_label, err_msg = _register_hotkey_with_fallback(user32, canonical)
        with _hotkey_lock:
            _hotkey_tid = tid if ok else 0
            _hotkey_active = ok
            _hotkey_label = active_label
            _hotkey_error = err_msg
        ready_evt.set()
        if not ok:
            return

        msg = wintypes.MSG()
        try:
            while not _hotkey_stop_event.is_set():
                rc = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if rc <= 0:
                    break
                if int(msg.message) == WM_HOTKEY and int(msg.wParam) == _HOTKEY_ID:
                    try:
                        toggle_overlay_from_hotkey()
                    except Exception as exc:
                        logger.debug("Hotkey toggle error: %s", exc)
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnregisterHotKey(None, _HOTKEY_ID)
            except Exception:
                pass
            with _hotkey_lock:
                _hotkey_active = False
                _hotkey_tid = 0

    thread = threading.Thread(target=_pump_loop, name="SkydiveOverlayHotkey", daemon=True)
    with _hotkey_lock:
        _hotkey_thread = thread
    thread.start()
    ready_evt.wait(timeout=1.5)

    with _hotkey_lock:
        return {
            "hotkey": _hotkey_label or canonical,
            "hotkey_active": bool(_hotkey_active),
            "hotkey_error": str(_hotkey_error),
        }


def stop_global_hotkey() -> None:
    """Cleanly stop the global Win32 hotkey message-pump thread and unregister hotkey."""
    global _hotkey_thread, _hotkey_tid, _hotkey_active
    with _hotkey_lock:
        thread = _hotkey_thread
        tid = _hotkey_tid
        _hotkey_stop_event.set()
        user32 = skydive_win32._user32

    if tid and user32 is not None:
        try:
            user32.PostThreadMessageW(int(tid), WM_QUIT, 0, 0)
        except Exception:
            pass

    if thread is not None and thread is not threading.current_thread() and thread.is_alive():
        thread.join(timeout=1.5)

    with _hotkey_lock:
        _hotkey_thread = None
        _hotkey_tid = 0
        _hotkey_active = False


def reconfigure_hotkey_if_running(hotkey_str: str | None) -> dict[str, Any]:
    """Restart the global hotkey listener if currently active, else update stored hotkey label."""
    global _hotkey_label, _hotkey_error
    raw = str(hotkey_str or settings.overlay_hotkey or "alt+space").strip().lower()
    parsed = parse_hotkey_spec(raw)
    canonical = parsed[2] if parsed is not None else "none"

    with _state_lock:
        overlay_registered = _show_cb is not None
    with _hotkey_lock:
        running = bool((_hotkey_thread is not None and _hotkey_thread.is_alive()) or _hotkey_active)

    if running or (overlay_registered and parsed is not None):
        return start_global_hotkey(canonical)

    with _hotkey_lock:
        _hotkey_label = canonical
        _hotkey_error = ""
    return {"hotkey": canonical, "hotkey_active": False, "hotkey_error": ""}
