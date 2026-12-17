"""Open-source Hybrid UIA + RapidOCR Screen Grounding (Microsoft UFO / Windows-Use / RapidOCR pattern).

Combines live Windows UI Automation element rects with selective cropped RapidOCR
text bounding boxes so text-only fast LLMs (Groq gpt-oss-120b, OpenAI, or offline
Ollama qwen2.5:1.5b) can drive multi-step GUI workflows when Gemini ComputerUse hits 429/500.
"""

from __future__ import annotations

import io
import json
import logging
import re
import threading
from types import SimpleNamespace
from typing import Any

from PIL import Image

from app.services import skydive_opensky, skydive_perception, skydive_win32

logger = logging.getLogger(__name__)

_ocr_lock = threading.Lock()
_ocr_engine: Any = None
_ocr_unavailable = False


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
    """Run RapidOCR cleanly inside foreground window crop (mapped back to global 0-999 space)."""
    ocr = _get_rapid_ocr()
    if ocr is None or not image_bytes:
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

            result, _ = ocr(im, use_det=True, use_cls=False, use_rec=True)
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
            return out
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


def find_screen_target_sync(
    query: str,
    image_bytes: bytes,
    screen_w: int,
    screen_h: int,
    *,
    allow_taskbar: bool = False,
    prefer_exact_button: bool = False,
) -> dict[str, Any] | None:
    """Screen-First Grounding: locate visible UIA or RapidOCR target text on active/visible windows."""
    fg = skydive_win32.get_foreground_window_info()
    uia = skydive_perception.capture_uia_controls_sync(max_items=96, timeout_sec=0.70)
    ocr_fg = _run_selective_ocr_boxes(
        image_bytes,
        screen_w,
        screen_h,
        fg_rect=fg.get("rect") if isinstance(fg.get("rect"), dict) else None,
        max_boxes=52,
    )

    candidates: list[dict[str, Any]] = []
    for item in uia:
        if not allow_taskbar and item.get("source") == "taskbar":
            continue
        candidates.append(item)
    candidates.extend(ocr_fg)

    # Fallback to full visible screen RapidOCR whenever foreground window OCR + UIA missed strong match
    # (critical for in-app modal dialogs such as WhatsApp Beta 'This file may be harmful' -> Cancel/Continue popup!)
    if image_bytes:
        best_pre = max((_score_target_match(str(c.get("name") or ""), query) for c in candidates), default=0.0)
        fg_title_low = str(fg.get("title") or "").lower()
        is_veritas_fg = "veritas" in fg_title_low or "127.0.0.1:5173" in fg_title_low or "localhost:5173" in fg_title_low
        if is_veritas_fg or best_pre < 0.80:
            full_ocr = _run_selective_ocr_boxes(image_bytes, screen_w, screen_h, fg_rect=None, max_boxes=64)
            candidates.extend(full_ocr)

    best_score = 0.0
    best_item: dict[str, Any] | None = None
    for cand in candidates:
        name = str(cand.get("name") or "").strip()
        if not name:
            continue
        sc = _score_target_match(name, query)
        if sc < 0.72:
            continue
        ctype = str(cand.get("control_type") or "").lower()
        if prefer_exact_button and ctype in ("button", "hyperlink", "menuitem", "tabitem"):
            sc += 0.05
        if prefer_exact_button and name.lower() == query.strip().lower():
            sc += 0.03
        if cand.get("source") == "foreground":
            sc += 0.02
        if sc > best_score:
            best_score = sc
            best_item = cand
    if best_item is None:
        return None
    return {
        "name": str(best_item.get("name") or query),
        "norm_x": int(best_item.get("norm_x") or 500),
        "norm_y": int(best_item.get("norm_y") or 500),
        "source": str(best_item.get("source") or "screen"),
        "control_type": str(best_item.get("control_type") or "control"),
        "score": round(best_score, 3),
    }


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
