"""Deterministic Windows/Browser OS skills + optional local Ollama (qwen2.5:1.5b) router for Skydive."""

from __future__ import annotations

from datetime import datetime
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from PIL import Image, ImageChops

from app.config import settings
from app.services import skydive_mark, skydive_perception, skydive_suite, skydive_win32

logger = logging.getLogger(__name__)

_LAST_SCREENSHOT_PATH: Path | None = None
_active_reminder_timers: list[threading.Timer] = []
_last_playback_speed: dict[int, float] = {}
_VALID_PLAYBACK_SPEEDS: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)


def _snap_playback_speed(val: float) -> float:
    return min(_VALID_PLAYBACK_SPEEDS, key=lambda s: abs(s - val))


def _schedule_veritas_reminder(minutes: float, label: str) -> dict[str, Any]:
    """Schedule a real VERITAS reminder via daemon timer -> DB Notification + Windows alert + external alert."""
    delay_sec = max(1.0, float(minutes) * 60.0)
    due_ts = time.time() + delay_sec
    due_local = datetime.fromtimestamp(due_ts).strftime("%I:%M %p").lstrip("0")
    clean_label = (label or f"{minutes:g}-minute reminder").strip()[:140]

    def _fire_reminder() -> None:
        logger.info("Skydive reminder due (%s): %s", due_local, clean_label)
        if sys.platform == "win32":
            try:
                import winsound

                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except Exception:
                pass
            try:
                safe_msg = clean_label.replace("'", "''")
                ps_script = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$n = New-Object System.Windows.Forms.NotifyIcon; "
                    "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                    "$n.Visible = $true; "
                    f"$n.ShowBalloonTip(8000, 'VERITAS Reminder', '{safe_msg}', [System.Windows.Forms.ToolTipIcon]::Info); "
                    "Start-Sleep -Seconds 9; $n.Dispose()"
                )
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass

    if not os.environ.get("PYTEST_CURRENT_TEST"):
        t = threading.Timer(delay_sec, _fire_reminder)
        t.daemon = True
        t.start()
        _active_reminder_timers.append(t)

    return {
        "ok": True,
        "action": "set_reminder",
        "summary": f"Reminder set for {minutes:g} minute(s) (due at {due_local}): {clean_label}. You will get an in-app and Windows alert when time is up.",
        "meta": {"minutes": minutes, "due_local": due_local, "label": clean_label},
    }

_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:hey\s+)?veritas[\s,]+)?(?:please\s+|now\s+|just\s+)?(?:can\s+you\s+|could\s+you\s+|would\s+you\s+)?",
    re.IGNORECASE,
)

# Risky file/credential/payment operations that must NEVER bypass safety confirmation
_BLOCKED_DESTRUCTIVE_RE = re.compile(
    r"\b("
    r"rm\s+-rf|format\s+(?:drive|disk|c:)|wipe\s+(?:disk|drive)|factory\s+reset|"
    r"delete\s+(?:the\s+|my\s+|all\s+)?(?:file|files|folder|directory|account|data|database)|"
    r"permanently\s+delete|regedit|confirm\s+payment|wire\s+transfer|bank\s+transfer|"
    r"credit\s+card|cvv|password|passcode|api\s+key|secret\s+key|private\s+key"
    r")\b",
    re.IGNORECASE,
)

_BROWSER_PROC_SET = frozenset({"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"})


_CONVERSATIONAL_GLUE_RE = re.compile(
    r"^(?:no(?:,\s*it(?:'s|\s+is)\s+not)?[\s,]+)?(?:(?:okay|ok|alright|so|well|now|then|actually|basically)[\s,]+)+",
    re.IGNORECASE,
)

_WINDOW_QUERY_ALIASES: dict[str, tuple[str, ...]] = {
    "gallery": ("gallery", "galleryapp", "photos", "photo", "samsung studio", "pictures", "image", "viewer"),
    "photos": ("photos", "gallery", "galleryapp", "photo", "pictures", "image viewer"),
    "photo": ("photos", "gallery", "galleryapp", "photo", "image"),
    "image": ("photos", "gallery", "galleryapp", "image", "viewer", ".png", ".jpg"),
    "picture": ("photos", "gallery", "galleryapp", "pictures", "viewer"),
    "antigravity": ("antigravity",),
    "vscode": ("visual studio code", "code"),
    "vs code": ("visual studio code", "code"),
    "whatsapp": ("whatsapp",),
    "whatsapp beta": ("whatsapp",),
    "edge": ("msedge", "microsoft edge", "edge"),
    "microsoft edge": ("msedge", "microsoft edge", "edge"),
    "chrome": ("chrome", "google chrome"),
    "google chrome": ("chrome", "google chrome"),
    "browser": ("msedge", "chrome", "firefox", "brave"),
    "terminal": ("windowsterminal", "terminal", "powershell", "cmd"),
    "command prompt": ("cmd", "windowsterminal", "terminal"),
    "cmd": ("cmd", "windowsterminal"),
    "powershell": ("powershell", "windowsterminal"),
    "explorer": ("explorer", "file explorer", "file manager"),
    "file explorer": ("explorer", "file explorer", "file manager"),
    "file manager": ("explorer", "file explorer", "file manager"),
    "files": ("explorer", "file explorer", "file manager"),
    "calculator": ("calculator", "calculatorapp", "calc"),
    "calc": ("calculator", "calculatorapp", "calc"),
    "notepad": ("notepad",),
    "settings": ("settings", "systemsettings"),
    "pdf": ("pdfcraft", "acrobat", "pdf"),
}


def _clean_command(text: str) -> str:
    s = " ".join(str(text or "").split()).strip()
    s = re.sub(r"[.!?]+$", "", s).strip()
    s = _POLITE_PREFIX_RE.sub("", s).strip()
    prev = None
    while s != prev:
        prev = s
        s = _CONVERSATIONAL_GLUE_RE.sub("", s).strip()
        s = _POLITE_PREFIX_RE.sub("", s).strip()
    return s


def _is_veritas_ui_window(title: str, proc: str) -> bool:
    """True only for the live VERITAS / Windows Skydive UI or overlay window (never screenshots or IDEs)."""
    t_low = str(title or "").strip().lower()
    p_low = str(proc or "").strip().lower()
    if (
        t_low in ("windows skydive", "windows skydive overlay")
        or t_low.startswith("windows skydive ")
        or t_low.startswith("windows skydive overlay")
        or "127.0.0.1:5173" in t_low
        or "localhost:5173" in t_low
    ):
        return True
    if p_low in _BROWSER_PROC_SET and ("veritas" in t_low or "truth command center" in t_low):
        return True
    return "veritas —" in t_low or "veritas -" in t_low or "truth command center" in t_low


def _is_standalone_browser_pwa(title: str, proc: str) -> bool:
    """True for installed PWAs / standalone YouTube desktop windows without a browser tab-bar title suffix."""
    tl = str(title or "").strip().lower()
    pl = str(proc or "").strip().lower()
    if pl not in _BROWSER_PROC_SET:
        return bool(tl)
    return not any(
        suf in tl
        for suf in (
            "- microsoft edge",
            "- google chrome",
            "- mozilla firefox",
            "- brave",
            "— microsoft edge",
            "— google chrome",
            "— mozilla firefox",
            "— brave",
        )
    )


def _find_standalone_app_window(app_name: str) -> dict[str, Any] | None:
    """Return an open standalone/PWA desktop window (e.g. YouTube Desktop App) if present."""
    q = " ".join(str(app_name or "").lower().split()).strip()
    if not q:
        return None
    for w in skydive_perception.list_open_windows_sync(limit=48):
        title = str(w.get("title") or "")
        proc = str(w.get("process") or "").lower()
        t_low = title.lower()
        if _is_veritas_ui_window(title, proc):
            continue
        if q in t_low and _is_standalone_browser_pwa(title, proc):
            return w
    return None


def _find_matching_window(query: str, *, exclude_veritas: bool = True) -> dict[str, Any] | None:
    q = " ".join(str(query or "").lower().split()).strip()
    if not q or q in ("it", "this", "that", "current", "active", "window", "app", "tab"):
        return None
    q_stripped = re.sub(r"^(?:the|this|that|current|active|open|visible|frontmost|front)\s+", "", q).strip()
    if q_stripped and q_stripped not in ("window", "app", "tab", "screen", "it", "this", "that"):
        q = q_stripped
    windows = skydive_perception.list_open_windows_sync(limit=64)

    if q in ("other window", "other app", "other", "other end", "background window", "previous window"):
        for w in windows:
            title_l = str(w.get("title") or "").lower()
            if w.get("foreground") or w.get("minimized"):
                continue
            if exclude_veritas and _is_veritas_ui_window(title_l, str(w.get("process") or "")):
                continue
            return w
        return None

    if q in ("browser", "web browser"):
        browser_cands = [
            w for w in windows
            if str(w.get("process") or "").lower() in _BROWSER_PROC_SET
            and (
                not exclude_veritas
                or (
                    "veritas" not in str(w.get("title") or "").lower()
                    and "127.0.0.1:5173" not in str(w.get("title") or "").lower()
                    and "localhost:5173" not in str(w.get("title") or "").lower()
                )
            )
        ]
        # Prefer active non-VERITAS, non-minimized browser window first
        non_veritas_vis = [
            w for w in browser_cands
            if not w.get("minimized")
            and "veritas" not in str(w.get("title") or "").lower()
            and "127.0.0.1:5173" not in str(w.get("title") or "").lower()
            and "localhost:5173" not in str(w.get("title") or "").lower()
        ]
        if non_veritas_vis:
            return non_veritas_vis[0]
        if browser_cands:
            non_min = [w for w in browser_cands if not w.get("minimized")]
            return non_min[0] if non_min else browser_cands[0]
        return None

    search_phrases: list[str] = [q]
    for alias_key, aliases in _WINDOW_QUERY_ALIASES.items():
        if q == alias_key or alias_key in q:
            for a in aliases:
                if a not in search_phrases:
                    search_phrases.append(a)

    best: tuple[int, dict[str, Any]] | None = None
    q_tokens = [t for t in re.split(r"[^a-z0-9]+", q) if len(t) >= 2]
    for w in windows:
        title = str(w.get("title") or "")
        proc = str(w.get("process") or "").lower()
        proc_stem = proc.removesuffix(".exe")
        t_low = title.lower()
        if exclude_veritas and _is_veritas_ui_window(title, proc):
            continue
        score = 0
        if q == t_low or q == proc_stem:
            score = 100
        elif q in t_low or q in proc:
            score = 84
        elif any(alias in t_low or alias in proc for alias in search_phrases[1:]):
            score = 72
        elif q_tokens and all(tok in t_low or tok in proc for tok in q_tokens):
            score = 65
        elif q_tokens:
            hits = sum(1 for tok in q_tokens if tok in t_low or tok in proc)
            if hits:
                score = hits * 20
        if score > 0 and not w.get("minimized"):
            score += 4
        if score > 0 and (best is None or score > best[0]):
            best = (score, w)
    return best[1] if best else None


