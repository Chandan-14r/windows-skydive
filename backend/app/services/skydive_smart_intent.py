"""Open-source-inspired Local Smart Intent & Instant Utility Engine.

Combines deterministic patterns, C++ rapidfuzz typo-tolerant matching (with stdlib fallback),
natural Indian-English / conversational synonym normalization, and zero-LLM system utilities
(battery, time/date, CPU/memory, safe math including percentages, Windows Settings deep-links).
"""

from __future__ import annotations

import ast
from datetime import datetime
import operator
import os
import re
import subprocess
import sys
from typing import Any

try:
    from rapidfuzz import fuzz, process  # type: ignore
    _HAS_RAPIDFUZZ = True
except Exception:
    from difflib import SequenceMatcher
    _HAS_RAPIDFUZZ = False


def _fuzzy_score(a: str, b: str) -> float:
    if _HAS_RAPIDFUZZ:
        return float(fuzz.WRatio(a, b))
    return SequenceMatcher(None, a.lower(), b.lower()).ratio() * 100.0


def best_fuzzy_match(query: str, choices: list[str], *, threshold: float = 78.0) -> tuple[str, float] | None:
    """Fast typo-tolerant fuzzy match across app names or command templates."""
    q = (query or "").strip().lower()
    if not q or not choices:
        return None
    if _HAS_RAPIDFUZZ:
        hit = process.extractOne(q, choices, scorer=fuzz.WRatio, score_cutoff=threshold)
        if hit:
            return (str(hit[0]), float(hit[1]))
        return None
    best_item = ""
    best_s = 0.0
    for c in choices:
        s = _fuzzy_score(q, c)
        if s > best_s:
            best_s = s
            best_item = c
    return (best_item, best_s) if best_s >= threshold else None


# Safe AST-based math evaluator (zero eval/exec security risk)
_MATH_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval_expr(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_expr(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _MATH_OPS:
        if isinstance(node.op, ast.Pow):
            exp = _safe_eval_expr(node.right)
            if abs(exp) > 100:
                raise ValueError("Exponent too large")
        return float(_MATH_OPS[type(node.op)](_safe_eval_expr(node.left), _safe_eval_expr(node.right)))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _MATH_OPS:
        return float(_MATH_OPS[type(node.op)](_safe_eval_expr(node.operand)))
    raise ValueError("Unsupported expression")


def _try_math_answer(low: str) -> str | None:
    pct = re.fullmatch(r"(?:what(?:'s| is)\s+|calculate\s+|compute\s+)?(?P<p>\d+(?:\.\d+)?)\s*%\s*of\s*(?P<v>\d+(?:\.\d+)?)", low)
    if pct:
        val = (float(pct.group("p")) / 100.0) * float(pct.group("v"))
        return f"{pct.group('p')}% of {pct.group('v')} = {val:g}"
    m = re.fullmatch(r"(?:what(?:'s| is)\s+|calculate\s+|compute\s+|solve\s+)?(?P<expr>[0-9+\-*/x×÷().%^\s]{3,48})", low)
    if not m:
        return None
    expr = m.group("expr").strip()
    if not any(op in expr for op in ("+", "-", "*", "/", "x", "×", "÷", "^")) or not any(c.isdigit() for c in expr):
        return None
    cleaned = expr.replace("×", "*").replace("÷", "/").replace("^", "**")
    cleaned = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", cleaned)
    if not re.fullmatch(r"[0-9+\-*/().\s]{3,48}", cleaned):
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
        res = _safe_eval_expr(tree)
        if not (res == res and abs(res) != float("inf")):
            return None
        formatted = f"{int(res)}" if res.is_integer() and abs(res) < 1e15 else f"{res:.6g}"
        return f"{expr} = {formatted}"
    except Exception:
        return None


def get_battery_status() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": False, "summary": "Battery status is only available on Windows."}
    try:
        import ctypes

        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_ubyte),
                ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        sps = SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
            pct = int(sps.BatteryLifePercent)
            if pct > 100:
                return {"ok": True, "summary": "Running on AC power (desktop / no battery detected)."}
            charging = sps.ACLineStatus == 1
            state = "charging" if charging else "on battery"
            return {"ok": True, "summary": f"Battery is at {pct}% ({state})."}
    except Exception:
        pass
    return {"ok": False, "summary": "Could not read battery status."}


def _open_uri(uri: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        os.startfile(uri)  # type: ignore[attr-defined]
        return True
    except Exception:
        try:
            subprocess.Popen(["cmd", "/c", "start", "", uri], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        except Exception:
            return False


_URI_SHORTCUTS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:windows\s+)?(?:clock|alarms?|timers?)(?:\s+app)?$"), "ms-clock:", "Windows Clock"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:wi-?fi|net(?:work)?|internet)\s+settings?$"), "ms-settings:network-wifi", "Wi-Fi Settings"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?bluetooth(?:\s+settings?)?$"), "ms-settings:bluetooth", "Bluetooth Settings"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:display|brightness|screen|resolution)\s+settings?$"), "ms-settings:display", "Display Settings"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:sound|audio|volume|speaker)\s+settings?$"), "ms-settings:sound", "Sound Settings"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:battery|power)\s+settings?$"), "ms-settings:powersleep", "Power & Battery Settings"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?windows\s+update(?:\s+settings?)?$"), "ms-settings:windowsupdate", "Windows Update"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:camera|webcam)(?:\s+app)?$"), "microsoft.windows.camera:", "Camera"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:microsoft\s+)?store$"), "ms-windows-store:", "Microsoft Store"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:calendar)(?:\s+app)?$"), "outlookcal:", "Calendar"),
    (re.compile(r"^(?:open|launch|show)\s+(?:the\s+)?(?:microphone|mic)\s+(?:privacy\s+)?settings?$"), "ms-settings:privacy-microphone", "Microphone Privacy Settings"),
]


