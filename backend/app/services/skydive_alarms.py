"""Persistent local alarm, timer & reminder engine with real Windows toast + chime alerts.

Supports:
- Absolute times: "schedule an alarm for 7 am", "set alarm at 10:30 pm", "wake me up at 6:30",
  "remind me at 5 pm to call mom", "remind me tomorrow at 9 am to submit assignment"
- Relative durations: "set a 5 minute timer", "5 minute timer", "timer for 30 seconds",
  "set a reminder for 43 minutes", "alarm in 20 mins"
- Listing & canceling: "show my alarms", "list reminders", "cancel my 7 am alarm", "cancel all alarms"
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
import uuid

from app.config import BACKEND_DIR

logger = logging.getLogger(__name__)

_ALARMS_FILE = BACKEND_DIR / "data" / "alarms.json"
_alarms_lock = threading.Lock()
_scheduler_started = False
_scheduler_stop = threading.Event()
_recent_fired: list[dict[str, Any]] = []


def _ensure_storage() -> None:
    _ALARMS_FILE.parent.mkdir(parents=True, exist_ok=True)


def _load_alarms_unlocked() -> list[dict[str, Any]]:
    try:
        if not _ALARMS_FILE.exists():
            return []
        data = json.loads(_ALARMS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_alarms_unlocked(alarms: list[dict[str, Any]]) -> None:
    try:
        _ensure_storage()
        tmp = _ALARMS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(alarms, indent=2), encoding="utf-8")
        tmp.replace(_ALARMS_FILE)
    except Exception as exc:
        logger.debug("Could not persist alarms: %s", exc)


def list_alarms(*, include_fired: bool = False) -> list[dict[str, Any]]:
    with _alarms_lock:
        rows = _load_alarms_unlocked()
    if include_fired:
        return rows
    return [r for r in rows if not r.get("fired")]


def cancel_alarm(alarm_id: str) -> bool:
    with _alarms_lock:
        rows = _load_alarms_unlocked()
        kept = [r for r in rows if r.get("id") != alarm_id]
        if len(kept) == len(rows):
            return False
        _save_alarms_unlocked(kept)
    return True


def cancel_matching_alarms(query: str = "") -> int:
    q = (query or "").strip().lower()
    with _alarms_lock:
        rows = _load_alarms_unlocked()
        active = [r for r in rows if not r.get("fired")]
        if not active:
            return 0
        if not q or q in ("all", "my", "every"):
            _save_alarms_unlocked([r for r in rows if r.get("fired")])
            return len(active)
        to_remove: set[str] = set()
        for r in active:
            hay = f"{r.get('label', '')} {r.get('due_local', '')} {r.get('kind', '')}".lower()
            if q in hay:
                to_remove.add(r["id"])
        # If no specific match and user said "cancel my alarm", cancel the next upcoming one
        if not to_remove and len(active) == 1:
            to_remove.add(active[0]["id"])
        if not to_remove:
            return 0
        _save_alarms_unlocked([r for r in rows if r.get("id") not in to_remove])
        return len(to_remove)


def consume_recent_fired() -> list[dict[str, Any]]:
    with _alarms_lock:
        out = list(_recent_fired)
        _recent_fired.clear()
        return out


def _fire_windows_alert(title: str, message: str) -> None:
    """Deliver a real Windows sound chime + native balloon/toast notification."""
    if os.environ.get("PYTEST_CURRENT_TEST") or sys.platform != "win32":
        return
    try:
        import winsound

        for _ in range(3):
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            time.sleep(0.28)
    except Exception:
        pass
    try:
        safe_title = title.replace("'", "''")[:80]
        safe_msg = message.replace("'", "''")[:200]
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; "
            "$n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.Visible = $true; "
            f"$n.ShowBalloonTip(10000, '{safe_title}', '{safe_msg}', [System.Windows.Forms.ToolTipIcon]::Info); "
            "Start-Sleep -Seconds 11; $n.Dispose()"
        )
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        logger.debug("Toast notification skipped: %s", exc)


def create_alarm(
    due_dt: datetime,
    label: str,
    *,
    kind: str = "alarm",
    open_clock_fallback: bool = False,
) -> dict[str, Any]:
    """Persist an alarm/timer/reminder and ensure the background scheduler is running."""
    now = datetime.now()
    if due_dt <= now:
        due_dt = now + timedelta(seconds=10)
    due_local = due_dt.strftime("%a %I:%M %p").replace(" 0", " ")
    if due_dt.date() == now.date():
        due_local = f"today at {due_dt.strftime('%I:%M %p').lstrip('0')}"
    elif due_dt.date() == (now + timedelta(days=1)).date():
        due_local = f"tomorrow at {due_dt.strftime('%I:%M %p').lstrip('0')}"

    clean_label = (label or f"{kind.title()} ({due_local})").strip()[:140]
    record = {
        "id": uuid.uuid4().hex[:10],
        "kind": kind,
        "label": clean_label,
        "due_ts": due_dt.timestamp(),
        "due_iso": due_dt.isoformat(),
        "due_local": due_local,
        "created_at": now.isoformat(),
        "fired": False,
    }
    with _alarms_lock:
        rows = [r for r in _load_alarms_unlocked() if not r.get("fired") or (now.timestamp() - float(r.get("due_ts") or 0)) < 86400]
        rows.append(record)
        rows.sort(key=lambda r: float(r.get("due_ts") or 0))
        _save_alarms_unlocked(rows)

    start_alarm_scheduler()

    # For very short checks or user feedback, compute exact wait nicely
    wait_sec = max(1, int(round((due_dt - now).total_seconds())))
    if wait_sec < 90:
        eta_str = f"in {wait_sec}s"
    elif wait_sec < 3600:
        eta_str = f"in {round(wait_sec / 60)} min"
    else:
        hrs = wait_sec // 3600
        mins = (wait_sec % 3600) // 60
        eta_str = f"in {hrs}h {mins}m" if mins else f"in {hrs}h"

    return {
        "ok": True,
        "action": f"set_{kind}",
        "alarm": record,
        "summary": f"{kind.title()} set for {due_local} ({eta_str}): {clean_label}. You will receive a Windows sound & alert notification (saved even if Skydive restarts).",
        "meta": {"id": record["id"], "due_local": due_local, "label": clean_label, "eta": eta_str},
    }


def _scheduler_loop() -> None:
    while not _scheduler_stop.is_set():
        now_ts = time.time()
        to_fire: list[dict[str, Any]] = []
        with _alarms_lock:
            rows = _load_alarms_unlocked()
            changed = False
            for r in rows:
                if not r.get("fired") and float(r.get("due_ts") or 0) <= now_ts:
                    r["fired"] = True
                    r["fired_at"] = datetime.now().isoformat()
                    to_fire.append(dict(r))
                    _recent_fired.append(dict(r))
                    if len(_recent_fired) > 20:
                        del _recent_fired[:-20]
                    changed = True
            if changed:
                _save_alarms_unlocked(rows)
        for item in to_fire:
            logger.info("Skydive %s fired: %s (%s)", item.get("kind"), item.get("label"), item.get("due_local"))
            title = f"Windows Skydive {str(item.get('kind') or 'Alarm').title()}"
            threading.Thread(
                target=_fire_windows_alert,
                args=(title, str(item.get("label") or "Time is up!")),
                daemon=True,
            ).start()
        _scheduler_stop.wait(2.0)


def start_alarm_scheduler() -> None:
    global _scheduler_started
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _alarms_lock:
        if _scheduler_started:
            return
        _scheduler_started = True
        _scheduler_stop.clear()
    threading.Thread(target=_scheduler_loop, name="skydive-alarm-scheduler", daemon=True).start()


def stop_alarm_scheduler() -> None:
    global _scheduler_started
    _scheduler_stop.set()
    with _alarms_lock:
        _scheduler_started = False


def _resolve_clock_time(hour: int, minute: int, meridiem: str | None, *, tomorrow: bool = False) -> datetime | None:
    if minute < 0 or minute > 59:
        return None
    now = datetime.now()
    if meridiem:
        m = meridiem.lower().replace(".", "").strip()
        if hour < 1 or hour > 12:
            return None
        if m == "pm" and hour != 12:
            hour += 12
        elif m == "am" and hour == 12:
            hour = 0
    else:
        if hour < 0 or hour > 23:
            return None

    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if tomorrow:
        target += timedelta(days=1)
    elif target <= now:
        # Without AM/PM on a 12-hour value like "set alarm for 7" when it's 10am -> try 7pm if today, else tomorrow 7am
        if not meridiem and 1 <= hour <= 11:
            pm_cand = now.replace(hour=hour + 12, minute=minute, second=0, microsecond=0)
            target = pm_cand if pm_cand > now else target + timedelta(days=1)
        else:
            target += timedelta(days=1)
    return target


_TIME_RE = r"(?P<hour>\d{1,2})(?::(?P<min>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?"
_UNIT_RE = r"(?P<unit>seconds?|secs?|s\b|minutes?|mins?|m\b|hours?|hrs?|h\b)"


def parse_alarm_or_reminder(text: str) -> dict[str, Any] | None:
    """Parse natural alarm, timer, and reminder commands in <0.2ms."""
    raw = " ".join((text or "").split()).strip().rstrip(".!?")
    if not raw:
        return None
    low = raw.lower()
    low = re.sub(
        r"^(?:(?:hey|ok)\s+skydive[\s,]+)?(?:please\s+|can you\s+|could you\s+|would you\s+)?",
        "",
        low,
    ).strip()

    # 1. List alarms / reminders
    if re.fullmatch(
        r"(?:show|list|view|check|what(?:'s| are))(?:\s+(?:me|all))?(?:\s+my)?\s+(?:active\s+)?(?:alarms?|timers?|reminders?)(?:\s+(?:are\s+set|list))?",
        low,
    ):
        return {"skill": "list_alarms", "args": {}}

    # 2. Cancel alarms / reminders
    m_cancel = re.fullmatch(
        r"(?:cancel|delete|remove|clear|stop|turn\s+off|disable)\s+(?:(?P<all>all|every)\s+)?(?:(?:the|my)\s+)?(?P<q>.*?)\s*(?:alarms?|timers?|reminders?)(?:\s+(?P<post>.+))?",
        low,
    )
    if m_cancel:
        q = "all" if m_cancel.group("all") else (m_cancel.group("q") or m_cancel.group("post") or "").strip()
        if re.fullmatch(r"(?:all|every|active|scheduled)", q):
            q = "all"
        return {"skill": "cancel_alarm", "args": {"query": q}}

    # 3. Shorthand "<N> minute/second/hour timer/alarm"
    m_short = re.fullmatch(
        rf"(?:(?:set|start|put|add|create|schedule|keep)\s+(?:a\s+|an\s+|me\s+a\s+)?)?(?P<num>\d+(?:\.\d+)?)[ -]*(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?)\s+(?P<kind>timer|alarm|reminder)(?:\s+(?:for|to|called|named|about)\s+(?P<label>.+))?",
        low,
    )
    if m_short:
        num = float(m_short.group("num"))
        unit = m_short.group("unit")
        sec = num if unit.startswith("sec") else (num * 3600 if unit.startswith(("hour", "hr")) else num * 60)
        if 1 <= sec <= 86400 * 7:
            due_dt = datetime.now() + timedelta(seconds=sec)
            lbl = (m_short.group("label") or f"{num:g} {unit} {m_short.group('kind')}").strip()
            return {"skill": "set_alarm", "args": {"due_ts": due_dt.timestamp(), "label": lbl, "kind": m_short.group("kind")}}

    # 4. Relative duration: "set/schedule/put/keep a timer/alarm/reminder for/in <N> <unit>" or "timer for 30 seconds"
    m_rel = re.fullmatch(
        rf"(?:(?:(?:set|start|put|add|create|schedule|keep)\s+)?(?:a\s+|an\s+|me\s+a\s+)?(?P<kind>timer|alarm|reminder)(?:\s+(?:to|for|called|named|about)\s+(?P<pre_lbl>(?!\d).+?))?|remind\s+me)\s+(?:for|in|after)\s+(?P<num>\d+(?:\.\d+)?)\s*{_UNIT_RE}(?:\s+from\s+now)?(?:\s+(?:to|for|called|named|about|saying|:)\s+(?P<post_lbl>.+))?",
        low,
    )
    if m_rel:
        num = float(m_rel.group("num"))
        unit = m_rel.group("unit")
        sec = num if unit.startswith("s") else (num * 3600 if unit.startswith("h") else num * 60)
        if 1 <= sec <= 86400 * 7:
            kind = m_rel.group("kind") or "reminder"
            lbl = (m_rel.group("post_lbl") or m_rel.group("pre_lbl") or f"{num:g} {unit} {kind}").strip()
            due_dt = datetime.now() + timedelta(seconds=sec)
            return {"skill": "set_alarm", "args": {"due_ts": due_dt.timestamp(), "label": lbl, "kind": kind}}

    # 5. Absolute clock time: "schedule an alarm for 7 am", "wake me up at 6:30", "remind me tomorrow at 9 am to ..."
    m_abs = re.fullmatch(
        rf"(?:(?:set|put|add|create|schedule|keep)\s+(?:a\s+|an\s+|me\s+an?\s+)?(?P<kind>alarm|reminder|timer)(?:\s+(?:to|called|named|for|about)\s+(?P<pre_lbl>(?!\d).*?))?|(?P<wake>wake\s+me(?:\s+up)?)|remind\s+me(?:\s+to\s+(?P<rem_pre>.+?))?)\s+(?:(?P<day>today|tomorrow|tonight)\s+)?(?:for|at|by)\s+(?:(?P<day2>today|tomorrow|tonight)\s+)?{_TIME_RE}(?:\s+(?P<day3>today|tomorrow|tonight))?(?:\s+(?:to|for|called|named|about|saying|:)\s+(?P<post_lbl>.+))?",
        low,
    )
    if m_abs:
        hour = int(m_abs.group("hour"))
        minute = int(m_abs.group("min") or 0)
        ampm = m_abs.group("ampm")
        day_word = (m_abs.group("day") or m_abs.group("day2") or m_abs.group("day3") or "").lower()
        if not ampm and day_word == "tonight" and 1 <= hour <= 11:
            ampm = "pm"
        due_dt = _resolve_clock_time(hour, minute, ampm, tomorrow=(day_word == "tomorrow"))
        if due_dt is not None:
            kind = "alarm" if m_abs.group("wake") else (m_abs.group("kind") or "reminder")
            lbl = (
                m_abs.group("post_lbl")
                or m_abs.group("rem_pre")
                or m_abs.group("pre_lbl")
                or ("Wake up alarm" if m_abs.group("wake") else f"{kind.title()} for {due_dt.strftime('%I:%M %p').lstrip('0')}")
            ).strip()
            return {"skill": "set_alarm", "args": {"due_ts": due_dt.timestamp(), "label": lbl, "kind": kind}}

    # 6. Minimal shorthand: "alarm 7 am", "alarm 7:30 pm"
    m_bare = re.fullmatch(rf"(?P<kind>alarm|wake\s+up)\s+(?:at\s+|for\s+)?{_TIME_RE}", low)
    if m_bare:
        due_dt = _resolve_clock_time(int(m_bare.group("hour")), int(m_bare.group("min") or 0), m_bare.group("ampm"))
        if due_dt is not None:
            return {
                "skill": "set_alarm",
                "args": {
                    "due_ts": due_dt.timestamp(),
                    "label": f"Alarm for {due_dt.strftime('%I:%M %p').lstrip('0')}",
                    "kind": "alarm",
                },
            }

    return None
