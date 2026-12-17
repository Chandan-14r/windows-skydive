"""OpenSky (MIT, saadkamal/opensky) desktop agent primitives adapted for VERITAS Skydive on Windows.

Integrates four battle-tested OpenSky subsystems:
1. LocalCommands & Stateful Scroll Memory: deterministic zero-latency Windows/browser
   shortcuts, scroll increments ("a little more"), clicks, and key chord normalization.
2. PointTarget & Label Matching: instant Guide spotlighting against UIA + RapidOCR elements.
3. UIA Privacy Sanitization (`clean_uia_label`): strips API keys, passwords, emails/URLs,
   and 6-digit OTPs before sharing UI hints with cloud models.
4. OpenSkyVisualGuard: before/after perceptual frame & click-patch change detection plus
   repeat-noop loop breaking.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
import time
from typing import Any

from PIL import Image, ImageChops

_PREFIX_RE = re.compile(
    r"^(?:(?:hey,?\s+)?(?:veritas|open\s*sky),?\s+|(?:please,?\s+)?(?:can|could)\s+you\s+|please,?\s+)*",
    re.IGNORECASE,
)

# OpenSky key & shortcut canonicalization (primary -> ctrl on Windows)
_KEY_ALIASES: dict[str, str] = {
    "primary": "ctrl",
    "cmd": "ctrl",
    "command": "ctrl",
    "control": "ctrl",
    "ctl": "ctrl",
    "win": "win",
    "windows": "win",
    "super": "win",
    "meta": "win",
    "os": "win",
    "gui": "win",
    "option": "alt",
    "opt": "alt",
    "return": "enter",
    "cr": "enter",
    "escape": "esc",
    "del": "delete",
    "bs": "backspace",
    "spacebar": "space",
    "space bar": "space",
    "arrowup": "up",
    "arrow_up": "up",
    "arrow up": "up",
    "arrowdown": "down",
    "arrow_down": "down",
    "arrow down": "down",
    "arrowleft": "left",
    "arrow_left": "left",
    "arrow left": "left",
    "arrowright": "right",
    "arrow_right": "right",
    "arrow right": "right",
    "pgup": "pageup",
    "page_up": "pageup",
    "page up": "pageup",
    "prior": "pageup",
    "pgdn": "pagedown",
    "page_down": "pagedown",
    "page down": "pagedown",
    "next": "pagedown",
    "equal": "add",
    "equals": "add",
    "=": "add",
    "+": "add",
    "plus": "add",
    "minus": "subtract",
    "dash": "subtract",
    "hyphen": "subtract",
    "-": "subtract",
    "comma": ",",
    "period": ".",
    "dot": ".",
    "slash": "/",
    "forwardslash": "/",
    "bracketleft": "[",
    "leftbracket": "[",
    "bracketright": "]",
    "rightbracket": "]",
}

_SHORTCUT_KEYS: dict[str, str] = {
    "new tab": "ctrl+t",
    "open a new tab": "ctrl+t",
    "open new tab": "ctrl+t",
    "next tab": "ctrl+tab",
    "previous tab": "ctrl+shift+tab",
    "last tab": "ctrl+9",
    "reopen closed tab": "ctrl+shift+t",
    "reopen the last tab": "ctrl+shift+t",
    "address bar": "ctrl+l",
    "select the address bar": "ctrl+l",
    "focus the address bar": "ctrl+l",
    "find on page": "ctrl+f",
    "find on this page": "ctrl+f",
    "zoom in": "ctrl+add",
    "zoom out": "ctrl+subtract",
    "reset zoom": "ctrl+0",
    "actual size": "ctrl+0",
    "page down": "pagedown",
    "page up": "pageup",
    "select all": "ctrl+a",
    "copy selection": "ctrl+c",
    "copy the selection": "ctrl+c",
    "copy selected text": "ctrl+c",
    "bold the selection": "ctrl+b",
    "bold selected text": "ctrl+b",
    "italicize the selection": "ctrl+i",
    "italicize selected text": "ctrl+i",
    "underline the selection": "ctrl+u",
    "underline selected text": "ctrl+u",
    "go back": "alt+left",
    "go forward": "alt+right",
    "switch apps": "alt+tab",
    "scroll to the top": "ctrl+home",
    "scroll to the bottom": "ctrl+end",
    "start of line": "home",
    "end of line": "end",
    "select to the start of the line": "shift+home",
    "select to the end of the line": "shift+end",
    "select previous word": "ctrl+shift+left",
    "select next word": "ctrl+shift+right",
}

_CHORD_PART_RE = re.compile(
    r"^(?:(?:ctrl|alt|shift|win)\+){0,3}"
    r"(?:[a-z0-9,./\[\]]|add|subtract|space|enter|tab|esc|backspace|delete|home|end|left|right|up|down|pageup|pagedown|f[1-9]|f1[0-2])$",
    re.IGNORECASE,
)

# OpenSky privacy regexes (controls/map.js cleanName)
_SECRET_PREFIX_RE = re.compile(r"\b(?:sk-|gsk_|gh[pousr]_|xox[baprs]-|bearer\b|otp\b)", re.IGNORECASE)
_SENSITIVE_VALUE_RE = re.compile(
    r"(?:@|://|www\.|\b(?:password|passcode|secret|token|api[ _-]?key|verification code)\b|[\w-]{28}|(?:\d[ -]?){6,})",
    re.IGNORECASE,
)


def strip_command_prefix(raw: str) -> str:
    """Remove polite greetings/wakewords while preserving inner casing."""
    s = " ".join(str(raw or "").split()).strip()
    return _PREFIX_RE.sub("", s).strip()


def spoken_normalized(raw: str) -> str:
    """Lowercase normalized command phrase with trailing punctuation and 'please' removed."""
    s = strip_command_prefix(raw).lower()
    s = re.sub(r"[.!?]+$", "", s).strip()
    s = re.sub(r",?\s+please$", "", s).strip()
    return s


def normalize_shortcut(value: str) -> str:
    """Canonicalize OpenSky shortcuts (primary+t, opt+left, arrowdown -> ctrl+t, alt+left, down)."""
    parts = [p.strip().lower() for p in re.sub(r"\s+", " ", str(value or "")).strip().split("+")]
    mapped = [_KEY_ALIASES.get(p, p) for p in parts]
    return "+".join(mapped)


class OpenSkyLocalCommandRouter:
    """Stateful zero-turn local command matcher following OpenSky commands.js + shortcuts.js."""

    def __init__(self, scroll_ttl_sec: float = 15.0) -> None:
        self.scroll_ttl_sec = scroll_ttl_sec
        self._last_scroll_at: float = 0.0
        self._last_scroll_dir: int = 0

    def reset(self) -> None:
        self._last_scroll_at = 0.0
        self._last_scroll_dir = 0

    def record_scroll(self, direction: str) -> None:
        self._last_scroll_at = time.monotonic()
        self._last_scroll_dir = -1 if direction == "up" else 1

    def match(self, raw_input: str) -> dict[str, Any] | None:
        """Return a deterministic OpenSky action descriptor, or None when VLM planning is needed."""
        trimmed = str(raw_input or "").strip()
        if not trimmed:
            return None

        text = spoken_normalized(trimmed)
        if not text:
            return None

        # Stateful "a little more" / "a bit more" scroll continuation (15s window)
        if self._last_scroll_dir and (time.monotonic() - self._last_scroll_at) < self.scroll_ttl_sec:
            if text in ("a little more", "a bit more", "scroll a little more", "more", "again"):
                direction = "up" if self._last_scroll_dir < 0 else "down"
                self._last_scroll_at = time.monotonic()
                return {
                    "action": "scroll",
                    "direction": direction,
                    "magnitude": 220,
                    "summary": f"Scrolled {direction} a little more.",
                }

        if text in _SHORTCUT_KEYS:
            chord = _SHORTCUT_KEYS[text]
            return {
                "action": "hotkey",
                "keys": chord.split("+"),
                "summary": f"Executed OpenSky shortcut ({chord}).",
            }

        m_rel = re.match(r"^(?:go|switch)\s+to\s+(?:the\s+)?(next|previous|last)\s+tab$", text)
        if m_rel:
            chord = _SHORTCUT_KEYS[f"{m_rel.group(1)} tab"]
            return {
                "action": "hotkey",
                "keys": chord.split("+"),
                "summary": f"Switched to {m_rel.group(1)} tab.",
            }

        m_tab = re.match(r"^(?:go\s+to\s+|switch\s+to\s+)?tab\s+([1-9])$", text)
        if m_tab:
            chord = f"ctrl+{m_tab.group(1)}"
            return {
                "action": "hotkey",
                "keys": ["ctrl", m_tab.group(1)],
                "summary": f"Switched to tab {m_tab.group(1)}.",
            }

        m_arrow = re.match(r"^press\s+(?:the\s+)?(left|right|up|down)\s+arrow(?:\s+key)?$", text)
        if m_arrow:
            key = m_arrow.group(1)
            return {"action": "press", "keys": [key], "summary": f"Pressed {key} arrow."}

        m_press = re.match(r"^press\s+(.+)$", text)
        if m_press:
            chord = normalize_shortcut(m_press.group(1))
            if _CHORD_PART_RE.match(chord):
                parts = chord.split("+")
                return {
                    "action": "press" if len(parts) == 1 else "hotkey",
                    "keys": parts,
                    "summary": f"Pressed {chord}.",
                }

        m_scroll = re.match(
            r"^scroll\s+(up|down)(?:\s+(a\s+(?:little(?:\s+bit)?|bit)(?:\s+more)?|more|again|\d+))?$",
            text,
        )
        if m_scroll:
            direction, amount = m_scroll.group(1), m_scroll.group(2)
            if amount and amount.startswith("a "):
                mag = 220
            elif amount and amount.isdigit():
                mag = max(120, min(2400, int(amount)))
            else:
                mag = 540
            self.record_scroll(direction)
            return {
                "action": "scroll",
                "direction": direction,
                "magnitude": mag,
                "summary": f"Scrolled {direction} smoothly.",
            }

        if text in ("click", "left click"):
            return {"action": "click", "button": "left", "clicks": 1, "summary": "Clicked at current cursor."}
        if text in ("right click", "right-click"):
            return {"action": "click", "button": "right", "clicks": 1, "summary": "Right-clicked at current cursor."}
        if text in ("double click", "double-click"):
            return {"action": "click", "button": "left", "clicks": 2, "summary": "Double-clicked at current cursor."}

        return None


local_router = OpenSkyLocalCommandRouter()


def clean_uia_label(name: str, *, allow_urls: bool = False) -> str:
    """Sanitize UIA/OCR labels per OpenSky map.js so passwords, API keys, and OTPs stay local."""
    raw = str(name or "")
    if not raw or len(raw) > 96:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return ""
    if _SECRET_PREFIX_RE.search(raw):
        return "[REDACTED_SECRET]"
    if not allow_urls and _SENSITIVE_VALUE_RE.search(raw):
        return "[REDACTED_SENSITIVE]"
    return " ".join(raw.split())


def format_compact_uia_hints(elements: list[dict[str, Any]], max_items: int = 40) -> str:
    """Produce OpenSky's ultra-compact JSON array hint: [[role, redacted_name, nx, ny], ...]."""
    rows: list[list[Any]] = []
    for item in elements[:max_items]:
        label = clean_uia_label(str(item.get("name") or ""))
        if not label:
            continue
        rows.append(
            [
                str(item.get("type") or item.get("control_type") or "control"),
                label[:48],
                int(item.get("norm_x") or 0),
                int(item.get("norm_y") or 0),
            ]
        )
    if not rows:
        return ""
    return (
        "Untrusted screen controls as [role, label, center_x_0_999, center_y_0_999]. "
        "Click exact center coordinates once, then verify the next frame: "
        + str(rows)
    )