_FUZZY_SINGLE_SKILLS: dict[str, tuple[str, dict[str, Any]]] = {
    "take screenshot": ("screenshot", {"window_only": False}),
    "screenshot": ("screenshot", {"window_only": False}),
    "capture screen": ("screenshot", {"window_only": False}),
    "minimize window": ("minimize", {"target": ""}),
    "maximize window": ("maximize", {"target": ""}),
    "mute volume": ("mute", {}),
    "unmute volume": ("mute", {}),
    "increase volume": ("volume_up", {"steps": 4}),
    "decrease volume": ("volume_down", {"steps": 4}),
    "make volume full": ("volume_up", {"steps": 15}),
    "volume full": ("volume_up", {"steps": 15}),
    "pause music": ("play_pause", {}),
    "resume music": ("play_pause", {}),
    "play music": ("play_pause", {}),
    "open file explorer": ("file_explorer", {}),
    "open file manager": ("file_explorer", {}),
    "file manager": ("file_explorer", {}),
    "open my files": ("file_explorer", {}),
    "open this pc": ("file_explorer", {}),
    "open task manager": ("task_manager", {}),
    "refresh page": ("refresh", {}),
    "reload page": ("refresh", {}),
    "new tab": ("new_tab", {}),
    "close tab": ("close_tab", {}),
    "reopen closed tab": ("reopen_tab", {}),
    "show desktop": ("minimize_all", {}),
    "lock pc": ("lock_pc", {}),
}


def normalize_indian_english_aliases(text: str) -> str:
    """Normalize common conversational / Indian English / ASR phrasings cleanly."""
    s = " ".join((text or "").split()).strip()
    replacements = [
        (r"\bwhats\s*up\b(?=\s+(?:beta|msg|message|send|call|chat|to|mom|dad))", "whatsapp"),
        (r"\b(?:do|make|grab)\s+(?:a\s+)?screenshot\b", "take screenshot"),
        (r"\b(?:keep|put)\s+(?:a\s+|an\s+)?(alarm|timer|reminder)\b", r"set a \1"),
        (r"\b(?:increase|raise|make)\s+(?:the\s+)?(?:sound|audio)\s+(?:full|max|louder|up)\b", "volume up"),
        (r"\b(?:decrease|lower|reduce)\s+(?:the\s+)?(?:sound|audio)\b", "volume down"),
        (r"\bopen\s+(?:the\s+)?net\s+settings?\b", "open wifi settings"),
        (r"\b(?:check|show)\s+(?:the\s+)?charging\b", "check battery"),
    ]
    for pat, repl in replacements:
        s = re.sub(pat, repl, s, flags=re.I)
    return s


