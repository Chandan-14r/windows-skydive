"""Click-through transparent Always-On-Top Windows HUD overlay for VERITAS Skydive.

Run as a lightweight isolated subprocess (`python -m app.services.skydive_overlay`) so
Tkinter owns the main thread cleanly without blocking FastAPI's asyncio event loop.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from typing import Any

CHROMA_KEY = "#010203"
DEFAULT_TARGET_TTL_MS = 6500
DEFAULT_STATUS_TTL_MS = 8500


def _enable_dpi_awareness() -> None:
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetThreadDpiAwarenessContext"):
            user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _is_parent_alive(parent_pid: int) -> bool:
    if parent_pid <= 0:
        return True
    if sys.platform == "win32":
        SYNCHRONIZE = 0x00100000
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(parent_pid))
        if not handle:
            return False
        try:
            wait_res = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
            # WAIT_TIMEOUT (0x00000102) means process is still running
            return wait_res == 0x00000102
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(parent_pid, 0)
        return True
    except OSError:
        return False


def _make_window_click_through(root: tk.Tk, width: int, height: int) -> None:
    """Apply Win32 WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOPMOST cleanly."""
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_LAYERED = 0x00080000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(
            hwnd,
            GWL_EXSTYLE,
            style | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
        HWND_TOPMOST = -1
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        SWP_SHOWWINDOW = 0x0040
        ctypes.windll.user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            int(width),
            int(height),
            SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW,
        )
    except Exception:
        pass


class SkydiveOverlayHUD:
    def __init__(self, parent_pid: int = 0) -> None:
        _enable_dpi_awareness()
        self.parent_pid = parent_pid
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=CHROMA_KEY)
        try:
            self.root.attributes("-transparentcolor", CHROMA_KEY)
        except Exception:
            pass

        try:
            sw = int(ctypes.windll.user32.GetSystemMetrics(0))
            sh = int(ctypes.windll.user32.GetSystemMetrics(1))
        except Exception:
            sw, sh = 0, 0
        self.width = sw if sw > 0 else self.root.winfo_screenwidth()
        self.height = sh if sh > 0 else self.root.winfo_screenheight()
        self.root.geometry(f"{self.width}x{self.height}+0+0")

        self.canvas = tk.Canvas(
            self.root,
            width=self.width,
            height=self.height,
            bg=CHROMA_KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.root.update_idletasks()
        _make_window_click_through(self.root, self.width, self.height)
        self._is_mapped = False
        # Withdraw immediately while idle so zero topmost layered HWND covers the user's cursor
        self.root.withdraw()

        self.cmd_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._pulse_phase = 0
        self._current_target: dict[str, Any] | None = None
        self._target_expires_at: float | None = None
        self._status_text = "VERITAS SKYDIVE · ESC ×2 ABORT"
        self._status_tone = "#14b8a6"
        self._status_visible = False
        self._status_expires_at: float | None = None

        reader = threading.Thread(target=self._read_stdin, daemon=True)
        reader.start()
        if self.parent_pid > 0:
            watchdog = threading.Thread(target=self._watch_parent, daemon=True)
            watchdog.start()

        self.root.after(40, self._tick)

    def _set_visible(self, visible: bool) -> None:
        if visible and not self._is_mapped:
            self.root.deiconify()
            self.root.update_idletasks()
            _make_window_click_through(self.root, self.width, self.height)
            self._is_mapped = True
        elif not visible and self._is_mapped:
            self.canvas.delete("status_pill")
            self.canvas.delete("target_hud")
            self.root.withdraw()
            self._is_mapped = False

    def _watch_parent(self) -> None:
        while _is_parent_alive(self.parent_pid):
            time.sleep(0.5)
        self.cmd_queue.put({"cmd": "quit"})

    def _read_stdin(self) -> None:
        try:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    if isinstance(msg, dict):
                        self.cmd_queue.put(msg)
                except Exception:
                    continue
        except Exception:
            pass
        self.cmd_queue.put({"cmd": "quit"})

    def _draw_status_pill(self) -> None:
        self.canvas.delete("status_pill")
        if not self._status_visible:
            return
        cx = self.width // 2
        text = self._status_text[:92]
        pad_x = 18
        text_id = self.canvas.create_text(
            cx,
            24,
            text=text,
            fill="#f8fafc",
            font=("Segoe UI", 10, "bold"),
            tags="status_pill",
        )
        bbox = self.canvas.bbox(text_id)
        if bbox:
            x0, y0, x1, y1 = bbox
            bg = self.canvas.create_rectangle(
                x0 - pad_x,
                y0 - 6,
                x1 + pad_x,
                y1 + 6,
                fill="#0b1118",
                outline=self._status_tone,
                width=2,
                tags="status_pill",
            )
            self.canvas.tag_lower(bg, text_id)

    def _draw_target(self) -> None:
        self.canvas.delete("target_hud")
        t = self._current_target
        if not t:
            return

        x = max(12, min(self.width - 12, int(t.get("x", 0))))
        y = max(12, min(self.height - 12, int(t.get("y", 0))))
        color = str(t.get("color") or "#14b8a6")
        label = str(t.get("label") or "").strip()[:88]
        mode = str(t.get("mode") or "act").upper()

        # Subtle pulsing outer ring & precision corner brackets
        pulse = (self._pulse_phase % 12) * 1.4
        r = 22 + pulse
        self.canvas.create_oval(
            x - r,
            y - r,
            x + r,
            y + r,
            outline=color,
            width=2,
            tags="target_hud",
        )
        b = 18
        arm = 8
        for dx, sx, dy, sy in [(-b, 1, -b, 1), (b, -1, -b, 1), (-b, 1, b, -1), (b, -1, b, -1)]:
            self.canvas.create_line(x + dx, y + dy, x + dx + sx * arm, y + dy, fill=color, width=3, tags="target_hud")
            self.canvas.create_line(x + dx, y + dy, x + dx, y + dy + sy * arm, fill=color, width=3, tags="target_hud")

        self.canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="#ffffff", width=1, tags="target_hud")

        if label:
            badge_text = f"[{mode}] {label}"
            label_y = y + 44 if y < self.height - 90 else y - 44
            label_x = max(170, min(self.width - 170, x))
            tid = self.canvas.create_text(
                label_x,
                label_y,
                text=badge_text,
                fill="#f8fafc",
                font=("Segoe UI", 10, "bold"),
                tags="target_hud",
            )
            bb = self.canvas.bbox(tid)
            if bb:
                rect = self.canvas.create_rectangle(
                    bb[0] - 12,
                    bb[1] - 6,
                    bb[2] + 12,
                    bb[3] + 6,
                    fill="#0d131b",
                    outline=color,
                    width=2,
                    tags="target_hud",
                )
                self.canvas.tag_lower(rect, tid)

    def _tick(self) -> None:
        now = time.monotonic()
        redraw_status = False
        redraw_target = False
        try:
            while True:
                msg = self.cmd_queue.get_nowait()
                cmd = msg.get("cmd")
                if cmd == "quit":
                    self.root.destroy()
                    return
                if cmd == "status":
                    self._status_text = str(msg.get("text") or self._status_text)
                    self._status_tone = str(msg.get("color") or "#14b8a6")
                    self._status_visible = bool(msg.get("visible", True))
                    ttl = msg.get("ttl_ms")
                    if self._status_visible:
                        ttl_ms = int(ttl) if ttl is not None else DEFAULT_STATUS_TTL_MS
                        self._status_expires_at = (now + ttl_ms / 1000.0) if ttl_ms > 0 else None
                    else:
                        self._status_expires_at = None
                    redraw_status = True
                elif cmd == "target":
                    self._current_target = msg
                    ttl = msg.get("ttl_ms")
                    ttl_ms = int(ttl) if ttl is not None else DEFAULT_TARGET_TTL_MS
                    self._target_expires_at = (now + ttl_ms / 1000.0) if ttl_ms > 0 else None
                    redraw_target = True
                elif cmd == "clear_target":
                    self._current_target = None
                    self._target_expires_at = None
                    redraw_target = True
                elif cmd == "clear_all":
                    self._current_target = None
                    self._target_expires_at = None
                    self._status_visible = False
                    self._status_expires_at = None
                    redraw_target = True
                    redraw_status = True
        except queue.Empty:
            pass

        if self._target_expires_at is not None and now >= self._target_expires_at:
            self._current_target = None
            self._target_expires_at = None
            redraw_target = True
        if self._status_expires_at is not None and now >= self._status_expires_at:
            self._status_visible = False
            self._status_expires_at = None
            redraw_status = True

        need_visible = bool(self._status_visible or self._current_target is not None)
        if not need_visible:
            self._set_visible(False)
            self.root.after(200, self._tick)
            return

        self._set_visible(True)
        if redraw_status:
            self._draw_status_pill()
        if redraw_target or self._current_target is not None:
            self._pulse_phase += 1
            self._draw_target()

        self.root.after(55, self._tick)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--parent-pid", type=int, default=0)
    ns, _ = parser.parse_known_args()
    SkydiveOverlayHUD(parent_pid=ns.parent_pid).run()
