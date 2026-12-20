"""Write-Anywhere text insertion & target-context capture across Windows applications."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import logging
import os
import re
import sys
import time
from typing import Any, Callable

from app.services import skydive_actions as actions
from app.services import skydive_grounding, skydive_os_skills, skydive_perception, skydive_win32

logger = logging.getLogger(__name__)

_BROWSER_PROCS: frozenset[str] = frozenset(
    {
        "msedge.exe",
        "chrome.exe",
        "firefox.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "arc.exe",
        "waterfox.exe",
    }
)

_IDE_OR_TERM_PROCS: frozenset[str] = frozenset(
    {
        "antigravity.exe",
        "code.exe",
        "cursor.exe",
        "pycharm64.exe",
        "windowsterminal.exe",
        "powershell.exe",
        "pwsh.exe",
        "cmd.exe",
    }
)

_HIGH_RISK_TEXT_RE = re.compile(
    r"\b("
    r"delete\s+(?:the\s+|my\s+|all\s+)?(?:file|files|folder|directory|account|data|database)|"
    r"permanently\s+delete|rm\s+-rf|format\s+(?:drive|disk|c:)|wipe\s+(?:disk|drive)|factory\s+reset|"
    r"uninstall|shut\s*down|reboot|restart\s+(?:pc|computer|windows)|regedit|"
    r"confirm\s+payment|make\s+payment|pay\s+now|wire\s+transfer|bank\s+transfer|transfer\s+money|send\s+money|"
    r"submit\s+order|place\s+order|complete\s+purchase|checkout|credit\s+card|cvv|"
    r"send\s+(?:an\s+|the\s+)?(?:email|e-mail|message|dm|whatsapp|sms)|reply\s+all|"
    r"accept\s+(?:legal|terms)|sign\s+contract|"
    r"password|passcode|pin\s+code|api\s+key|secret\s+key|private\s+key"
    r")\b",
    re.IGNORECASE,
)

_PASSWORD_LABEL_RE = re.compile(
    r"\b(?:password|passcode|pin(?:\s*code)?|cvv|otp|secret(?:\s*key)?)\b",
    re.IGNORECASE,
)

_FIELD_NOISE_SUFFIX_RE = re.compile(
    r"\s+(?:text\s*)?(?:field|box|input|area|bar|control)$",
    re.IGNORECASE,
)


def has_high_risk_text(text: str) -> bool:
    return bool(text and _HIGH_RISK_TEXT_RE.search(text))


def is_password_control(ctrl: dict[str, Any] | None, hint: str = "") -> bool:
    if ctrl and bool(ctrl.get("is_password")):
        return True
    parts = [hint]
    if ctrl:
        parts.append(str(ctrl.get("name") or ""))
        parts.append(str(ctrl.get("automation_id") or ""))
    combined = " ".join(p for p in parts if p)
    return bool(combined and _PASSWORD_LABEL_RE.search(combined))


def make_field_id(target_hwnd: int, name: str, control_type: str, norm_x: int, norm_y: int) -> str:
    """Bind each field_id deterministically to (target_hwnd, name, control_type, norm_x, norm_y)."""
    raw = f"{int(target_hwnd)}|{str(name or '').strip()}|{str(control_type or '').strip().lower()}|{int(norm_x)}|{int(norm_y)}"
    return "fld_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _is_skydive_window(title: str, proc_name: str) -> bool:
    t_low = str(title or "").strip().lower()
    p_low = str(proc_name or "").strip().lower()
    if t_low in ("windows skydive", "windows skydive overlay") or t_low.startswith("windows skydive overlay"):
        return True
    if p_low in _IDE_OR_TERM_PROCS:
        return False
    return skydive_os_skills._is_veritas_ui_window(title, proc_name)


def _is_whatsapp_context(win_info: dict[str, Any]) -> bool:
    proc = str(win_info.get("process_name") or win_info.get("process") or "").lower()
    title = str(win_info.get("title") or "")
    if proc.startswith("whatsapp"):
        return True
    if proc == "applicationframehost.exe" and title.lower().startswith("whatsapp"):
        return True
    if proc in _BROWSER_PROCS and re.search(r"\bWhatsApp\b", title, re.I):
        return True
    return False


def _is_youtube_context(win_info: dict[str, Any]) -> bool:
    proc = str(win_info.get("process_name") or win_info.get("process") or "").lower()
    title = str(win_info.get("title") or "")
    return proc in _BROWSER_PROCS and bool(re.search(r"(?:^|\s|[-|])YouTube(?:\s|$)", title, re.I))


def _is_youtube_comment_box(ctrl: dict[str, Any] | None, hint: str = "") -> bool:
    parts = [hint]
    if ctrl:
        parts.append(str(ctrl.get("name") or ""))
        parts.append(str(ctrl.get("automation_id") or ""))
    combined = " ".join(p for p in parts if p).lower()
    if "search" in combined and "comment" not in combined:
        return False
    return bool(re.search(r"(?:add\s+a\s+(?:public\s+)?comment|\bcomment\b|contenteditable-root)", combined, re.I))


def _is_youtube_search_bar(ctrl: dict[str, Any] | None, hint: str = "") -> bool:
    if _is_youtube_comment_box(ctrl, hint):
        return False
    parts = [hint]
    if ctrl:
        parts.append(str(ctrl.get("name") or ""))
        parts.append(str(ctrl.get("automation_id") or ""))
    combined = " ".join(p for p in parts if p).lower()
    return bool(re.search(r"\b(?:search_query|search(?:\s+youtube)?|address(?:\s+and\s+search)?\s+bar|omnibox)\b", combined, re.I))


def _is_valid_window(hwnd: int) -> bool:
    if not hwnd:
        return False
    if sys.platform == "win32" and skydive_win32._user32 is not None:
        try:
            if hasattr(skydive_win32._user32, "IsWindow"):
                return bool(skydive_win32._user32.IsWindow(int(hwnd)))
        except Exception:
            return False
    return True


def _get_overlay_captured_hwnd() -> int:
    try:
        from app.services import skydive_overlay_bridge  # type: ignore

        return int(skydive_overlay_bridge.get_captured_hwnd() or 0)
    except ImportError:
        return 0
    except Exception:
        return 0


def _hide_overlay_via_bridge() -> None:
    try:
        from app.services import skydive_overlay_bridge  # type: ignore

        skydive_overlay_bridge.hide_overlay_window(restore_focus=False)
    except ImportError:
        pass
    except Exception as exc:
        logger.debug("Overlay hide bridge skipped: %s", exc)


def _get_window_info_for_hwnd(hwnd: int) -> dict[str, Any]:
    fg = skydive_win32.get_foreground_window_info()
    if int(fg.get("hwnd") or 0) == int(hwnd):
        return fg
    for w in skydive_perception.list_open_windows_sync(limit=24):
        if int(w.get("hwnd") or 0) == int(hwnd):
            return {
                "hwnd": int(hwnd),
                "title": str(w.get("title") or ""),
                "process_name": str(w.get("process") or ""),
                "class_name": "",
                "rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
            }
    return {
        "hwnd": int(hwnd),
        "title": "",
        "process_name": "",
        "class_name": "",
        "rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
    }


def _resolve_target_window(requested_hwnd: int = 0) -> tuple[int, dict[str, Any], str]:
    """Resolve target HWND, rejecting Skydive/Overlay windows cleanly."""
    if requested_hwnd:
        if not _is_valid_window(requested_hwnd):
            return 0, {}, "Target window no longer exists."
        info = _get_window_info_for_hwnd(requested_hwnd)
        if _is_skydive_window(str(info.get("title") or ""), str(info.get("process_name") or "")):
            return 0, info, "Cannot write into Windows Skydive UI or Overlay window."
        return int(requested_hwnd), info, ""

    captured_hwnd = _get_overlay_captured_hwnd()
    if captured_hwnd and _is_valid_window(captured_hwnd):
        info = _get_window_info_for_hwnd(captured_hwnd)
        if not _is_skydive_window(str(info.get("title") or ""), str(info.get("process_name") or "")):
            return captured_hwnd, info, ""

    fg = skydive_win32.get_foreground_window_info()
    fg_hwnd = int(fg.get("hwnd") or 0)
    if fg_hwnd and not _is_skydive_window(str(fg.get("title") or ""), str(fg.get("process_name") or "")):
        return fg_hwnd, fg, ""

    for w in skydive_perception.list_open_windows_sync(limit=16):
        wh = int(w.get("hwnd") or 0)
        if not wh or w.get("minimized"):
            continue
        title = str(w.get("title") or "")
        proc = str(w.get("process") or "")
        if _is_skydive_window(title, proc):
            continue
        return wh, {
            "hwnd": wh,
            "title": title,
            "process_name": proc,
            "class_name": "",
            "rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
        }, ""

    if fg_hwnd and _is_skydive_window(str(fg.get("title") or ""), str(fg.get("process_name") or "")):
        return 0, fg, "Cannot write into Windows Skydive UI or Overlay window."
    return 0, {}, "No target desktop window is available."


def _capture_desktop_png() -> bytes:
    try:
        import mss
        from PIL import Image

        skydive_win32.ensure_thread_dpi()
        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            buf = io.BytesIO()
            img.save(buf, format="PNG", compress_level=1)
            return buf.getvalue()
    except Exception as exc:
        logger.debug("Writer desktop screenshot skipped: %s", exc)
        return b""


def _get_screen_size() -> tuple[int, int]:
    return skydive_perception._get_screen_metrics()


def _denormalize_coord(val: float, span: int) -> int:
    px = int(round((float(val) / 1000.0) * span))
    return max(4, min(max(5, span - 5), px))


def _annotate_fields(target_hwnd: int, controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for ctrl in controls:
        if not ctrl.get("editable") or not ctrl.get("enabled", True):
            continue
        name = str(ctrl.get("name") or ctrl.get("automation_id") or "Text input")
        ctype = str(ctrl.get("control_type") or "edit")
        nx = int(ctrl.get("norm_x") or 0)
        ny = int(ctrl.get("norm_y") or 0)
        fields.append(
            {
                **ctrl,
                "name": name,
                "control_type": ctype,
                "norm_x": nx,
                "norm_y": ny,
                "is_password": bool(ctrl.get("is_password") or is_password_control(ctrl)),
                "field_id": make_field_id(target_hwnd, name, ctype, nx, ny),
            }
        )
    return fields


def capture_target_context(hwnd: int = 0) -> dict[str, Any]:
    """Capture non-Skydive target window metadata, GetGUIThreadInfo focus, and deterministic UIA text_fields."""
    resolved_hwnd, win_info, _err = _resolve_target_window(hwnd)
    if not resolved_hwnd:
        return {
            "target_hwnd": 0,
            "hwnd": 0,
            "title": "",
            "process_name": "",
            "class_name": "",
            "rect": {"left": 0, "top": 0, "right": 0, "bottom": 0},
            "gui_focus": skydive_win32.get_gui_focus_info(0),
            "has_caret": False,
            "text_fields": [],
            "is_whatsapp": False,
            "is_youtube": False,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }

    gui_focus = skydive_win32.get_gui_focus_info(resolved_hwnd)
    controls = skydive_perception.capture_uia_controls_sync(
        max_items=64,
        timeout_sec=0.95,
        foreground_only=True,
        target_hwnd=resolved_hwnd,
    )
    text_fields = _annotate_fields(resolved_hwnd, controls)
    has_caret = bool(
        gui_focus.get("caret_active")
        or gui_focus.get("hwnd_focus")
        or any(f.get("focused") for f in text_fields)
    )
    return {
        "target_hwnd": resolved_hwnd,
        "hwnd": resolved_hwnd,
        "title": str(win_info.get("title") or ""),
        "process_name": str(win_info.get("process_name") or ""),
        "class_name": str(win_info.get("class_name") or ""),
        "rect": dict(win_info.get("rect") or {"left": 0, "top": 0, "right": 0, "bottom": 0}),
        "gui_focus": gui_focus,
        "has_caret": has_caret,
        "text_fields": text_fields,
        "is_whatsapp": _is_whatsapp_context(win_info),
        "is_youtube": _is_youtube_context(win_info),
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }


def _score_field_hint(field: dict[str, Any], hint: str) -> float:
    raw_q = " ".join(str(hint or "").lower().split()).strip()
    if not raw_q:
        return 0.0
    stripped_q = _FIELD_NOISE_SUFFIX_RE.sub("", raw_q).strip() or raw_q
    candidates = [
        " ".join(str(field.get("name") or "").lower().split()).strip(),
        " ".join(str(field.get("automation_id") or "").lower().split()).strip(),
    ]
    best = 0.0
    for cand in candidates:
        if not cand:
            continue
        if cand == raw_q or cand == stripped_q:
            best = max(best, 1.0)
        elif cand.startswith(stripped_q + " ") or cand.endswith(" " + stripped_q):
            best = max(best, 0.92)
        elif len(stripped_q) >= 3 and stripped_q in cand:
            best = max(best, 0.85)
        else:
            q_tokens = [t for t in re.findall(r"[a-z0-9]+", stripped_q) if len(t) >= 2]
            c_tokens = set(re.findall(r"[a-z0-9]+", cand))
            if q_tokens and all(t in c_tokens for t in q_tokens):
                best = max(best, 0.80)
    return best


def _match_uia_field(
    fields: list[dict[str, Any]],
    *,
    field_id: str = "",
    target_hint: str = "",
    norm_x: float | None = None,
    norm_y: float | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Resolve one unique editable UIA field or return status ('ok'|'stale'|'ambiguous'|'not_found')."""
    if field_id:
        exact = [f for f in fields if f.get("field_id") == field_id]
        if len(exact) == 1:
            return exact[0], "ok"
        if len(exact) > 1:
            return None, "ambiguous"
        return None, "stale"

    if norm_x is not None and norm_y is not None:
        nx, ny = float(norm_x), float(norm_y)
        hits = [
            f
            for f in fields
            if abs(nx - float(f.get("norm_x") or 0)) <= 12 and abs(ny - float(f.get("norm_y") or 0)) <= 12
        ]
        if not hits:
            for f in fields:
                bounds = f.get("norm_bounds") or []
                if len(bounds) == 4 and bounds[0] <= nx <= bounds[2] and bounds[1] <= ny <= bounds[3]:
                    hits.append(f)
        if len(hits) == 1:
            return hits[0], "ok"
        if len(hits) > 1:
            return None, "ambiguous"
        if not target_hint:
            return None, "not_found"

    if target_hint:
        scored: list[tuple[float, dict[str, Any]]] = []
        for f in fields:
            sc = _score_field_hint(f, target_hint)
            if sc > 0.0:
                scored.append((sc, f))
        if scored:
            top = max(sc for sc, _ in scored)
            top_hits = [f for sc, f in scored if sc == top]
            if len(top_hits) > 1:
                return None, "ambiguous"
            return top_hits[0], "ok"

    return None, "not_found"


