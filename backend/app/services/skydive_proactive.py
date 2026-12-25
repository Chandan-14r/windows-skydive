"""Proactive system alerts, hardware threshold watcher & daily topic monitor.

Works 100% locally with stdlib/Win32 telemetry (no psutil or API key required):
- CPU, RAM, Disk, and Battery thresholds with cooldown hysteresis
- Opt-in daily topic headline monitoring (crypto/finance terms blocked)
- Time-aware, non-repetitive proactive check-in prompts backed by AI memory
"""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import hashlib
import html
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Any
import urllib.parse
import urllib.request
import uuid

from app.config import BACKEND_DIR
from app.services import skydive_alarms, skydive_memory

logger = logging.getLogger(__name__)

PROACTIVE_PATH = BACKEND_DIR / "data" / "proactive.json"
_lock = threading.RLock()
_scheduler_stop = threading.Event()
_scheduler_thread: threading.Thread | None = None
_last_metric_alert: dict[str, float] = {}
_last_cpu_sample: tuple[int, int] | None = None
_last_checkin_mono = 0.0

_BLOCKED_MONITOR_TERMS = frozenset({
    "bitcoin", "ethereum", "dogecoin", "solana", "binance",
    "nft", "blockchain", "defi", "altcoin", "memecoin", "coin", "token",
    "crypto", "kripto", "cripto", "krypto", "крипто", "仮想通貨", "暗号資産",
    "cryptocurrency",
})

_DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "hardware_alerts": True,
    "cpu_threshold": 90,
    "ram_threshold": 90,
    "disk_threshold": 92,
    "battery_low_threshold": 20,
    "alert_cooldown_minutes": 15,
    "windows_toast": True,
    "checkin_enabled": False,
    "min_silence_minutes": 15,
    "checkin_cooldown_minutes": 20,
}


def _empty_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "config": dict(_DEFAULT_CONFIG),
        "monitors": {},
        "alerts": [],
        "rotation": 0,
    }


def _load_doc() -> dict[str, Any]:
    raw = skydive_memory.atomic_read_json(PROACTIVE_PATH, None)
    doc = _empty_doc()
    if isinstance(raw, dict):
        cfg = dict(_DEFAULT_CONFIG)
        if isinstance(raw.get("config"), dict):
            for k in cfg:
                if k in raw["config"] and raw["config"][k] is not None:
                    cfg[k] = raw["config"][k]
        doc["config"] = cfg
        if isinstance(raw.get("monitors"), dict):
            doc["monitors"] = dict(raw["monitors"])
        if isinstance(raw.get("alerts"), list):
            doc["alerts"] = list(raw["alerts"])[:80]
        doc["rotation"] = int(raw.get("rotation") or 0)
    return doc


def _save_doc(doc: dict[str, Any]) -> None:
    doc["alerts"] = list(doc.get("alerts") or [])[:80]
    skydive_memory.atomic_write_json(PROACTIVE_PATH, doc)


def is_blocked_topic(topic: str) -> bool:
    low = str(topic or "").lower()
    return any(term in low for term in _BLOCKED_MONITOR_TERMS)


def _slug(topic: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(topic or "").lower().strip())[:40].strip("_")


