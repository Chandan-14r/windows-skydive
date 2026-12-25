"""Isolated Windows worker for the optional FatihMakes/Mark-LVIII add-on.

Run by the private add-on interpreter, never by Mark's GUI or plugin loader.
Keep module-level imports standard-library only for Skydive and setup.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

REVISION = "87ae1c6c50acbbee19020fe646b0f04512a70635"
HOME = Path(os.environ.get("LOCALAPPDATA", "")) / "WindowsSkydive" / "MarkLVIII" / REVISION[:8]
PYTHON = HOME / "venv" / "Scripts" / "python.exe"
SOURCE = HOME / "source"
FILES = {
    "actions/window_control.py": "cb55cc40900fed608aec38ab913506b1fedc48e92f69e62a186dd6a622a1d259",
    "actions/system_monitor.py": "add566373ddbed4c13ba627ae3b5637b5cd35486d47d0f964dbc6c7ad3f5fbb7",
    "core/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "core/lazyimport.py": "2dee5aafca74e9fe9a5e4a7f12346330b354e780e6bffa9caba864320b64d64c",
    "core/appidentity.py": "929e613b182216ac019e412ed9f209d7db182e150d100e743a7a5c6a55fad01a",
    "core/outcome.py": "cfceec76ad8ae2415e9352eb1b2e934ead68b1425c82b6d251d51260e931c47f",
    "core/screenview.py": "09cd6d283d2cd04ae7ddcc29be90649ecd50cf4172da261073957ebbe62b729a",
    "LICENSE": "8cfa5ae94344a7ad756f9e1f1434a36572596c21444cab30311effd090cda877",
}


def verify(name: str, content: bytes) -> None:
    if hashlib.sha256(content).hexdigest() != FILES[name]:
        raise ValueError(f"Unexpected Mark-LVIII file: {name}")


def result(ok: bool, summary: str, **meta) -> dict:
    return {"ok": ok, "summary": summary, "meta": meta}


def app_key(name: str) -> str:
    stem = name.casefold().removesuffix(".exe").replace(" ", "")
    return {
        "edge": "msedge", "microsoftedge": "msedge", "googlechrome": "chrome",
        "vscode": "code", "visualstudiocode": "code", "word": "winword",
        "terminal": "windowsterminal", "calculator": "calculatorapp", "teams": "msteams",
    }.get(stem, stem)


def eligible(row: dict) -> bool:
    title = row["title"].strip().casefold()
    return bool(row["process"] and row["process"].casefold() != "windows-skydive.exe"
                and not title.startswith(("windows skydive", "veritas —", "veritas -"))
                and "truth command center" not in title)


def choose_window(rows: list[dict], target: str) -> dict | None:
    # The panel sends a numeric handle + PID, never a window title as a command.
    if target.startswith("#"):
        return next((r for r in rows if target == f"#{r['hwnd']}-{r['pid']}"), None)
    if not target:
        return next((r for r in rows if not r["minimized"]), None)
    name = app_key(target)
    matches = [r for r in rows if target.casefold().removesuffix(".exe") == r["process"].casefold().removesuffix(".exe")]
    if not matches:
        matches = [r for r in rows if name == app_key(r["process"])]
    if not matches:
        matches = [r for r in rows if target.casefold() == r["product"].casefold()]
    if not matches:
        matches = [r for r in rows if target.casefold() == r["title"].casefold()]
    return matches[0] if matches else None


def audio_sessions():
    from pycaw.pycaw import AudioUtilities
    import psutil

    sessions = {}
    for session in AudioUtilities.GetAllSessions():
        try:
            process = session.Process
            if process:
                name = process.name().casefold().removesuffix(".exe")
                if name and name != "windows-skydive":
                    sessions.setdefault(name, []).append(session.SimpleAudioVolume)
        except (psutil.Error, OSError):
            continue  # an audio session may have ended during enumeration
    return sessions


def set_volume(sessions: dict, target: str, value: str) -> dict:
    # Mark's generic volume lookup includes substring matches. Restrict changes
    # to the requested executable, then check every session on this device.
    name = target.casefold().removesuffix(".exe")
    volumes = sessions.get(name) or sessions.get(app_key(target))
    if not volumes:
        return result(False, f"No audio session for {target}. Start playback and try again.")
    level = int(value) if value.isdecimal() else None
    if value not in ("mute", "unmute") and (level is None or not 0 <= level <= 100):
        return result(False, "Choose a volume between 0 and 100%.")
    muted = value == "mute"
    for volume in volumes:
        if level is not None:
            volume.SetMasterVolume(level / 100, None)
        volume.SetMute(int(muted), None)
    if not all(bool(v.GetMute()) == muted and
               (level is None or round(v.GetMasterVolume() * 100) == level) for v in volumes):
        return result(False, f"Windows could not verify all audio sessions for {target}.")
    state = f"at {level}%" if level is not None else "muted" if muted else "unmuted"
    return result(True, f"{target} audio is {state}.", sessions=len(volumes), verified=True)


def system_status() -> dict:
    from actions.system_monitor import get_system_status
    import psutil

    stats = get_system_status()
    stats["disk_percent"] = psutil.disk_usage(os.environ["SystemDrive"] + "\\").percent
    return stats


def dispatch(request: dict) -> dict:
    from actions import window_control
    from core import screenview

    screenview.ensure_per_monitor_dpi()
    action = request["action"]
    target = request.get("target", "")
    if action == "status":
        stats = system_status()
        summary = f"CPU {stats['cpu_percent']}%, RAM {stats['ram_percent']}%, disk {stats['disk_percent']}% used"
        if stats["gpu_percent"] is not None:
            summary += f", GPU {stats['gpu_percent']}%"
        return result(True, f"{summary}. Uptime {stats['uptime']}.", **stats)
    if action == "volume":
        return set_volume(audio_sessions(), target, request["value"])
    rows = [r for r in screenview.taskbar_windows() if eligible(r)]
    if action == "list":
        apps = list(dict.fromkeys(r["process"].removesuffix(".exe") for r in rows))
        return result(True, "Open apps include " + ", ".join(apps[:15]) + "." if apps else "No open apps found.")
    if action == "dashboard":
        windows = [{"id": f"#{r['hwnd']}-{r['pid']}", "name": r["process"].removesuffix(".exe"),
                    "title": r["title"][:160], "minimized": r["minimized"]} for r in rows[:60]]
        try:
            audio = [{"name": name, "level": round(v[0].GetMasterVolume() * 100),
                      "muted": bool(v[0].GetMute())} for name, v in sorted(audio_sessions().items())]
        except Exception:
            audio = None  # no default playback device
        return result(True, "Connected", stats=system_status(), windows=windows, audio=audio,
                      monitors=len(window_control._monitors()))
    if action not in {"focus", "minimize", "maximize", "restore", "snap_left", "snap_right", "move_to_monitor"}:
        return result(False, "Unsupported window action.")
    row = choose_window(rows, target)
    if not row:
        return result(False, "No matching window. Check the open apps in Mark LVIII.")
    import ctypes
    from ctypes import wintypes

    hwnd = row["hwnd"]
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value or pid.value != row["pid"]:
        return result(False, "The selected window changed. Refresh the list.")
    if action == "move_to_monitor" and row["minimized"]:
        return result(False, "Restore the window before moving it to another monitor.")
    ok, message = window_control._win_do(action, hwnd, request.get("monitor", ""))
    name = row["process"].removesuffix(".exe")
    if not ok or not ctypes.windll.user32.IsWindow(hwnd):
        if message.startswith("there is "):
            return result(False, message.capitalize() + ".")
        return result(False, f"Windows could not verify the change to {name}.")
    return result(True, f"{name} {message}.", verified=True, app=name)


if __name__ == "__main__":
    from contextlib import redirect_stdout

    for filename in FILES:
        verify(filename, (SOURCE / filename).read_bytes())
    sys.path.insert(0, str(SOURCE))
    with redirect_stdout(sys.stderr):
        response = dispatch(json.load(sys.stdin))
    print(json.dumps(response, allow_nan=False))
