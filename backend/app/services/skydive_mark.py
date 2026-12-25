"""Translate explicit desktop commands into bounded, isolated Mark-LVIII calls."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from app.services import mark_lviii_worker as worker

logger = logging.getLogger(__name__)
WORKER = Path(__file__).with_name("mark_lviii_worker.py")
_SLOTS = threading.BoundedSemaphore(2)
_WINDOW_ID = r"#\d{1,20}-\d{1,12}"
_APP = r"[\w][\w .+-]{0,79}?"
_MONITORS = {"first": "1", "second": "2", "third": "3", "fourth": "4", "other": "next"}


def installed() -> bool:
    return (os.name == "nt" and worker.HOME.is_absolute() and worker.PYTHON.is_file()
            and (worker.SOURCE / "actions/window_control.py").is_file() and WORKER.is_file())


def parse(text: str) -> dict | None:
    """Match a complete command. Never send arbitrary goals to the worker."""
    low = " ".join(text.casefold().split()).rstrip(".!?")
    low = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+|(?:can|could|would) you )+", "", low)
    if re.search(r"\b(?:and|then)\b", low):
        return None
    if re.fullmatch(r"(?:(?:show|check|what('?s| is)) (?:me )?)?(?:my |the )?"
                    r"(?:system (?:status|stats|usage|health)|pc (?:status|stats)|"
                    r"(?:cpu|ram|gpu|memory|disk) usage)", low):
        return {"action": "status"}
    if re.fullmatch(r"(?:list|show)(?: me)? (?:all )?(?:my |the )?(?:open |running )(?:windows|apps)|list windows"
                    r"|what (?:apps|windows) are open", low):
        return {"action": "list"}
    # A clicked row is revalidated against the latest taskbar snapshot.
    row = re.fullmatch(rf"(focus|minimize|maximize|restore) window ({_WINDOW_ID})", low)
    if row:
        return {"action": row[1], "target": row[2]}
    if low not in ("restore window", "restore this window", "restore the window"):
        restore = re.fullmatch(rf"restore (?:the )?({_APP})(?: window)?", low)
        if restore and not low.endswith(" tab"):
            return {"action": "restore", "target": restore[1]}

    app = rf"(?:the )?(?P<target>window {_WINDOW_ID}|{_APP})"
    snap = re.fullmatch(rf"(?:snap|move|dock|put|place) {app} (?:to |on )?(?:the )?(left|right)(?: half| side)?", low)
    move = re.fullmatch(
        rf"(?:put|move|send|place) {app} (?:to|on|onto) (?:the |my )?"
        r"(?:(next|previous|other|first|second|third|fourth|\d+) (?:monitor|screen|display)"
        r"|(?:monitor|screen|display) (?:number )?(\d+))", low)
    if snap or move:
        target = (snap or move)["target"].removeprefix("window ")
        if target in ("to", "to the", "on", "on the"):
            target = ""
        if target in {"it", "this", "this window", "current window", "active window", "window"}:
            target = ""
        target = target.removesuffix(" window")
        if snap:
            return {"action": "snap_" + snap[2], "target": target}
        monitor = move[2] or move[3]
        return {"action": "move_to_monitor", "target": target, "monitor": _MONITORS.get(monitor, monitor)}

    mute = re.fullmatch(rf"(mute|unmute) ({_APP})", low)
    volume = re.fullmatch(rf"set (?:the )?(?:volume (?:of|for|on) ({_APP})|({_APP})(?:'s|’s)? volume)"
                          r" (?:to |at )?(\d+)\s*(?:%|percent)?", low)
    if mute or volume:
        target = mute[2] if mute else volume[1] or volume[2]
        if target not in {"system", "my system", "audio", "volume", "sound", "pc", "computer", "all"}:
            return {"action": "volume", "target": target, "value": mute[1] if mute else volume[3]}
    return None


def execute(args: dict, abort_flag: threading.Event | None = None) -> dict:
    def failure(message: str) -> dict:
        return {"ok": False, "summary": message, "action": "mark_lviii", "meta": {}}

    if abort_flag and abort_flag.is_set():
        return failure("Stopped.")
    if not installed():
        return failure("Mark LVIII is unavailable. Open its panel in Skydive for setup instructions.")
    if not _SLOTS.acquire(blocking=False):
        return failure("Mark LVIII is busy. Try again shortly.")
    try:
        # No shell, credentials, project imports or plugin discovery.
        env = {key: os.environ[key] for key in (
            "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "USERPROFILE",
        ) if key in os.environ}
        with subprocess.Popen(
            [str(worker.PYTHON), "-I", "-B", str(WORKER)], cwd=worker.HOME,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=env,
        ) as process:
            deadline = time.monotonic() + 8
            data = json.dumps(args).encode("ascii")
            while True:
                stopped = abort_flag and abort_flag.is_set()
                if stopped or time.monotonic() >= deadline:
                    process.kill()
                    process.communicate()
                    return failure("Stopped." if stopped else "Mark LVIII timed out. Check the app before retrying.")
                try:
                    stdout, stderr = process.communicate(data, timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    data = None
            if process.returncode:
                logger.warning("Mark LVIII worker failed: %s", stderr.decode(errors="replace")[-400:])
                return failure("Mark LVIII could not read Windows or verify its files. Check the add-on setup.")
            response = json.loads(stdout)
            return {**response, "action": "mark_" + args["action"]}
    except (OSError, ValueError, TypeError):
        logger.exception("Could not run Mark LVIII")
        return failure("Could not start Mark LVIII. Check the add-on setup.")
    finally:
        _SLOTS.release()