# ── Stdlib / Win32 system telemetry ──────────────────────────────────────────

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def sample_system_metrics() -> dict[str, Any]:
    """Read local CPU/RAM/Disk/Battery metrics using Win32 ctypes + stdlib."""
    global _last_cpu_sample
    metrics: dict[str, Any] = {
        "cpu_percent": None,
        "ram_percent": None,
        "ram_used_gb": None,
        "ram_total_gb": None,
        "disk_percent": None,
        "battery_percent": None,
        "ac_plugged": None,
        "sampled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    try:
        drive = (os.environ.get("SystemDrive") or str(Path.home().anchor or "/"))
        if drive and not drive.endswith(("\\", "/")):
            drive += "\\"
        usage = shutil.disk_usage(drive)
        if usage.total > 0:
            metrics["disk_percent"] = round((usage.used / usage.total) * 100.0, 1)
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            mem = _MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                total_gb = mem.ullTotalPhys / (1024 ** 3)
                avail_gb = mem.ullAvailPhys / (1024 ** 3)
                metrics["ram_percent"] = round(float(mem.dwMemoryLoad), 1)
                metrics["ram_total_gb"] = round(total_gb, 1)
                metrics["ram_used_gb"] = round(max(0.0, total_gb - avail_gb), 1)
        except Exception:
            pass
        try:
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                i_val = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
                t_val = ((kernel.dwHighDateTime << 32) | kernel.dwLowDateTime) + ((user.dwHighDateTime << 32) | user.dwLowDateTime)
                if _last_cpu_sample is not None:
                    di = i_val - _last_cpu_sample[0]
                    dt = t_val - _last_cpu_sample[1]
                    if dt > 0:
                        metrics["cpu_percent"] = round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)
                _last_cpu_sample = (i_val, t_val)
        except Exception:
            pass
        try:
            pwr = _SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(pwr)):
                if 0 <= pwr.BatteryLifePercent <= 100:
                    metrics["battery_percent"] = int(pwr.BatteryLifePercent)
                if pwr.ACLineStatus in (0, 1):
                    metrics["ac_plugged"] = bool(pwr.ACLineStatus == 1)
        except Exception:
            pass
    return metrics


# ── Alert store & threshold evaluation ───────────────────────────────────────

