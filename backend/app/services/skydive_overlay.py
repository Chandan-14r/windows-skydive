"""Click-through transparent Always-On-Top Windows HUD overlay for Windows Skydive.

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
DEFAULT_CURSOR_TTL_MS = 4500
CURSOR_GLIDE_DURATION_S = 0.32
RIPPLE_DURATION_S = 0.52


def _ease_out_cubic(t: float) -> float:
    clamped = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - clamped) ** 3


def compute_cursor_position(
    start_x: float,
    start_y: float,
    target_x: float,
    target_y: float,
    elapsed_s: float,
    duration_s: float = CURSOR_GLIDE_DURATION_S,
) -> tuple[float, float, bool]:
    """Interpolate virtual AI cursor using ease-out cubic curve. Returns (x, y, done)."""
    if duration_s <= 0 or elapsed_s >= duration_s:
        return (float(target_x), float(target_y), True)
    e = _ease_out_cubic(elapsed_s / duration_s)
    return (
        start_x + (target_x - start_x) * e,
        start_y + (target_y - start_y) * e,
        False,
    )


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


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Return full multi-monitor virtual desktop bounds: (origin_x, origin_y, width, height)."""
    try:
        user32 = ctypes.windll.user32
        vx = int(user32.GetSystemMetrics(76))   # SM_XVIRTUALSCREEN
        vy = int(user32.GetSystemMetrics(77))   # SM_YVIRTUALSCREEN
        vw = int(user32.GetSystemMetrics(78))   # SM_CXVIRTUALSCREEN
        vh = int(user32.GetSystemMetrics(79))   # SM_CYVIRTUALSCREEN
        if vw > 0 and vh > 0:
            return (vx, vy, vw, vh)
    except Exception:
        pass
    try:
        user32 = ctypes.windll.user32
        sw = int(user32.GetSystemMetrics(0))
        sh = int(user32.GetSystemMetrics(1))
        if sw > 0 and sh > 0:
            return (0, 0, sw, sh)
    except Exception:
        pass
    return (0, 0, 1920, 1080)


def screen_to_canvas(
    x: float,
    y: float,
    origin_x: int,
    origin_y: int,
    width: int,
    height: int,
    pad: int = 4,
) -> tuple[float, float]:
    """Translate global virtual-screen coordinates (may be negative on left/top monitors) to canvas-local coords."""
    cx = max(float(pad), min(float(max(pad + 1, width - pad)), float(x) - float(origin_x)))
    cy = max(float(pad), min(float(max(pad + 1, height - pad)), float(y) - float(origin_y)))
    return (cx, cy)