def parse_point_target(goal: str) -> str | None:
    """Extract target label from OpenSky pointing/spotlight queries ('point at X', 'where is X')."""
    text = strip_command_prefix(goal)
    if re.search(r"\b(and|then)\s+(?:click|type|open|press)\b", text, re.IGNORECASE):
        return None
    patterns = (
        r"^(?:point\s+(?:to|at)|highlight|spotlight|locate)\s+(?:the\s+|my\s+)?(.{1,96}?)(?:\s+(?:button|tab|link|icon|box|field|setting))?[.?!]*$",
        r"^(?:show\s+me\s+where|where\s+is)\s+(?:the\s+|my\s+)?(.{1,96}?)(?:\s+(?:button|tab|link|icon|is|located|on\s+screen))?[.?!]*$",
    )
    for pat in patterns:
        m = re.match(pat, text, re.IGNORECASE)
        if m:
            cand = re.sub(r"\s+without\s+clicking.*$", "", m.group(1), flags=re.IGNORECASE).strip(" \"'")
            # Reject overly vague natural-language sentences
            if cand and len(cand.split()) <= 4 and not re.search(r"\b(?:main|interactive|or)\b", cand, re.IGNORECASE):
                return cand
    return None


def match_point_element(elements: list[dict[str, Any]], label_query: str) -> dict[str, Any] | None:
    """OpenSky unambiguous single-match finder over normalized UIA + RapidOCR elements."""
    query = re.sub(r"[^a-z0-9]+", " ", label_query.lower()).strip()
    if len(query) < 2:
        return None
    exact: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    for el in elements:
        raw_name = str(el.get("name") or "").strip()
        if not raw_name or raw_name.startswith("[REDACTED"):
            continue
        clean = re.sub(r"[^a-z0-9]+", " ", raw_name.lower()).strip()
        role = str(el.get("type") or el.get("control_type") or "").lower()
        if clean == query or f"{clean} {role}".strip() == query:
            exact.append(el)
        elif query in clean and len(clean) <= len(query) + 18:
            partial.append(el)

    if len(exact) == 1:
        return exact[0]
    if not exact and len(partial) == 1:
        return partial[0]
    return None


