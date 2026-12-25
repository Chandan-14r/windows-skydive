"""Native Win32 SendInput hardware actuation & PerMonitorV2 DPI primitives for VERITAS Skydive v2.0."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Literal, Sequence

from PIL import Image
import pyperclip

logger = logging.getLogger(__name__)

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

WHEEL_DELTA = 120

# Virtual Key (VK) constants
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_PAUSE = 0x13
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_SNAPSHOT = 0x2C
VK_INSERT = 0x2D
VK_DELETE = 0x2E
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_APPS = 0x5D
VK_DIVIDE = 0x6F
VK_ADD = 0x6B
VK_SUBTRACT = 0x6D
VK_NUMLOCK = 0x90
VK_SCROLL = 0x91
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5

_EXTENDED_VK_CODES: frozenset[int] = frozenset(
    {
        VK_LWIN,
        VK_RWIN,
        VK_APPS,
        VK_RCONTROL,
        VK_RMENU,
        VK_INSERT,
        VK_DELETE,
        VK_HOME,
        VK_END,
        VK_PRIOR,
        VK_NEXT,
        VK_LEFT,
        VK_UP,
        VK_RIGHT,
        VK_DOWN,
        VK_SNAPSHOT,
        VK_DIVIDE,
        VK_NUMLOCK,
    }
)

_KEY_NAME_TO_VK: dict[str, int] = {
    "backspace": VK_BACK,
    "back": VK_BACK,
    "tab": VK_TAB,
    "enter": VK_RETURN,
    "return": VK_RETURN,
    "kp_enter": VK_RETURN,
    "shift": VK_SHIFT,
    "shiftleft": VK_LSHIFT,
    "shift_l": VK_LSHIFT,
    "lshift": VK_LSHIFT,
    "shiftright": VK_RSHIFT,
    "shift_r": VK_RSHIFT,
    "rshift": VK_RSHIFT,
    "ctrl": VK_CONTROL,
    "control": VK_CONTROL,
    "control_l": VK_LCONTROL,
    "ctrlleft": VK_LCONTROL,
    "ctrl_l": VK_LCONTROL,
    "lctrl": VK_LCONTROL,
    "ctrlright": VK_RCONTROL,
    "control_r": VK_RCONTROL,
    "ctrl_r": VK_RCONTROL,
    "rctrl": VK_RCONTROL,
    "alt": VK_MENU,
    "altleft": VK_LMENU,
    "alt_l": VK_LMENU,
    "lalt": VK_LMENU,
    "option": VK_MENU,
    "altright": VK_RMENU,
    "alt_r": VK_RMENU,
    "ralt": VK_RMENU,
    "altgr": VK_RMENU,
    "pause": VK_PAUSE,
    "capslock": VK_CAPITAL,
    "caps_lock": VK_CAPITAL,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "space": VK_SPACE,
    "spacebar": VK_SPACE,
    "pageup": VK_PRIOR,
    "page_up": VK_PRIOR,
    "pgup": VK_PRIOR,
    "prior": VK_PRIOR,
    "pagedown": VK_NEXT,
    "page_down": VK_NEXT,
    "pgdn": VK_NEXT,
    "next": VK_NEXT,
    "end": VK_END,
    "home": VK_HOME,
    "left": VK_LEFT,
    "arrowleft": VK_LEFT,
    "up": VK_UP,
    "arrowup": VK_UP,
    "right": VK_RIGHT,
    "arrowright": VK_RIGHT,
    "down": VK_DOWN,
    "arrowdown": VK_DOWN,
    "printscreen": VK_SNAPSHOT,
    "print_screen": VK_SNAPSHOT,
    "prtsc": VK_SNAPSHOT,
    "insert": VK_INSERT,
    "ins": VK_INSERT,
    "delete": VK_DELETE,
    "del": VK_DELETE,
    "win": VK_LWIN,
    "winleft": VK_LWIN,
    "win_l": VK_LWIN,
    "lwin": VK_LWIN,
    "meta": VK_LWIN,
    "super": VK_LWIN,
    "super_l": VK_LWIN,
    "cmd": VK_LWIN,
    "command": VK_LWIN,
    "winright": VK_RWIN,
    "win_r": VK_RWIN,
    "rwin": VK_RWIN,
    "super_r": VK_RWIN,
    "apps": VK_APPS,
    "menu": VK_APPS,
    "numlock": VK_NUMLOCK,
    "scrolllock": VK_SCROLL,
    "add": VK_ADD,
    "numpad_add": VK_ADD,
    "subtract": VK_SUBTRACT,
    "numpad_subtract": VK_SUBTRACT,
    "volume_mute": VK_VOLUME_MUTE,
    "volumemute": VK_VOLUME_MUTE,
    "volume_down": VK_VOLUME_DOWN,
    "volumedown": VK_VOLUME_DOWN,
    "volume_up": VK_VOLUME_UP,
    "volumeup": VK_VOLUME_UP,
    "play_pause": VK_MEDIA_PLAY_PAUSE,
    "mediaplaypause": VK_MEDIA_PLAY_PAUSE,
    "next_track": VK_MEDIA_NEXT_TRACK,
    "prev_track": VK_MEDIA_PREV_TRACK,
    # Common OEM punctuation
    "plus": 0xBB,
    "+": 0xBB,
    "equal": 0xBB,
    "equals": 0xBB,
    "=": 0xBB,
    "minus": 0xBD,
    "_": 0xBD,
    "-": 0xBD,
    "comma": 0xBC,
    ",": 0xBC,
    "period": 0xBE,
    ".": 0xBE,
    "slash": 0xBF,
    "/": 0xBF,
    "semicolon": 0xBA,
    ";": 0xBA,
    "quote": 0xDE,
    "apostrophe": 0xDE,
    "'": 0xDE,
    "bracketleft": 0xDB,
    "[": 0xDB,
    "bracketright": 0xDD,
    "]": 0xDD,
    "backslash": 0xDC,
    "\\": 0xDC,
    "grave": 0xC0,
    "backtick": 0xC0,
    "`": 0xC0,
}

for _fn_idx in range(1, 25):
    _KEY_NAME_TO_VK[f"f{_fn_idx}"] = 0x6F + _fn_idx


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
_shell32 = ctypes.WinDLL("shell32", use_last_error=True) if sys.platform == "win32" else None
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if sys.platform == "win32" else None

_input_state_lock = threading.Lock()
_held_mouse_buttons: set[str] = set()
_held_key_vks: dict[int, bool] = {}

if _user32 is not None:
    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT
    _user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    _user32.MapVirtualKeyW.restype = wintypes.UINT
    _user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    _user32.VkKeyScanW.restype = ctypes.c_short
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = wintypes.BOOL
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.CountClipboardFormats.argtypes = []
    _user32.CountClipboardFormats.restype = ctypes.c_int
    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
    _user32.GetGUIThreadInfo.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL


def ensure_thread_dpi() -> None:
    """Set PerMonitorV2 DPI awareness on the calling thread cleanly."""
    if sys.platform != "win32" or _user32 is None:
        return
    try:
        if hasattr(_user32, "SetThreadDpiAwarenessContext"):
            _user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            _user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def get_cursor_pos() -> tuple[int, int]:
    """Return physical screen cursor coordinates (x, y) under PerMonitorV2 DPI."""
    ensure_thread_dpi()
    if _user32 is None:
        return (0, 0)
    pt = wintypes.POINT()
    if _user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return (0, 0)


def _query_process_name(pid: int) -> str:
    if not pid or _kernel32 is None:
        return ""
    handle = _kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
    except Exception:
        pass
    finally:
        _kernel32.CloseHandle(handle)
    return ""


def get_foreground_window_info() -> dict[str, Any]:
    """Return title, class_name, pid, process_name, hwnd, and physical rect for the foreground window."""
    ensure_thread_dpi()
    if _user32 is None:
        return {
            "hwnd": 0,
            "title": "",
            "class_name": "",
            "pid": 0,
            "process_name": "",
            "rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
        }
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return {
            "hwnd": 0,
            "title": "",
            "class_name": "",
            "pid": 0,
            "process_name": "",
            "rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
        }
    title = ""
    try:
        tlen = _user32.GetWindowTextLengthW(hwnd)
        if tlen > 0:
            tbuf = ctypes.create_unicode_buffer(tlen + 2)
            _user32.GetWindowTextW(hwnd, tbuf, tlen + 2)
            title = tbuf.value
    except Exception:
        pass

    class_name = ""
    try:
        cbuf = ctypes.create_unicode_buffer(256)
        if _user32.GetClassNameW(hwnd, cbuf, 256) > 0:
            class_name = cbuf.value
    except Exception:
        pass

    pid = wintypes.DWORD(0)
    try:
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    except Exception:
        pass
    proc_name = _query_process_name(int(pid.value))

    rect = wintypes.RECT()
    rect_dict = {"left": 0, "top": 0, "right": 0, "bottom": 0}
    try:
        if _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            rect_dict = {
                "left": int(rect.left),
                "top": int(rect.top),
                "right": int(rect.right),
                "bottom": int(rect.bottom),
            }
    except Exception:
        pass

    return {
        "hwnd": int(hwnd),
        "title": title,
        "class_name": class_name,
        "pid": int(pid.value),
        "process_name": proc_name,
        "rect": rect_dict,
    }


def get_gui_focus_info(hwnd: int = 0) -> dict[str, Any]:
    """Inspect Win32 GUI focus & caret state via GetGUIThreadInfo without mutating focus."""
    default: dict[str, Any] = {
        "hwnd": int(hwnd or 0),
        "hwnd_active": 0,
        "hwnd_focus": 0,
        "hwnd_caret": 0,
        "caret_active": False,
        "caret_rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
        "flags": 0,
    }
    if sys.platform != "win32" or _user32 is None:
        return default
    ensure_thread_dpi()
    try:
        target_hwnd = int(hwnd or 0) or int(_user32.GetForegroundWindow() or 0)
        if not target_hwnd:
            return default
        tid = int(_user32.GetWindowThreadProcessId(target_hwnd, None) or 0)
        if not tid:
            return {**default, "hwnd": target_hwnd}
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if not _user32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return {**default, "hwnd": target_hwnd}
        hwnd_active = int(gti.hwndActive or 0)
        hwnd_focus = int(gti.hwndFocus or 0)
        hwnd_caret = int(gti.hwndCaret or 0)
        flags = int(gti.flags or 0)
        rc = gti.rcCaret
        caret_rect = {
            "left": int(rc.left),
            "top": int(rc.top),
            "right": int(rc.right),
            "bottom": int(rc.bottom),
        }
        has_caret_rect = (int(rc.right) > int(rc.left)) or (int(rc.bottom) > int(rc.top))
        gui_caretblinking = 0x0001
        caret_active = bool(hwnd_caret or (flags & gui_caretblinking) or has_caret_rect)
        return {
            "hwnd": target_hwnd,
            "hwnd_active": hwnd_active,
            "hwnd_focus": hwnd_focus,
            "hwnd_caret": hwnd_caret,
            "caret_active": caret_active,
            "caret_rect": caret_rect,
            "flags": flags,
        }
    except Exception as exc:
        logger.debug("get_gui_focus_info failed: %s", exc)
        return default


def _send_inputs(inputs: list[INPUT]) -> int:
    if not inputs or _user32 is None:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return int(_user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


def _abs_mouse_coords(x: int, y: int) -> tuple[int, int, int]:
    """Convert physical pixel (x, y) to Win32 SendInput absolute [0..65535] coordinates."""
    ensure_thread_dpi()
    if _user32 is None:
        return (0, 0, MOUSEEVENTF_ABSOLUTE)
    vx = int(_user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    vy = int(_user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    vw = int(_user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    vh = int(_user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    if vw > 0 and vh > 0:
        cx = max(vx, min(vx + vw - 1, int(x)))
        cy = max(vy, min(vy + vh - 1, int(y)))
        dx = int(((cx - vx + 0.5) * 65535.0) / vw)
        dy = int(((cy - vy + 0.5) * 65535.0) / vh)
        return (
            max(0, min(65535, dx)),
            max(0, min(65535, dy)),
            MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        )
    sw = max(1, int(_user32.GetSystemMetrics(0)))
    sh = max(1, int(_user32.GetSystemMetrics(1)))
    cx = max(0, min(sw - 1, int(x)))
    cy = max(0, min(sh - 1, int(y)))
    dx = int(((cx + 0.5) * 65535.0) / sw)
    dy = int(((cy + 0.5) * 65535.0) / sh)
    return max(0, min(65535, dx)), max(0, min(65535, dy)), MOUSEEVENTF_ABSOLUTE


def _make_mouse_input(flags: int, dx: int = 0, dy: int = 0, mouse_data: int = 0) -> INPUT:
    return INPUT(
        type=INPUT_MOUSE,
        u=_INPUT_UNION(
            mi=_MOUSEINPUT(
                dx=int(dx),
                dy=int(dy),
                mouseData=ctypes.c_uint32(mouse_data).value,
                dwFlags=int(flags),
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def align_windows_pointer(x: int, y: int, *, tolerance_px: int = 2) -> tuple[int, int]:
    """OpenSky alignWindowsPointer: snap cursor cleanly via SetCursorPos if SendInput drifted."""
    ensure_thread_dpi()
    tx, ty = int(x), int(y)
    cur_x, cur_y = get_cursor_pos()
    if abs(cur_x - tx) <= tolerance_px and abs(cur_y - ty) <= tolerance_px:
        return cur_x, cur_y
    if _user32 is not None and not os.environ.get("PYTEST_CURRENT_TEST"):
        _user32.SetCursorPos(tx, ty)
        cur_x, cur_y = get_cursor_pos()
        if abs(cur_x - tx) > tolerance_px or abs(cur_y - ty) > tolerance_px:
            _user32.SetCursorPos(tx, ty)
            cur_x, cur_y = get_cursor_pos()
    return cur_x, cur_y


def is_user_holding_keys_or_mouse() -> bool:
    """OpenSky windowsTyping/button check (skips gamepad VKs 0xC3..0xDA to avoid false aborts)."""
    if sys.platform != "win32" or _user32 is None:
        return False
    try:
        for btn_vk in (0x01, 0x02, 0x04, 0x05, 0x06):
            if _user32.GetAsyncKeyState(btn_vk) < 0:
                return True
        for vk in range(8, 223):
            if 0xC3 <= vk <= 0xDA:
                continue
            if _user32.GetAsyncKeyState(vk) < 0:
                return True
    except Exception:
        return False
    return False


def move_mouse_smooth(
    x: int,
    y: int,
    duration: float = 0.0,
    steps: int = 1,
    abort_flag: threading.Event | None = None,
) -> tuple[int, int]:
    """Instant OpenSky hardware cursor move (or smooth interpolated move when duration/steps > 1)."""
    ensure_thread_dpi()
    tx, ty = int(x), int(y)
    sx, sy = get_cursor_pos()
    dist = ((tx - sx) ** 2 + (ty - sy) ** 2) ** 0.5
    if duration <= 0.01 or steps <= 1 or dist <= 48:
        dx, dy, abs_flag = _abs_mouse_coords(tx, ty)
        _send_inputs([_make_mouse_input(MOUSEEVENTF_MOVE | abs_flag, dx, dy)])
        return align_windows_pointer(tx, ty)

    n_steps = max(2, min(5, int(steps)))
    step_delay = min(0.035, float(duration)) / n_steps
    for i in range(1, n_steps + 1):
        if abort_flag is not None and abort_flag.is_set():
            break
        t = i / n_steps
        ease = 1.0 - (1.0 - t) ** 2
        ix = round(sx + (tx - sx) * ease)
        iy = round(sy + (ty - sy) * ease)
        dx, dy, abs_flag = _abs_mouse_coords(ix, iy)
        _send_inputs([_make_mouse_input(MOUSEEVENTF_MOVE | abs_flag, dx, dy)])
        if i < n_steps and step_delay > 0:
            time.sleep(step_delay)
    return align_windows_pointer(tx, ty)


def _button_flags(button: str) -> tuple[int, int]:
    btn = str(button or "left").strip().lower()
    if btn == "right":
        return MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    if btn == "middle":
        return MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    return MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP


def click_mouse(
    x: int | None = None,
    y: int | None = None,
    button: str = "left",
    clicks: int = 1,
    duration: float = 0.0,
    restore_cursor: bool = False,
) -> tuple[int, int]:
    """OpenSky instant pointer alignment + atomic SendInput click(s) with guaranteed release.

    When restore_cursor=True, the user's physical mouse is returned to its original
    coordinates right after the click so Skydive behaves like an independent AI cursor.
    """
    ensure_thread_dpi()
    orig_pos: tuple[int, int] | None = None
    if restore_cursor and x is not None and y is not None:
        try:
            orig_pos = get_cursor_pos()
        except Exception:
            orig_pos = None

    if x is not None and y is not None:
        move_mouse_smooth(int(x), int(y), duration=duration, steps=1)
    else:
        x, y = get_cursor_pos()

    btn = str(button or "left").strip().lower()
    down_flag, up_flag = _button_flags(btn)
    dx, dy, abs_flag = _abs_mouse_coords(int(x), int(y))
    n_clicks = max(1, int(clicks))
    try:
        for i in range(n_clicks):
            with _input_state_lock:
                _held_mouse_buttons.add(btn)
            try:
                if _send_inputs([_make_mouse_input(down_flag | abs_flag, dx, dy)]) != 1:
                    raise RuntimeError("Windows rejected mouse down.")
                time.sleep(0.004)
            finally:
                try:
                    if _send_inputs([_make_mouse_input(up_flag | abs_flag, dx, dy)]) != 1:
                        raise RuntimeError("Windows rejected mouse up.")
                finally:
                    with _input_state_lock:
                        _held_mouse_buttons.discard(btn)
            if i + 1 < n_clicks:
                time.sleep(0.042)
        clicked_pos = get_cursor_pos()
    finally:
        if orig_pos is not None:
            try:
                # Only restore if user did not move or hold their physical mouse during the click
                cur_x, cur_y = get_cursor_pos()
                near_target = abs(cur_x - int(x)) <= 12 and abs(cur_y - int(y)) <= 12
                if near_target and not is_user_holding_keys_or_mouse():
                    align_windows_pointer(orig_pos[0], orig_pos[1])
            except Exception:
                pass
    return clicked_pos


def mouse_down_at(x: int | None = None, y: int | None = None, button: str = "left") -> tuple[int, int]:
    """Move to (x, y) if given and hold mouse button down via SendInput."""
    ensure_thread_dpi()
    if x is not None and y is not None:
        move_mouse_smooth(int(x), int(y), duration=0.015, steps=2)
    else:
        x, y = get_cursor_pos()
    btn = str(button or "left").strip().lower()
    down_flag, _ = _button_flags(btn)
    dx, dy, abs_flag = _abs_mouse_coords(int(x), int(y))
    with _input_state_lock:
        _held_mouse_buttons.add(btn)
    _send_inputs([_make_mouse_input(down_flag | abs_flag, dx, dy)])
    return get_cursor_pos()


def mouse_up_at(x: int | None = None, y: int | None = None, button: str = "left") -> tuple[int, int]:
    """Move to (x, y) if given and release mouse button via SendInput."""
    ensure_thread_dpi()
    if x is not None and y is not None:
        move_mouse_smooth(int(x), int(y), duration=0.015, steps=2)
    else:
        x, y = get_cursor_pos()
    btn = str(button or "left").strip().lower()
    _, up_flag = _button_flags(btn)
    dx, dy, abs_flag = _abs_mouse_coords(int(x), int(y))
    _send_inputs([_make_mouse_input(up_flag | abs_flag, dx, dy)])
    with _input_state_lock:
        _held_mouse_buttons.discard(btn)
    return get_cursor_pos()


def drag_mouse(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    duration: float = 0.055,
    button: str = "left",
    abort_flag: threading.Event | None = None,
) -> tuple[int, int]:
    """Fast smooth SendInput drag with guaranteed button release even if aborted."""
    ensure_thread_dpi()
    sx, sy = int(start_x), int(start_y)
    ex, ey = int(end_x), int(end_y)
    move_mouse_smooth(sx, sy, duration=0.02, steps=3, abort_flag=abort_flag)
    if abort_flag is not None and abort_flag.is_set():
        return get_cursor_pos()

    btn = str(button or "left").strip().lower()
    down_flag, up_flag = _button_flags(btn)
    sdx, sdy, abs_flag = _abs_mouse_coords(sx, sy)
    with _input_state_lock:
        _held_mouse_buttons.add(btn)
    _send_inputs([_make_mouse_input(down_flag | abs_flag, sdx, sdy)])
    try:
        time.sleep(0.012)
        steps = 6
        step_delay = max(0.018, float(duration)) / steps
        for i in range(1, steps + 1):
            if abort_flag is not None and abort_flag.is_set():
                break
            t = i / steps
            ease = 1.0 - (1.0 - t) ** 2
            ix = round(sx + (ex - sx) * ease)
            iy = round(sy + (ey - sy) * ease)
            dx, dy, abs_flag = _abs_mouse_coords(ix, iy)
            _send_inputs([_make_mouse_input(MOUSEEVENTF_MOVE | abs_flag, dx, dy)])
            if i < steps:
                time.sleep(step_delay)
        time.sleep(0.012)
    finally:
        cur_x, cur_y = get_cursor_pos() if (abort_flag and abort_flag.is_set()) else (ex, ey)
        edx, edy, abs_flag = _abs_mouse_coords(cur_x, cur_y)
        _send_inputs([_make_mouse_input(up_flag | abs_flag, edx, edy)])
        with _input_state_lock:
            _held_mouse_buttons.discard(btn)
    return get_cursor_pos()


def scroll_mouse(
    x: int | None = None,
    y: int | None = None,
    direction: str = "down",
    magnitude: int = 360,
    smooth: bool = True,
    duration: float = 0.20,
    abort_flag: threading.Event | None = None,
    *,
    combine_notches: bool = False,
) -> tuple[int, int]:
    """Send whole wheel notches with optional pacing."""
    ensure_thread_dpi()
    if x is not None and y is not None:
        move_mouse_smooth(int(x), int(y), duration=0.02, steps=2, abort_flag=abort_flag)

    dir_low = str(direction or "down").strip().lower()
    flag = MOUSEEVENTF_HWHEEL if dir_low in ("left", "right") else MOUSEEVENTF_WHEEL
    sign = 1 if dir_low in ("up", "right") else -1
    # Some controls discard partial notches. Send the first notch immediately.
    count = max(1, min(48, round(abs(int(magnitude)) / 90)))
    delta = sign * WHEEL_DELTA
    if combine_notches and not smooth:
        # Chromium can drop wheel events issued within the same rendering frame.
        delta *= count
        count = 1
    delay = min(0.045, max(0.0, duration) / count) if smooth else 0
    for i in range(count):
        if abort_flag and abort_flag.is_set():
            break
        if _send_inputs([_make_mouse_input(flag, mouse_data=delta)]) != 1:
            raise RuntimeError("Windows did not accept the wheel input.")
        if delay and i + 1 < count:
            time.sleep(delay)
    return get_cursor_pos()


def resolve_vk(key_name: str) -> tuple[int, bool]:
    """Resolve key name to (virtual_key_code, is_extended)."""
    raw = str(key_name or "").strip()
    if not raw:
        raise ValueError("Empty key name")
    low = raw.lower().replace("-", "_")
    if low in _KEY_NAME_TO_VK:
        vk = _KEY_NAME_TO_VK[low]
        return vk, vk in _EXTENDED_VK_CODES

    if len(raw) == 1:
        ch = raw.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            vk = ord(ch)
            return vk, False
        if _user32 is not None:
            vk_scan = _user32.VkKeyScanW(raw)
            if vk_scan != -1:
                vk = vk_scan & 0xFF
                return vk, vk in _EXTENDED_VK_CODES

    if low in _KEY_NAME_TO_VK:
        vk = _KEY_NAME_TO_VK[low]
        return vk, vk in _EXTENDED_VK_CODES
    raise ValueError(f"Unsupported Windows virtual key: {key_name!r}")


def _make_vk_input(vk: int, *, key_up: bool = False, extended: bool | None = None) -> INPUT:
    is_ext = (vk in _EXTENDED_VK_CODES) if extended is None else extended
    flags = 0
    if is_ext:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    scan = int(_user32.MapVirtualKeyW(vk, 0)) if _user32 is not None else 0
    return INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=int(vk),
                wScan=scan,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def key_down(key_name: str) -> None:
    """Press and hold a single Windows key via SendInput (with KEYEVENTF_EXTENDEDKEY where required)."""
    ensure_thread_dpi()
    vk, is_ext = resolve_vk(key_name)
    with _input_state_lock:
        _held_key_vks[vk] = is_ext
    _send_inputs([_make_vk_input(vk, key_up=False, extended=is_ext)])


def key_up(key_name: str) -> None:
    """Release a single Windows key via SendInput."""
    ensure_thread_dpi()
    vk, is_ext = resolve_vk(key_name)
    _send_inputs([_make_vk_input(vk, key_up=True, extended=is_ext)])
    with _input_state_lock:
        _held_key_vks.pop(vk, None)


def release_all_held_inputs() -> int:
    """Emergency-release any mouse buttons or keyboard keys held by Skydive so cursor never sticks."""
    if sys.platform != "win32" or _user32 is None:
        return 0
    ensure_thread_dpi()
    released = 0
    with _input_state_lock:
        buttons = list(_held_mouse_buttons)
        vks = list(_held_key_vks.items())
        _held_mouse_buttons.clear()
        _held_key_vks.clear()

    if buttons:
        cx, cy = get_cursor_pos()
        dx, dy, abs_flag = _abs_mouse_coords(cx, cy)
        for btn in buttons:
            _, up_flag = _button_flags(btn)
            _send_inputs([_make_mouse_input(up_flag | abs_flag, dx, dy)])
            released += 1

    # Always release common modifier VKs if Windows reports they got stuck down synthetically
    mod_vks = {
        VK_CONTROL: False,
        VK_LCONTROL: False,
        VK_RCONTROL: True,
        VK_MENU: False,
        VK_LMENU: False,
        VK_RMENU: True,
        VK_SHIFT: False,
        VK_LSHIFT: False,
        VK_RSHIFT: False,
        VK_LWIN: True,
        VK_RWIN: True,
    }
    for vk, is_ext in vks:
        mod_vks[vk] = is_ext

    for vk, is_ext in mod_vks.items():
        if vk in dict(vks) or (_user32.GetAsyncKeyState(vk) & 0x8000):
            _send_inputs([_make_vk_input(vk, key_up=True, extended=is_ext)])
            released += 1
    return released


def press_key(key_name: str, hold_seconds: float = 0.015) -> None:
    """Press and release a single key via Win32 SendInput."""
    ensure_thread_dpi()
    vk, is_ext = resolve_vk(key_name)
    _send_inputs([_make_vk_input(vk, key_up=False, extended=is_ext)])
    if hold_seconds > 0:
        time.sleep(hold_seconds)
    _send_inputs([_make_vk_input(vk, key_up=True, extended=is_ext)])


def send_hotkey(keys: Sequence[str] | str, hold_seconds: float = 0.025) -> bool:
    """Press a key chord cleanly via Win32 SendInput and release in reverse order."""
    ensure_thread_dpi()
    if isinstance(keys, str):
        key_list = [part.strip() for part in keys.split("+") if part.strip()]
    else:
        key_list = [str(k).strip() for k in keys if str(k).strip()]
    if not key_list:
        raise ValueError("Empty hotkey sequence")

    resolved = [resolve_vk(k) for k in key_list]
    pressed: list[tuple[int, bool]] = []
    sent_ok = True
    try:
        for vk, is_ext in resolved:
            if _send_inputs([_make_vk_input(vk, key_up=False, extended=is_ext)]) == 0:
                sent_ok = False
            pressed.append((vk, is_ext))
            time.sleep(0.012)
        if hold_seconds > 0:
            time.sleep(hold_seconds)
    finally:
        for vk, is_ext in reversed(pressed):
            if _send_inputs([_make_vk_input(vk, key_up=True, extended=is_ext)]) == 0:
                sent_ok = False
            time.sleep(0.008)
    return sent_ok


_WINUI3_SLOW_PROCS: frozenset[str] = frozenset(
    {
        "notepad.exe",
        "explorer.exe",
        "applicationframehost.exe",
        "calculatorapp.exe",
        "systemsettings.exe",
        "shellexperiencehost.exe",
        "searchhost.exe",
    }
)


_TERMINAL_PROCS: frozenset[str] = frozenset(
    {
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "windowsterminal.exe",
        "openconsole.exe",
        "conhost.exe",
        "wsl.exe",
        "mintty.exe",
        "wezterm-gui.exe",
    }
)


def _release_stuck_modifiers_before_typing() -> None:
    """Release any stuck Ctrl/Alt/Shift/Win state so typed characters never mutate into hotkeys."""
    if sys.platform != "win32" or _user32 is None or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    mods = (
        (VK_CONTROL, False),
        (VK_LCONTROL, False),
        (VK_RCONTROL, True),
        (VK_MENU, False),
        (VK_LMENU, False),
        (VK_RMENU, True),
        (VK_SHIFT, False),
        (VK_LSHIFT, False),
        (VK_RSHIFT, False),
        (VK_LWIN, True),
        (VK_RWIN, True),
    )
    ups = [_make_vk_input(vk, key_up=True, extended=ext) for vk, ext in mods if _user32.GetAsyncKeyState(vk) < 0]
    if ups:
        _send_inputs(ups)
        time.sleep(0.01)


def _is_unmocked_win32_in_pytest() -> bool:
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return isinstance(_user32, ctypes.WinDLL) and hasattr(getattr(_user32, "CountClipboardFormats", None), "argtypes")


def _clipboard_text_only_safe() -> bool:
    """Return True when clipboard is empty or holds text only (preserves user images/files)."""
    if sys.platform != "win32" or _user32 is None or _is_unmocked_win32_in_pytest():
        return False
    try:
        cnt = int(_user32.CountClipboardFormats())
        if cnt == 0:
            return True
        CF_TEXT = 1
        CF_UNICODETEXT = 13
        CF_LOCALE = 16
        CF_OEMTEXT = 7
        text_cnt = sum(
            1
            for fmt in (CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE)
            if _user32.IsClipboardFormatAvailable(fmt)
        )
        return bool(_user32.IsClipboardFormatAvailable(CF_UNICODETEXT)) and cnt <= text_cnt + 1
    except Exception:
        return False


def _norm_clipboard_text(val: str | None) -> str:
    return str(val or "").replace("\r\n", "\n").replace("\r", "\n")


def _clear_clipboard() -> bool:
    if sys.platform != "win32" or _user32 is None:
        return False
    for attempt in range(4):
        try:
            if _user32.OpenClipboard(0):
                try:
                    _user32.EmptyClipboard()
                    return True
                finally:
                    _user32.CloseClipboard()
        except Exception:
            pass
        if attempt < 3:
            time.sleep(0.02)
    return False


def _send_unicode_segment(
    segment: str,
    per_char_delay: float = 0.015,
    *,
    expected_hwnd: int = 0,
    abort_flag: threading.Event | None = None,
) -> tuple[bool, str]:
    """OpenSky typeWindowsText: separate key-down & key-up per UTF-16 code unit with HWND lock."""
    if not segment:
        return True, ""
    utf16 = segment.encode("utf-16-le")
    for idx in range(0, len(utf16), 2):
        if abort_flag is not None and abort_flag.is_set():
            return False, "Typing aborted"
        if (
            expected_hwnd
            and _user32 is not None
            and int(_user32.GetForegroundWindow() or 0) != expected_hwnd
        ):
            return False, "Target window focus changed during typing"

        unit = int.from_bytes(utf16[idx : idx + 2], "little")
        down_inp = INPUT(
            type=INPUT_KEYBOARD,
            u=_INPUT_UNION(
                ki=_KEYBDINPUT(wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
            ),
        )
        up_inp = INPUT(
            type=INPUT_KEYBOARD,
            u=_INPUT_UNION(
                ki=_KEYBDINPUT(
                    wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
                )
            ),
        )
        if _send_inputs([down_inp]) == 0 or _send_inputs([up_inp]) == 0:
            return False, "Input blocked by Windows privilege boundary (UIPI) or system focus protection."
        if per_char_delay > 0:
            time.sleep(per_char_delay)
    return True, ""


def _paste_preserving_clipboard(text: str, *, expected_hwnd: int = 0) -> bool:
    """OpenSky paste.js pattern: save clipboard, write text, verify readback & HWND, Ctrl+V, restore/clear."""
    was_empty = False
    old_clip: str | None = None
    try:
        if _user32 is not None and int(_user32.CountClipboardFormats()) == 0:
            was_empty = True
        else:
            old_clip = pyperclip.paste()
    except Exception:
        old_clip = None

    norm_target = _norm_clipboard_text(text)
    try:
        pyperclip.copy(text)
        time.sleep(0.035)
        if _norm_clipboard_text(pyperclip.paste()) != norm_target:
            return False
        if (
            expected_hwnd
            and _user32 is not None
            and int(_user32.GetForegroundWindow() or 0) != expected_hwnd
        ):
            return False
        if send_hotkey(["ctrl", "v"], hold_seconds=0.025) is False:
            return False
        time.sleep(0.10)
        return True
    except Exception as exc:
        logger.debug("Clipboard paste fallback failed: %s", exc)
        return False
    finally:
        try:
            cur_clip = _norm_clipboard_text(pyperclip.paste())
        except Exception:
            cur_clip = None
        if cur_clip == norm_target:
            if was_empty:
                _clear_clipboard()
            elif old_clip is not None:
                for attempt in range(4):
                    try:
                        pyperclip.copy(old_clip)
                        break
                    except Exception:
                        if attempt < 3:
                            time.sleep(0.02)


def send_unicode_text(
    text: str,
    press_enter: bool = False,
    clear_before: bool = False,
    *,
    abort_flag: threading.Event | None = None,
    expected_hwnd: int | None = None,
) -> dict[str, Any]:
    """OpenSky-hardened zero-typo typing: modifier unstick + verified paste + HWND-locked VK_PACKET."""
    ensure_thread_dpi()
    _release_stuck_modifiers_before_typing()
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if expected_hwnd is None:
        expected_hwnd = int(_user32.GetForegroundWindow() or 0) if (_user32 is not None and not os.environ.get("PYTEST_CURRENT_TEST")) else 0

    def interrupted():
        return (abort_flag and abort_flag.is_set()) or (
            expected_hwnd and _user32 is not None and int(_user32.GetForegroundWindow() or 0) != expected_hwnd
        )

    if interrupted():
        return {"typed": False, "warning": "Input interrupted before typing"}
    if clear_before:
        send_hotkey(["ctrl", "a"])
        time.sleep(0.035)
        if interrupted():
            return {"typed": False, "warning": "Input interrupted before clearing"}
        press_key("backspace")
        time.sleep(0.035)
        if interrupted():
            return {"typed": False, "warning": "Input interrupted after clearing"}

    method = "unicode_sendinput"
    focus_warning = ""
    if normalized:
        fg = get_foreground_window_info()
        proc = str(fg.get("process_name") or "").lower()
        can_verified_paste = (
            len(normalized) >= 24 and proc not in _TERMINAL_PROCS and _clipboard_text_only_safe()
        )
        if can_verified_paste and _paste_preserving_clipboard(normalized, expected_hwnd=expected_hwnd):
            method = "clipboard_paste_preserved"
        else:
            per_char_delay = 0.012 if proc in _WINUI3_SLOW_PROCS else 0.005
            lines = normalized.split("\n")
            for li, line in enumerate(lines):
                if line:
                    ok, warn = _send_unicode_segment(
                        line,
                        per_char_delay=per_char_delay,
                        expected_hwnd=expected_hwnd,
                        abort_flag=abort_flag,
                    )
                    if not ok:
                        focus_warning = warn
                        break
                if li + 1 < len(lines):
                    time.sleep(0.02)
                    press_key("enter")
                    time.sleep(0.02)

    if press_enter and not focus_warning:
        time.sleep(0.025)
        if abort_flag is not None and abort_flag.is_set():
            focus_warning = "Aborted before submission"
        elif expected_hwnd and _user32 is not None and int(_user32.GetForegroundWindow() or 0) != expected_hwnd:
            focus_warning = "Focus changed before submission"
        else:
            press_key("enter")

    out: dict[str, Any] = {
        "typed": not bool(focus_warning),
        "length": len(normalized),
        "method": method,
        "press_enter": bool(press_enter),
        "clear_before": bool(clear_before),
    }
    if focus_warning:
        out["warning"] = focus_warning
    return out


def allow_set_foreground(pid: int = -1) -> None:
    """Permit a launched or existing target app/browser to take foreground focus over Skydive."""
    if sys.platform != "win32" or _user32 is None or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        ASFW_ANY = 0xFFFFFFFF
        target_pid = ASFW_ANY if int(pid) < 0 else int(pid)
        _user32.AllowSetForegroundWindow(ctypes.c_uint(target_pid))
    except Exception:
        pass


def launch_target(command_or_path: str, args: str = "") -> dict[str, Any]:
    """Launch an application, folder, URI, or .lnk shortcut via Win32 ShellExecuteW / os.startfile / explorer."""
    ensure_thread_dpi()
    target = str(command_or_path or "").strip()
    arg_str = str(args or "").strip()
    if not target:
        raise ValueError("Empty launch target")

    allow_set_foreground(-1)

    # Encoded URL segments must never be interpreted as %ENVIRONMENT_VARIABLES%.
    expanded = target if target.lower().startswith(("https://", "http://")) else os.path.expandvars(os.path.expanduser(target))
    low = expanded.lower()

    # Special Windows AppUserModelID or shell: targets via explorer.exe
    if low.startswith("shell:appsfolder\\"):
        subprocess.Popen(["explorer.exe", expanded])
        return {"launched": True, "target": expanded, "args": arg_str, "method": "explorer_appsfolder"}

    # Try os.startfile when no explicit CLI arguments are provided
    if not arg_str and hasattr(os, "startfile"):
        try:
            os.startfile(expanded)  # type: ignore[attr-defined]
            return {"launched": True, "target": expanded, "args": "", "method": "os.startfile"}
        except OSError as exc:
            logger.debug("os.startfile failed for %r (%s); trying ShellExecuteW", expanded, exc)

    # Try Win32 ShellExecuteW
    if _shell32 is not None:
        try:
            rc = int(
                _shell32.ShellExecuteW(
                    None,
                    "open",
                    expanded,
                    arg_str or None,
                    None,
                    1,  # SW_SHOWNORMAL
                )
            )
            if rc > 32:
                return {"launched": True, "target": expanded, "args": arg_str, "method": "ShellExecuteW"}
        except Exception as exc:
            logger.debug("ShellExecuteW failed for %r: %s", expanded, exc)

    # Final fallback: explorer for folders/shell URIs or subprocess.Popen
    if low.startswith("shell:") or os.path.isdir(expanded):
        subprocess.Popen(["explorer.exe", expanded])
        return {"launched": True, "target": expanded, "args": arg_str, "method": "explorer"}

    cmd = [expanded] + ([arg_str] if arg_str else [])
    subprocess.Popen(cmd, shell=False)
    return {"launched": True, "target": expanded, "args": arg_str, "method": "subprocess"}


def window_show_command(action: str, hwnd: int = 0) -> dict[str, Any]:
    """Minimize, maximize, restore, or focus the foreground (or specific) Win32 window."""
    if sys.platform != "win32" or _user32 is None:
        return {"ok": False, "reason": "non-win32"}
    ensure_thread_dpi()
    target_hwnd = int(hwnd or 0) or int(_user32.GetForegroundWindow() or 0)
    if not target_hwnd:
        return {"ok": False, "reason": "no_foreground_window"}
    act = str(action or "").strip().lower()
    if act == "minimize":
        _user32.ShowWindow(target_hwnd, 6)  # SW_MINIMIZE
    elif act == "maximize":
        _user32.ShowWindow(target_hwnd, 3)  # SW_MAXIMIZE
    elif act == "restore":
        _user32.ShowWindow(target_hwnd, 9)  # SW_RESTORE
    elif act == "close":
        _user32.PostMessageW(target_hwnd, 0x0010, 0, 0)  # WM_CLOSE directly to target window HWND
    elif act == "focus":
        if _user32.IsIconic(target_hwnd):
            _user32.ShowWindow(target_hwnd, 9)
        fg_hwnd = int(_user32.GetForegroundWindow() or 0)
        attached = False
        fg_tid = 0
        cur_tid = 0
        try:
            if fg_hwnd and fg_hwnd != target_hwnd:
                cur_tid = int(ctypes.windll.kernel32.GetCurrentThreadId() or 0)
                fg_tid = int(_user32.GetWindowThreadProcessId(fg_hwnd, None) or 0)
                if cur_tid and fg_tid and cur_tid != fg_tid:
                    attached = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
            _user32.BringWindowToTop(target_hwnd)
            if not _user32.SetForegroundWindow(target_hwnd):
                # Fallback benign ALT pulse unlocks Windows SetForegroundWindow restriction cleanly
                _send_inputs([_make_vk_input(VK_MENU, key_up=False), _make_vk_input(VK_MENU, key_up=True)])
                _user32.BringWindowToTop(target_hwnd)
                _user32.SetForegroundWindow(target_hwnd)
        finally:
            if attached and cur_tid and fg_tid:
                _user32.AttachThreadInput(cur_tid, fg_tid, False)
    else:
        return {"ok": False, "reason": f"unknown window action {act}"}
    return {"ok": True, "action": act, "hwnd": target_hwnd}


def restore_foreground_window(hwnd: int, timeout_sec: float = 0.6) -> bool:
    """Restore (if minimized) and focus target hwnd, polling up to timeout_sec for confirmation."""
    if sys.platform != "win32" or _user32 is None:
        return False
    target_hwnd = int(hwnd or 0)
    if not target_hwnd:
        return False
    try:
        if hasattr(_user32, "IsWindow") and not _user32.IsWindow(target_hwnd):
            return False
    except Exception:
        return False
    ensure_thread_dpi()
    deadline = time.monotonic() + max(0.05, float(timeout_sec))
    window_show_command("focus", target_hwnd)
    if int(_user32.GetForegroundWindow() or 0) == target_hwnd:
        return True
    retried = False
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        time.sleep(min(0.025, max(0.005, remaining)))
        if int(_user32.GetForegroundWindow() or 0) == target_hwnd:
            return True
        if not retried and remaining <= (float(timeout_sec) * 0.5):
            retried = True
            window_show_command("focus", target_hwnd)
            if int(_user32.GetForegroundWindow() or 0) == target_hwnd:
                return True
    return int(_user32.GetForegroundWindow() or 0) == target_hwnd


def resize_active_window(
    *,
    width: int | None = None,
    height: int | None = None,
    scale_factor: float | None = None,
    hwnd: int = 0,
) -> dict[str, Any]:
    """Resize and center the target/foreground window cleanly within primary work area."""
    if sys.platform != "win32" or _user32 is None:
        return {"ok": False, "reason": "non-win32"}
    ensure_thread_dpi()
    target_hwnd = int(hwnd or 0) or int(_user32.GetForegroundWindow() or 0)
    if not target_hwnd:
        return {"ok": False, "reason": "no_foreground_window"}

    if _user32.IsZoomed(target_hwnd):
        _user32.ShowWindow(target_hwnd, 9)  # Unmaximize before resizing cleanly

    rect = wintypes.RECT()
    if not _user32.GetWindowRect(target_hwnd, ctypes.byref(rect)):
        return {"ok": False, "reason": "get_window_rect_failed"}

    cur_w = max(320, int(rect.right - rect.left))
    cur_h = max(240, int(rect.bottom - rect.top))
    sw = max(800, int(_user32.GetSystemMetrics(0) or 1920))
    sh = max(600, int(_user32.GetSystemMetrics(1) or 1080))

    if width is not None and height is not None:
        new_w = max(360, min(sw, int(width)))
        new_h = max(260, min(sh - 40, int(height)))
    elif scale_factor is not None:
        new_w = max(420, min(sw, int(round(cur_w * float(scale_factor)))))
        new_h = max(320, min(sh - 40, int(round(cur_h * float(scale_factor)))))
    else:
        new_w = int(sw * 0.72)
        new_h = int((sh - 48) * 0.78)

    new_x = max(0, (sw - new_w) // 2)
    new_y = max(0, ((sh - 48) - new_h) // 2)
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040
    ok = bool(_user32.SetWindowPos(target_hwnd, 0, new_x, new_y, new_w, new_h, SWP_NOZORDER | SWP_SHOWWINDOW))
    return {"ok": ok, "hwnd": target_hwnd, "width": new_w, "height": new_h, "x": new_x, "y": new_y}


def lock_workstation() -> bool:
    """Lock the Windows session immediately."""
    if sys.platform != "win32" or _user32 is None:
        return False
    return bool(_user32.LockWorkStation())


def copy_png_to_clipboard(png_bytes: bytes) -> bool:
    """Copy a PNG image onto the Windows clipboard as CF_DIB so user can Ctrl+V immediately."""
    if sys.platform != "win32" or _user32 is None or _kernel32 is None or not png_bytes:
        return False
    try:
        img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        bmp_buf = io.BytesIO()
        img.save(bmp_buf, "BMP")
        dib_data = bmp_buf.getvalue()[14:]  # Strip 14-byte BITMAPFILEHEADER -> BITMAPINFOHEADER + pixels

        GMEM_MOVEABLE = 0x0002
        CF_DIB = 8
        _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        _kernel32.GlobalAlloc.restype = ctypes.c_void_p
        _kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        _kernel32.GlobalLock.restype = ctypes.c_void_p
        _kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        _kernel32.GlobalUnlock.restype = wintypes.BOOL
        _kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        _kernel32.GlobalFree.restype = ctypes.c_void_p
        _user32.OpenClipboard.argtypes = [wintypes.HWND]
        _user32.OpenClipboard.restype = wintypes.BOOL
        _user32.EmptyClipboard.argtypes = []
        _user32.EmptyClipboard.restype = wintypes.BOOL
        _user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        _user32.SetClipboardData.restype = ctypes.c_void_p
        _user32.CloseClipboard.argtypes = []
        _user32.CloseClipboard.restype = wintypes.BOOL

        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib_data))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            return False
        ctypes.memmove(ptr, dib_data, len(dib_data))
        _kernel32.GlobalUnlock(hmem)

        if not _user32.OpenClipboard(0):
            _kernel32.GlobalFree(hmem)
            return False
        try:
            _user32.EmptyClipboard()
            if not _user32.SetClipboardData(CF_DIB, hmem):
                _kernel32.GlobalFree(hmem)
                return False
            return True
        finally:
            _user32.CloseClipboard()
    except Exception as exc:
        logger.debug("copy_png_to_clipboard skipped: %s", exc)
        return False


def get_work_area() -> tuple[int, int, int, int]:
    """Return usable primary monitor work area (x, y, width, height) excluding taskbar."""
    if sys.platform != "win32" or _user32 is None:
        return (0, 0, 1920, 1032)
    ensure_thread_dpi()
    rc = wintypes.RECT()
    if _user32.SystemParametersInfoW(48, 0, ctypes.byref(rc), 0):  # SPI_GETWORKAREA
        w = max(640, int(rc.right - rc.left))
        h = max(480, int(rc.bottom - rc.top))
        return (int(rc.left), int(rc.top), w, h)
    sw = max(800, int(_user32.GetSystemMetrics(0) or 1920))
    sh = max(600, int(_user32.GetSystemMetrics(1) or 1080))
    return (0, 0, sw, max(480, sh - 48))


def snap_window_bounds(hwnd: int, side: Literal["left", "right"] = "left") -> dict[str, Any]:
    """Snap a window HWND cleanly to the left or right half of the desktop work area."""
    if sys.platform != "win32" or _user32 is None:
        return {"ok": False, "reason": "non-win32"}
    target_hwnd = int(hwnd or 0)
    if not target_hwnd:
        return {"ok": False, "reason": "invalid_hwnd"}
    ensure_thread_dpi()
    if _user32.IsIconic(target_hwnd) or _user32.IsZoomed(target_hwnd):
        _user32.ShowWindow(target_hwnd, 9)  # SW_RESTORE
    wx, wy, ww, wh = get_work_area()
    half_w = ww // 2
    if str(side).lower() == "right":
        nx, ny, nw, nh = wx + half_w, wy, ww - half_w, wh
    else:
        nx, ny, nw, nh = wx, wy, half_w, wh
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040
    ok = bool(_user32.SetWindowPos(target_hwnd, 0, nx, ny, nw, nh, SWP_NOZORDER | SWP_SHOWWINDOW))
    return {"ok": ok, "hwnd": target_hwnd, "side": side, "x": nx, "y": ny, "width": nw, "height": nh}