def _pick_visible_foreground_window() -> dict[str, Any] | None:
    """Return actual visible foreground window (never skips visible window for minimize/screenshot)."""
    fg = skydive_win32.get_foreground_window_info()
    fg_title = str(fg.get("title") or "").strip().lower()
    fg_proc = str(fg.get("process_name") or "").strip().lower()
    if fg.get("hwnd") and fg_title not in ("program manager", "") and fg_proc != "progman":
        return fg
    for w in skydive_perception.list_open_windows_sync(limit=12):
        if not w.get("minimized") and w.get("hwnd"):
            return w
    return fg if fg.get("hwnd") else None


def _pick_non_veritas_foreground_or_browser() -> dict[str, Any] | None:
    """Return foreground window unless it is VERITAS UI, in which case prefer the top background non-VERITAS window."""
    fg = skydive_win32.get_foreground_window_info()
    fg_title = str(fg.get("title") or "").lower()
    if fg.get("hwnd") and not _is_veritas_ui_window(fg_title, fg.get("process_name", "")):
        return fg
    for w in skydive_perception.list_open_windows_sync(limit=12):
        t_low = str(w.get("title") or "").lower()
        if _is_veritas_ui_window(t_low, w.get("process", "")):
            continue
        if w.get("minimized"):
            continue
        return w
    return fg if fg.get("hwnd") else None


