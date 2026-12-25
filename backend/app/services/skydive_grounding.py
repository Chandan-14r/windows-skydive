"""Open-source Hybrid UIA + RapidOCR Screen Grounding (Microsoft UFO / Windows-Use / RapidOCR pattern).

Combines live Windows UI Automation element rects with selective cropped RapidOCR
text bounding boxes so text-only fast LLMs (Groq gpt-oss-120b, OpenAI, or offline
Ollama qwen2.5:1.5b) can drive multi-step GUI workflows when Gemini ComputerUse hits 429/500.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import threading
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
from PIL import Image

from app.services import skydive_opensky, skydive_perception, skydive_win32

logger = logging.getLogger(__name__)

_ocr_lock = threading.Lock()
_ocr_engine: Any = None
_ocr_unavailable = False
_ocr_cache_lock = threading.Lock()
_ocr_result_cache: dict[tuple[str, tuple[int, int, int, int] | None, int], tuple[float, list[dict[str, Any]]]] = {}
_OCR_CACHE_TTL_SEC = 8.0


def warm_rapidocr_async() -> None:
    """Silently warm RapidOCR ONNX runtime in background so first screen command never stalls."""
    def _warm() -> None:
        _get_rapid_ocr()
    threading.Thread(target=_warm, name="skydive-ocr-warmup", daemon=True).start()


def _get_rapid_ocr() -> Any | None:
    """Lazily initialize RapidOCR ONNX runtime singleton (0ms overhead until sparse UIA fallback)."""
    global _ocr_engine, _ocr_unavailable
    if _ocr_unavailable:
        return None
    if _ocr_engine is not None:
        return _ocr_engine
    with _ocr_lock:
        if _ocr_engine is not None or _ocr_unavailable:
            return _ocr_engine
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            _ocr_engine = RapidOCR()
            return _ocr_engine
        except Exception as exc:
            logger.debug("RapidOCR unavailable: %s", exc)
            _ocr_unavailable = True
            return None


def _run_selective_ocr_boxes(
    image_bytes: bytes,
    screen_w: int,
    screen_h: int,
    fg_rect: dict[str, int] | None = None,
    max_boxes: int = 36,
) -> list[dict[str, Any]]:
    """Run RapidOCR cleanly inside foreground window crop (NumPy + SHA-256 cached, 0-999 space)."""
    if not image_bytes:
        return []
    rect_key = (
        (
            int(fg_rect.get("left", 0)),
            int(fg_rect.get("top", 0)),
            int(fg_rect.get("right", screen_w)),
            int(fg_rect.get("bottom", screen_h)),
        )
        if fg_rect
        else None
    )
    frame_key = (hashlib.sha256(image_bytes).hexdigest(), rect_key, max_boxes)
    now_mono = time.monotonic()
    with _ocr_cache_lock:
        cached = _ocr_result_cache.get(frame_key)
        if cached and (now_mono - cached[0]) < _OCR_CACHE_TTL_SEC:
            return list(cached[1])

    ocr = _get_rapid_ocr()
    if ocr is None:
        return []
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw_im:
            im = raw_im.convert("RGB")
            iw, ih = im.size
            offset_x, offset_y = 0, 0
            crop_w, crop_h = iw, ih

            # Map physical fg_rect into captured image space so OCR focuses only on active window
            if fg_rect and screen_w > 0 and screen_h > 0:
                rx0 = max(0, int(int(fg_rect.get("left", 0)) * iw / screen_w))
                ry0 = max(0, int(int(fg_rect.get("top", 0)) * ih / screen_h))
                rx1 = min(iw, int(int(fg_rect.get("right", screen_w)) * iw / screen_w))
                ry1 = min(ih, int(int(fg_rect.get("bottom", screen_h)) * ih / screen_h))
                if (rx1 - rx0) >= 160 and (ry1 - ry0) >= 120:
                    im = im.crop((rx0, ry0, rx1, ry1))
                    offset_x, offset_y = rx0, ry0
                    crop_w, crop_h = im.size

            scale = 1.0
            max_side = max(crop_w, crop_h)
            if max_side > 880:
                scale = 880.0 / float(max_side)
                im = im.resize(
                    (max(64, int(crop_w * scale)), max(64, int(crop_h * scale))),
                    Image.Resampling.BILINEAR,
                )

            # Passing NumPy ndarray to RapidOCR is ~2.4x faster than passing PIL.Image
            result, _ = ocr(np.asarray(im), use_det=True, use_cls=False, use_rec=True)
            if not result:
                return []

            out: list[dict[str, Any]] = []
            for entry in result:
                if not entry or len(entry) < 3:
                    continue
                box, text, score = entry[0], str(entry[1] or "").strip(), float(entry[2] or 0.0)
                if not text or score < 0.50 or len(box) < 3:
                    continue
                cx_scaled = sum(float(pt[0]) for pt in box) / len(box)
                cy_scaled = sum(float(pt[1]) for pt in box) / len(box)
                cx_im = offset_x + (cx_scaled / scale)
                cy_im = offset_y + (cy_scaled / scale)
                nx = max(4, min(995, int((cx_im / max(1, iw)) * 1000)))
                ny = max(4, min(995, int((cy_im / max(1, ih)) * 1000)))
                out.append(
                    {
                        "name": text[:72],
                        "control_type": "ocr_text",
                        "source": "rapidocr",
                        "norm_x": nx,
                        "norm_y": ny,
                        "score": round(score, 2),
                    }
                )
                if len(out) >= max_boxes:
                    break
            with _ocr_cache_lock:
                if len(_ocr_result_cache) > 12:
                    _ocr_result_cache.clear()
                _ocr_result_cache[frame_key] = (time.monotonic(), out)
            return list(out)
    except Exception as exc:
        logger.debug("Selective RapidOCR failed cleanly: %s", exc)
        return []


def collect_grounded_screen_elements(
    screen_w: int,
    screen_h: int,
    *,
    image_bytes: bytes | None = None,
    include_ocr_on_sparse: bool = True,
) -> dict[str, Any]:
    """Gather structured UIA interactive elements (+ RapidOCR for web/Electron DOMs)."""
    fg = skydive_win32.get_foreground_window_info()
    windows = skydive_perception.list_open_windows_sync(limit=10)
    uia = skydive_perception.capture_uia_controls_sync(max_items=56, timeout_sec=0.85)
    fg_ctrls = [c for c in uia if c.get("source") == "foreground"]

    ocr_items: list[dict[str, Any]] = []
    if include_ocr_on_sparse and image_bytes and len(fg_ctrls) < 28:
        ocr_items = _run_selective_ocr_boxes(
            image_bytes,
            screen_w,
            screen_h,
            fg_rect=fg.get("rect") if isinstance(fg.get("rect"), dict) else None,
            max_boxes=32,
        )

    elements: list[dict[str, Any]] = []
    for item in [*uia, *ocr_items][:64]:
        safe_name = skydive_opensky.clean_uia_label(str(item.get("name") or ""))
        if not safe_name:
            continue
        elements.append(
            {
                "id": len(elements) + 1,
                "name": safe_name[:68],
                "type": str(item.get("control_type") or "control"),
                "source": str(item.get("source") or "uia"),
                "norm_x": int(item.get("norm_x") or 0),
                "norm_y": int(item.get("norm_y") or 0),
                "norm_bounds": list(item.get("norm_bounds") or []),
                "focused": bool(item.get("focused")),
                "editable": bool(item.get("editable")),
            }
        )

    lines = [
        f"ACTIVE_WINDOW: title={fg.get('title') or 'Desktop'!r} proc={fg.get('process_name') or 'unknown'}",
        "OPEN_WINDOWS: "
        + (", ".join(f"{w['title'][:36]}[{w['process']}]" for w in windows[:6]) or "none"),
        "[GROUNDED_UI_ELEMENTS (0-999 coordinates)]:",
    ]
    for el in elements:
        flags = []
        if el["focused"]:
            flags.append("FOCUSED")
        if el["editable"]:
            flags.append("EDITABLE")
        flag_str = f" [{' '.join(flags)}]" if flags else ""
        lines.append(
            f"#{el['id']} [{el['source']}:{el['type']}] {el['name']!r}{flag_str} @({el['norm_x']},{el['norm_y']})"
        )

    return {
        "prompt_text": "\n".join(lines)[:4600],
        "elements": elements,
        "foreground": fg,
        "ocr_used": bool(ocr_items),
    }


def _score_target_match(candidate_name: str, query: str) -> float:
    c_low = " ".join(str(candidate_name or "").lower().split()).strip()
    q_low = " ".join(str(query or "").lower().split()).strip()
    if not c_low or not q_low:
        return 0.0
    if c_low == q_low:
        return 1.0
    c_alnum = " ".join(re.findall(r"[a-z0-9]+", c_low))
    q_alnum = " ".join(re.findall(r"[a-z0-9]+", q_low))
    if not c_alnum or not q_alnum:
        return 0.0
    if c_alnum == q_alnum:
        return 0.98
    if q_alnum in c_alnum and len(q_alnum) >= 4:
        return 0.91 - min(0.15, (len(c_alnum) - len(q_alnum)) * 0.002)
    q_tokens = [t for t in q_alnum.split() if len(t) >= 2] or q_alnum.split()
    c_tokens = set(c_alnum.split())
    if not q_tokens:
        return 0.0
    hits = sum(1 for t in q_tokens if t in c_tokens or (len(t) >= 4 and t in c_alnum))
    ratio = hits / len(q_tokens)
    if hits >= 1 and ratio >= 0.65:
        return 0.72 + (ratio * 0.16)
    # Match button/tab labels that have counts or extra badges like "App Packs (411)" for query "App Packs"
    if len(q_tokens) >= 1 and c_alnum.startswith(q_alnum + " "):
        return 0.88
    return 0.0


_CLICK_FILLER_WORDS = frozenset({
    "the", "a", "an", "my", "this", "that", "section", "tab", "icon",
    "button", "btn", "link", "bar", "area", "option", "item", "page", "panel",
})
_HREF_ALIASES: dict[str, tuple[str, ...]] = {
    "reel": ("/reels", "/reel/"),
    "reels": ("/reels", "/reel/"),
    "message": ("/direct/inbox", "/direct/", "/messages"),
    "messages": ("/direct/inbox", "/direct/", "/messages"),
    "dm": ("/direct/inbox", "/direct/", "/messages"),
    "dms": ("/direct/inbox", "/direct/", "/messages"),
    "inbox": ("/direct/inbox", "/inbox", "/messages"),
    "explore": ("/explore",),
    "search": ("/explore", "/search"),
    "notification": ("/notifications", "/activity"),
    "notifications": ("/notifications", "/activity"),
    "profile": ("/profile",),
    "home": ("/home",),
    "short": ("/shorts",),
    "shorts": ("/shorts",),
}


def _stem_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def choose_screen_target(items: list[dict], query: str) -> dict | None:
    """Resolve a unique visible control with whole-word, singular/plural, filler-strip & href support."""
    def normalize(text):
        return " ".join(re.findall(r"\w+|[+#]", str(text or "").casefold()))

    raw_key = normalize(query)
    if not raw_key:
        return None
    # Strip natural UI filler words ("reel section" -> "reel", "Messages tab" -> "messages")
    stripped_tokens = [t for t in raw_key.split() if t not in _CLICK_FILLER_WORDS]
    key = " ".join(stripped_tokens) if stripped_tokens else raw_key
    key_tokens = [t for t in key.split() if len(t) >= 2] or key.split()
    key_stems = [_stem_token(t) for t in key_tokens]
    href_patterns = _HREF_ALIASES.get(key, ()) or (
        _HREF_ALIASES.get(key_stems[0], ()) if len(key_stems) == 1 else ()
    )

    ranked = []
    for item in items:
        if item.get("source") == "rapidocr" and item.get("score", 0) < .85:
            continue
        if not item.get("enabled", True) or item.get("control_type") == "document":
            continue
        name = normalize(item.get("name", ""))
        href = str(item.get("href") or "").lower()
        if not 0 < int(item.get("norm_x") or 0) < 999 or not 0 < int(item.get("norm_y") or 0) < 999:
            continue
        if not name and not href:
            continue
        name_tokens = name.split() if name else []
        name_stems = {_stem_token(t) for t in name_tokens}
        score = 0.0
        if name and (name == raw_key or name == key):
            score = 1.0
        elif name and (
            re.fullmatch(re.escape(key) + r" \d+", name)
            or re.fullmatch(re.escape(raw_key) + r" \d+", name)
        ):
            score = 0.96
        elif name and len(key_tokens) == 1 and len(name_tokens) == 1 and _stem_token(name_tokens[0]) == key_stems[0]:
            score = 0.95
        elif href and href_patterns and any(pat in href for pat in href_patterns):
            score = 0.91
        elif name and len(key) >= 3 and name.startswith(key + " "):
            score = 0.86
        elif name and len(key) >= 4 and re.search(rf"\b{re.escape(key)}\b", name):
            # Whole-word phrase match prevents matching "Follow" inside "Unfollow"
            score = 0.82
        elif name and len(key_stems) >= 2:
            hits = sum(1 for st in key_stems if st in name_stems)
            ratio = hits / len(key_stems)
            if hits >= 2 and ratio >= 0.72:
                score = 0.74 + (ratio * 0.06)
        if score <= 0.0:
            continue
        ranked.append((score, item))
    if not ranked:
        return None
    best = max(score for score, _ in ranked)
    matches = [item for score, item in ranked if score == best]
    if len(matches) != 1:
        # Prefer shorter exact control label when a link and its icon wrapper share the exact same spot
        uniq_spots: dict[tuple[int, int], dict] = {}
        for m in matches:
            spot = (int(m["norm_x"]) // 18, int(m["norm_y"]) // 18)
            uniq_spots.setdefault(spot, m)
        if len(uniq_spots) == 1:
            return {**next(iter(uniq_spots.values())), "score": best}
        return {"ambiguous": True}
    return {**matches[0], "score": best}


def verified_model_target(items: list[dict], x, y, *, typing: bool = False) -> dict | None:
    """Resolve a planner suggestion against the currently visible foreground controls."""
    visible = [c for c in items if c.get("source") == "foreground" and c.get("enabled", True)
               and c.get("name") and c.get("control_type") != "document"
               and (not typing or c.get("editable"))]
    if x is None and y is None and typing:
        matches = [c for c in visible if c.get("focused")]
    elif isinstance(x, (float, int)) and isinstance(y, (float, int)) and 0 < x < 999 and 0 < y < 999:
        matches = [c for c in visible if abs(x - c["norm_x"]) <= 6 and abs(y - c["norm_y"]) <= 6]
        if not matches:
            enclosing: list[tuple[int, dict]] = []
            for c in visible:
                bounds = c.get("norm_bounds")
                if bounds and bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]:
                    area = max(1, (bounds[2] - bounds[0]) * (bounds[3] - bounds[1]))
                    enclosing.append((area, c))
            if enclosing:
                enclosing.sort(key=lambda pair: pair[0])
                # Pick the tightest enclosing control (e.g. a bookmark button inside a toolbar container)
                matches = [enclosing[0][1]]
        elif len(matches) > 1:
            matches.sort(key=lambda c: (abs(x - c["norm_x"]) ** 2 + abs(y - c["norm_y"]) ** 2))
            matches = [matches[0]]
    else:
        return None
    if len(matches) != 1:
        return None
    hit = matches[0]
    if sum(c["name"].casefold() == hit["name"].casefold() and c.get("control_type") == hit.get("control_type")
           for c in visible) != 1:
        return None
    return hit


def find_screen_target_sync(query: str, image_bytes: bytes, screen_w: int, screen_h: int,
                            *, allow_taskbar: bool = False) -> dict | None:
    if not image_bytes:
        items = skydive_perception.capture_uia_controls_sync(max_items=260, timeout_sec=.95,
                                                              foreground_only=not allow_taskbar)
        hit = choose_screen_target([i for i in items if allow_taskbar or i["source"] == "foreground"], query)
        if not hit and not allow_taskbar:
            # Scan browser hyperlinks WITH href metadata so icon-only sidebars (Instagram Reels/Messages, X nav) match!
            fg = skydive_win32.get_foreground_window_info()
            proc = str(fg.get("process_name") or "").lower()
            if proc in ("msedge.exe", "chrome.exe", "firefox.exe", "brave.exe"):
                links = skydive_perception.capture_uia_controls_sync(max_items=260, timeout_sec=.95, browser_links=True)
                hit = choose_screen_target([i for i in links if i["source"] == "foreground"], query)
            if not hit and any(i.get("control_type") == "hyperlink" for i in items):
                # Chrome's tab strip and toolbar live outside the renderer.
                controls = skydive_perception.capture_uia_controls_sync(max_items=200, timeout_sec=.65)
                hit = choose_screen_target([i for i in controls if i["source"] == "foreground"], query)
        return hit
    fg = skydive_win32.get_foreground_window_info()
    boxes = _run_selective_ocr_boxes(image_bytes, screen_w, screen_h,
                                     fg_rect=None if allow_taskbar else fg.get("rect"), max_boxes=64)
    hit = choose_screen_target(boxes, query)
    return hit if hit and hit.get("score") == 1 else None


def find_search_clear_x_sync(screen_w: int, screen_h: int) -> dict[str, Any] | None:
    """Locate the X / Clear search button inside WhatsApp or browser search bars cleanly."""
    uia = skydive_perception.capture_uia_controls_sync(max_items=72, timeout_sec=0.55)
    for item in uia:
        if item.get("source") == "taskbar":
            continue
        ctype = str(item.get("control_type") or "").lower()
        if ctype not in ("button", "splitbutton", "menuitem"):
            continue
        ny = int(item.get("norm_y") or 0)
        nx = int(item.get("norm_x") or 0)
        if ny > 300 or nx > 820:
            continue
        low = str(item.get("name") or "").strip().lower()
        aid = str(item.get("automation_id") or "").strip().lower()
        if low in ("x", "×", "✕", "clear", "clear search", "cancel search", "clear text", "reset") or "clear" in low or "clear" in aid:
            return {"name": str(item.get("name") or "Clear search X"), "norm_x": nx, "norm_y": ny, "source": "uia_clear_btn"}

    # Fallback: locate upper search edit box and compute its right-inner clear 'X' icon coordinate
    for item in uia:
        if item.get("source") == "taskbar" or not item.get("editable"):
            continue
        ny = int(item.get("norm_y") or 0)
        if ny > 280:
            continue
        bounds = item.get("norm_bounds") or []
        if len(bounds) == 4:
            x1, y1, x2, y2 = [int(v) for v in bounds]
            if (x2 - x1) >= 80:
                return {
                    "name": "Search clear X",
                    "norm_x": max(x1 + 20, x2 - 14),
                    "norm_y": (y1 + y2) // 2,
                    "source": "search_box_right_edge",
                }
    return None


def build_planner_prompt(
    goal: str,
    mode: str,
    step_history: list[str],
    grounded_prompt: str,
) -> str:
    hist = "\n".join(step_history[-6:]) or "(none)"
    return (
        f"Goal ({mode.upper()} mode): {goal}\n"
        f"Previous executed steps:\n{hist}\n\n"
        f"{grounded_prompt}\n\n"
        "Respond with ONLY valid JSON choosing the next desktop action (or 1-3 ordered actions in 'steps').\n"
        "RULES:\n"
        "1) If a control label is in GROUNDED_UI_ELEMENTS, copy its exact (x, y) coordinates.\n"
        "2) NEVER repeat an action (especially 'type' text or selecting an item) that ALREADY succeeded in Previous executed steps.\n"
        "3) If the goal is already completed (e.g. text was already typed/submitted or target selected), return {\"action\":\"done\",\"summary\":\"...\"} immediately.\n"
        "Single action format:\n"
        '{"action":"click|double_click|right_click|type|hotkey|press_key|scroll|drag_and_drop|wait|done",'
        '"x":0-999,"y":0-999,"start_x":0,"start_y":0,"end_x":0,"end_y":0,'
        '"text":"","press_enter":false,"keys":[],"key":"","direction":"down","seconds":1,'
        '"intent":"concise reason","summary":"completion summary if action==done"}\n'
        "Or batch format (1-3 sequential steps when coordinates are already known):\n"
        '{"steps":[{"action":"click","x":500,"y":750,"intent":"focus input"},{"action":"type","text":"hi","press_enter":true,"intent":"type and send"}]}'
    )


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse strict or fenced JSON from model response cleanly."""
    clean = str(raw_text or "").strip()
    if clean.startswith("```"):
        clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", clean, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(clean)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    m = re.search(r"\{.*\}", clean, flags=re.DOTALL)
    if m:
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Could not parse JSON action payload: {clean[:160]}")


