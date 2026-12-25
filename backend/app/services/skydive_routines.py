"""Automated daily routines & pure-data time-rule scheduler for Windows Skydive.

Supports pure-data recurrence rules (`once`, `weekly`, `monthly` with 31=month-end,
`interval`), plus `startup` and `idle` triggers, quiet hours (for unprompted
routines), per-kind grace windows for missed fires, and pluggable host execution.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Callable

from app.config import BACKEND_DIR
from app.services import skydive_alarms, skydive_memory, skydive_proactive

logger = logging.getLogger(__name__)

ROUTINES_PATH = BACKEND_DIR / "data" / "routines.json"
ALL_DAYS = [1, 2, 3, 4, 5, 6, 7]
KINDS = ("say", "command", "research", "briefing")
GRACE = {"say": 2 * 3600, "command": 45 * 60, "briefing": 45 * 60, "research": 6 * 3600}

_lock = threading.RLock()
_stop_evt = threading.Event()
_thread: threading.Thread | None = None
_startup_fired: set[str] = set()
_idle_last: dict[str, float] = {}
_host_callbacks: dict[str, Callable[..., Any]] = {}


def parse_hhmm(value: Any) -> tuple[int, int]:
    text = str(value or "").strip().replace(".", ":")
    hour_s, _, min_s = text.partition(":")
    try:
        h, m = int(hour_s), int(min_s or 0)
    except ValueError:
        raise ValueError(f"'{value}' is not a valid HH:MM time.") from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"'{value}' is not a valid HH:MM time.")
    return h, m


def format_hhmm(value: Any) -> str:
    return "%02d:%02d" % parse_hhmm(value)


def parse_days(value: Any) -> list[int]:
    if value in (None, "", []):
        return list(ALL_DAYS)
    items = value if isinstance(value, (list, tuple)) else re.split(r"[^\d]+", str(value))
    days = sorted({int(x) for x in items if str(x).strip().isdigit() and 1 <= int(x) <= 7})
    if not days:
        raise ValueError("Days must be ISO numbers 1–7 (1 = Monday).")
    return days


def next_fire(rule: dict[str, Any], after: datetime) -> datetime | None:
    """Return the first datetime strictly after `after` matching `rule`, or None."""
    kind = str(rule.get("type") or "")
    if kind == "once":
        at = datetime.fromtimestamp(float(rule["at_ts"]), after.tzinfo)
        return at if at > after else None
    days = set(rule.get("days") or ALL_DAYS)
    if kind == "weekly":
        hour, minute = parse_hhmm(rule["time"])
        for i in range(8):
            cand = (after + timedelta(days=i)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if cand > after and cand.isoweekday() in days:
                return cand
        return None
    if kind == "monthly":
        hour, minute = parse_hhmm(rule["time"])
        want = max(1, min(31, int(rule["day"])))
        year, month = after.year, after.month
        for _ in range(14):
            day = min(want, calendar.monthrange(year, month)[1])
            cand = datetime(year, month, day, hour, minute, tzinfo=after.tzinfo)
            if cand > after:
                return cand
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return None
    if kind == "interval":
        step = max(5, int(rule["minutes"]))
        sh, sm = parse_hhmm(rule.get("start") or "00:00")
        eh, em = parse_hhmm(rule.get("end") or "23:59")
        for i in range(8):
            base = (after + timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
            if base.isoweekday() not in days:
                continue
            start, end = base.replace(hour=sh, minute=sm), base.replace(hour=eh, minute=em)
            cand = start
            if after >= start:
                done = int((after - start).total_seconds() // (step * 60)) + 1
                cand = start + timedelta(minutes=step * done)
            if start <= cand <= end and cand > after:
                return cand
        return None
    return None


def describe_rule(rule: dict[str, Any]) -> str:
    kind = rule.get("type")
    days = list(rule.get("days") or ALL_DAYS)
    day_names = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Sun"}
    on = "every day" if days == ALL_DAYS else ", ".join(day_names.get(d, str(d)) for d in days)
    if kind == "once":
        return "Once at " + datetime.fromtimestamp(float(rule["at_ts"])).strftime("%Y-%m-%d %H:%M")
    if kind == "weekly":
        return f"At {rule['time']} ({on})"
    if kind == "monthly":
        d_label = "last day" if int(rule["day"]) == 31 else f"day {rule['day']}"
        return f"Monthly on {d_label} at {rule['time']}"
    if kind == "interval":
        return f"Every {rule['minutes']}m ({rule.get('start', '00:00')}–{rule.get('end', '23:59')}, {on})"
    return str(kind)


def in_quiet_hours(quiet_hours: str, now_dt: datetime) -> bool:
    raw = str(quiet_hours or "").strip().replace(" ", "")
    if not raw or "-" not in raw:
        return False
    first, _, last = raw.partition("-")
    try:
        sh, sm = parse_hhmm(first)
        eh, em = parse_hhmm(last)
    except ValueError:
        return False
    cur = now_dt.hour * 60 + now_dt.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start == end:
        return False
    return (start <= cur < end) if start < end else (cur >= start or cur < end)


def _check_trigger(trigger: dict[str, Any]) -> dict[str, Any]:
    t = str(trigger.get("type") or "time").strip().lower()
    if t == "startup":
        return {"type": "startup"}
    if t == "idle":
        return {
            "type": "idle",
            "idle_minutes": max(1, min(240, int(trigger.get("idle_minutes") or 15))),
            "every_minutes": max(5, min(720, int(trigger.get("every_minutes") or 60))),
        }
    if t == "time":
        rule = dict(trigger.get("rule") or {})
        rtype = str(rule.get("type") or "weekly")
        if rtype == "weekly":
            return {"type": "time", "rule": {"type": "weekly", "time": format_hhmm(rule.get("time") or "09:00"), "days": parse_days(rule.get("days"))}}
        if rtype == "monthly":
            day = max(1, min(31, int(rule.get("day") or 1)))
            return {"type": "time", "rule": {"type": "monthly", "day": day, "time": format_hhmm(rule.get("time") or "09:00")}}
        if rtype == "interval":
            step = max(5, int(rule.get("minutes") or 30))
            return {
                "type": "time",
                "rule": {
                    "type": "interval",
                    "minutes": step,
                    "start": format_hhmm(rule.get("start") or "08:00"),
                    "end": format_hhmm(rule.get("end") or "22:00"),
                    "days": parse_days(rule.get("days")),
                },
            }
        if rtype == "once":
            return {"type": "time", "rule": {"type": "once", "at_ts": float(rule["at_ts"])}}
    raise ValueError("Unsupported trigger configuration.")


def _default_routines() -> list[dict[str, Any]]:
    now = datetime.now().astimezone()
    nxt_m = next_fire({"type": "weekly", "time": "09:00", "days": [1, 2, 3, 4, 5]}, now)
    nxt_e = next_fire({"type": "weekly", "time": "18:00", "days": [1, 2, 3, 4, 5]}, now)
    return [
        {
            "id": "r_morning",
            "name": "Weekday Morning Briefing",
            "kind": "briefing",
            "text": "Compile system health, alerts, active reminders, and saved focus notes.",
            "trigger": {"type": "time", "rule": {"type": "weekly", "time": "09:00", "days": [1, 2, 3, 4, 5]}},
            "quiet": False,
            "enabled": False,
            "system": True,
            "created": time.time(),
            "next_ts": nxt_m.timestamp() if nxt_m else 0.0,
            "last_run": 0.0,
            "runs": 0,
            "last_result": "",
        },
        {
            "id": "r_break",
            "name": "Hydration & Eye Break",
            "kind": "say",
            "text": "Quick break check: hydrate and rest your eyes for 20 seconds.",
            "trigger": {"type": "time", "rule": {"type": "interval", "minutes": 60, "start": "09:00", "end": "21:00", "days": [1, 2, 3, 4, 5, 6, 7]}},
            "quiet": True,
            "enabled": False,
            "system": True,
            "created": time.time(),
            "next_ts": 0.0,
            "last_run": 0.0,
            "runs": 0,
            "last_result": "",
        },
        {
            "id": "r_evening",
            "name": "Evening Wrap-Up",
            "kind": "briefing",
            "text": "Summarize open alerts and remaining reminders before finishing the day.",
            "trigger": {"type": "time", "rule": {"type": "weekly", "time": "18:00", "days": [1, 2, 3, 4, 5]}},
            "quiet": True,
            "enabled": False,
            "system": True,
            "created": time.time(),
            "next_ts": nxt_e.timestamp() if nxt_e else 0.0,
            "last_run": 0.0,
            "runs": 0,
            "last_result": "",
        },
    ]


def _load_doc() -> dict[str, Any]:
    raw = skydive_memory.atomic_read_json(ROUTINES_PATH, None)
    if isinstance(raw, dict) and isinstance(raw.get("routines"), list):
        raw.setdefault("version", 1)
        raw.setdefault("quiet_hours", "23:00-07:00")
        raw.setdefault("log", [])
        return raw
    return {
        "version": 1,
        "quiet_hours": "23:00-07:00",
        "routines": _default_routines(),
        "log": [],
    }


def _save_doc(doc: dict[str, Any]) -> None:
    doc["log"] = list(doc.get("log") or [])[:50]
    skydive_memory.atomic_write_json(ROUTINES_PATH, doc)


def register_host(*, run_command=None, start_research=None, idle_seconds=None) -> None:
    if run_command:
        _host_callbacks["run_command"] = run_command
    if start_research:
        _host_callbacks["start_research"] = start_research
    if idle_seconds:
        _host_callbacks["idle_seconds"] = idle_seconds


def build_daily_briefing() -> str:
    """Compile a concise local daily briefing (no API key required)."""
    now = datetime.now()
    hour = now.hour
    greeting = "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 17 else "Good evening"
    persona = skydive_memory.get_persona()
    who = persona.get("user_call_name") or ""
    header = f"{greeting}{', ' + who if who else ''} — {now.strftime('%A, %b %d, %I:%M %p')}."

    metrics = skydive_proactive.sample_system_metrics()
    parts = [header]
    m_bits = []
    if metrics.get("ram_percent") is not None:
        m_bits.append(f"RAM {metrics['ram_percent']:.0f}%")
    if metrics.get("disk_percent") is not None:
        m_bits.append(f"Disk {metrics['disk_percent']:.0f}%")
    if metrics.get("battery_percent") is not None:
        m_bits.append(f"Battery {metrics['battery_percent']}%")
    if m_bits:
        parts.append("System: " + " · ".join(m_bits) + ".")

    alarms = skydive_alarms.list_alarms()
    if alarms:
        parts.append(f"Upcoming alarms/reminders ({len(alarms)}): " + ", ".join(str(a.get("label") or a.get("due_local")) for a in alarms[:3]) + ".")
    else:
        parts.append("No pending alarms or reminders.")

    alerts = [a for a in skydive_proactive.snapshot()["alerts"] if not a.get("acknowledged")]
    if alerts:
        parts.append(f"Active alerts ({len(alerts)}): " + ", ".join(a["title"] for a in alerts[:3]) + ".")

    projects = skydive_memory.search_memory("", category="projects", limit=3)
    if projects:
        parts.append("Active projects: " + "; ".join(p["value"] for p in projects) + ".")
    return " ".join(parts)


def add_routine(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("kind") or "say").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"Kind must be one of: {', '.join(KINDS)}")
    text = str(payload.get("text") or "").strip()
    if kind != "briefing" and not text:
        raise ValueError("Provide the text, command, or research topic for this routine.")
    trigger = _check_trigger(dict(payload.get("trigger") or {"type": "time", "rule": {"type": "weekly", "time": "09:00", "days": ALL_DAYS}}))
    now_dt = datetime.now().astimezone()
    nxt_ts = 0.0
    if trigger["type"] == "time":
        nxt = next_fire(trigger["rule"], now_dt)
        if nxt is None:
            raise ValueError("The scheduled time has already passed.")
        nxt_ts = nxt.timestamp()
    row = {
        "id": "r_" + secrets.token_hex(3),
        "name": " ".join(str(payload.get("name") or text or kind.title()).split())[:80],
        "kind": kind,
        "text": text[:600],
        "trigger": trigger,
        "quiet": bool(payload.get("quiet", trigger["type"] == "idle")),
        "enabled": bool(payload.get("enabled", True)),
        "system": False,
        "created": time.time(),
        "next_ts": nxt_ts,
        "last_run": 0.0,
        "runs": 0,
        "last_result": "",
    }
    with _lock:
        doc = _load_doc()
        doc["routines"].append(row)
        _save_doc(doc)
    return _decorate(row)


def update_routine(rid: str, updates: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        doc = _load_doc()
        row = next((r for r in doc["routines"] if r["id"] == rid), None)
        if row is None:
            raise ValueError("Routine not found.")
        if "trigger" in updates and updates["trigger"] is not None:
            row["trigger"] = _check_trigger(dict(updates["trigger"]))
            row["next_ts"] = 0.0
        for key in ("name", "text", "quiet", "enabled"):
            if key in updates and updates[key] is not None:
                row[key] = updates[key]
        if "kind" in updates and updates["kind"] is not None:
            k = str(updates["kind"]).lower()
            if k not in KINDS:
                raise ValueError(f"Kind must be one of: {', '.join(KINDS)}")
            row["kind"] = k
        if row["trigger"]["type"] == "time" and (not row["next_ts"] or updates.get("enabled")):
            nxt = next_fire(row["trigger"]["rule"], datetime.now().astimezone())
            if nxt is not None:
                row["next_ts"] = nxt.timestamp()
        _save_doc(doc)
        return _decorate(row)


def delete_routine(rid: str) -> bool:
    with _lock:
        doc = _load_doc()
        row = next((r for r in doc["routines"] if r["id"] == rid), None)
        if row is None:
            return False
        if row.get("system"):
            raise ValueError("Built-in routines can be disabled, not deleted.")
        doc["routines"].remove(row)
        _save_doc(doc)
        return True


def update_settings(quiet_hours: str) -> dict[str, Any]:
    qh = str(quiet_hours or "").strip()
    if qh:
        first, sep, last = qh.replace(" ", "").partition("-")
        if not sep:
            raise ValueError("Quiet hours must look like '23:00-07:00'.")
        qh = f"{format_hhmm(first)}-{format_hhmm(last)}"
    with _lock:
        doc = _load_doc()
        doc["quiet_hours"] = qh
        _save_doc(doc)
        return {"quiet_hours": qh}


def _execute_routine(row: dict[str, Any]) -> str:
    kind = row["kind"]
    if kind == "briefing":
        summary = build_daily_briefing()
        skydive_proactive._append_alert("routine_briefing", "info", row["name"], summary, meta={"routine_id": row["id"]})
        return summary
    if kind == "say":
        msg = row["text"]
        skydive_proactive._append_alert("routine_say", "info", row["name"], msg, meta={"routine_id": row["id"]})
        return msg
    if kind == "command":
        cb = _host_callbacks.get("run_command")
        if cb:
            try:
                cb(row["text"])
                return f"Dispatched command: {row['text']}"
            except Exception as exc:
                return f"Command failed: {exc}"
        skydive_proactive._append_alert("routine_command", "info", row["name"], row["text"], meta={"routine_id": row["id"]})
        return f"Queued command alert: {row['text']}"
    if kind == "research":
        cb = _host_callbacks.get("start_research")
        if cb:
            try:
                task = cb(row["text"])
                tid = task.get("id", "") if isinstance(task, dict) else ""
                return f"Started research task {tid}: {row['text']}"
            except Exception as exc:
                return f"Research launch failed: {exc}"
        return f"Research host unavailable for: {row['text']}"
    return "Done."


def run_now(rid_or_name: str) -> dict[str, Any]:
    with _lock:
        doc = _load_doc()
        q = str(rid_or_name or "").strip().lower()
        row = next((r for r in doc["routines"] if r["id"] == rid_or_name or r["name"].lower() == q or (q and q in r["name"].lower())), None)
        if row is None:
            raise ValueError(f"Routine '{rid_or_name}' not found.")
    result = _execute_routine(row)
    with _lock:
        doc = _load_doc()
        cur = next((r for r in doc["routines"] if r["id"] == row["id"]), None)
        if cur:
            cur["last_run"] = time.time()
            cur["runs"] = int(cur.get("runs") or 0) + 1
            cur["last_result"] = result[:400]
            doc["log"].insert(0, {"id": cur["id"], "name": cur["name"], "at": cur["last_run"], "result": result[:240]})
            _save_doc(doc)
    return {"ok": True, "routine": cur["name"] if cur else row["name"], "result": result}


def tick(*, now_ts: float | None = None, idle_secs: float = 0.0) -> list[str]:
    """Advance due routines once. Returns list of executed routine IDs."""
    ts = time.time() if now_ts is None else now_ts
    now_dt = datetime.fromtimestamp(ts).astimezone()
    to_fire: list[dict[str, Any]] = []
    dirty = False

    with _lock:
        doc = _load_doc()
        quiet_now = in_quiet_hours(doc.get("quiet_hours", ""), now_dt)
        for row in doc["routines"]:
            if not row.get("enabled"):
                continue
            trig = row["trigger"]
            if row.get("quiet") and quiet_now:
                continue
            if trig["type"] == "startup":
                if row["id"] not in _startup_fired:
                    _startup_fired.add(row["id"])
                    to_fire.append(dict(row))
                continue
            if trig["type"] == "idle":
                need = float(trig.get("idle_minutes", 15)) * 60.0
                every = float(trig.get("every_minutes", 60)) * 60.0
                last = _idle_last.get(row["id"], 0.0)
                if idle_secs >= need and (ts - last) >= every:
                    _idle_last[row["id"]] = ts
                    to_fire.append(dict(row))
                continue
            if trig["type"] == "time":
                nxt_ts = float(row.get("next_ts") or 0.0)
                if not nxt_ts:
                    nxt = next_fire(trig["rule"], now_dt)
                    row["next_ts"] = nxt.timestamp() if nxt else 0.0
                    dirty = True
                    continue
                if ts >= nxt_ts:
                    late = ts - nxt_ts
                    grace = GRACE.get(row["kind"], 2700)
                    nxt = next_fire(trig["rule"], now_dt)
                    row["next_ts"] = nxt.timestamp() if nxt else 0.0
                    dirty = True
                    if late <= grace:
                        to_fire.append(dict(row))
                    else:
                        doc["log"].insert(0, {"id": row["id"], "name": row["name"], "at": ts, "result": f"Skipped ({int(late // 60)}m late)"})
        if dirty:
            _save_doc(doc)

    fired_ids: list[str] = []
    for row in to_fire:
        res = _execute_routine(row)
        fired_ids.append(row["id"])
        with _lock:
            doc = _load_doc()
            cur = next((r for r in doc["routines"] if r["id"] == row["id"]), None)
            if cur:
                cur["last_run"] = ts
                cur["runs"] = int(cur.get("runs") or 0) + 1
                cur["last_result"] = res[:400]
                if cur["trigger"]["type"] == "time" and cur["trigger"]["rule"]["type"] == "once":
                    cur["enabled"] = False
                doc["log"].insert(0, {"id": cur["id"], "name": cur["name"], "at": ts, "result": res[:240]})
                _save_doc(doc)
    return fired_ids


def _decorate(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    trig = row.get("trigger") or {}
    if trig.get("type") == "time":
        out["schedule_label"] = describe_rule(trig.get("rule") or {})
    elif trig.get("type") == "startup":
        out["schedule_label"] = "On Skydive startup"
    elif trig.get("type") == "idle":
        out["schedule_label"] = f"When idle {trig.get('idle_minutes', 15)}m (every {trig.get('every_minutes', 60)}m)"
    else:
        out["schedule_label"] = str(trig.get("type"))
    nxt_ts = float(row.get("next_ts") or 0.0)
    out["next_label"] = datetime.fromtimestamp(nxt_ts).strftime("%Y-%m-%d %H:%M") if nxt_ts > 0 else ""
    return out


def snapshot() -> dict[str, Any]:
    doc = _load_doc()
    return {
        "quiet_hours": doc.get("quiet_hours", ""),
        "routines": [_decorate(r) for r in doc["routines"]],
        "log": doc.get("log", [])[:20],
    }


def start_scheduler() -> None:
    global _thread
    if "PYTEST_CURRENT_TEST" in os.environ or _thread is not None:
        return
    _stop_evt.clear()

    def _loop() -> None:
        while not _stop_evt.is_set():
            try:
                idle_fn = _host_callbacks.get("idle_seconds")
                idle_secs = float(idle_fn()) if idle_fn else 0.0
                tick(idle_secs=idle_secs)
            except Exception as exc:
                logger.debug("Routine scheduler error: %s", exc)
            _stop_evt.wait(10.0)

    _thread = threading.Thread(target=_loop, daemon=True, name="SkydiveRoutines")
    _thread.start()


def stop_scheduler() -> None:
    global _thread
    _stop_evt.set()
    _thread = None


# ── Natural-language command parsing ─────────────────────────────────────────

def parse_command(text: str) -> dict[str, Any] | None:
    low = " ".join(str(text or "").strip().split()).rstrip(".!?")
    low = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)", "", low, flags=re.IGNORECASE)
    if re.fullmatch(r"(?:give me (?:a |my )?)?(?:morning|daily|evening)\s+briefing|brief me", low, re.IGNORECASE):
        return {"action": "briefing"}
    if re.fullmatch(r"(?:list|show)\s+(?:my\s+)?routines", low, re.IGNORECASE):
        return {"action": "list"}
    m_run = re.match(r"^run\s+routine\s+(?P<n>.+)$", low, re.IGNORECASE)
    if m_run:
        return {"action": "run", "target": m_run.group("n").strip()}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "").lower()
    if act == "briefing":
        summary = build_daily_briefing()
        return {"ok": True, "action": "routine_briefing", "summary": summary, "meta": {}}
    if act == "list":
        rows = snapshot()["routines"]
        names = [f"{r['name']} ({'on' if r['enabled'] else 'off'})" for r in rows]
        return {
            "ok": True,
            "action": "routine_list",
            "summary": "Routines: " + ", ".join(names) + "." if names else "No routines configured.",
            "meta": {"routines": rows},
        }
    if act == "run":
        try:
            res = run_now(str(args.get("target") or ""))
            return {"ok": True, "action": "routine_run", "summary": res["result"], "meta": res}
        except ValueError as exc:
            return {"ok": False, "action": "routine_run", "summary": str(exc), "meta": {}}
    return {"ok": False, "action": "routine_unknown", "summary": "Unsupported routine command.", "meta": {}}