def _make_window_click_through(
    root: tk.Tk,
    width: int,
    height: int,
    origin_x: int = 0,
    origin_y: int = 0,
) -> None:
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
            int(origin_x),
            int(origin_y),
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

        vx, vy, vw, vh = get_virtual_screen_bounds()
        self.origin_x = vx
        self.origin_y = vy
        self.width = vw if vw > 0 else self.root.winfo_screenwidth()
        self.height = vh if vh > 0 else self.root.winfo_screenheight()
        try:
            self.primary_w = int(ctypes.windll.user32.GetSystemMetrics(0)) or self.width
        except Exception:
            self.primary_w = self.width
        self.root.geometry(f"{self.width}x{self.height}{self.origin_x:+d}{self.origin_y:+d}")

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
        _make_window_click_through(self.root, self.width, self.height, self.origin_x, self.origin_y)
        self._is_mapped = False
        # Withdraw immediately while idle so zero topmost layered HWND covers the user's cursor
        self.root.withdraw()

        self.cmd_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._pulse_phase = 0
        self._current_target: dict[str, Any] | None = None
        self._target_expires_at: float | None = None
        self._status_text = "Skydive · Ready"
        self._status_tone = "#38bdf8"
        self._status_visible = False
        self._status_expires_at: float | None = None
        self._status_detail = ""
        self._status_halo_id: int | None = None
        self._status_dot_center: tuple[float, float] | None = None
        self._last_topmost_raise = 0.0
        self._answer_title = ""
        self._answer_body = ""
        self._answer_tone = "#38bdf8"
        self._answer_visible = False
        self._answer_expires_at: float | None = None

        # Virtual AI Ghost Cursor ("external mouse") state
        self._cursor_visible = False
        self._cursor_x = float(self.width // 2)
        self._cursor_y = float(self.height // 2)
        self._cursor_sx = self._cursor_x
        self._cursor_sy = self._cursor_y
        self._cursor_tx = self._cursor_x
        self._cursor_ty = self._cursor_y
        self._cursor_move_start = 0.0
        self._cursor_label = ""
        self._cursor_color = "#10b981"
        self._cursor_expires_at: float | None = None
        self._ripples: list[dict[str, Any]] = []

        reader = threading.Thread(target=self._read_stdin, daemon=True)
        reader.start()
        if self.parent_pid > 0:
            watchdog = threading.Thread(target=self._watch_parent, daemon=True)
            watchdog.start()

        self.root.after(40, self._tick)

    def _refresh_bounds(self) -> None:
        _enable_dpi_awareness()
        vx, vy, vw, vh = get_virtual_screen_bounds()
        if vw > 0 and vh > 0 and (vx, vy, vw, vh) != (self.origin_x, self.origin_y, self.width, self.height):
            self.origin_x, self.origin_y, self.width, self.height = vx, vy, vw, vh
            self.root.geometry(f"{self.width}x{self.height}{self.origin_x:+d}{self.origin_y:+d}")
            self.canvas.config(width=self.width, height=self.height)
        try:
            self.primary_w = int(ctypes.windll.user32.GetSystemMetrics(0)) or self.width
        except Exception:
            self.primary_w = self.width

    def _raise_topmost(self, *, force: bool = False) -> None:
        """Keep the click-through HUD above newly focused apps (Edge/ChatGPT/Explorer)."""
        now = time.monotonic()
        if not force and (now - getattr(self, "_last_topmost_raise", 0.0)) < 0.35:
            return
        self._last_topmost_raise = now
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            HWND_TOPMOST = -1
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOACTIVATE = 0x0010
            ctypes.windll.user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        except Exception:
            pass

    def _set_visible(self, visible: bool) -> None:
        if visible and not self._is_mapped:
            self._refresh_bounds()
            self.root.deiconify()
            self.root.update_idletasks()
            _make_window_click_through(self.root, self.width, self.height, self.origin_x, self.origin_y)
            self._last_topmost_raise = time.monotonic()
            self._is_mapped = True
        elif not visible and self._is_mapped:
            self.canvas.delete("status_pill")
            self.canvas.delete("answer_card")
            self.canvas.delete("target_hud")
            self.canvas.delete("ai_cursor")
            self.canvas.delete("ai_ripple")
            self._status_halo_id = None
            self._status_dot_center = None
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

    def _create_rounded_rect(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        **kwargs: Any,
    ) -> int:
        r = max(2.0, min(radius, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
        pts = [
            x0 + r, y0,
            x1 - r, y0,
            x1, y0,
            x1, y0 + r,
            x1, y1 - r,
            x1, y1,
            x1 - r, y1,
            x0 + r, y1,
            x0, y1,
            x0, y1 - r,
            x0, y0 + r,
            x0, y0,
        ]
        return self.canvas.create_polygon(pts, smooth=True, splinesteps=18, **kwargs)

    def _draw_status_pill(self) -> None:
        self.canvas.delete("status_pill")
        if not self._status_visible:
            return
        # Center on the primary display rather than straddling a multi-monitor bezel
        cx = max(160, min(self.width - 160, -self.origin_x + self.primary_w // 2))
        cy = max(26, min(self.height - 26, -self.origin_y + 28))
        raw = str(self._status_text or "").strip()
        # Strip any legacy VERITAS prefix so the standalone overlay feels sleek and crisp
        raw = raw.replace("VERITAS SKYDIVE", "Skydive").replace("VERITAS", "Skydive").strip()
        if raw.lower().startswith("skydive ·"):
            body = raw[9:].strip()
        elif raw.lower().startswith("skydive "):
            body = raw[8:].strip()
        elif raw.lower() == "skydive":
            body = "Working…"
        else:
            body = raw
        body = body[:86]
        display = body or "Working…"

        # Measure brand + live caption side by side in a sleek Dynamic-Island-style rounded pill
        brand_id = self.canvas.create_text(
            0, 0, text="Skydive", fill="#f8fafc",
            font=("Segoe UI", 9, "bold"), anchor="w", tags="status_pill",
        )
        b_box = self.canvas.bbox(brand_id) or (0, 0, 50, 14)
        bw = b_box[2] - b_box[0]

        cap_id = self.canvas.create_text(
            0, 0, text=display, fill="#cbd5e1",
            font=("Segoe UI", 9), anchor="w", tags="status_pill",
        )
        c_box = self.canvas.bbox(cap_id) or (0, 0, 80, 14)
        cw = c_box[2] - c_box[0]

        dot_r = 4
        gap_dot_brand = 9
        gap_sep = 10
        pad_x = 16
        pad_y = 9
        content_w = (dot_r * 2) + gap_dot_brand + bw + gap_sep + 1 + gap_sep + cw
        pill_w = content_w + pad_x * 2
        pill_h = max(b_box[3] - b_box[1], c_box[3] - c_box[1]) + pad_y * 2
        x0 = cx - pill_w / 2.0
        y0 = cy - pill_h / 2.0
        x1 = cx + pill_w / 2.0
        y1 = cy + pill_h / 2.0

        # Subtle dark glass pill with thin tonal ring
        bg = self._create_rounded_rect(
            x0, y0, x1, y1, pill_h / 2.0,
            fill="#0b1220", outline=self._status_tone, width=1, tags="status_pill",
        )
        # Inner hairline highlight along the top edge
        self.canvas.create_line(
            x0 + pill_h / 2.0, y0 + 2, x1 - pill_h / 2.0, y0 + 2,
            fill="#1e293b", width=1, tags="status_pill",
        )

        # Animated live status dot (subtle pulse halo updated in-place without rebuilding pill)
        dot_cx = x0 + pad_x + dot_r
        halo_r = dot_r + 1.5 + (self._pulse_phase % 6) * 0.55
        self._status_halo_id = self.canvas.create_oval(
            dot_cx - halo_r, cy - halo_r, dot_cx + halo_r, cy + halo_r,
            outline=self._status_tone, width=1, tags="status_pill",
        )
        self._status_dot_center = (dot_cx, cy)
        self.canvas.create_oval(
            dot_cx - dot_r, cy - dot_r, dot_cx + dot_r, cy + dot_r,
            fill=self._status_tone, outline="", tags="status_pill",
        )

        brand_x = dot_cx + dot_r + gap_dot_brand
        self.canvas.coords(brand_id, brand_x, cy)
        sep_x = brand_x + bw + gap_sep
        self.canvas.create_line(sep_x, cy - 6, sep_x, cy + 6, fill="#334155", width=1, tags="status_pill")
        self.canvas.coords(cap_id, sep_x + 1 + gap_sep, cy)
        self.canvas.tag_lower(bg)

    def _draw_answer_card(self) -> None:
        """Render a sleek ChatGPT/Operator-style rounded answer card right below the top pill."""
        self.canvas.delete("answer_card")
        if not self._answer_visible or not self._answer_body:
            return
        cx = max(280, min(self.width - 280, -self.origin_x + self.primary_w // 2))
        top_y = max(62, min(self.height - 200, -self.origin_y + 62))
        max_text_w = min(500, max(280, self.primary_w - 80))

        title_txt = (self._answer_title or "").strip()[:90]
        body_txt = (self._answer_body or "").strip()[:560]

        pad_x = 18
        pad_y = 14
        cur_y = top_y + pad_y

        header_id = self.canvas.create_text(
            cx - max_text_w / 2.0 + 18,
            cur_y,
            text="Skydive",
            fill="#f8fafc",
            font=("Segoe UI", 9, "bold"),
            anchor="nw",
            tags="answer_card",
        )
        hb = self.canvas.bbox(header_id) or (0, 0, 50, 14)
        if title_txt:
            q_id = self.canvas.create_text(
                hb[2] + 10,
                cur_y,
                text=f"· {title_txt}",
                fill="#94a3b8",
                font=("Segoe UI", 9),
                anchor="nw",
                width=max(120, max_text_w - 96),
                tags="answer_card",
            )
            qb = self.canvas.bbox(q_id) or hb
            cur_y = max(hb[3], qb[3]) + 8
        else:
            cur_y = hb[3] + 8

        body_id = self.canvas.create_text(
            cx - max_text_w / 2.0,
            cur_y,
            text=body_txt,
            fill="#e2e8f0",
            font=("Segoe UI", 10),
            anchor="nw",
            width=max_text_w,
            tags="answer_card",
        )
        bb = self.canvas.bbox(body_id) or (0, cur_y, max_text_w, cur_y + 20)
        card_w = max_text_w + pad_x * 2
        card_h = (bb[3] - top_y) + pad_y
        x0 = cx - card_w / 2.0
        x1 = cx + card_w / 2.0
        y0 = top_y
        y1 = top_y + card_h

        bg = self._create_rounded_rect(
            x0, y0, x1, y1, 18.0,
            fill="#0b1220", outline=self._answer_tone, width=1, tags="answer_card",
        )
        # Subtle glowing dot next to "Skydive" header
        dot_x = cx - max_text_w / 2.0 + 5
        dot_y = top_y + pad_y + 7
        self.canvas.create_oval(
            dot_x - 4, dot_y - 4, dot_x + 4, dot_y + 4,
            fill=self._answer_tone, outline="", tags="answer_card",
        )
        # Inner hairline divider under header
        self.canvas.create_line(
            x0 + pad_x, cur_y - 4, x1 - pad_x, cur_y - 4,
            fill="#1e293b", width=1, tags="answer_card",
        )
        self.canvas.tag_lower(bg)

    def _draw_target(self) -> None:
        self.canvas.delete("target_hud")
        t = self._current_target
        if not t:
            return

        lx, ly = screen_to_canvas(
            int(t.get("x", 0)),
            int(t.get("y", 0)),
            self.origin_x,
            self.origin_y,
            self.width,
            self.height,
            pad=12,
        )
        x, y = int(round(lx)), int(round(ly))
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

    def _glide_cursor_to(
        self,
        x: int,
        y: int,
        *,
        label: str = "",
        color: str = "#10b981",
        ttl_ms: int | None = None,
        now: float | None = None,
        snap_if_hidden: bool = False,
    ) -> float:
        """Glide cursor to physical (x, y). Returns remaining glide delay in seconds."""
        ts = time.monotonic() if now is None else now
        cx, cy = screen_to_canvas(x, y, self.origin_x, self.origin_y, self.width, self.height, pad=4)
        was_visible = self._cursor_visible
        if not was_visible:
            if snap_if_hidden:
                self._cursor_x, self._cursor_y = cx, cy
            else:
                # Start glide subtly offset near target so cursor doesn't fly across entire monitor
                self._cursor_x = max(12.0, min(float(self.width - 12), cx - 36.0))
                self._cursor_y = max(12.0, min(float(self.height - 12), cy + 24.0))
        dist = ((cx - self._cursor_x) ** 2 + (cy - self._cursor_y) ** 2) ** 0.5
        self._cursor_sx = self._cursor_x
        self._cursor_sy = self._cursor_y
        self._cursor_tx = cx
        self._cursor_ty = cy
        self._cursor_move_start = ts - CURSOR_GLIDE_DURATION_S if (snap_if_hidden and not was_visible) or dist <= 4.0 else ts
        self._cursor_label = (label or "").strip()[:56]
        self._cursor_color = color or "#10b981"
        self._cursor_visible = True
        eff_ttl = int(ttl_ms) if ttl_ms is not None else DEFAULT_CURSOR_TTL_MS
        self._cursor_expires_at = (ts + eff_ttl / 1000.0) if eff_ttl > 0 else None
        return 0.0 if (snap_if_hidden and not was_visible) or dist <= 12.0 else CURSOR_GLIDE_DURATION_S

    def _draw_ripples(self, now: float) -> None:
        self.canvas.delete("ai_ripple")
        alive: list[dict[str, Any]] = []
        for rp in self._ripples:
            age = now - rp["start"]
            if age < 0:
                alive.append(rp)
                continue
            if age >= RIPPLE_DURATION_S:
                continue
            prog = _ease_out_cubic(age / RIPPLE_DURATION_S)
            rad = 6 + prog * 34
            rx, ry = rp["x"], rp["y"]
            width = max(1, int(round(3.0 * (1.0 - prog) + 0.5)))
            self.canvas.create_oval(
                rx - rad,
                ry - rad,
                rx + rad,
                ry + rad,
                outline=rp["color"],
                width=width,
                tags="ai_ripple",
            )
            alive.append(rp)
        self._ripples = alive

    def _draw_ai_cursor(self, now: float) -> None:
        self.canvas.delete("ai_cursor")
        if not self._cursor_visible:
            return
        nx, ny, _done = compute_cursor_position(
            self._cursor_sx,
            self._cursor_sy,
            self._cursor_tx,
            self._cursor_ty,
            now - self._cursor_move_start,
        )
        self._cursor_x, self._cursor_y = nx, ny
        x, y = int(round(nx)), int(round(ny))
        color = self._cursor_color

        # Crisp external AI pointer arrow (distinct, bold, high-contrast over both dark and light apps)
        shadow_pts = [
            x + 1, y + 2,
            x + 1, y + 27,
            x + 8, y + 21,
            x + 13, y + 30,
            x + 18, y + 28,
            x + 12, y + 19,
            x + 21, y + 19,
        ]
        self.canvas.create_polygon(
            shadow_pts,
            fill="#020617",
            outline="#020617",
            width=1,
            tags="ai_cursor",
        )
        pts = [
            x, y,
            x, y + 25,
            x + 7, y + 19,
            x + 12, y + 28,
            x + 17, y + 26,
            x + 11, y + 17,
            x + 20, y + 17,
        ]
        self.canvas.create_polygon(
            pts,
            fill="#0f172a",
            outline=color,
            width=2,
            tags="ai_cursor",
        )
        # Crisp bright tip dot so exact click coordinate is unmistakable
        self.canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill="#ffffff", outline=color, width=1, tags="ai_cursor")

        # Avoid stacking a duplicate cursor pill on top of an active target reticle showing the same intent
        target_label = str((self._current_target or {}).get("label") or "").strip().lower()
        cursor_raw = (self._cursor_label or "").strip()
        cursor_low = cursor_raw.lower()
        skip_cursor_pill = bool(
            self._current_target
            and target_label
            and (
                not cursor_low
                or target_label == cursor_low
                or target_label.startswith(cursor_low)
                or cursor_low.startswith(target_label)
            )
        )
        if not skip_cursor_pill:
            tag_text = f"Skydive · {cursor_raw}" if cursor_raw else "Skydive AI"
            flip_left = x > self.width - 240
            lx = x - 12 if flip_left else x + 22
            ly = y + 22 if y < self.height - 60 else y - 16
            tid = self.canvas.create_text(
                lx,
                ly,
                text=tag_text,
                fill="#f8fafc",
                font=("Segoe UI", 9, "bold"),
                anchor="e" if flip_left else "w",
                tags="ai_cursor",
            )
            bb = self.canvas.bbox(tid)
            if bb:
                bg = self._create_rounded_rect(
                    bb[0] - 10,
                    bb[1] - 4,
                    bb[2] + 10,
                    bb[3] + 4,
                    10.0,
                    fill="#0b1220",
                    outline=color,
                    width=1,
                    tags="ai_cursor",
                )
                self.canvas.tag_lower(bg, tid)

    def _tick(self) -> None:
        now = time.monotonic()
        redraw_status = False
        redraw_answer = False
        redraw_target = False
        redraw_cursor = False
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
                elif cmd == "answer":
                    self._answer_title = str(msg.get("title") or "").strip()
                    self._answer_body = str(msg.get("body") or "").strip()
                    self._answer_tone = str(msg.get("color") or "#38bdf8")
                    self._answer_visible = bool(self._answer_body)
                    ttl = msg.get("ttl_ms")
                    ttl_ms = int(ttl) if ttl is not None else 7500
                    self._answer_expires_at = (now + ttl_ms / 1000.0) if (self._answer_visible and ttl_ms > 0) else None
                    redraw_answer = True
                elif cmd == "clear_answer":
                    self._answer_visible = False
                    self._answer_expires_at = None
                    redraw_answer = True
                elif cmd == "target":
                    self._current_target = msg
                    ttl = msg.get("ttl_ms")
                    ttl_ms = int(ttl) if ttl is not None else DEFAULT_TARGET_TTL_MS
                    self._target_expires_at = (now + ttl_ms / 1000.0) if ttl_ms > 0 else None
                    # Also glide the external AI cursor to every target automatically
                    self._glide_cursor_to(
                        int(msg.get("x", 0)),
                        int(msg.get("y", 0)),
                        label=str(msg.get("label") or ""),
                        color=str(msg.get("color") or "#10b981"),
                        ttl_ms=ttl_ms,
                        now=now,
                    )
                    redraw_target = True
                    redraw_cursor = True
                elif cmd == "cursor_move":
                    self._glide_cursor_to(
                        int(msg.get("x", 0)),
                        int(msg.get("y", 0)),
                        label=str(msg.get("label") or ""),
                        color=str(msg.get("color") or "#10b981"),
                        ttl_ms=msg.get("ttl_ms"),
                        now=now,
                    )
                    redraw_cursor = True
                elif cmd == "cursor_click":
                    raw_x = int(msg.get("x", 0))
                    raw_y = int(msg.get("y", 0))
                    cx_f, cy_f = screen_to_canvas(raw_x, raw_y, self.origin_x, self.origin_y, self.width, self.height, pad=4)
                    cx, cy = int(round(cx_f)), int(round(cy_f))
                    btn = str(msg.get("button") or "left").lower()
                    col = "#f59e0b" if btn == "right" else str(msg.get("color") or "#10b981")
                    # On cold clicks glide smoothly from a short local offset so user sees the Ghost Cursor move;
                    # on active glide fire the ripple right when the tip arrives!
                    glide_delay = self._glide_cursor_to(
                        raw_x,
                        raw_y,
                        label=str(msg.get("label") or f"{btn.title()} click"),
                        color=col,
                        ttl_ms=msg.get("ttl_ms"),
                        now=now,
                        snap_if_hidden=bool(msg.get("snap", False)),
                    )
                    ripple_start = now + glide_delay
                    self._ripples.append({"x": cx, "y": cy, "start": ripple_start, "color": col})
                    if btn == "double":
                        self._ripples.append({"x": cx, "y": cy, "start": ripple_start + 0.12, "color": col})
                    redraw_cursor = True
                elif cmd == "cursor_clear":
                    self._cursor_visible = False
                    self._cursor_expires_at = None
                    self._ripples.clear()
                    redraw_cursor = True
                elif cmd == "clear_target":
                    self._current_target = None
                    self._target_expires_at = None
                    redraw_target = True
                elif cmd == "clear_all":
                    self._current_target = None
                    self._target_expires_at = None
                    self._status_visible = False
                    self._status_expires_at = None
                    self._answer_visible = False
                    self._answer_expires_at = None
                    self._cursor_visible = False
                    self._cursor_expires_at = None
                    self._ripples.clear()
                    redraw_target = True
                    redraw_status = True
                    redraw_answer = True
                    redraw_cursor = True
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
        if self._answer_expires_at is not None and now >= self._answer_expires_at:
            self._answer_visible = False
            self._answer_expires_at = None
            redraw_answer = True
        if self._cursor_expires_at is not None and now >= self._cursor_expires_at:
            self._cursor_visible = False
            self._cursor_expires_at = None
            redraw_cursor = True

        need_visible = bool(
            self._status_visible
            or self._answer_visible
            or self._current_target is not None
            or self._cursor_visible
            or self._ripples
        )
        if not need_visible:
            self._set_visible(False)
            self.root.after(200, self._tick)
            return

        self._set_visible(True)
        if redraw_status or redraw_answer or redraw_target or redraw_cursor:
            self._raise_topmost()
        if redraw_status or redraw_answer or redraw_target or (self._current_target is not None):
            self._pulse_phase += 1
        elif self._status_visible:
            self._pulse_phase += 1
        if redraw_status:
            self._draw_status_pill()
        elif self._status_visible and getattr(self, "_status_halo_id", None) and getattr(self, "_status_dot_center", None):
            dot_cx, dot_cy = self._status_dot_center  # type: ignore[misc]
            halo_r = 5.5 + (self._pulse_phase % 6) * 0.55
            self.canvas.coords(
                self._status_halo_id,
                dot_cx - halo_r, dot_cy - halo_r, dot_cx + halo_r, dot_cy + halo_r,
            )
        if redraw_answer:
            self._draw_answer_card()
        if redraw_target or self._current_target is not None:
            self._draw_target()
        if redraw_cursor or self._cursor_visible or self._ripples:
            self._draw_ripples(now)
            self._draw_ai_cursor(now)

        # Keep status pill & answer card cleanly readable above any target ring or cursor glow
        if self._status_visible:
            self.canvas.tag_raise("status_pill")
        if self._answer_visible:
            self.canvas.tag_raise("answer_card")

        animating = bool(self._ripples or (self._cursor_visible and (now - self._cursor_move_start) < CURSOR_GLIDE_DURATION_S))
        self.root.after(16 if animating else 55, self._tick)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--parent-pid", type=int, default=0)
    ns, _ = parser.parse_known_args()
    SkydiveOverlayHUD(parent_pid=ns.parent_pid).run()