def action_dict_to_genai_response(parsed: dict[str, Any], model_label: str) -> tuple[Any, str]:
    """Convert structured single or OpenSky batch planner JSON into shared google.genai response shape."""
    from google.genai import types

    allowed_keys = {
        "x",
        "y",
        "start_x",
        "start_y",
        "end_x",
        "end_y",
        "text",
        "press_enter",
        "clear_before",
        "keys",
        "key",
        "direction",
        "magnitude",
        "seconds",
        "intent",
    }

    raw_steps = parsed.get("steps")
    if isinstance(raw_steps, list) and raw_steps:
        parts: list[Any] = []
        seen_type_texts: set[str] = set()
        for step in raw_steps[:3]:
            if not isinstance(step, dict):
                continue
            act = str(step.get("action") or "").strip().lower()
            if not act:
                continue
            if act == "done":
                if not parts:
                    summary = str(step.get("summary") or step.get("intent") or f"Completed via {model_label}.")
                    parts.append(types.Part.from_text(text=summary))
                break
            if act in ("type", "type_text_at"):
                norm_t = " ".join(str(step.get("text") or "").split()).strip().lower()
                if not norm_t or norm_t in seen_type_texts:
                    continue
                seen_type_texts.add(norm_t)
            args = {k: v for k, v in step.items() if k in allowed_keys and v is not None}
            if not args.get("intent"):
                args["intent"] = f"Execute {act} via {model_label}"
            parts.append(types.Part(function_call=types.FunctionCall(name=act, args=args)))
        if not parts:
            parts = [types.Part.from_text(text=f"Completed via {model_label}.")]
        fake_resp = SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))])
        return fake_resp, model_label

    action = str(parsed.get("action") or "done").strip().lower()
    if action == "done":
        summary = str(parsed.get("summary") or parsed.get("intent") or f"Completed via {model_label}.")
        parts = [types.Part.from_text(text=summary)]
    else:
        args = {k: v for k, v in parsed.items() if k in allowed_keys and v is not None}
        if not args.get("intent"):
            args["intent"] = f"Execute {action} via {model_label}"
        parts = [types.Part(function_call=types.FunctionCall(name=action, args=args))]

    fake_resp = SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))])
    return fake_resp, model_label