def _run_shutdown_cmd(args: list[str]) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Windows shutdown command is only supported on Win32."
    proc = subprocess.run(
        ["shutdown.exe", *args],
        capture_output=True,
        text=True,
        timeout=5,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    msg = (proc.stdout or proc.stderr or "").strip()
    return proc.returncode == 0, msg


def _parse_rules_os_skill(raw_goal: str) -> dict[str, Any] | None:
    """Match deterministic OS, browser, zoom/scale, scroll, screenshot, and power commands in <1ms."""
    if not raw_goal or _BLOCKED_DESTRUCTIVE_RE.search(raw_goal):
        return None
    core = _clean_command(raw_goal)
    if not core:
        return None
    low = core.lower()

    # Do not swallow complex multi-step actions like "open chrome and click ..." or "scroll down and click ..."
    if re.search(r"\b(?:and|then)\s+(?:click|double[- ]?click|right[- ]?click|drag|compute|calculate)\b", low):
        return None

    # --- 1. Power, Session & Timed Reminders ---
    if re.match(r"^(?:cancel|abort|stop)\s+(?:the\s+)?(?:pc\s+|computer\s+)?(?:shut\s*down|restart|reboot)$", low):
        return {"skill": "cancel_shutdown", "args": {}}
    if re.match(r"^(?:shut\s*down|power\s*off|turn\s*off)(?:\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|system|windows))?$", low):
        return {"skill": "shutdown_pc", "args": {"delay_sec": 15}}
    if re.match(r"^(?:restart|reboot)(?:\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|system|windows))?$", low):
        return {"skill": "restart_pc", "args": {"delay_sec": 15}}
    if re.match(r"^lock(?:\s+(?:the\s+|my\s+)?(?:pc|computer|screen|workstation|windows))?$", low):
        return {"skill": "lock_pc", "args": {}}
    if re.match(r"^(?:sleep|put\s+(?:the\s+|my\s+)?(?:pc|computer|laptop)\s+to\s+sleep)$", low):
        return {"skill": "sleep_pc", "args": {}}

    m_rem = (
        re.match(
            r"^(?:set|put|add|create|schedule)\s+(?:a\s+)?(?:reminder|alarm|timer)(?:\s+(?:to|about)\s+(?P<pre_msg>.+?))?\s+(?:for|in|after)\s+(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+from\s+now)?(?:\s+(?:to|about|for|saying|:)\s+(?P<msg>.+))?$",
            low,
        )
        or re.match(
            r"^remind\s+me\s+(?:in|after)\s+(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+from\s+now)?(?:\s+(?:to|about|for|saying|:)\s+(?P<msg>.+))?$",
            low,
        )
    )
    if m_rem:
        num = float(m_rem.group("num"))
        unit = m_rem.group("unit").lower()
        mins = num / 60.0 if unit.startswith("sec") else (num * 60.0 if unit.startswith(("hour", "hr")) else num)
        if 0.05 <= mins <= 1440.0:
            raw_lbl = (m_rem.groupdict().get("msg") or m_rem.groupdict().get("pre_msg") or "").strip()
            return {"skill": "set_reminder", "args": {"minutes": round(mins, 2), "label": raw_lbl or f"{num:g} {unit} reminder"}}

    # --- 2. Screenshot / Screen Capture & Folder Reveal ---
    if re.match(r"^(?:snip|snipping\s+tool|region\s+screenshot|take\s+(?:a\s+)?snip)$", low):
        return {"skill": "snip_screen", "args": {}}
    m_open_ss = re.match(
        r"^(?:open|show|go\s+to|launch)\s+(?:the\s+|my\s+)?(?:(?:recent(?:ly)?\s+(?:taken\s+)?|last\s+)?screenshots?\s+(?:folder|directory)|folder\s+(?:containing|where|with)\s+(?:the\s+)?(?:recent(?:ly)?\s+taken\s+|last\s+)?screenshots?.*|recent(?:ly)?\s+taken\s+screenshot)$",
        low,
    )
    if m_open_ss:
        return {"skill": "open_screenshots", "args": {}}

    m_ss_paste = re.match(
        r"^(?:take|capture|grab|save)(?:\s+(?:a|the))?\s+screen\s*shot(?:\s+of\s+(?:(?:the|this|my|current|active|front|visible|entire)\s+)*(?P<scope>window|tab|screen|desktop|session))?\s*(?:,?\s*(?:and|then)\s+)paste(?:\s+(?:it|that|the\s+screenshot))?(?:\s+(?:in|into|inside|on)\s+(?:the\s+)?(?P<target>.+?))?$",
        low,
    )
    if m_ss_paste:
        scope = (m_ss_paste.group("scope") or "").lower()
        return {
            "skill": "screenshot_and_paste",
            "args": {"window_only": scope in ("window", "tab"), "target": (m_ss_paste.group("target") or "").strip()},
        }

    m_ss_open = re.match(
        r"^(?:take|capture|grab|save)(?:\s+(?:a|the))?\s+screen\s*shot(?:\s+of\s+(?:(?:the|this|my|current|active|front|visible|entire)\s+)*(?P<scope>window|tab|screen|desktop|session))?\s*(?:,?\s*(?:and|then)\s+)open(?:\s+(?:it|that|the\s+screenshot))?(?:\s+(?:in|with)\s+(?:the\s+)?(?P<viewer>.+?))?$",
        low,
    )
    if m_ss_open:
        scope = (m_ss_open.group("scope") or "").lower()
        return {
            "skill": "screenshot_and_open",
            "args": {"window_only": scope in ("window", "tab"), "viewer": (m_ss_open.group("viewer") or "").strip()},
        }
    m_ss = re.match(
        r"^(?:(?:take|capture|grab|save)(?:\s+(?:a|the))?\s+(?:screen\s*shot|screen\s+capture|screen\s+snap|snapshot)|screen\s*shot)"
        r"(?:\s+(?:of\s+)?(?:(?:the|this|my|current|active|front|visible|entire)\s+)*(?P<scope>window|tab|screen|display|desktop)(?:\s+(?:which|that)\s+i(?:\s+am|'m)\s+seeing(?:\s+now)?)?)?$",
        low,
    )
    if m_ss:
        scope = (m_ss.group("scope") or "").lower()
        return {"skill": "screenshot", "args": {"window_only": scope in ("window", "tab")}}

    # --- 3. Smooth Scrolling ---
    if re.match(r"^(?:scroll|go)\s+(?:to\s+(?:the\s+)?)?top(?:\s+of\s+(?:the\s+)?page)?$", low):
        return {"skill": "scroll_top", "args": {}}
    if re.match(r"^(?:scroll|go)\s+(?:to\s+(?:the\s+)?)?bottom(?:\s+of\s+(?:the\s+)?page)?$", low):
        return {"skill": "scroll_bottom", "args": {}}
    if re.match(r"^page\s*down$", low):
        return {"skill": "page_down", "args": {}}
    if re.match(r"^page\s*up$", low):
        return {"skill": "page_up", "args": {}}

    scroll = re.fullmatch(
        r"(?:(quickly|slowly|smoothly|fast) )?scroll(?: (?:the )?(?:page|screen|window|tab))?"
        r"(?: (a little|a bit|slightly))? (up|down|left|right)(?: (.*))?", low)
    if scroll:
        prefix, small, direction, extra = scroll.groups()
        extra = extra or ""
        if re.search(r"\b(?:until|then|and|click|type|send|open|find|to)\b", extra):
            return None
        ticks = re.fullmatch(r"(\d{1,4})(?: *(notches?|steps?|times?|pixels?|px|lines?))?", extra)
        amount = 360
        if ticks:
            n = int(ticks[1])
            if n == 0:
                return None
            amount = n if (ticks[2] or "px").startswith("p") else n * 90
        elif small or re.search(r"\b(slightly|little|bit|gently)\b", extra):
            amount = 90
        elif re.search(r"\b(lot|far|more|fast|faster|quicker|quickly|deep|hard)\b", extra):
            amount = 720
        slow = prefix in ("slowly", "smoothly") or "slowly" in extra
        return {"skill": "scroll", "args": {"direction": direction, "magnitude": amount,
                                             "duration": 0.18 if slow else 0}}
    if low == "scroll":
        return {"skill": "scroll", "args": {"direction": "down", "magnitude": 360, "duration": 0}}

    # --- 4. Browser / Tab Scale & Zoom ("resize the tab scale") ---
    m_zoom_pct = re.match(
        r"^(?:resize|set|change|adjust|zoom)(?:\s+(?:the\s+|this\s+)?)?(?:tab|page|browser|screen|window)?\s*(?:scale|zoom)(?:\s+level)?\s*(?:to\s+|at\s+)?(?P<pct>\d{2,3})\s*%?$",
        low,
    )
    if m_zoom_pct:
        pct = max(25, min(300, int(m_zoom_pct.group("pct"))))
        return {"skill": "zoom_percent", "args": {"percent": pct}}

    if re.match(
        r"^(?:reset|default|normal)\s+(?:the\s+)?(?:tab\s+|page\s+)?(?:scale|zoom)(?:\s+to\s+100%?)?$",
        low,
    ):
        return {"skill": "zoom_reset", "args": {}}

    if re.match(
        r"^(?:zoom\s+in|scale\s+up|(?:increase|enlarge|bigger)\s+(?:the\s+)?(?:tab\s+|page\s+)?(?:scale|zoom|text)|make\s+(?:the\s+)?(?:tab|page|text)\s+bigger)$",
        low,
    ):
        return {"skill": "zoom_in", "args": {"steps": 2}}

    if re.match(
        r"^(?:zoom\s+out|scale\s+down|(?:decrease|reduce|shrink|smaller)\s+(?:the\s+)?(?:tab\s+|page\s+)?(?:scale|zoom|text)|make\s+(?:the\s+)?(?:tab|page|text)\s+smaller)$",
        low,
    ):
        return {"skill": "zoom_out", "args": {"steps": 2}}

    m_scale_dir = re.match(
        r"^(?:resize|change|adjust)\s+(?:the\s+|this\s+)?(?:tab|page)\s+scale(?:\s+(?P<dir>up|down|bigger|larger|smaller|reset))?$",
        low,
    )
    if m_scale_dir:
        d = (m_scale_dir.group("dir") or "up").lower()
        if d == "reset":
            return {"skill": "zoom_reset", "args": {}}
        if d in ("down", "smaller"):
            return {"skill": "zoom_out", "args": {"steps": 2}}
        return {"skill": "zoom_in", "args": {"steps": 2}}

    # --- 5. Window Management (Minimize, Maximize, Restore, Snap, Resize) ---
    mark = skydive_mark.parse(low)
    if mark:
        if mark["action"] in ("snap_left", "snap_right") and not mark["target"] and not skydive_mark.installed():
            return {"skill": mark["action"], "args": {}}
        return {"skill": "mark_lviii", "args": mark}

    suite = skydive_suite.parse_command(raw_goal)
    if suite:
        return {"skill": "mark_suite", "args": suite}

    if re.match(r"^(?:minimize\s+all|show\s+desktop|hide\s+all(?:\s+windows)?)$", low):
        return {"skill": "minimize_all", "args": {}}

    m_min = re.match(
        r"^minimize(?:\s+(?:the\s+|this\s+)?(?P<target>.+?))?$",
        low,
    )
    if m_min:
        tgt = (m_min.group("target") or "").strip()
        generic_view_re = re.compile(
            r"^(?:this|the|current|active|front|top|visible)?\s*"
            r"(?:window|tab|app|screen|page|view|display)"
            r"(?:\s+(?:which|that)?\s*(?:i(?:\s+am|'m)\s+(?:seeing|viewing|looking\s+at)|is\s+(?:open|visible|frontmost))(?:\s+now)?)?$|"
            r"^(?:what\s+i(?:\s+am|'m)\s+(?:seeing|looking\s+at)(?:\s+now)?|this|it|that)$",
            re.IGNORECASE,
        )
        if not tgt or generic_view_re.match(tgt):
            tgt = ""
        else:
            tgt = re.sub(r"\s+(?:window|tab|app|screen)$", "", tgt).strip()
        return {"skill": "minimize", "args": {"target": tgt}}

    if re.match(
        r"^(?:maximize|full\s*screen|fullscreen|expand)\s+(?:the\s+|this\s+|current\s+|playing\s+)?(?:(?:youtube|playing)\s+)?(?:video(?:\s+player)?|player)(?:\s+playing)?$",
        low,
    ):
        return {"skill": "fullscreen", "args": {"video_player": True, "target": "youtube" if "youtube" in low else ""}}

    m_max = re.match(
        r"^maximize(?:\s+(?:the\s+|this\s+)?(?:(?P<target>.+?)(?:\s+window|\s+app)?|window|app))?$",
        low,
    )
    if m_max:
        tgt = (m_max.group("target") or "").strip()
        if tgt in ("this", "the", "current", "active", "window", "app"):
            tgt = ""
        return {"skill": "maximize", "args": {"target": tgt}}

    if re.match(r"^(?:restore|unmaximize|normal\s+size)(?:\s+(?:the\s+|this\s+)?window)?$", low):
        return {"skill": "restore", "args": {}}

    m_fs = re.match(
        r"^(?:(?:toggle|enter|exit|make)\s+)?"
        r"(?:(?:the\s+|this\s+|current\s+|active\s+)?(?P<pre>video(?:\s+player)?|player|browser|window|screen|app)\s+)?"
        r"(?:into\s+|to\s+)?"
        r"(?:full\s*screen|fullscreen)"
        r"(?:\s+(?:the\s+|this\s+|current\s+|active\s+)?(?P<post>video(?:\s+player)?|player|browser|window|screen))?"
        r"(?:\s+(?:in|on)\s+(?:the\s+)?(?:browser|chrome|edge|youtube|tab))?$",
        low,
    )
    if m_fs:
        sub = f"{m_fs.group('pre') or ''} {m_fs.group('post') or ''}".lower()
        is_video = "video" in sub or "player" in sub
        return {"skill": "fullscreen", "args": {"video_player": True}} if is_video else {"skill": "fullscreen", "args": {}}

    m_split = (
        re.match(
            r"^split(?:\s+(?:the|my))?\s+screen\s+(?:into|with|between)\s+(?P<left>.+?)\s+and\s+(?P<right>.+?)(?:\s+side\s+by\s+side)?$",
            low,
        )
        or re.match(
            r"^(?:split|tile)\s+(?P<left>.+?)\s+and\s+(?P<right>.+?)(?:\s+side\s+by\s+side|\s+in\s+(?:half|split\s*screen))$",
            low,
        )
        or re.match(
            r"^(?:put|place|open|tile|snap|show)\s+(?P<left>.+?)\s+(?:on\s+(?:the\s+)?left(?:\s+side|\s+half)?|on\s+one\s+side)\s+and\s+(?P<right>.+?)\s+(?:on\s+(?:the\s+)?right(?:\s+side|\s+half)?|on\s+the\s+other(?:\s+side|\s+half)?)$",
            low,
        )
    )
    if m_split:
        strip_side_re = re.compile(
            r"\s+(?:on\s+one\s+side|on\s+the\s+other(?:\s+side|\s+half)?|on\s+(?:the\s+)?(?:left|right)(?:\s+side|\s+half)?|side\s+by\s+side)$",
            re.IGNORECASE,
        )
        left_app = strip_side_re.sub("", m_split.group("left").strip()).strip()
        right_app = strip_side_re.sub("", m_split.group("right").strip()).strip()
        left_app = re.sub(r"^(?:the|app)\s+", "", left_app, flags=re.IGNORECASE).strip()
        right_app = re.sub(r"^(?:the|app)\s+", "", right_app, flags=re.IGNORECASE).strip()
        if left_app and right_app and not re.search(r"\bscreen\b", left_app, re.I):
            return {"skill": "split_screen", "args": {"left": left_app, "right": right_app}}

    if re.match(r"^(?:snap|move|dock)\s+(?:the\s+|this\s+)?(?:window\s+)?(?:to\s+(?:the\s+)?)?left(?:\s+half)?$", low):
        return {"skill": "snap_left", "args": {}}
    if re.match(r"^(?:snap|move|dock)\s+(?:the\s+|this\s+)?(?:window\s+)?(?:to\s+(?:the\s+)?)?right(?:\s+half)?$", low):
        return {"skill": "snap_right", "args": {}}

    m_res_dim = re.match(
        r"^resize(?:\s+(?:the\s+|this\s+)?)?(?:window|app)\s+(?:to\s+)?(?P<w>\d{3,4})\s*(?:x|by|\*)\s*(?P<h>\d{3,4})$",
        low,
    )
    if m_res_dim:
        return {"skill": "resize_window", "args": {"width": int(m_res_dim.group("w")), "height": int(m_res_dim.group("h"))}}

    m_res_rel = re.match(
        r"^(?:resize|scale|make)\s+(?:the\s+|this\s+)?(?:window|tab)\s+(?P<adj>smaller|shrink|bigger|larger|half|medium)$",
        low,
    )
    if m_res_rel:
        adj = m_res_rel.group("adj")
        factor = 0.78 if adj in ("smaller", "shrink", "half") else 1.25 if adj in ("bigger", "larger") else 1.0
        return {"skill": "resize_window", "args": {"scale_factor": factor}}

    # --- 6. Tab & Browser Controls ---
    if re.match(r"^close\s+(?:the\s+|this\s+|current\s+)?tab$", low):
        return {"skill": "close_tab", "args": {}}
    if re.match(r"^close\s+(?:the\s+|this\s+|that\s+|current\s+)?(?:video|youtube\s+video|youtube\s+tab)$", low):
        return {"skill": "close_tab", "args": {"target": "youtube"}}

    m_close_win = re.match(
        r"^(?:close|exit|quit)(?:\s+(?:the\s+|this\s+|that\s+|current\s+|open\s+)?)?(?:(?P<target>.+?)(?:\s+window|\s+app)?|window|app)(?:\s+(?:now|please|right\s+now))?$",
        low,
    )
    if m_close_win:
        tgt = (m_close_win.group("target") or "").strip()
        tgt = re.sub(r"\s+(?:now|please|right\s+now)$", "", tgt, flags=re.I).strip()
        if tgt not in ("popup", "pop-up", "dialog", "dialogue", "modal", "banner", "alert", "overlay", "prompt"):
            if tgt in ("this", "the", "that", "current", "active", "window", "app"):
                tgt = ""
            return {"skill": "close_window", "args": {"target": tgt}}

    if re.match(r"^(?:open\s+(?:a\s+)?)?new\s+tab$", low):
        return {"skill": "new_tab", "args": {}}
    if re.match(r"^(?:reopen|restore)\s+(?:the\s+|last\s+)?closed\s+tab$", low):
        return {"skill": "reopen_tab", "args": {}}
    if re.match(r"^(?:next|switch)\s+tab$", low):
        return {"skill": "next_tab", "args": {}}
    if re.match(r"^(?:previous|prev|last)\s+tab$", low):
        return {"skill": "prev_tab", "args": {}}
    if re.match(r"^(?:refresh|reload)(?:\s+(?:the\s+|this\s+)?(?:page|tab|screen))?$", low):
        return {"skill": "refresh", "args": {}}
    if re.match(r"^(?:go\s+)?back(?:\s+(?:page|to\s+(?:the\s+)?(?:previous|last)\s+page))?$", low):
        return {"skill": "go_back", "args": {}}
    if re.match(r"^(?:go\s+)?forward(?:\s+(?:page|to\s+(?:the\s+)?next\s+page))?$", low):
        return {"skill": "go_forward", "args": {}}

    # --- 6b. Video / YouTube Playback Speed Control (NEVER clicks another video link) ---
    m_speed_num = (
        re.search(
            r"\b(?:play|watch|set|change|make|run|put)\b.{0,32}?\b(?:at|in|to)\s+(?P<spd>\d+(?:\.\d+)?)\s*x?(?:\s*speed|\s*playback\s*speed)?\b",
            low,
        )
        or re.match(
            r"^(?:(?:youtube|video|playback)\s+)?speed\s*(?:to|at|=|:)?\s*(?P<spd>\d+(?:\.\d+)?)\s*x?$",
            low,
        )
        or re.match(r"^(?P<spd>\d+(?:\.\d+)?)\s*x\s*(?:speed|playback)?$", low)
    )
    if m_speed_num and (
        "speed" in low
        or "video" in low
        or "youtube" in low
        or "playback" in low
        or re.search(r"\d+(?:\.\d+)?\s*x\b", low)
    ):
        try:
            spd_val = float(m_speed_num.group("spd"))
            if 0.1 <= spd_val <= 4.0:
                return {
                    "skill": "playback_speed",
                    "args": {
                        "speed": _snap_playback_speed(spd_val),
                        "target": "youtube" if "youtube" in low else "",
                    },
                }
        except ValueError:
            pass

    if re.match(
        r"^(?:(?:set|reset|change|play|watch)\s+(?:the\s+|this\s+)?(?:video|youtube|playback)?\s*(?:at|to|in)?\s*)?(?:normal|default|regular)\s+(?:playback\s+)?speed$",
        low,
    ) or re.match(r"^reset\s+(?:the\s+)?(?:video|playback)\s+speed$", low):
        return {
            "skill": "playback_speed",
            "args": {"speed": 1.0, "target": "youtube" if "youtube" in low else ""},
        }

    if re.match(
        r"^(?:speed\s+up|play\s+faster|faster|increase\s+(?:the\s+)?(?:video\s+|playback\s+)?speed)(?:\s+(?:the\s+|this\s+)?(?:video|youtube))?$",
        low,
    ):
        return {
            "skill": "playback_speed",
            "args": {"delta": 0.25, "target": "youtube" if "youtube" in low else ""},
        }

    if re.match(
        r"^(?:slow\s+down|play\s+slower|slower|decrease\s+(?:the\s+)?(?:video\s+|playback\s+)?speed)(?:\s+(?:the\s+|this\s+)?(?:video|youtube))?$",
        low,
    ):
        return {
            "skill": "playback_speed",
            "args": {"delta": -0.25, "target": "youtube" if "youtube" in low else ""},
        }

    # Explicit "open YouTube on my desktop" / "open YouTube desktop app" -> focus standalone YouTube app window
    m_desk_app = re.match(
        r"^(?:open|launch|focus|switch\s+to|show|go\s+to)\s+(?:the\s+|my\s+)?(?P<app>youtube|spotify|whatsapp(?:\s+beta)?|discord|telegram|slack)(?:\s+app)?\s+(?:on|in|from)\s+(?:my\s+|the\s+)?desktop(?:\s+app)?$|^(?:open|launch|focus|switch\s+to|show)\s+(?:the\s+|my\s+)?(?P<app2>youtube)\s+(?:desktop|app|desktop\s+app)$",
        low,
    )
    if m_desk_app:
        app_tgt = (m_desk_app.group("app") or m_desk_app.group("app2") or "").strip()
        if app_tgt:
            return {"skill": "focus_window", "args": {"target": app_tgt, "prefer_standalone": True}}

    m_focus = re.match(
        r"^(?:focus|switch\s+to|bring\s+up|select|choose|pick|switch\s+tab\s+to)\s+(?:the\s+|my\s+)?(?P<target>.+?)(?:\s+(?:window|app|tab|page))?$",
        low,
    )
    if m_focus:
        tgt = m_focus.group("target").strip()
        if tgt in ("next window", "other window", "window"):
            return {"skill": "switch_window", "args": {}}
        if _find_matching_window(tgt, exclude_veritas=False) is not None:
            return {"skill": "focus_window", "args": {"target": tgt}}
        # For explicit app/tab names like "select youtube" or "choose whatsapp", let focus_window handle smart messaging
        if re.fullmatch(r"(?:youtube|whatsapp(?:\s+beta)?|chrome|google\s+chrome|edge|microsoft\s+edge|vs\s*code|vscode|spotify|discord|gmail|github|notepad|calculator)", tgt):
            return {"skill": "focus_window", "args": {"target": tgt}}
    if re.match(r"^(?:alt\s+tab|switch\s+window|next\s+window)$", low):
        return {"skill": "switch_window", "args": {}}

    # --- 7. Audio, Clipboard & System Shortcuts ---
    if re.match(r"^(?:volume\s+up|increase\s+volume|louder)$", low):
        return {"skill": "volume_up", "args": {"steps": 3}}
    if re.match(r"^(?:volume\s+down|decrease\s+volume|quieter|lower\s+volume)$", low):
        return {"skill": "volume_down", "args": {"steps": 3}}
    if re.match(r"^(?:mute|unmute|toggle\s+mute|mute\s+audio)$", low):
        return {"skill": "mute", "args": {}}
    if re.match(
        r"^(?:play\s+pause|pause\s+media|resume\s+media|play\s+or\s+pause|"
        r"(?:pause|resume|unpause)(?:\s+(?:it|this|that|the\s+video|video|playback|the\s+youtube\s+video|youtube))?|"
        r"stop\s+(?:the\s+)?video|continue\s+playing|play\s+(?:it|the\s+video))$",
        low,
    ):
        want_tgt = "youtube" if "youtube" in low else ""
        return {"skill": "play_pause", "args": {"target": want_tgt, "verb": low.split()[0]}}

    m_del_sel = re.match(
        r"^(?:delete|remove|clear|erase)\s+(?:the\s+)?(?:selected|highlighted)(?:\s+text|\s+words?|\s+part|\s+portion)?(?:\s+(?:in|from)\s+(?:the\s+)?(?P<target>.+?))?$",
        low,
    )
    if m_del_sel:
        return {"skill": "delete_selection", "args": {"target": (m_del_sel.group("target") or "").strip()}}

    m_ctrl_end = re.match(
        r"^(?:press\s+ctrl\s*\+?\s*end(?:\s+to\s+.*)?|(?:move|go|put)\s+(?:the\s+)?cursor\s+to\s+(?:the\s+)?(?:very\s+)?end(?:\s+of\s+(?:the\s+)?text(?:\s+box)?)?(?:\s+(?:in|inside|on)\s+(?:the\s+)?(?P<target>.+?))?)$",
        low,
    )
    if m_ctrl_end:
        return {"skill": "ctrl_end", "args": {"target": (m_ctrl_end.groupdict().get("target") or "").strip()}}

    simple_map = {
        "copy": "copy",
        "copy that": "copy",
        "paste": "paste",
        "paste it": "paste",
        "cut": "cut",
        "undo": "undo",
        "redo": "redo",
        "select all": "select_all",
        "save": "save",
        "save file": "save",
        "save the file": "save",
        "task manager": "task_manager",
        "open task manager": "task_manager",
        "file explorer": "file_explorer",
        "open file explorer": "file_explorer",
        "file manager": "file_explorer",
        "open file manager": "file_explorer",
        "windows explorer": "file_explorer",
        "open windows explorer": "file_explorer",
        "my files": "file_explorer",
        "open my files": "file_explorer",
        "open files": "file_explorer",
        "my computer": "file_explorer",
        "open my computer": "file_explorer",
        "this pc": "file_explorer",
        "open this pc": "file_explorer",
    }
    if low in simple_map:
        return {"skill": simple_map[low], "args": {}}

    m_clip = re.match(
        r"^(?P<op>undo|redo|copy|paste|cut|select\s+all)(?:\s+(?:the\s+|that\s+|last\s+)?(?:text(?:\s+(?:entry|input|deletion))?|last\s+(?:text\s+)?(?:entry|input|action|deletion)|selection|everything|all))?(?:\s+(?:in|into|inside|on)\s+(?:the\s+)?(?P<target>.+?))?$",
        low,
    )
    if m_clip:
        op_key = m_clip.group("op").replace(" ", "_")
        return {"skill": op_key, "args": {"target": (m_clip.group("target") or "").strip()}}

    m_save = re.match(r"^save(?:\s+(?:the\s+|this\s+)?(?:file|document))?\s+(?:in|inside|on)\s+(?:the\s+)?(?P<target>.+?)(?:\s+window)?$", low)
    if m_save:
        return {"skill": "save", "args": {"target": m_save.group("target").strip()}}

    m_press = re.match(r"^(?:press|hit)(?:\s+the)?\s+(?P<key>[a-z0-9_+ -]{1,18})(?:\s+key)?$", low)
    if m_press:
        raw_k = m_press.group("key").strip().replace(" ", "_")
        try:
            skydive_win32.resolve_vk(raw_k)
            return {"skill": "press_single_key", "args": {"key": raw_k}}
        except ValueError:
            pass

    m_find = re.match(r"^(?:find|search\s+page\s+for)\s+(?P<q>.+)$", low)
    if m_find:
        return {"skill": "find_text", "args": {"query": core[len(core) - len(m_find.group("q")) :].strip()}}

    return None


_ALLOWED_OLLAMA_SKILLS = frozenset(
    {
        "minimize",
        "minimize_all",
        "maximize",
        "restore",
        "fullscreen",
        "snap_left",
        "snap_right",
        "new_tab",
        "reopen_tab",
        "next_tab",
        "prev_tab",
        "refresh",
        "go_back",
        "go_forward",
        "zoom_in",
        "zoom_out",
        "zoom_reset",
        "zoom_percent",
        "scroll",
        "scroll_top",
        "scroll_bottom",
        "page_up",
        "page_down",
        "screenshot",
        "screenshot_and_open",
        "snip_screen",
        "ctrl_end",
        "volume_up",
        "volume_down",
        "mute",
        "play_pause",
        "playback_speed",
        "copy",
        "select_all",
    }
)


def _route_via_ollama_offline(raw_goal: str) -> dict[str, Any] | None:
    """Use already-running local Ollama (e.g. qwen2.5:1.5b) as an offline ~550ms OS skill router."""
    cleaned = _clean_command(raw_goal)
    if not cleaned or _BLOCKED_DESTRUCTIVE_RE.search(cleaned):
        return None

    base = (settings.ollama_base_url or "http://127.0.0.1:11434").rstrip("/").replace("localhost", "127.0.0.1")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=0.35) as resp:
            tags = json.loads(resp.read().decode("utf-8"))
        models = [str(m.get("name") or "") for m in (tags.get("models") or []) if m.get("name")]
        if not models:
            return None
        model = next((m for m in models if "qwen2.5" in m.lower()), models[0])

        skills_csv = ", ".join(sorted(_ALLOWED_OLLAMA_SKILLS))
        prompt = (
            f"Allowed OS skills: {skills_csv}, none.\n"
            "Map the Windows desktop user command into strict JSON: "
            '{"skill":"<allowed_or_none>","args":{...}}.\n'
            'Examples: "make tab scale smaller" -> {"skill":"zoom_out","args":{"steps":2}}, '
            '"shut off my laptop" -> {"skill":"none","args":{}}, '
            '"take pic of screen" -> {"skill":"screenshot","args":{}}, '
            '"open calculator and compute 9*9" -> {"skill":"none","args":{}}.\n'
            f"Command: {cleaned}"
        )
        body = json.dumps(
            {
                "model": model,
                "stream": False,
                "keep_alive": "3m",
                "format": "json",
                "options": {"num_predict": 56, "temperature": 0},
                "messages": [{"role": "user", "content": prompt}],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.2) as r2:
            data = json.loads(r2.read().decode("utf-8"))
        content = str((data.get("message") or {}).get("content") or "{}").strip()
        parsed = json.loads(content)
        skill = str(parsed.get("skill") or "none").strip().lower()
        if skill not in _ALLOWED_OLLAMA_SKILLS:
            return None
        args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
        # The model may interpret a gesture on the current window. Named targets,
        # typed content and state-changing commands belong to the explicit rules.
        if set(args) - {"steps", "percent", "direction", "magnitude"}:
            return None
        if skill == "scroll" and args.get("direction") not in ("up", "down", "left", "right"):
            return None
        for key, limit in (("steps", 20), ("percent", 500), ("magnitude", 3000)):
            if key in args and (type(args[key]) is not int or not 0 < args[key] <= limit):
                return None
        return {"skill": skill, "args": args, "routed_by": f"ollama/{model}"}
    except Exception:
        return None


def parse_os_skill_intent(raw_goal: str, *, allow_ollama_router: bool = True) -> dict[str, Any] | None:
    """Resolve an immediate local OS skill via rules (<1ms) or running offline Ollama (~550ms)."""
    ruled = _parse_rules_os_skill(raw_goal)
    if ruled is not None:
        if (ruled["skill"] in {"minimize", "maximize", "restore", "snap_left", "snap_right"}
                and not ruled["args"].get("target") and skydive_mark.installed()):
            ruled = {"skill": "mark_lviii", "args": {"action": ruled["skill"], "target": ""}}
        ruled["routed_by"] = (
            "mark-lviii" if ruled["skill"] == "mark_lviii"
            else "mark-lviii-suite" if ruled["skill"] == "mark_suite"
            else "win32-rules"
        )
        return ruled
    if allow_ollama_router:
        return _route_via_ollama_offline(raw_goal)
    return None


def _scroll_sample(rect: dict) -> Image.Image | None:
    """Small in-memory content sample. Never save or upload these pixels."""
    left, top = rect.get("left", 0), rect.get("top", 0)
    width, height = rect.get("right", 0) - left, rect.get("bottom", 0) - top
    if width < 100 or height < 180:
        return None
    try:
        import mss
        with mss.MSS() as capture:
            shot = capture.grab({"left": left + 12, "top": top + min(145, height // 3),
                                 "width": width - 24, "height": height - min(145, height // 3) - 40})
            image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            return image.resize((144, 90), Image.Resampling.BOX).convert("L")
    except Exception:
        return None


def _content_changed(before: Image.Image | None, rect: dict) -> bool | None:
    if before is None:
        return None
    after = _scroll_sample(rect)
    if after is None:
        return None
    difference = ImageChops.difference(before, after).histogram()
    return sum(difference[9:]) > 45


def execute_os_skill_sync(
    intent: dict[str, Any],
    *,
    capture_png_fn: Callable[[], bytes] | None = None,
    screenshots_dir: Path | None = None,
    abort_flag: threading.Event | None = None,
) -> dict[str, Any]:
    """Execute one local OS skill synchronously via Win32 SendInput / ShowWindow / OS APIs."""
    skill = str(intent.get("skill") or "").strip().lower()
    args = dict(intent.get("args") or {})

    if skill == "mark_lviii":
        return skydive_mark.execute(args, abort_flag)

    if skill == "mark_suite":
        return skydive_suite.execute_command(args)

    if skill == "scroll":
        direction = str(args.get("direction") or "down").lower()
        magnitude = int(args.get("magnitude") or 360)
        duration = float(args.get("duration") or 0)
        fg = skydive_win32.get_foreground_window_info()
        if _is_veritas_ui_window(fg.get("title", ""), fg.get("process_name", "")):
            return {"ok": False, "summary": "Focus the page you want to scroll. Skydive is in front."}
        rect = fg.get("rect") or {}
        cursor = skydive_win32.get_cursor_pos()
        x, y = cursor
        left, top = rect.get("left", 0), rect.get("top", 0)
        width, height = rect.get("right", 0)-left, rect.get("bottom", 0)-top
        if not fg.get("hwnd") or width <= 0 or height <= 0:
            return {"ok": False, "summary": "Focus a visible window to scroll."}
        center = left + width // 2, top + height // 2
        inside = left+8 < x < left+width-8 and top+min(145, height//3) < y < top+height-35
        browser = fg.get("process_name", "").lower() in _BROWSER_PROC_SET
        # Use the chat pane instead of the contacts sidebar in WhatsApp.
        if fg.get("process_name", "").lower().startswith("whatsapp") and not inside:
            center = left + width * 2 // 3, center[1]
        targets = [(None, None)] if inside else [center]
        if browser and inside and abs(x - center[0]) > width * .2 and direction in ("up", "down"):
            targets.append(center)
        before = _scroll_sample(rect)
        for attempt, target in enumerate(targets):
            current = skydive_win32.get_foreground_window_info()
            if (not current.get("hwnd") or current["hwnd"] != fg["hwnd"] or current.get("rect") != rect
                    or current.get("title") != fg.get("title") or (abort_flag and abort_flag.is_set())
                    or (inside and skydive_win32.get_cursor_pos() != cursor)):
                return {"ok": False, "summary": "Scroll stopped because the target changed."}
            skydive_win32.scroll_mouse(*target, direction, magnitude=magnitude, smooth=duration>0,
                                        duration=duration, abort_flag=abort_flag,
                                        combine_notches=browser and magnitude <= 720)
            changed = None
            if before is not None:
                for delay in (.065, .095):
                    time.sleep(delay)
                    if skydive_win32.get_foreground_window_info().get("hwnd") != fg["hwnd"]:
                        return {"ok": False, "summary": "Window changed during scrolling."}
                    changed = _content_changed(before, rect)
                    if changed is not False:
                        break
            if changed is not False:
                summary = (f"Sent scroll {direction}. Visible content changed." if changed else
                           f"Sent scroll {direction}. Movement could not be checked.")
                return {"ok": True, "action": "scroll", "summary": summary,
                        "meta": {**args, "content_changed": changed, "retried": bool(attempt)}}
        return {"ok": False, "action": "scroll", "summary": f"No visible movement after scrolling {direction}. "
                "The pane may be at its limit.", "meta": {**args, "content_changed": False}}

    if skill == "scroll_top":
        skydive_win32.send_hotkey(["ctrl", "home"])
        return {"ok": True, "action": "hotkey", "summary": "Scrolled to the top of the page.", "meta": args}
    if skill == "scroll_bottom":
        skydive_win32.send_hotkey(["ctrl", "end"])
        return {"ok": True, "action": "hotkey", "summary": "Scrolled to the bottom of the page.", "meta": args}
    if skill == "page_down":
        skydive_win32.press_key("pagedown")
        return {"ok": True, "action": "press_key", "summary": "Paged down.", "meta": args}
    if skill == "page_up":
        skydive_win32.press_key("pageup")
        return {"ok": True, "action": "press_key", "summary": "Paged up.", "meta": args}

    if skill == "minimize":
        target = str(args.get("target") or "").strip()
        win = _find_matching_window(target) if target else _pick_visible_foreground_window()
        hwnd = int(win.get("hwnd") or 0) if win else 0
        if not hwnd:
            return {"ok": False, "summary": "No matching window to minimize."}
        res = skydive_win32.window_show_command("minimize", hwnd=hwnd)
        title = str((win or {}).get("title") or "active window")[:48]
        return {"ok": bool(res.get("ok")), "action": "window_minimize", "summary": f"Minimized {title}.", "meta": res}

    if skill == "minimize_all":
        skydive_win32.send_hotkey(["win", "d"])
        return {"ok": True, "action": "hotkey", "summary": "Minimized all windows (Show Desktop).", "meta": {}}

    if skill == "maximize":
        target = str(args.get("target") or "").strip()
        win = _find_matching_window(target) if target else _pick_non_veritas_foreground_or_browser()
        hwnd = int(win.get("hwnd") or 0) if win else 0
        if not hwnd:
            return {"ok": False, "summary": "No matching window to maximize."}
        skydive_win32.window_show_command("focus", hwnd=hwnd)
        res = skydive_win32.window_show_command("maximize", hwnd=hwnd)
        title = str((win or {}).get("title") or "active window")[:48]
        return {"ok": bool(res.get("ok")), "action": "window_maximize", "summary": f"Maximized {title}.", "meta": res}

    if skill == "restore":
        win = _pick_non_veritas_foreground_or_browser()
        hwnd = int(win.get("hwnd") or 0) if win else 0
        res = skydive_win32.window_show_command("restore", hwnd=hwnd)
        return {"ok": bool(res.get("ok")), "action": "window_restore", "summary": "Restored window size.", "meta": res}

    if skill == "set_reminder":
        mins = float(args.get("minutes") or 1.0)
        lbl = str(args.get("label") or f"{mins:g} minute reminder")
        return _schedule_veritas_reminder(mins, lbl)

    if skill == "delete_selection":
        tgt = str(args.get("target") or "").strip()
        if tgt:
            win = _find_matching_window(tgt, exclude_veritas=True)
            if win and win.get("hwnd"):
                skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        # NEVER send Ctrl+A here: only delete what the user already selected!
        skydive_win32.press_key("backspace")
        return {"ok": True, "action": "press_key", "summary": "Deleted only the selected text (Backspace).", "meta": {"key": "backspace", "target": tgt}}

    if skill == "ctrl_end":
        tgt = str(args.get("target") or "").strip()
        if tgt:
            win = _find_matching_window(tgt, exclude_veritas=True)
            if win and win.get("hwnd"):
                skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        skydive_win32.send_hotkey(["ctrl", "end"])
        return {"ok": True, "action": "hotkey", "summary": "Moved cursor to the very end (Ctrl+End).", "meta": {"keys": ["ctrl", "end"]}}

    if skill == "playback_speed":
        tgt = str(args.get("target") or "").strip()
        win = (
            (_find_matching_window(tgt, exclude_veritas=True) if tgt else None)
            or _find_matching_window("youtube", exclude_veritas=True)
            or _pick_non_veritas_foreground_or_browser()
        )
        hwnd = int(win.get("hwnd") or 0) if win else 0
        if hwnd:
            skydive_win32.window_show_command("focus", hwnd=hwnd)
            time.sleep(0.08)
        title = str((win or {}).get("title") or "active browser window")

        delta = args.get("delta")
        if delta is not None:
            step_delta = float(delta)
            keys = ["shift", "."] if step_delta > 0 else ["shift", ","]
            skydive_win32.send_hotkey(keys)
            cur = _last_playback_speed.get(hwnd, 1.0)
            nxt = _snap_playback_speed(cur + step_delta)
            _last_playback_speed[hwnd] = nxt
            return {
                "ok": True,
                "action": "hotkey",
                "summary": f"{'Increased' if step_delta > 0 else 'Decreased'} playback speed on {title[:40]} ({nxt:g}x via Shift+{'>' if step_delta > 0 else '<'}).",
                "meta": {"speed": nxt, "delta": step_delta, "keys": keys, "hwnd": hwnd},
            }

        target_speed = _snap_playback_speed(float(args.get("speed") or 1.0))
        target_label = "Normal" if target_speed == 1.0 else f"{target_speed:g}"
        sw, sh = skydive_perception._get_screen_metrics()

        # 1. Try exact YouTube UIA player Settings -> Playback speed -> <speed> (never clicks any video link!)
        try:
            uia = skydive_perception.capture_uia_controls_sync(max_items=60, timeout_sec=0.5)
            gear_btn = next(
                (
                    c for c in uia
                    if c.get("source") != "taskbar"
                    and str(c.get("control_type") or "").lower() == "button"
                    and str(c.get("name") or "").strip().lower() == "settings"
                    and int(c.get("norm_y") or 0) >= 350
                ),
                None,
            )
            if gear_btn is not None:
                gx = max(4, min(sw - 5, int(round(int(gear_btn["norm_x"]) / 1000.0 * sw))))
                gy = max(4, min(sh - 5, int(round(int(gear_btn["norm_y"]) / 1000.0 * sh))))
                skydive_win32.click_mouse(gx, gy, button="left", clicks=1, duration=0.0)
                time.sleep(0.18)
                uia2 = skydive_perception.capture_uia_controls_sync(max_items=60, timeout_sec=0.45)
                speed_row = next(
                    (c for c in uia2 if "playback speed" in str(c.get("name") or "").lower()),
                    None,
                )
                if speed_row is not None:
                    sx = max(4, min(sw - 5, int(round(int(speed_row["norm_x"]) / 1000.0 * sw))))
                    sy = max(4, min(sh - 5, int(round(int(speed_row["norm_y"]) / 1000.0 * sh))))
                    skydive_win32.click_mouse(sx, sy, button="left", clicks=1, duration=0.0)
                    time.sleep(0.18)
                    uia3 = skydive_perception.capture_uia_controls_sync(max_items=60, timeout_sec=0.45)
                    opt = next(
                        (
                            c for c in uia3
                            if str(c.get("name") or "").strip().lower() in (
                                target_label.lower(),
                                f"{target_speed:g}x",
                                f"{target_speed:.2f}".rstrip("0").rstrip("."),
                            )
                        ),
                        None,
                    )
                    if opt is not None:
                        ox = max(4, min(sw - 5, int(round(int(opt["norm_x"]) / 1000.0 * sw))))
                        oy = max(4, min(sh - 5, int(round(int(opt["norm_y"]) / 1000.0 * sh))))
                        skydive_win32.click_mouse(ox, oy, button="left", clicks=1, duration=0.0)
                        time.sleep(0.06)
                        skydive_win32.press_key("esc")
                        _last_playback_speed[hwnd] = target_speed
                        return {
                            "ok": True,
                            "action": "playback_speed",
                            "summary": f"Set playback speed to {target_speed:g}x via YouTube player settings.",
                            "meta": {"speed": target_speed, "method": "uia_menu", "hwnd": hwnd},
                        }
                skydive_win32.press_key("esc")
        except Exception as exc:
            logger.debug("YouTube UIA speed menu skipped: %s", exc)

        # 2. Fast deterministic YouTube native hotkey fallback: Shift+> (+0.25x) / Shift+< (-0.25x)
        current_speed = _last_playback_speed.get(hwnd, 1.0)
        steps = int(round((target_speed - current_speed) / 0.25))
        if steps != 0:
            keys = ["shift", "."] if steps > 0 else ["shift", ","]
            for _ in range(abs(steps)):
                skydive_win32.send_hotkey(keys)
                time.sleep(0.05)
        _last_playback_speed[hwnd] = target_speed
        return {
            "ok": True,
            "action": "playback_speed",
            "summary": (
                f"Set playback speed to {target_speed:g}x on {title[:40]} "
                f"({abs(steps)}x Shift+{'>' if steps >= 0 else '<'})."
            ),
            "meta": {"speed": target_speed, "steps": steps, "method": "youtube_hotkey", "hwnd": hwnd},
        }

    if skill == "fullscreen":
        is_video = bool(args.get("video_player"))
        tgt = str(args.get("target") or "").strip()
        win = (
            (_find_matching_window(tgt, exclude_veritas=True) if tgt else None)
            or (_find_matching_window("youtube", exclude_veritas=True) if is_video else None)
            or _pick_non_veritas_foreground_or_browser()
        )
        if win and win.get("hwnd"):
            skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
            time.sleep(0.06)
        if is_video:
            # Prefer clicking YouTube / HTML5 video Full screen UIA button directly so focus in search box still works
            uia = skydive_perception.capture_uia_controls_sync(max_items=48, timeout_sec=0.45)
            fs_btn = next(
                (
                    c
                    for c in uia
                    if c.get("source") != "taskbar"
                    and str(c.get("control_type") or "").lower() == "button"
                    and ("full screen" in str(c.get("name") or "").lower() or "fullscreen" in str(c.get("name") or "").lower())
                    and "exit" not in str(c.get("name") or "").lower()
                    and "toggle full screen" not in str(c.get("name") or "").lower()
                ),
                None,
            )
            if fs_btn is not None:
                sw, sh = skydive_perception._get_screen_metrics()
                px = max(4, min(sw - 5, int(round(int(fs_btn["norm_x"]) / 1000.0 * sw))))
                py = max(4, min(sh - 5, int(round(int(fs_btn["norm_y"]) / 1000.0 * sh))))
                skydive_win32.click_mouse(px, py, button="left", clicks=1, duration=0.0)
                return {
                    "ok": True,
                    "action": "click",
                    "summary": f"Clicked video '{fs_btn['name']}' button.",
                    "meta": {"button": fs_btn["name"], "px": px, "py": py, "video_player": True},
                }
        key = "f" if is_video else "f11"
        skydive_win32.press_key(key)
        return {
            "ok": True,
            "action": "press_key",
            "summary": f"Toggled {'video player' if is_video else 'window'} fullscreen ({key.upper()}).",
            "meta": {"key": key, "video_player": is_video},
        }

    if skill == "split_screen":
        left_q = str(args.get("left") or "").strip()
        right_q = str(args.get("right") or "").strip()
        if not left_q or not right_q:
            return {"ok": False, "action": "split_screen", "summary": "Need two apps to split screen.", "meta": args}

        def _resolve_or_launch(app_q: str) -> tuple[dict[str, Any] | None, str]:
            win = _find_matching_window(app_q, exclude_veritas=False)
            if win and win.get("hwnd"):
                return win, str(win.get("title") or app_q)
            tgt = skydive_perception.resolve_app_or_folder_target(app_q)
            if tgt is not None:
                skydive_win32.launch_target(tgt["launch"])
                for _ in range(14):
                    time.sleep(0.10)
                    win2 = _find_matching_window(app_q, exclude_veritas=False)
                    if win2 and win2.get("hwnd"):
                        return win2, str(win2.get("title") or tgt["name"])
            return None, app_q

        left_win, left_label = _resolve_or_launch(left_q)
        right_win, right_label = _resolve_or_launch(right_q)
        if right_win and left_win and int(right_win["hwnd"]) == int(left_win["hwnd"]):
            # If both queries resolved to same browser exe, try finding a distinct second window
            all_wins = skydive_perception.list_open_windows_sync(limit=40)
            for w in all_wins:
                if int(w.get("hwnd") or 0) != int(left_win["hwnd"]) and any(
                    tok in str(w.get("title") or "").lower() or tok in str(w.get("process") or "").lower()
                    for tok in (right_q.lower(), *_WINDOW_QUERY_ALIASES.get(right_q.lower(), ()))
                ):
                    right_win = w
                    right_label = str(w.get("title") or right_q)
                    break

        snapped_parts: list[str] = []
        missing_parts: list[str] = []
        if left_win and left_win.get("hwnd"):
            skydive_win32.snap_window_bounds(int(left_win["hwnd"]), "left")
            skydive_win32.window_show_command("focus", hwnd=int(left_win["hwnd"]))
            snapped_parts.append(f"{left_label} (Left)")
        else:
            missing_parts.append(left_q)
        if right_win and right_win.get("hwnd"):
            skydive_win32.snap_window_bounds(int(right_win["hwnd"]), "right")
            skydive_win32.window_show_command("focus", hwnd=int(right_win["hwnd"]))
            snapped_parts.append(f"{right_label} (Right)")
        else:
            missing_parts.append(right_q)

        ok_split = len(snapped_parts) >= 1 and not missing_parts
        if snapped_parts and missing_parts:
            summary_txt = f"Split-snapped {' & '.join(snapped_parts)}, but could not find '{', '.join(missing_parts)}'."
        elif snapped_parts:
            summary_txt = f"Split screen cleanly: {snapped_parts[0]} and {snapped_parts[1]} side-by-side." if len(snapped_parts) == 2 else f"Snapped {snapped_parts[0]}."
        else:
            summary_txt = f"Could not find open windows for '{left_q}' or '{right_q}'."
        return {
            "ok": ok_split,
            "action": "split_screen",
            "summary": summary_txt,
            "meta": {"left": left_label, "right": right_label, "missing": missing_parts},
        }

    if skill == "snap_left":
        skydive_win32.send_hotkey(["win", "left"])
        return {"ok": True, "action": "hotkey", "summary": "Snapped active window to the left half.", "meta": {}}

    if skill == "snap_right":
        skydive_win32.send_hotkey(["win", "right"])
        return {"ok": True, "action": "hotkey", "summary": "Snapped active window to the right half.", "meta": {}}

    if skill == "resize_window":
        win = _pick_non_veritas_foreground_or_browser()
        hwnd = int(win.get("hwnd") or 0) if win else 0
        res = skydive_win32.resize_active_window(
            width=args.get("width"),
            height=args.get("height"),
            scale_factor=args.get("scale_factor"),
            hwnd=hwnd,
        )
        return {
            "ok": bool(res.get("ok")),
            "action": "window_resize",
            "summary": f"Resized window to {res.get('width', '?')}×{res.get('height', '?')}.",
            "meta": res,
        }

    if skill == "focus_window":
        target = str(args.get("target") or "").strip()
        prefer_standalone = bool(args.get("prefer_standalone"))
        win = _find_standalone_app_window(target) if prefer_standalone else None
        if win is None:
            win = _find_matching_window(target, exclude_veritas=False)
        if win and win.get("hwnd"):
            skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
            return {"ok": True, "action": "window_focus", "summary": f"Focused {win.get('title', target)}.", "meta": win}
        if prefer_standalone:
            return {"ok": False, "action": "window_focus", "summary": f"No standalone desktop {target} window is currently open.", "meta": {}}
        return {"ok": False, "action": "window_focus", "summary": f"Window {target!r} not found.", "meta": {}}

    if skill == "switch_window":
        skydive_win32.send_hotkey(["alt", "tab"])
        return {"ok": True, "action": "hotkey", "summary": "Switched to previous window.", "meta": {}}

    if skill == "close_tab":
        want_tgt = str(args.get("target") or "").strip().lower()
        win = _pick_non_veritas_foreground_or_browser()
        if want_tgt and win and want_tgt not in str(win.get("title") or "").lower():
            # Look for a browser window currently displaying the requested video/site tab before closing
            for cand in skydive_perception.list_open_windows_sync(limit=20):
                cp = str(cand.get("process") or "").lower()
                ct = str(cand.get("title") or "").lower()
                if cp in _BROWSER_PROC_SET and want_tgt in ct and not _is_veritas_ui_window(ct, cp):
                    win = cand
                    break
        if win and win.get("hwnd") and str(win.get("process") or "").lower() in _BROWSER_PROC_SET:
            skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        skydive_win32.send_hotkey(["ctrl", "w"])
        lbl = str((win or {}).get("title") or "active tab")[:48]
        return {"ok": True, "action": "hotkey", "summary": f"Closed tab ({lbl}).", "meta": {"hwnd": int((win or {}).get("hwnd") or 0)}}

    if skill == "close_window":
        target = str(args.get("target") or "").strip()
        target_low = target.lower()
        # Smart YouTube disambiguation: if the active/foreground window is a browser tab on YouTube,
        # close that YouTube tab (Ctrl+W) instead of killing a paused desktop YouTube app in the background!
        if target_low in ("youtube", "youtube video", "youtube tab"):
            fg = skydive_win32.get_foreground_window_info()
            fg_proc = str(fg.get("process_name") or "").lower()
            fg_title = str(fg.get("title") or "")
            if fg.get("hwnd") and fg_proc in _BROWSER_PROC_SET and "youtube" in fg_title.lower():
                is_pwa = not any(
                    suf in fg_title.lower()
                    for suf in ("- microsoft edge", "- google chrome", "- mozilla firefox", "- brave", "— microsoft edge", "— google chrome")
                )
                if not is_pwa:
                    skydive_win32.send_hotkey(["ctrl", "w"])
                    return {"ok": True, "action": "hotkey", "summary": f"Closed YouTube tab ({fg_title[:48]}).", "meta": {"hwnd": int(fg["hwnd"])}}
            # Also prefer a non-minimized browser window whose active tab title contains YouTube over a minimized PWA
            vis_browser_yt = None
            for cand in skydive_perception.list_open_windows_sync(limit=20):
                cp = str(cand.get("process") or "").lower()
                ct = str(cand.get("title") or "")
                ctl = ct.lower()
                if not cand.get("minimized") and cp in _BROWSER_PROC_SET and "youtube" in ctl and not _is_veritas_ui_window(ctl, cp):
                    is_pwa = not any(
                        suf in ctl
                        for suf in ("- microsoft edge", "- google chrome", "- mozilla firefox", "- brave", "— microsoft edge", "— google chrome")
                    )
                    if not is_pwa:
                        vis_browser_yt = cand
                        break
            if vis_browser_yt is not None and not (fg.get("hwnd") and "youtube" in fg_title.lower()):
                skydive_win32.window_show_command("focus", hwnd=int(vis_browser_yt["hwnd"]))
                skydive_win32.send_hotkey(["ctrl", "w"])
                return {"ok": True, "action": "hotkey", "summary": f"Closed active YouTube tab ({str(vis_browser_yt.get('title') or '')[:48]}).", "meta": {"hwnd": int(vis_browser_yt["hwnd"])}}
        win = _find_matching_window(target, exclude_veritas=True) if target else _pick_non_veritas_foreground_or_browser()
        if target and (not win or not win.get("hwnd")):
            return {"ok": False, "action": "close_window", "summary": f"No open window matched '{target}'.", "meta": {}}
        if not win or not win.get("hwnd"):
            return {"ok": False, "action": "close_window", "summary": "No non-VERITAS window available to close.", "meta": {}}
        if _is_veritas_ui_window(str(win.get("title") or ""), str(win.get("process") or "")):
            return {"ok": False, "action": "close_window", "summary": "Protected VERITAS workspace from accidental close.", "meta": {}}
        target_hwnd = int(win["hwnd"])
        skydive_win32.window_show_command("focus", hwnd=target_hwnd)
        skydive_win32.send_hotkey(["alt", "f4"])
        # Fallback to direct WM_CLOSE only if Win32 window remains alive & visible
        if sys.platform == "win32":
            time.sleep(0.08)
            try:
                import ctypes

                if ctypes.windll.user32.IsWindow(target_hwnd) and ctypes.windll.user32.IsWindowVisible(target_hwnd):
                    skydive_win32.window_show_command("close", hwnd=target_hwnd)
            except Exception:
                pass
        label = str(win.get("title") or target or "active window")[:48]
        return {"ok": True, "action": "hotkey", "summary": f"Closed window ({label}).", "meta": {"hwnd": target_hwnd}}

    if skill in ("new_tab", "reopen_tab", "next_tab", "prev_tab", "refresh", "go_back", "go_forward"):
        tab_hotkeys = {
            "new_tab": (["ctrl", "t"], "Opened new tab."),
            "reopen_tab": (["ctrl", "shift", "t"], "Reopened last closed tab."),
            "next_tab": (["ctrl", "tab"], "Switched to next tab."),
            "prev_tab": (["ctrl", "shift", "tab"], "Switched to previous tab."),
            "refresh": (["ctrl", "r"], "Refreshed page."),
            "go_back": (["alt", "left"], "Navigated back."),
            "go_forward": (["alt", "right"], "Navigated forward."),
        }
        keys, msg = tab_hotkeys[skill]
        skydive_win32.send_hotkey(keys)
        return {"ok": True, "action": "hotkey", "summary": msg, "meta": {"keys": keys}}

    if skill in ("zoom_in", "zoom_out", "zoom_reset", "zoom_percent"):
        win = _pick_non_veritas_foreground_or_browser()
        if win and win.get("hwnd") and str(win.get("process") or "").lower() in _BROWSER_PROC_SET:
            skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        if skill == "zoom_reset":
            skydive_win32.send_hotkey(["ctrl", "0"])
            return {"ok": True, "action": "hotkey", "summary": "Reset tab scale to 100%.", "meta": {"percent": 100}}
        if skill == "zoom_in":
            steps = max(1, min(6, int(args.get("steps") or 2)))
            for _ in range(steps):
                skydive_win32.send_hotkey(["ctrl", "add"])
            return {"ok": True, "action": "hotkey", "summary": f"Zoomed in ({steps} steps).", "meta": {"steps": steps}}
        if skill == "zoom_out":
            steps = max(1, min(6, int(args.get("steps") or 2)))
            for _ in range(steps):
                skydive_win32.send_hotkey(["ctrl", "subtract"])
            return {"ok": True, "action": "hotkey", "summary": f"Zoomed out ({steps} steps).", "meta": {"steps": steps}}
        pct = max(25, min(300, int(args.get("percent") or 100)))
        skydive_win32.send_hotkey(["ctrl", "0"])
        delta_steps = round((pct - 100) / 10)
        key = "add" if delta_steps > 0 else "subtract"
        for _ in range(min(10, abs(delta_steps))):
            skydive_win32.send_hotkey(["ctrl", key])
        return {"ok": True, "action": "hotkey", "summary": f"Set tab scale to ~{pct}%.", "meta": {"percent": pct}}

    if skill == "snip_screen":
        skydive_win32.send_hotkey(["win", "shift", "s"])
        return {"ok": True, "action": "hotkey", "summary": "Launched Windows Snipping overlay (Win+Shift+S).", "meta": {}}

    if skill in ("screenshot", "screenshot_and_paste", "screenshot_and_open"):
        global _LAST_SCREENSHOT_PATH
        if capture_png_fn is None:
            return {"ok": False, "action": "screenshot", "summary": "Capture provider unavailable.", "meta": {}}
        png_bytes = capture_png_fn()
        window_only = bool(args.get("window_only"))
        fg_title = ""
        if window_only:
            fg = _pick_visible_foreground_window()
            rect = (fg or {}).get("rect") if isinstance((fg or {}).get("rect"), dict) else None
            fg_title = str((fg or {}).get("title") or "")[:40]
            if rect:
                try:
                    sw, sh = skydive_perception._get_screen_metrics()
                    with Image.open(io.BytesIO(png_bytes)) as im:
                        iw, ih = im.size
                        x0 = max(0, min(iw - 1, int(round(int(rect.get("left", 0)) * iw / max(1, sw)))))
                        y0 = max(0, min(ih - 1, int(round(int(rect.get("top", 0)) * ih / max(1, sh)))))
                        x1 = max(x0 + 20, min(iw, int(round(int(rect.get("right", sw)) * iw / max(1, sw)))))
                        y1 = max(y0 + 20, min(ih, int(round(int(rect.get("bottom", sh)) * ih / max(1, sh)))))
                        if (x1 - x0) >= 80 and (y1 - y0) >= 60:
                            buf = io.BytesIO()
                            im.crop((x0, y0, x1, y1)).save(buf, format="PNG")
                            png_bytes = buf.getvalue()
                except Exception as exc:
                    logger.debug("Window screenshot crop skipped: %s", exc)
        save_dir = screenshots_dir or (Path.home() / "Pictures" / "Screenshots")
        save_dir.mkdir(parents=True, exist_ok=True)
        fname = f"VERITAS_Screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        out_path = save_dir / fname
        out_path.write_bytes(png_bytes)
        _LAST_SCREENSHOT_PATH = out_path
        copied = skydive_win32.copy_png_to_clipboard(png_bytes)
        clip_note = " & copied to clipboard" if copied else ""
        scope_note = f" of {fg_title}" if (window_only and fg_title) else ""

        if skill == "screenshot_and_paste":
            tgt = str(args.get("target") or "").strip()
            if tgt:
                w = _find_matching_window(tgt, exclude_veritas=False)
                if w and w.get("hwnd"):
                    skydive_win32.window_show_command("focus", hwnd=int(w["hwnd"]))
                    time.sleep(0.08)
            skydive_win32.send_hotkey(["ctrl", "v"])
            return {
                "ok": True,
                "action": "screenshot_and_paste",
                "summary": f"Saved screenshot{scope_note} ({out_path.name}) and pasted it into {tgt or 'active window'}.",
                "meta": {"path": str(out_path), "clipboard": copied, "target": tgt},
            }

        if skill == "screenshot_and_open":
            if sys.platform == "win32":
                os.startfile(str(out_path))  # noqa: S606
            return {
                "ok": True,
                "action": "screenshot_and_open",
                "summary": f"Saved screenshot ({out_path.name}) and opened it cleanly.",
                "meta": {"path": str(out_path), "clipboard": copied},
            }

        return {
            "ok": True,
            "action": "screenshot",
            "summary": f"Saved screenshot{scope_note} to {out_path}{clip_note}.",
            "meta": {"path": str(out_path), "clipboard": copied, "bytes": len(png_bytes), "window_only": window_only},
        }

    if skill == "open_screenshots":
        save_dir = screenshots_dir or (Path.home() / "Pictures" / "Screenshots")
        save_dir.mkdir(parents=True, exist_ok=True)
        target_file = _LAST_SCREENSHOT_PATH if (_LAST_SCREENSHOT_PATH and _LAST_SCREENSHOT_PATH.exists()) else None
        if target_file is None:
            pngs = sorted(save_dir.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            if pngs:
                target_file = pngs[0]
        if sys.platform == "win32":
            if target_file is not None:
                subprocess.Popen(["explorer.exe", f"/select,{target_file}"])
            else:
                subprocess.Popen(["explorer.exe", str(save_dir)])
        summary_target = str(target_file or save_dir)
        return {
            "ok": True,
            "action": "open_screenshots",
            "summary": f"Opened Screenshots folder ({summary_target}).",
            "meta": {"path": summary_target},
        }

    if skill == "shutdown_pc":
        delay = max(5, min(60, int(args.get("delay_sec") or 15)))
        ok, msg = _run_shutdown_cmd(["/s", "/t", str(delay), "/c", f"VERITAS Skydive shutdown in {delay}s (say cancel shutdown to stop)"])
        return {
            "ok": ok,
            "action": "power_shutdown",
            "summary": f"PC shutdown scheduled in {delay}s. Say 'cancel shutdown' anytime to stop." if ok else f"Shutdown call returned: {msg}",
            "meta": {"delay_sec": delay, "detail": msg},
        }

    if skill == "restart_pc":
        delay = max(5, min(60, int(args.get("delay_sec") or 15)))
        ok, msg = _run_shutdown_cmd(["/r", "/t", str(delay), "/c", f"VERITAS Skydive restart in {delay}s (say cancel shutdown to stop)"])
        return {
            "ok": ok,
            "action": "power_restart",
            "summary": f"PC restart scheduled in {delay}s. Say 'cancel shutdown' anytime to stop." if ok else f"Restart call returned: {msg}",
            "meta": {"delay_sec": delay, "detail": msg},
        }

    if skill == "cancel_shutdown":
        ok, msg = _run_shutdown_cmd(["/a"])
        return {
            "ok": True,
            "action": "power_cancel_shutdown",
            "summary": "Cancelled scheduled Windows shutdown/restart." if ok else f"No pending shutdown to cancel ({msg or 'ok'}).",
            "meta": {"detail": msg},
        }

    if skill == "lock_pc":
        ok = skydive_win32.lock_workstation()
        return {"ok": ok, "action": "lock_pc", "summary": "Locked Windows screen.", "meta": {}}

    if skill == "sleep_pc":
        if sys.platform == "win32":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return {"ok": True, "action": "sleep_pc", "summary": "Putting PC to sleep.", "meta": {}}
        return {"ok": False, "action": "sleep_pc", "summary": "Sleep is Win32-only.", "meta": {}}

    if skill in ("volume_up", "volume_down"):
        steps = max(1, min(10, int(args.get("steps") or 3)))
        key = "volume_up" if skill == "volume_up" else "volume_down"
        for _ in range(steps):
            skydive_win32.press_key(key)
        return {"ok": True, "action": "press_key", "summary": f"{'Raised' if skill == 'volume_up' else 'Lowered'} system volume.", "meta": {}}

    if skill == "mute":
        skydive_win32.press_key("mute")
        return {"ok": True, "action": "press_key", "summary": "Toggled system mute.", "meta": {}}

    if skill == "play_pause":
        tgt = str(args.get("target") or "").strip().lower()
        verb = str(args.get("verb") or "toggle").strip().lower()
        fg = skydive_win32.get_foreground_window_info()
        fg_title = str(fg.get("title") or "")
        fg_low = fg_title.lower()
        win = None
        if tgt:
            win = _find_matching_window(tgt, exclude_veritas=True)
        elif any(k in fg_low for k in ("youtube", "netflix", "hotstar", "prime video", "vlc", "media player")):
            win = fg
        else:
            win = _find_matching_window("youtube", exclude_veritas=True)
        if win and win.get("hwnd") and "youtube" in str(win.get("title") or "").lower():
            skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
            time.sleep(0.06)
            skydive_win32.press_key("k")
            lbl = str(win.get("title") or "YouTube")[:42]
            action_word = "Paused/toggled" if "pause" in verb else "Toggled"
            return {"ok": True, "action": "press_key", "summary": f"{action_word} YouTube playback ({lbl}) via 'K'.", "meta": {"hwnd": int(win["hwnd"]), "key": "k"}}
        if win and win.get("hwnd"):
            skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        skydive_win32.press_key("play_pause")
        return {"ok": True, "action": "press_key", "summary": "Sent media play/pause key.", "meta": {}}

    if skill == "find_text":
        skydive_win32.send_hotkey(["ctrl", "f"])
        q = str(args.get("query") or "").strip()
        if q:
            skydive_win32.send_unicode_text(q, press_enter=True)
        return {"ok": True, "action": "hotkey", "summary": f"Searching page for '{q}'." if q else "Opened page find (Ctrl+F).", "meta": {"query": q}}

    if skill == "press_single_key":
        k = str(args.get("key") or "").strip()
        if not k:
            return {"ok": False, "action": "press_key", "summary": "Empty key name.", "meta": {}}
        skydive_win32.press_key(k)
        return {"ok": True, "action": "press_key", "summary": f"Pressed key {k.upper()}.", "meta": {"key": k}}

    if skill == "save":
        tgt = str(args.get("target") or "").strip()
        if tgt:
            win = _find_matching_window(tgt, exclude_veritas=True)
            if win and win.get("hwnd"):
                skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        skydive_win32.send_hotkey(["ctrl", "s"])
        return {"ok": True, "action": "hotkey", "summary": f"Triggered save (Ctrl+S){' in ' + tgt if tgt else ''}.", "meta": {"keys": ["ctrl", "s"]}}

    if skill == "file_explorer":
        try:
            if hasattr(skydive_win32, "allow_set_foreground"):
                skydive_win32.allow_set_foreground(-1)
            subprocess.Popen(["explorer.exe"])
            return {"ok": True, "action": "launch_target", "summary": "Opened Windows File Explorer.", "meta": {"target": "explorer.exe"}}
        except Exception:
            skydive_win32.send_hotkey(["win", "e"])
            return {"ok": True, "action": "hotkey", "summary": "Opened Windows File Explorer (Win+E).", "meta": {"keys": ["win", "e"]}}

    shortcut_table = {
        "copy": (["ctrl", "c"], "Copied selection (Ctrl+C)."),
        "paste": (["ctrl", "v"], "Pasted clipboard (Ctrl+V)."),
        "cut": (["ctrl", "x"], "Cut selection (Ctrl+X)."),
        "undo": (["ctrl", "z"], "Undid last edit (Ctrl+Z)."),
        "redo": (["ctrl", "y"], "Redid edit (Ctrl+Y)."),
        "select_all": (["ctrl", "a"], "Selected all (Ctrl+A)."),
        "task_manager": (["ctrl", "shift", "esc"], "Opened Windows Task Manager."),
        "file_explorer": (["win", "e"], "Opened Windows File Explorer."),
    }
    if skill in shortcut_table:
        keys, msg = shortcut_table[skill]
        tgt = str(args.get("target") or "").strip()
        if tgt:
            win = _find_matching_window(tgt, exclude_veritas=False)
            if win and win.get("hwnd"):
                skydive_win32.window_show_command("focus", hwnd=int(win["hwnd"]))
        skydive_win32.send_hotkey(keys)
        return {"ok": True, "action": "hotkey", "summary": f"{msg.rstrip('.')} ({tgt})." if tgt else msg, "meta": {"keys": keys, "target": tgt}}

    return {"ok": False, "action": skill, "summary": f"Unsupported OS skill {skill}.", "meta": args}