def _handle_whatsapp_write(
    *,
    text: str,
    target_hwnd: int,
    clear_before: bool,
    press_enter: bool,
    confirm_whatsapp: bool,
    require_safety_confirmations: bool,
) -> dict[str, Any]:
    """Enforce WhatsApp draft-first safety gate: verified recipient + compose editor, never blind Enter."""
    wa_controls = skydive_perception.capture_whatsapp_controls_fast_sync(target_hwnd, "submit")
    if not wa_controls:
        wa_controls = skydive_perception.capture_uia_controls_sync(
            max_items=64,
            timeout_sec=0.95,
            action_fields=True,
            foreground_only=True,
            target_hwnd=target_hwnd,
        )

    if actions.possible_viewer(wa_controls):
        return {
            "inserted": False,
            "safety_blocked": True,
            "app": "whatsapp",
            "reason": "WhatsApp media viewer is open. Close it before inserting text.",
        }

    recipient = actions.recipient(wa_controls)
    editor = actions.compose(wa_controls, youtube=False)
    if not recipient or not editor:
        return {
            "inserted": False,
            "safety_blocked": True,
            "app": "whatsapp",
            "reason": "Could not verify the active WhatsApp recipient and compose box. Nothing typed.",
        }

    if is_password_control(editor):
        return {
            "inserted": False,
            "safety_blocked": True,
            "app": "whatsapp",
            "reason": "Password fields are protected.",
        }

    existing_val = editor.get("value")
    if existing_val and not clear_before:
        return {
            "inserted": False,
            "safety_blocked": True,
            "app": "whatsapp",
            "reason": "WhatsApp compose box already contains text; clear it or enable clear_before.",
        }

    screen_w, screen_h = _get_screen_size()
    if not editor.get("focused"):
        px = _denormalize_coord(editor["norm_x"], screen_w)
        py = _denormalize_coord(editor["norm_y"], screen_h)
        skydive_win32.click_mouse(px, py, button="left", clicks=1, duration=0.0)
        time.sleep(0.06)
        fg_now = skydive_win32.get_foreground_window_info()
        if int(fg_now.get("hwnd") or 0) != target_hwnd:
            return {
                "inserted": False,
                "app": "whatsapp",
                "reason": "WhatsApp lost focus before typing.",
            }

    # Never press Enter directly inside WhatsApp compose!
    typed_res = skydive_win32.send_unicode_text(
        text,
        press_enter=False,
        clear_before=clear_before,
        expected_hwnd=target_hwnd,
    )
    if not typed_res.get("typed"):
        return {
            "inserted": False,
            "app": "whatsapp",
            "reason": typed_res.get("warning") or "WhatsApp input interrupted.",
        }

    if confirm_whatsapp or require_safety_confirmations:
        try:
            from app.services import skydive_engine

            skydive_engine.set_pending_whatsapp_draft(
                {
                    "contact": recipient,
                    "recipient": recipient,
                    "message": text,
                    "target": {"name": "whatsapp beta"},
                    "hwnd": target_hwnd,
                    "action": "message",
                    "video": "",
                }
            )
        except Exception as exc:
            logger.debug("Could not store pending WhatsApp draft: %s", exc)
        return {
            "inserted": True,
            "drafted_only": True,
            "requires_confirmation": True,
            "press_enter": False,
            "recipient": recipient,
            "app": "whatsapp",
            "target_hwnd": target_hwnd,
            "method": "whatsapp_draft_gate",
            "summary": f"Drafted WhatsApp message for {recipient} (not sent). Confirm separately to send.",
        }

    if press_enter:
        post_controls = skydive_perception.capture_whatsapp_controls_fast_sync(target_hwnd, "submit") or wa_controls
        post_editor = actions.compose(post_controls, youtube=False) or editor
        send_btn = actions.submit_button(post_controls, post_editor, False)
        if not send_btn:
            return {
                "inserted": True,
                "drafted_only": True,
                "press_enter": False,
                "recipient": recipient,
                "app": "whatsapp",
                "target_hwnd": target_hwnd,
                "method": "whatsapp_draft_gate",
                "summary": f"Typed message for {recipient}, but could not verify Send button.",
            }
        sx = _denormalize_coord(send_btn["norm_x"], screen_w)
        sy = _denormalize_coord(send_btn["norm_y"], screen_h)
        skydive_win32.click_mouse(sx, sy, button="left", clicks=1, duration=0.0)
        return {
            "inserted": True,
            "drafted_only": False,
            "press_enter": False,
            "recipient": recipient,
            "app": "whatsapp",
            "target_hwnd": target_hwnd,
            "method": "whatsapp_verified_send",
            "summary": f"Sent WhatsApp message to {recipient}.",
        }

    return {
        "inserted": True,
        "drafted_only": True,
        "press_enter": False,
        "recipient": recipient,
        "app": "whatsapp",
        "target_hwnd": target_hwnd,
        "method": "whatsapp_draft_gate",
        "summary": f"Inserted draft for {recipient} in WhatsApp.",
    }