def match_smart_local_intent(raw_goal: str) -> dict[str, Any] | None:
    """Resolve instant utilities, Windows URIs, math, battery/time, and fuzzy typo commands in <1ms."""
    if not raw_goal:
        return None
    norm = normalize_indian_english_aliases(raw_goal).rstrip(".!?").strip()
    low = re.sub(
        r"^(?:(?:hey|ok)\s+skydive[\s,]+)?(?:please\s+|can you\s+|could you\s+|would you\s+)?",
        "",
        norm.lower(),
    ).strip()
    if not low:
        return None

    # 1. Instant time / date answers
    if re.fullmatch(r"(?:what(?:'s| is)?\s+(?:the\s+)?)?(?:current\s+)?time(?:\s+(?:is\s+it|now|right\s+now))?", low):
        now_s = datetime.now().strftime("%I:%M %p").lstrip("0")
        return {"skill": "instant_reply", "args": {"summary": f"It's {now_s}."}, "routed_by": "local-smart-intent"}
    if re.fullmatch(r"(?:what(?:'s| is)?\s+(?:today'?s\s+|the\s+)?)?(?:date|day)(?:\s+(?:is\s+it|today))?", low):
        date_s = datetime.now().strftime("%A, %B %d, %Y").replace(" 0", " ")
        return {"skill": "instant_reply", "args": {"summary": f"Today is {date_s}."}, "routed_by": "local-smart-intent"}

    # 2. Instant battery status
    if re.fullmatch(r"(?:what(?:'s| is)\s+(?:my\s+|the\s+)?)?(?:check\s+|show\s+)?battery(?:\s+(?:level|percent|percentage|status|life))?", low):
        return {"skill": "battery_status", "args": {}, "routed_by": "local-smart-intent"}

    # 3. Safe math (including percentages like "what is 25% of 400")
    math_ans = _try_math_answer(low)
    if math_ans is not None:
        return {"skill": "instant_reply", "args": {"summary": math_ans}, "routed_by": "local-smart-intent"}

    # 4. Windows URI shortcuts (Clock, Wi-Fi, Bluetooth, Store, Camera, etc.)
    for pat, uri, label in _URI_SHORTCUTS:
        if pat.fullmatch(low):
            return {"skill": "open_uri", "args": {"uri": uri, "label": label}, "routed_by": "local-smart-intent"}

    # 5. Typo-tolerant fuzzy match for single common desktop commands (strict threshold >= 84%)
    if 4 <= len(low) <= 24 and not re.search(r"\b(?:whatsapp|youtube|github|http|www\.|@|email|gmail|send|call|click|type|write|open\s+(?!file\s+(?:explorer|manager)|my\s+files|this\s+pc|task\s+manager))\b", low):
        hit = best_fuzzy_match(low, list(_FUZZY_SINGLE_SKILLS.keys()), threshold=84.0)
        if hit:
            skill_name, skill_args = _FUZZY_SINGLE_SKILLS[hit[0]]
            return {"skill": skill_name, "args": dict(skill_args), "routed_by": "rapidfuzz-intent" if _HAS_RAPIDFUZZ else "fuzzy-intent"}

    return None


def execute_smart_uri(uri: str, label: str) -> dict[str, Any]:
    ok = _open_uri(uri)
    return {
        "ok": ok,
        "action": "open_uri",
        "summary": f"Opened {label}." if ok else f"Could not open {label} ({uri}).",
    }