def _append_alert(kind: str, severity: str, title: str, message: str, *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    alert = {
        "id": "a_" + uuid.uuid4().hex[:10],
        "kind": kind,
        "severity": severity,
        "title": title[:120],
        "message": message[:500],
        "meta": dict(meta or {}),
        "acknowledged": False,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with _lock:
        doc = _load_doc()
        doc["alerts"].insert(0, alert)
        _save_doc(doc)
        want_toast = bool(doc["config"].get("windows_toast"))
    if want_toast and "PYTEST_CURRENT_TEST" not in os.environ and sys.platform == "win32":
        threading.Thread(
            target=skydive_alarms._fire_windows_alert,
            args=(title, message),
            daemon=True,
        ).start()
    return alert


def evaluate_thresholds(metrics: dict[str, Any] | None = None, *, now_mono: float | None = None) -> list[dict[str, Any]]:
    """Compare live metrics against thresholds with cooldown hysteresis."""
    doc = _load_doc()
    cfg = doc["config"]
    if not cfg.get("enabled") or not cfg.get("hardware_alerts"):
        return []
    snap = metrics if metrics is not None else sample_system_metrics()
    cooldown_sec = max(60.0, float(cfg.get("alert_cooldown_minutes") or 15) * 60.0)
    now = time.monotonic() if now_mono is None else now_mono
    fired: list[dict[str, Any]] = []

    checks: list[tuple[str, float | None, float, str, str, str]] = [
        ("cpu", snap.get("cpu_percent"), float(cfg["cpu_threshold"]), "warning", "High CPU usage", "CPU is at {v:.0f}% (threshold {t:.0f}%)."),
        ("ram", snap.get("ram_percent"), float(cfg["ram_threshold"]), "warning", "High memory usage", "RAM is at {v:.0f}% (threshold {t:.0f}%)."),
        ("disk", snap.get("disk_percent"), float(cfg["disk_threshold"]), "critical", "Low disk space", "System drive is {v:.0f}% full (threshold {t:.0f}%)."),
    ]
    for key, val, thresh, sev, title, fmt in checks:
        if val is None or float(val) < thresh:
            continue
        last = _last_metric_alert.get(key)
        if last is not None and (now - last) < cooldown_sec:
            continue
        _last_metric_alert[key] = now
        fired.append(_append_alert(f"system_{key}", sev, title, fmt.format(v=float(val), t=thresh), meta={"value": val, "threshold": thresh}))

    bat = snap.get("battery_percent")
    ac = snap.get("ac_plugged")
    bat_thresh = float(cfg["battery_low_threshold"])
    if bat is not None and ac is False and float(bat) <= bat_thresh:
        last = _last_metric_alert.get("battery")
        if last is None or (now - last) >= cooldown_sec:
            _last_metric_alert["battery"] = now
            fired.append(
                _append_alert(
                    "system_battery",
                    "critical" if bat <= 10 else "warning",
                    "Battery running low",
                    f"Battery is at {bat}% and unplugged (threshold {int(bat_thresh)}%).",
                    meta={"value": bat, "threshold": bat_thresh},
                )
            )
    return fired


def update_config(updates: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        doc = _load_doc()
        cfg = dict(doc["config"])
        for bool_k in ("enabled", "hardware_alerts", "windows_toast", "checkin_enabled"):
            if bool_k in updates and updates[bool_k] is not None:
                cfg[bool_k] = bool(updates[bool_k])
        for pct_k in ("cpu_threshold", "ram_threshold", "disk_threshold"):
            if pct_k in updates and updates[pct_k] is not None:
                cfg[pct_k] = max(30, min(99, int(updates[pct_k])))
        if "battery_low_threshold" in updates and updates["battery_low_threshold"] is not None:
            cfg["battery_low_threshold"] = max(5, min(60, int(updates["battery_low_threshold"])))
        for min_k in ("alert_cooldown_minutes", "min_silence_minutes", "checkin_cooldown_minutes"):
            if min_k in updates and updates[min_k] is not None:
                cfg[min_k] = max(1, min(1440, int(updates[min_k])))
        doc["config"] = cfg
        _save_doc(doc)
        return cfg


def ack_alert(alert_id: str) -> bool:
    with _lock:
        doc = _load_doc()
        for row in doc["alerts"]:
            if row.get("id") == alert_id:
                row["acknowledged"] = True
                _save_doc(doc)
                return True
    return False


def clear_alerts() -> int:
    with _lock:
        doc = _load_doc()
        count = len(doc["alerts"])
        doc["alerts"] = []
        _save_doc(doc)
        return count


# ── Topic headline monitors (daily dedup, crypto/finance blocked) ────────────

def add_monitor(topic: str) -> dict[str, Any]:
    clean = " ".join(str(topic or "").strip().split())[:80]
    if not clean:
        raise ValueError("Specify a topic to monitor.")
    if is_blocked_topic(clean):
        raise ValueError("Crypto and financial token topics are blocked by default.")
    slug = _slug(clean)
    if not slug:
        raise ValueError("Topic must contain letters or numbers.")
    with _lock:
        doc = _load_doc()
        if slug in doc["monitors"]:
            return {"added": False, "slug": slug, "monitor": doc["monitors"][slug], "message": f"Already monitoring {clean}."}
        row = {
            "slug": slug,
            "topic": clean,
            "added": datetime.now().strftime("%Y-%m-%d"),
            "last_check": "",
            "last_hash": "",
            "last_headline": "",
        }
        doc["monitors"][slug] = row
        _save_doc(doc)
    return {"added": True, "slug": slug, "monitor": row, "message": f"Now monitoring: {clean}."}


def remove_monitor(slug_or_topic: str) -> bool:
    raw = str(slug_or_topic or "").strip().lower()
    slug = _slug(raw)
    with _lock:
        doc = _load_doc()
        if slug in doc["monitors"]:
            del doc["monitors"][slug]
            _save_doc(doc)
            return True
        for k, v in list(doc["monitors"].items()):
            if raw and raw in str(v.get("topic") or "").lower():
                del doc["monitors"][k]
                _save_doc(doc)
                return True
    return False


def _fetch_ddg_headline(topic: str) -> dict[str, str] | None:
    """Lightweight stdlib DDG HTML news/result probe with strict timeout."""
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(f"{topic} news")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 WindowsSkydive/1.2"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        body = resp.read(250_000).decode("utf-8", errors="replace")
    m = re.search(r'class="result__a"[^>]*href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>', body, re.S)
    if not m:
        return None
    title = html.unescape(re.sub(r"<[^>]+>", "", m.group("title"))).strip()
    href = html.unescape(m.group("href")).strip()
    if not title:
        return None
    return {"title": title[:180], "url": href[:300]}


def check_monitors(*, force: bool = False, fetcher=None) -> list[dict[str, Any]]:
    today = datetime.now().strftime("%Y-%m-%d")
    get_headline = fetcher or _fetch_ddg_headline
    fired: list[dict[str, Any]] = []
    with _lock:
        doc = _load_doc()
        items = list(doc["monitors"].items())
    for slug, info in items:
        if not force and info.get("last_check") == today:
            continue
        topic = str(info.get("topic") or slug)
        try:
            hit = get_headline(topic)
        except Exception as exc:
            logger.debug("Topic monitor check failed for %s: %s", topic, exc)
            continue
        with _lock:
            doc = _load_doc()
            cur = doc["monitors"].get(slug)
            if not cur:
                continue
            cur["last_check"] = today
            if hit and hit.get("title"):
                h = hashlib.md5(hit["title"].encode("utf-8", errors="ignore")).hexdigest()[:12]
                if h != cur.get("last_hash"):
                    cur["last_hash"] = h
                    cur["last_headline"] = hit["title"]
                    _save_doc(doc)
                    fired.append(
                        _append_alert(
                            "topic_monitor",
                            "info",
                            f"Update: {topic}",
                            hit["title"],
                            meta={"topic": topic, "url": hit.get("url", "")},
                        )
                    )
                    continue
            _save_doc(doc)
    return fired


# ── Context-aware proactive check-in builder (ProactiveEngine 2.0 pattern) ───

def build_checkin_prompt(*, recent_turns: list[str] | None = None) -> dict[str, Any]:
    with _lock:
        doc = _load_doc()
        rotation = int(doc.get("rotation") or 0)
        doc["rotation"] = rotation + 1
        monitors = [str(v.get("topic") or k) for k, v in doc["monitors"].items()][:4]
        _save_doc(doc)

    now = datetime.now()
    hour = now.hour
    period = "morning" if 6 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening" if 18 <= hour < 23 else "late night"
    focus_idx = rotation % 3
    if focus_idx == 0:
        focus = "Check in on active projects or goals from memory and offer one practical next step."
    elif focus_idx == 1:
        focus = f"Offer a warm {period} check-in — a break reminder, posture check, or timely tip."
    else:
        focus = "Share one concise, genuinely useful suggestion based on the user's interests or system state."

    mem = skydive_memory.format_memory_for_prompt()
    lines = [
        f"Current time: {now.strftime('%A, %B %d, %Y — %I:%M %p')} ({period})",
        mem,
    ]
    if monitors:
        lines.append("Tracked topics: " + ", ".join(monitors))
    if recent_turns:
        lines.append("Recent turns:\n" + "\n".join(recent_turns[-6:]))
    lines.append("Focus: " + focus)
    lines.append("Respond in 1–2 warm, natural sentences without robotic prefixes.")
    return {"period": period, "rotation": rotation, "prompt": "\n\n".join(lines)}


def should_trigger_checkin(last_user_activity_mono: float, *, now_mono: float | None = None) -> bool:
    doc = _load_doc()
    cfg = doc["config"]
    if not cfg.get("enabled") or not cfg.get("checkin_enabled"):
        return False
    now = time.monotonic() if now_mono is None else now_mono
    min_silence = max(60.0, float(cfg.get("min_silence_minutes") or 15) * 60.0)
    cooldown = max(60.0, float(cfg.get("checkin_cooldown_minutes") or 20) * 60.0)
    return (now - last_user_activity_mono) >= min_silence and (now - _last_checkin_mono) >= cooldown


def mark_checkin_sent() -> None:
    global _last_checkin_mono
    _last_checkin_mono = time.monotonic()


def snapshot() -> dict[str, Any]:
    doc = _load_doc()
    unacked = sum(1 for a in doc["alerts"] if not a.get("acknowledged"))
    return {
        "config": doc["config"],
        "metrics": sample_system_metrics(),
        "alerts": doc["alerts"],
        "unacknowledged": unacked,
        "monitors": list(doc["monitors"].values()),
    }


def start_scheduler() -> None:
    global _scheduler_thread
    if "PYTEST_CURRENT_TEST" in os.environ or _scheduler_thread is not None:
        return
    _scheduler_stop.clear()

    def _loop() -> None:
        tick = 0
        while not _scheduler_stop.is_set():
            try:
                evaluate_thresholds()
                if tick % 120 == 0:
                    check_monitors()
            except Exception as exc:
                logger.debug("Proactive scheduler tick error: %s", exc)
            tick += 1
            _scheduler_stop.wait(30.0)

    _scheduler_thread = threading.Thread(target=_loop, daemon=True, name="SkydiveProactive")
    _scheduler_thread.start()


def stop_scheduler() -> None:
    global _scheduler_thread
    _scheduler_stop.set()
    _scheduler_thread = None


# ── Natural-language command parsing ─────────────────────────────────────────

def parse_command(text: str) -> dict[str, Any] | None:
    low = " ".join(str(text or "").strip().split()).rstrip(".!?")
    low = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)", "", low, flags=re.IGNORECASE)
    m_add = re.match(r"^(?:monitor|watch|track)\s+(?:topic|news\s+(?:about|on))\s+(?P<t>.+)$", low, re.IGNORECASE)
    if m_add:
        return {"action": "add_monitor", "topic": m_add.group("t").strip()}
    m_rem = re.match(r"^stop\s+(?:monitoring|watching|tracking)\s+(?P<t>.+)$", low, re.IGNORECASE)
    if m_rem:
        return {"action": "remove_monitor", "topic": m_rem.group("t").strip()}
    if re.fullmatch(r"(?:list|show)\s+(?:my\s+)?(?:monitored|tracked|watched)\s+topics", low, re.IGNORECASE):
        return {"action": "list_monitors"}
    if re.fullmatch(r"(?:show|check|list)\s+(?:my\s+|the\s+)?(?:proactive\s+|system\s+)?alerts", low, re.IGNORECASE):
        return {"action": "list_alerts"}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "").lower()
    if act == "add_monitor":
        try:
            res = add_monitor(str(args.get("topic") or ""))
            return {"ok": True, "action": "monitor_add", "summary": res["message"], "meta": res}
        except ValueError as exc:
            return {"ok": False, "action": "monitor_add", "summary": str(exc), "meta": {}}
    if act == "remove_monitor":
        ok = remove_monitor(str(args.get("topic") or ""))
        return {
            "ok": ok,
            "action": "monitor_remove",
            "summary": f"Stopped monitoring {args.get('topic')}." if ok else f"No monitor matched '{args.get('topic')}'.",
            "meta": {},
        }
    if act == "list_monitors":
        topics = [m["topic"] for m in snapshot()["monitors"]]
        return {
            "ok": True,
            "action": "monitor_list",
            "summary": "Monitoring: " + ", ".join(topics) + "." if topics else "No topics are currently monitored.",
            "meta": {"topics": topics},
        }
    if act == "list_alerts":
        snap = snapshot()
        alerts = [a for a in snap["alerts"] if not a.get("acknowledged")]
        summary = f"{len(alerts)} active alert(s): " + "; ".join(a["title"] for a in alerts[:3]) if alerts else "All clear — no active system alerts."
        return {"ok": True, "action": "alerts_list", "summary": summary, "meta": {"alerts": alerts}}
    return {"ok": False, "action": "proactive_unknown", "summary": "Unsupported alert command.", "meta": {}}