def insert_text_anywhere(
    *,
    text: str,
    mode: str = "cursor",
    target_hwnd: int = 0,
    target_hint: str = "",
    field_id: str = "",
    norm_x: float | None = None,
    norm_y: float | None = None,
    clear_before: bool = False,
    press_enter: bool = False,
    hide_overlay_first: bool = True,
    confirm_whatsapp: bool = True,
    require_safety_confirmations: bool = True,
    hide_overlay_cb: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Insert text into focused cursor or targeted visible field across Windows apps with safety gates."""
    payload_text = str(text or "")
    write_mode = str(mode or "cursor").strip().lower()
    if write_mode not in ("cursor", "target_field"):
        return {"inserted": False, "reason": f"Unsupported write mode: {write_mode}"}

    if not payload_text and not clear_before:
        return {"inserted": False, "reason": "Text to insert cannot be empty."}

    # 1. High-risk text gate
    if require_safety_confirmations and has_high_risk_text(payload_text):
        return {
            "inserted": False,
            "safety_blocked": True,
            "reason": "High-risk text detected (credentials, payments, or destructive commands require manual entry).",
        }

    # 2. Target window resolution (rejecting Windows Skydive & Overlay)
    resolved_hwnd, win_info, resolve_err = _resolve_target_window(target_hwnd)
    if not resolved_hwnd:
        is_self = "skydive" in resolve_err.lower() or "overlay" in resolve_err.lower()
        return {
            "inserted": False,
            **({"safety_blocked": True} if is_self else {}),
            "reason": resolve_err or "No target window available.",
        }

    # 3. Overlay hide & focus restore
    if hide_overlay_first:
        if hide_overlay_cb is not None:
            try:
                hide_overlay_cb()
            except Exception as exc:
                logger.debug("hide_overlay_cb failed: %s", exc)
        else:
            _hide_overlay_via_bridge()
        restored = skydive_win32.restore_foreground_window(resolved_hwnd)
        fg_after = skydive_win32.get_foreground_window_info()
        if not restored or int(fg_after.get("hwnd") or 0) != resolved_hwnd:
            return {
                "inserted": False,
                "target_hwnd": resolved_hwnd,
                "reason": "Could not restore focus to the target window. Nothing typed.",
            }
        win_info = fg_after
    else:
        fg_now = skydive_win32.get_foreground_window_info()
        if int(fg_now.get("hwnd") or 0) != resolved_hwnd:
            restored = skydive_win32.restore_foreground_window(resolved_hwnd)
            fg_after = skydive_win32.get_foreground_window_info()
            if not restored or int(fg_after.get("hwnd") or 0) != resolved_hwnd:
                return {
                    "inserted": False,
                    "target_hwnd": resolved_hwnd,
                    "reason": "Target window is not focused and could not be activated. Nothing typed.",
                }
            win_info = fg_after
        else:
            win_info = fg_now

    target_title = str(win_info.get("title") or "")
    target_proc = str(win_info.get("process_name") or "").lower()
    if _is_skydive_window(target_title, target_proc):
        return {
            "inserted": False,
            "safety_blocked": True,
            "reason": "Cannot write into Windows Skydive UI or Overlay window.",
        }

    # 4a. WhatsApp protected app gate
    if _is_whatsapp_context(win_info):
        return _handle_whatsapp_write(
            text=payload_text,
            target_hwnd=resolved_hwnd,
            clear_before=clear_before,
            press_enter=press_enter,
            confirm_whatsapp=confirm_whatsapp,
            require_safety_confirmations=require_safety_confirmations,
        )

    # Scan live UIA controls for safety (password protection / YouTube gates / target_field lookup)
    is_youtube = _is_youtube_context(win_info)
    uia_controls = skydive_perception.capture_uia_controls_sync(
        max_items=64,
        timeout_sec=0.95,
        foreground_only=True,
        action_fields=is_youtube,
        target_hwnd=resolved_hwnd,
    )
    editable_fields = _annotate_fields(resolved_hwnd, uia_controls)
    focused_ctrls = [c for c in uia_controls if c.get("focused")]

    # 4b. Password field protection (hint + focused controls)
    if any(is_password_control(c) for c in focused_ctrls) or is_password_control(None, target_hint):
        return {
            "inserted": False,
            "safety_blocked": True,
            "reason": "Password and credential fields are protected; please enter sensitive input directly.",
        }

    if write_mode == "cursor":
        if is_youtube:
            focused_edit = next((c for c in focused_ctrls if c.get("editable")), None)
            if focused_edit is not None and _is_youtube_comment_box(focused_edit, target_hint):
                return {
                    "inserted": False,
                    "safety_blocked": True,
                    "requires_confirmation": True,
                    "app": "youtube",
                    "reason": "YouTube comments require draft-first confirmation. Use the YouTube comment command and confirm separately.",
                }
            if focused_edit is None and "comment" in target_hint.lower():
                return {
                    "inserted": False,
                    "safety_blocked": True,
                    "requires_confirmation": True,
                    "app": "youtube",
                    "reason": "YouTube comments require draft-first confirmation.",
                }

        typed_res = skydive_win32.send_unicode_text(
            payload_text,
            press_enter=press_enter,
            clear_before=clear_before,
            expected_hwnd=resolved_hwnd,
        )
        if not typed_res.get("typed"):
            return {
                "inserted": False,
                "mode": "cursor",
                "target_hwnd": resolved_hwnd,
                "target_title": target_title,
                "process_name": target_proc,
                "reason": typed_res.get("warning") or "Text insertion was interrupted or blocked.",
            }
        return {
            "inserted": True,
            "mode": "cursor",
            "target_hwnd": resolved_hwnd,
            "target_title": target_title,
            "process_name": target_proc,
            "method": typed_res.get("method", "unicode_sendinput"),
            "length": typed_res.get("length", len(payload_text)),
            "press_enter": bool(press_enter),
            "summary": f"Inserted {len(payload_text)} characters at cursor in {target_title or target_proc or 'active window'}.",
        }

    # 5. mode == "target_field"
    matched_field, match_status = _match_uia_field(
        editable_fields,
        field_id=field_id,
        target_hint=target_hint,
        norm_x=norm_x,
        norm_y=norm_y,
    )
    matched_source = "uia"

    if match_status == "stale":
        return {
            "inserted": False,
            "stale": True,
            "target_hwnd": resolved_hwnd,
            "reason": "Target field no longer matches live UI (page scrolled or changed). Re-capture fields and retry.",
        }
    if match_status == "ambiguous":
        return {
            "inserted": False,
            "ambiguous": True,
            "target_hwnd": resolved_hwnd,
            "reason": f"Multiple visible fields matched '{target_hint or 'coordinates'}'. Choose a specific field.",
        }

    screen_w, screen_h = _get_screen_size()

    if matched_field is None:
        # RapidOCR fallback ONLY when UIA is sparse and target_hint is supplied (and no explicit field_id)
        if target_hint and (len(uia_controls) < 28 or not editable_fields):
            png_bytes = _capture_desktop_png()
            if png_bytes:
                ocr_boxes = skydive_grounding._run_selective_ocr_boxes(
                    png_bytes,
                    screen_w,
                    screen_h,
                    fg_rect=win_info.get("rect") if isinstance(win_info.get("rect"), dict) else None,
                    max_boxes=40,
                )
                ocr_hit = skydive_grounding.choose_screen_target(ocr_boxes, target_hint)
                if ocr_hit and ocr_hit.get("ambiguous"):
                    return {
                        "inserted": False,
                        "ambiguous": True,
                        "target_hwnd": resolved_hwnd,
                        "reason": f"Multiple OCR labels matched '{target_hint}'. Be more specific.",
                    }
                if ocr_hit:
                    matched_field = {
                        "name": str(ocr_hit.get("name") or target_hint),
                        "control_type": "ocr_text",
                        "norm_x": int(ocr_hit.get("norm_x") or 0),
                        "norm_y": int(ocr_hit.get("norm_y") or 0),
                        "focused": False,
                        "editable": True,
                        "is_password": False,
                        "field_id": "",
                    }
                    matched_source = "rapidocr"

    if matched_field is None:
        return {
            "inserted": False,
            "target_hwnd": resolved_hwnd,
            "reason": f"Could not find target field '{target_hint or field_id or 'specified coordinates'}'.",
        }

    # Password field protection on matched field
    if is_password_control(matched_field, target_hint):
        return {
            "inserted": False,
            "safety_blocked": True,
            "target_hwnd": resolved_hwnd,
            "reason": "Password and credential fields are protected; please type directly in the app.",
        }

    # YouTube comment vs search bar gate on matched field
    if is_youtube and _is_youtube_comment_box(matched_field, target_hint) and not _is_youtube_search_bar(matched_field, target_hint):
        return {
            "inserted": False,
            "safety_blocked": True,
            "requires_confirmation": True,
            "app": "youtube",
            "target_hwnd": resolved_hwnd,
            "reason": "YouTube comments require draft-first confirmation. Use the YouTube comment command and confirm separately.",
        }

    # Click target field center and verify focus/caret
    if not matched_field.get("focused") or matched_source == "rapidocr":
        px = _denormalize_coord(matched_field["norm_x"], screen_w)
        py = _denormalize_coord(matched_field["norm_y"], screen_h)
        skydive_win32.click_mouse(px, py, button="left", clicks=1, duration=0.0)
        time.sleep(0.07)

        fg_check = skydive_win32.get_foreground_window_info()
        if int(fg_check.get("hwnd") or 0) != resolved_hwnd:
            return {
                "inserted": False,
                "target_hwnd": resolved_hwnd,
                "reason": "Target window lost focus after clicking field. Nothing typed.",
            }

        if matched_source == "rapidocr":
            gui_focus = skydive_win32.get_gui_focus_info(resolved_hwnd)
            post_uia = skydive_perception.capture_uia_controls_sync(
                max_items=16,
                timeout_sec=0.45,
                foreground_only=True,
                target_hwnd=resolved_hwnd,
            )
            post_focused = [c for c in post_uia if c.get("focused")]
            if any(is_password_control(c) for c in post_focused):
                return {
                    "inserted": False,
                    "safety_blocked": True,
                    "target_hwnd": resolved_hwnd,
                    "reason": "Password field focused after click; insertion blocked.",
                }
            has_editable_focus = bool(
                gui_focus.get("caret_active")
                or gui_focus.get("hwnd_focus")
                or any(c.get("editable") for c in post_focused)
            )
            if not has_editable_focus:
                return {
                    "inserted": False,
                    "target_hwnd": resolved_hwnd,
                    "reason": "Clicked RapidOCR target, but no active text cursor or editable control gained focus.",
                }

    typed_res = skydive_win32.send_unicode_text(
        payload_text,
        press_enter=press_enter,
        clear_before=clear_before,
        expected_hwnd=resolved_hwnd,
    )
    if not typed_res.get("typed"):
        return {
            "inserted": False,
            "mode": "target_field",
            "target_hwnd": resolved_hwnd,
            "target_title": target_title,
            "process_name": target_proc,
            "field_id": matched_field.get("field_id", ""),
            "field_name": matched_field.get("name", ""),
            "source": matched_source,
            "reason": typed_res.get("warning") or "Text insertion was interrupted or blocked.",
        }

    return {
        "inserted": True,
        "mode": "target_field",
        "target_hwnd": resolved_hwnd,
        "target_title": target_title,
        "process_name": target_proc,
        "field_id": matched_field.get("field_id", ""),
        "field_name": matched_field.get("name", ""),
        "source": matched_source,
        "method": typed_res.get("method", "unicode_sendinput"),
        "length": typed_res.get("length", len(payload_text)),
        "press_enter": bool(press_enter),
        "summary": f"Inserted {len(payload_text)} characters into '{matched_field.get('name', 'field')}' ({matched_source}).",
    }