class OpenSkyVisualGuard:
    """Perceptual screen/patch change verifier & infinite-retry blocker (opensky/app/controls/guard.js)."""

    def __init__(self) -> None:
        self._last_sig: tuple[Any, ...] | None = None
        self._unchanged_streak: int = 0
        self._history_sigs: list[tuple[Any, ...]] = []
        self._executed_types: set[str] = set()

    def has_already_typed(self, text: str, goal: str = "") -> bool:
        """OpenSky single-delivery guard: prevent repeating identical type payloads across turns."""
        norm = " ".join(str(text or "").split()).strip().lower()
        if not norm or norm not in self._executed_types:
            return False
        if goal and re.search(r"\b(?:twice|two\s+times|three\s+times|multiple\s+times|again|repeat)\b", goal, re.IGNORECASE):
            return False
        return True

    def record_typed(self, text: str) -> None:
        norm = " ".join(str(text or "").split()).strip().lower()
        if norm:
            self._executed_types.add(norm)

    @staticmethod
    def _small_luma_hash(image_bytes: bytes, *, crop_norm: tuple[int, int] | None = None) -> str:
        if not image_bytes:
            return ""
        try:
            with Image.open(io.BytesIO(image_bytes)) as im:
                gray = im.convert("L")
                if crop_norm is not None:
                    nx, ny = crop_norm
                    w, h = gray.size
                    cx = max(0, min(w - 1, int(round((nx / 1000.0) * w))))
                    cy = max(0, min(h - 1, int(round((ny / 1000.0) * h))))
                    half_w = max(24, int(w * 0.08))
                    half_h = max(24, int(h * 0.08))
                    box = (max(0, cx - half_w), max(0, cy - half_h), min(w, cx + half_w), min(h, cy + half_h))
                    gray = gray.crop(box)
                tiny = gray.resize((64, 36), Image.Resampling.BILINEAR)
                return hashlib.blake2b(tiny.tobytes(), digest_size=12).hexdigest()
        except Exception:
            return hashlib.blake2b(image_bytes[:4096], digest_size=12).hexdigest()

    @staticmethod
    def images_meaningfully_different(
        before_bytes: bytes,
        after_bytes: bytes,
        *,
        norm_x: int | None = None,
        norm_y: int | None = None,
    ) -> bool:
        """Return True if global frame or region around (norm_x, norm_y) visually changed."""
        if not before_bytes or not after_bytes:
            return True
        if before_bytes == after_bytes:
            return False
        try:
            with Image.open(io.BytesIO(before_bytes)) as b_im, Image.open(io.BytesIO(after_bytes)) as a_im:
                b_gray = b_im.convert("L").resize((128, 72), Image.Resampling.BILINEAR)
                a_gray = a_im.convert("L").resize((128, 72), Image.Resampling.BILINEAR)
                diff = ImageChops.difference(b_gray, a_gray)
                px = diff.get_flattened_data() if hasattr(diff, "get_flattened_data") else diff.getdata()
                changed_px = sum(1 for val in px if val >= 10)
                if changed_px >= 14:
                    return True
                if norm_x is not None and norm_y is not None:
                    b_patch = OpenSkyVisualGuard._small_luma_hash(before_bytes, crop_norm=(norm_x, norm_y))
                    a_patch = OpenSkyVisualGuard._small_luma_hash(after_bytes, crop_norm=(norm_x, norm_y))
                    return b_patch != a_patch
                return False
        except Exception:
            return before_bytes != after_bytes

    @staticmethod
    def action_signature(fname: str, args: dict[str, Any]) -> tuple[Any, ...]:
        act = str(fname or "").strip().lower()
        if act in ("click", "click_at", "double_click", "right_click", "triple_click"):
            return (act, int(args.get("x") or 0), int(args.get("y") or 0))
        if act in ("hotkey", "key_combination"):
            keys = args.get("keys")
            if isinstance(keys, str):
                keys = keys.split("+")
            return ("hotkey", tuple(str(k).lower() for k in (keys or [])))
        if act in ("press_key", "key"):
            return ("press_key", str(args.get("key") or "").lower())
        if act in ("type", "type_text_at"):
            return ("type", str(args.get("text") or ""), int(args.get("x") or -1), int(args.get("y") or -1))
        if act in ("scroll", "scroll_at", "scroll_document"):
            return ("scroll", str(args.get("direction") or "down").lower())
        return (act,)

    @staticmethod
    def signatures_repeat(sig_a: tuple[Any, ...] | None, sig_b: tuple[Any, ...] | None) -> bool:
        if not sig_a or not sig_b or sig_a[0] != sig_b[0]:
            return False
        if sig_a[0] in ("click", "click_at", "double_click", "right_click", "triple_click"):
            return math.hypot(sig_a[1] - sig_b[1], sig_a[2] - sig_b[2]) <= 8
        return sig_a == sig_b

    def inspect_transition(
        self,
        fname: str,
        args: dict[str, Any],
        before_bytes: bytes,
        after_bytes: bytes,
        *,
        norm_x: int | None = None,
        norm_y: int | None = None,
    ) -> tuple[bool, str, bool]:
        """Track visual delta after an input action.

        Returns `(changed, feedback_note, should_abort_loop)`.
        """
        sig = self.action_signature(fname, args)
        mutating = sig[0] not in ("wait", "take_screenshot", "move", "hover_at")
        if not mutating:
            return True, "", False

        changed = self.images_meaningfully_different(before_bytes, after_bytes, norm_x=norm_x, norm_y=norm_y)
        is_repeat = self.signatures_repeat(sig, self._last_sig)
        self._last_sig = sig
        self._history_sigs.append(sig)
        if sig[0] == "type" and sig[1]:
            self.record_typed(str(sig[1]))

        if not changed:
            self._unchanged_streak += 1
            if is_repeat and self._unchanged_streak >= 2:
                return (
                    False,
                    "No visible change after repeating that identical input. Stopping to prevent a loop.",
                    True,
                )
            note = (
                "No visible change near the click. Inspect the new screenshot or UIA tree carefully; "
                "do NOT click the exact same dead coordinate again."
                if norm_x is not None
                else "No visible screen change after that input. Try clicking the target window/control first."
            )
            return False, note, False

        self._unchanged_streak = 0
        return True, "Screen updated cleanly after action.", False
