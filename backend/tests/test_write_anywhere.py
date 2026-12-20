"""Tests for Win32 focus/clipboard hardening, Write-Anywhere insertion, safety gates, and provider routing."""

from __future__ import annotations

import asyncio
import ctypes
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from app.services import (
    skydive_engine as engine,
    skydive_grounding as grounding,
    skydive_os_skills as os_skills,
    skydive_perception as perception,
    skydive_win32 as win32,
    skydive_writer as writer,
)


def _uia_item(
    name: str,
    role: str = "edit",
    x: int = 500,
    y: int = 500,
    *,
    focused: bool = False,
    editable: bool | None = None,
    is_password: bool = False,
    automation_id: str = "",
    value: str | None = None,
    bounds: list[int] | None = None,
) -> dict:
    if editable is None:
        editable = role in ("edit", "combobox", "document")
    row = {
        "name": name,
        "control_type": role,
        "source": "foreground",
        "norm_x": x,
        "norm_y": y,
        "norm_bounds": bounds or [max(0, x - 60), max(0, y - 15), min(999, x + 60), min(999, y + 15)],
        "focused": focused,
        "enabled": True,
        "editable": editable,
        "is_password": is_password,
        "automation_id": automation_id,
    }
    if value is not None:
        row["value"] = value
    return row


# ---------------------------------------------------------------------------
# Win32 Hardening: GetGUIThreadInfo, focus restore, UIPI, clipboard safety
# ---------------------------------------------------------------------------


def test_get_gui_focus_info_and_window_focus_fallback_no_nameerror(monkeypatch):
    fake_user32 = Mock()
    fake_user32.GetForegroundWindow.return_value = 101
    fake_user32.GetWindowThreadProcessId.return_value = 555

    def fake_get_gui(tid, ptr):
        assert tid == 555
        gti = ctypes.cast(ptr, ctypes.POINTER(win32._GUITHREADINFO)).contents
        gti.flags = 0x0001  # GUI_CARETBLINKING
        gti.hwndActive = 101
        gti.hwndFocus = 202
        gti.hwndCaret = 303
        gti.rcCaret.left = 10
        gti.rcCaret.top = 20
        gti.rcCaret.right = 12
        gti.rcCaret.bottom = 38
        return 1

    fake_user32.GetGUIThreadInfo.side_effect = fake_get_gui
    monkeypatch.setattr(win32, "_user32", fake_user32)

    info = win32.get_gui_focus_info(101)
    assert info["hwnd"] == 101
    assert info["hwnd_focus"] == 202
    assert info["hwnd_caret"] == 303
    assert info["caret_active"] is True
    assert info["caret_rect"] == {"left": 10, "top": 20, "right": 12, "bottom": 38}

    # Verify window_show_command("focus", hwnd) ALT pulse uses _make_vk_input cleanly (no _kb_input NameError)
    fake_user32.IsIconic.return_value = 1
    fake_user32.IsWindow.return_value = 1
    fake_user32.SetForegroundWindow.side_effect = [0, 1]
    fake_user32.GetForegroundWindow.side_effect = [99, 101, 101]
    fake_user32.AttachThreadInput.return_value = 0
    monkeypatch.setattr(win32, "_send_inputs", Mock(return_value=2))
    monkeypatch.setattr(win32, "_make_vk_input", lambda vk, *, key_up=False, extended=None: (vk, key_up))
    assert win32.restore_foreground_window(101, timeout_sec=0.1) is True
    fake_user32.ShowWindow.assert_called_with(101, 9)


def test_send_unicode_text_uipi_blocked_reports_typed_false(monkeypatch):
    fake_user32 = Mock()
    fake_user32.GetForegroundWindow.return_value = 77
    monkeypatch.setattr(win32, "_user32", fake_user32)
    monkeypatch.setattr(win32, "get_foreground_window_info", lambda: {"hwnd": 77, "process_name": "regedit.exe"})
    monkeypatch.setattr(win32, "_clipboard_text_only_safe", lambda: False)
    monkeypatch.setattr(win32, "_send_inputs", lambda _batch: 0)

    res = win32.send_unicode_text("hello", expected_hwnd=77)
    assert res["typed"] is False
    assert "privilege boundary" in res["warning"].lower() or "uipi" in res["warning"].lower()


def test_send_unicode_text_focus_change_mid_type_aborts(monkeypatch):
    fake_user32 = Mock()
    fg_seq = iter([100, 100, 100, 200, 200])
    fake_user32.GetForegroundWindow.side_effect = lambda: next(fg_seq, 200)
    monkeypatch.setattr(win32, "_user32", fake_user32)
    monkeypatch.setattr(win32, "get_foreground_window_info", lambda: {"hwnd": 100, "process_name": "notepad.exe"})
    monkeypatch.setattr(win32, "_clipboard_text_only_safe", lambda: False)
    monkeypatch.setattr(win32, "_send_inputs", lambda _batch: 1)

    res = win32.send_unicode_text("abcdef", expected_hwnd=100)
    assert res["typed"] is False
    assert "focus changed" in res["warning"].lower()


def test_clipboard_restoration_empty_clearing_and_non_text_preservation(monkeypatch):
    # Case 1: Existing text clipboard is restored cleanly (including CRLF readback normalization)
    clip_state = {"text": "original\r\nclipboard", "formats": 1, "unicode": True, "cleared": False}
    fake_user32 = Mock()
    fake_user32.GetForegroundWindow.return_value = 50
    fake_user32.CountClipboardFormats.side_effect = lambda: clip_state["formats"]
    fake_user32.IsClipboardFormatAvailable.side_effect = lambda fmt: clip_state["unicode"] and fmt in (1, 13)
    fake_user32.OpenClipboard.return_value = 1
    fake_user32.EmptyClipboard.side_effect = lambda: clip_state.update({"text": "", "formats": 0, "cleared": True}) or 1
    fake_user32.CloseClipboard.return_value = 1
    fake_user32.MapVirtualKeyW.return_value = 0

    monkeypatch.setattr(win32, "_user32", fake_user32)
    monkeypatch.setattr(win32, "get_foreground_window_info", lambda: {"hwnd": 50, "process_name": "notepad.exe"})
    monkeypatch.setattr(win32, "send_hotkey", Mock(return_value=True))
    monkeypatch.setattr(win32, "_send_inputs", lambda _b: 1)

    def fake_copy(val):
        # Simulate Windows converting \n -> \r\n on clipboard readback without doubling existing \r\n
        clip_state["text"] = val.replace("\r\n", "\n").replace("\n", "\r\n")
        clip_state["formats"] = 1

    monkeypatch.setattr(win32.pyperclip, "copy", fake_copy)
    monkeypatch.setattr(win32.pyperclip, "paste", lambda: clip_state["text"])

    long_msg = "Hello\nThis is a twenty-four+ char message."
    res1 = win32.send_unicode_text(long_msg, expected_hwnd=50)
    assert res1["typed"] is True
    assert res1["method"] == "clipboard_paste_preserved"
    assert clip_state["text"] == "original\r\nclipboard"

    # Case 2: Empty clipboard before paste -> cleared on finish
    clip_state.update({"text": "", "formats": 0, "unicode": False, "cleared": False})
    res2 = win32.send_unicode_text(long_msg, expected_hwnd=50)
    assert res2["typed"] is True
    assert res2["method"] == "clipboard_paste_preserved"
    assert clip_state["cleared"] is True

    # Case 3: Non-text clipboard (e.g. screenshot/files) even for >280 chars multiline -> NEVER clobbered
    clip_state.update({"text": "", "formats": 2, "unicode": False, "cleared": False})
    very_long = ("A" * 160) + "\n" + ("B" * 160)
    sent_chars = []
    monkeypatch.setattr(win32, "_send_inputs", lambda batch: sent_chars.append(batch) or 1)
    res3 = win32.send_unicode_text(very_long, expected_hwnd=50)
    assert res3["typed"] is True
    assert res3["method"] == "unicode_sendinput"
    assert len(sent_chars) > 0
    assert clip_state["formats"] == 2

    # Case 4: Terminal process -> never uses clipboard paste
    clip_state.update({"text": "keep", "formats": 1, "unicode": True})
    monkeypatch.setattr(win32, "get_foreground_window_info", lambda: {"hwnd": 50, "process_name": "windowsterminal.exe"})
    res4 = win32.send_unicode_text(long_msg, expected_hwnd=50)
    assert res4["typed"] is True
    assert res4["method"] == "unicode_sendinput"
    assert clip_state["text"] == "keep"


# ---------------------------------------------------------------------------
# Write-Anywhere Service: Cursor & Targeted Field Modes + Safety Gates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "proc,title",
    [
        ("notepad.exe", "Untitled - Notepad"),
        ("code.exe", "app.py - Visual Studio Code"),
        ("windowsterminal.exe", "Windows PowerShell"),
    ],
)
def test_cursor_insertion_across_notepad_vscode_and_terminal(monkeypatch, proc, title):
    fg = {"hwnd": 701, "title": title, "process_name": proc, "rect": {"left": 0, "top": 0, "right": 1200, "bottom": 800}}
    hidden = []

    monkeypatch.setattr(writer, "_is_valid_window", lambda hwnd: hwnd == 701)
    monkeypatch.setattr(writer.skydive_win32, "get_foreground_window_info", lambda: fg)
    monkeypatch.setattr(writer.skydive_win32, "restore_foreground_window", lambda hwnd, timeout_sec=0.6: hwnd == 701)
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [])
    monkeypatch.setattr(writer.skydive_win32, "send_unicode_text", Mock(return_value={"typed": True, "method": "unicode_sendinput", "length": 11}))

    res = writer.insert_text_anywhere(
        text="hello world",
        mode="cursor",
        target_hwnd=701,
        hide_overlay_first=True,
        hide_overlay_cb=lambda: hidden.append(True),
    )
    assert res["inserted"] is True
    assert res["process_name"] == proc
    assert hidden == [True]
    writer.skydive_win32.send_unicode_text.assert_called_once()


def test_self_protection_rejects_skydive_and_overlay_windows(monkeypatch):
    assert os_skills._is_veritas_ui_window("Windows Skydive", "python.exe") is True
    assert os_skills._is_veritas_ui_window("Windows Skydive Overlay", "python.exe") is True
    assert engine._is_veritas_browser_window("Windows Skydive", "python.exe") is True
    assert engine._is_veritas_browser_window("Windows Skydive Overlay", "python.exe") is True
    assert engine._is_veritas_browser_window("Windows Skydive", "code.exe") is False

    for title in ("Windows Skydive", "Windows Skydive Overlay"):
        monkeypatch.setattr(writer, "_is_valid_window", lambda _h: True)
        monkeypatch.setattr(
            writer.skydive_win32,
            "get_foreground_window_info",
            lambda t=title: {"hwnd": 99, "title": t, "process_name": "python.exe"},
        )
        res = writer.insert_text_anywhere(text="hello", mode="cursor", target_hwnd=99, hide_overlay_first=False)
        assert res["inserted"] is False
        assert res["safety_blocked"] is True


def test_targeted_field_uia_deterministic_id_stale_and_ambiguous(monkeypatch):
    fg = {"hwnd": 310, "title": "Profile Form - Edge", "process_name": "msedge.exe", "rect": {"left": 0, "top": 0, "right": 1920, "bottom": 1080}}
    subject = _uia_item("Subject", "edit", 450, 220, focused=False)
    notes = _uia_item("Notes", "edit", 450, 420, focused=False)

    monkeypatch.setattr(writer, "_is_valid_window", lambda h: h == 310)
    monkeypatch.setattr(writer.skydive_win32, "get_foreground_window_info", lambda: fg)
    monkeypatch.setattr(writer.skydive_win32, "restore_foreground_window", lambda h, timeout_sec=0.6: True)
    monkeypatch.setattr(writer.skydive_win32, "get_gui_focus_info", lambda _h=0: {"caret_active": True, "hwnd_focus": 311})
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [subject, notes])
    monkeypatch.setattr(writer.skydive_perception, "_get_screen_metrics", lambda: (1920, 1080))
    click_mock = Mock()
    type_mock = Mock(return_value={"typed": True, "method": "unicode_sendinput", "length": 8})
    monkeypatch.setattr(writer.skydive_win32, "click_mouse", click_mock)
    monkeypatch.setattr(writer.skydive_win32, "send_unicode_text", type_mock)

    ctx = writer.capture_target_context(310)
    assert len(ctx["text_fields"]) == 2
    subj_id = ctx["text_fields"][0]["field_id"]
    assert subj_id.startswith("fld_")

    # Exact field_id match works and prioritizes UIA over RapidOCR
    with patch.object(grounding, "_run_selective_ocr_boxes", side_effect=AssertionError("UIA should precede OCR")):
        res = writer.insert_text_anywhere(
            text="Quarterly update",
            mode="target_field",
            target_hwnd=310,
            field_id=subj_id,
            hide_overlay_first=False,
        )
    assert res["inserted"] is True
    assert res["source"] == "uia"
    assert res["field_id"] == subj_id
    click_mock.assert_called_once()
    type_mock.assert_called_once()

    # Stale field_id after scroll/layout change must be rejected
    moved_subject = _uia_item("Subject", "edit", 450, 360, focused=False)
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [moved_subject])
    click_mock.reset_mock()
    type_mock.reset_mock()
    stale_res = writer.insert_text_anywhere(
        text="Quarterly update",
        mode="target_field",
        target_hwnd=310,
        field_id=subj_id,
        hide_overlay_first=False,
    )
    assert stale_res["inserted"] is False
    assert stale_res.get("stale") is True
    click_mock.assert_not_called()
    type_mock.assert_not_called()

    # Ambiguous target_hint rejects instead of clicking blindly
    dup1 = _uia_item("Email", "edit", 450, 200)
    dup2 = _uia_item("Email", "edit", 450, 320)
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [dup1, dup2])
    ambig_res = writer.insert_text_anywhere(
        text="a@example.com",
        mode="target_field",
        target_hwnd=310,
        target_hint="Email",
        hide_overlay_first=False,
    )
    assert ambig_res["inserted"] is False
    assert ambig_res.get("ambiguous") is True
    click_mock.assert_not_called()
    type_mock.assert_not_called()


def test_targeted_field_rapidocr_requires_gui_focus_after_click(monkeypatch):
    fg = {"hwnd": 410, "title": "Electron App", "process_name": "app.exe", "rect": {"left": 0, "top": 0, "right": 1000, "bottom": 1000}}
    monkeypatch.setattr(writer, "_is_valid_window", lambda h: h == 410)
    monkeypatch.setattr(writer.skydive_win32, "get_foreground_window_info", lambda: fg)
    monkeypatch.setattr(writer.skydive_win32, "restore_foreground_window", lambda h, timeout_sec=0.6: True)
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [])
    monkeypatch.setattr(writer.skydive_perception, "_get_screen_metrics", lambda: (1000, 1000))
    monkeypatch.setattr(writer, "_capture_desktop_png", lambda: b"fake-png")
    monkeypatch.setattr(
        grounding,
        "_run_selective_ocr_boxes",
        lambda *a, **k: [{"name": "Search docs", "control_type": "ocr_text", "source": "rapidocr", "norm_x": 300, "norm_y": 150, "score": 0.96}],
    )
    click_mock = Mock()
    type_mock = Mock(return_value={"typed": True, "method": "unicode_sendinput", "length": 4})
    monkeypatch.setattr(writer.skydive_win32, "click_mouse", click_mock)
    monkeypatch.setattr(writer.skydive_win32, "send_unicode_text", type_mock)

    # First: no caret/focus after OCR click -> REFUSE insertion
    monkeypatch.setattr(writer.skydive_win32, "get_gui_focus_info", lambda _h=0: {"caret_active": False, "hwnd_focus": 0})
    bad_res = writer.insert_text_anywhere(
        text="test",
        mode="target_field",
        target_hwnd=410,
        target_hint="Search docs",
        hide_overlay_first=False,
    )
    assert bad_res["inserted"] is False
    click_mock.assert_called_once()
    type_mock.assert_not_called()

    # Second: caret becomes active after OCR click -> ALLOW insertion
    click_mock.reset_mock()
    monkeypatch.setattr(writer.skydive_win32, "get_gui_focus_info", lambda _h=0: {"caret_active": True, "hwnd_focus": 411})
    ok_res = writer.insert_text_anywhere(
        text="test",
        mode="target_field",
        target_hwnd=410,
        target_hint="Search docs",
        hide_overlay_first=False,
    )
    assert ok_res["inserted"] is True
    assert ok_res["source"] == "rapidocr"
    type_mock.assert_called_once()


def test_password_field_and_high_risk_text_rejected(monkeypatch):
    fg = {"hwnd": 510, "title": "Sign in", "process_name": "chrome.exe", "rect": {"left": 0, "top": 0, "right": 1000, "bottom": 1000}}
    monkeypatch.setattr(writer, "_is_valid_window", lambda h: h == 510)
    monkeypatch.setattr(writer.skydive_win32, "get_foreground_window_info", lambda: fg)
    monkeypatch.setattr(writer.skydive_win32, "restore_foreground_window", lambda h, timeout_sec=0.6: True)
    type_mock = Mock()
    monkeypatch.setattr(writer.skydive_win32, "send_unicode_text", type_mock)

    # High-risk text gate
    hr_res = writer.insert_text_anywhere(text="rm -rf /tmp/data", mode="cursor", target_hwnd=510, hide_overlay_first=False)
    assert hr_res["inserted"] is False
    assert hr_res["safety_blocked"] is True
    type_mock.assert_not_called()

    # UIA IsPasswordPropertyId (30019) in cursor mode
    pw_ctrl = _uia_item("Pass", "edit", 500, 500, focused=True, is_password=True)
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [pw_ctrl])
    pw_res = writer.insert_text_anywhere(text="hello123", mode="cursor", target_hwnd=510, hide_overlay_first=False)
    assert pw_res["inserted"] is False
    assert pw_res["safety_blocked"] is True
    type_mock.assert_not_called()

    # Password label in target_field mode
    pw_named = _uia_item("Enter PIN", "edit", 500, 550, focused=False, is_password=False)
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [pw_named])
    pin_res = writer.insert_text_anywhere(text="1234", mode="target_field", target_hwnd=510, target_hint="Enter PIN", hide_overlay_first=False)
    assert pin_res["inserted"] is False
    assert pin_res["safety_blocked"] is True
    type_mock.assert_not_called()


def test_whatsapp_and_youtube_safety_gates_preserved(monkeypatch):
    engine.clear_pending_whatsapp_draft()
    type_mock = Mock(return_value={"typed": True, "method": "unicode_sendinput", "length": 5})
    click_mock = Mock()
    monkeypatch.setattr(writer.skydive_win32, "send_unicode_text", type_mock)
    monkeypatch.setattr(writer.skydive_win32, "click_mouse", click_mock)
    monkeypatch.setattr(writer.skydive_win32, "press_key", Mock())
    monkeypatch.setattr(writer.skydive_win32, "restore_foreground_window", lambda h, timeout_sec=0.6: True)
    monkeypatch.setattr(writer.skydive_perception, "_get_screen_metrics", lambda: (1000, 1000))

    # 1. WhatsApp without verified recipient/compose -> blocked
    wa_fg = {"hwnd": 610, "title": "WhatsApp Beta", "process_name": "WhatsApp.exe", "rect": {"left": 0, "top": 0, "right": 1000, "bottom": 1000}}
    monkeypatch.setattr(writer, "_is_valid_window", lambda h: h in (610, 620))
    monkeypatch.setattr(writer.skydive_win32, "get_foreground_window_info", lambda: wa_fg)
    monkeypatch.setattr(writer.skydive_perception, "capture_whatsapp_controls_fast_sync", lambda *a, **k: [])
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [])
    blocked_wa = writer.insert_text_anywhere(text="Hello", mode="cursor", target_hwnd=610, press_enter=True, hide_overlay_first=False)
    assert blocked_wa["inserted"] is False
    assert blocked_wa["safety_blocked"] is True
    type_mock.assert_not_called()

    # 2. WhatsApp with verified recipient + compose -> draft-first, press_enter=False, pending draft created
    wa_controls = [
        _uia_item("Contact info Alex Chen", "button", 450, 80, editable=False),
        _uia_item("Type a message to Alex Chen", "edit", 500, 900, focused=True, value=""),
        _uia_item("Send", "button", 880, 900, editable=False),
    ]
    monkeypatch.setattr(writer.skydive_perception, "capture_whatsapp_controls_fast_sync", lambda *a, **k: wa_controls)
    drafted_wa = writer.insert_text_anywhere(
        text="Hello",
        mode="cursor",
        target_hwnd=610,
        press_enter=True,
        confirm_whatsapp=True,
        hide_overlay_first=False,
    )
    assert drafted_wa["inserted"] is True
    assert drafted_wa["drafted_only"] is True
    assert drafted_wa["requires_confirmation"] is True
    assert drafted_wa["press_enter"] is False
    assert type_mock.call_args.kwargs["press_enter"] is False
    click_mock.assert_not_called()
    assert engine.get_pending_whatsapp_draft()["recipient"] == "Alex Chen"
    engine.clear_pending_whatsapp_draft()

    # 3. YouTube comment box blocked, while YouTube search bar allowed
    yt_fg = {"hwnd": 620, "title": "Python Tutorial - YouTube", "process_name": "chrome.exe", "rect": {"left": 0, "top": 0, "right": 1000, "bottom": 1000}}
    monkeypatch.setattr(writer.skydive_win32, "get_foreground_window_info", lambda: yt_fg)
    yt_comment = _uia_item("Add a comment…", "edit", 450, 620, focused=True, value="")
    yt_search = _uia_item("Search", "edit", 450, 120, focused=False, automation_id="search_query", value="")
    monkeypatch.setattr(writer.skydive_perception, "capture_uia_controls_sync", lambda *a, **k: [yt_comment, yt_search])

    type_mock.reset_mock()
    click_mock.reset_mock()
    yt_blocked = writer.insert_text_anywhere(text="Nice video!", mode="cursor", target_hwnd=620, hide_overlay_first=False)
    assert yt_blocked["inserted"] is False
    assert yt_blocked["safety_blocked"] is True
    type_mock.assert_not_called()

    yt_allowed = writer.insert_text_anywhere(
        text="lofi beats",
        mode="target_field",
        target_hwnd=620,
        target_hint="Search",
        press_enter=True,
        hide_overlay_first=False,
    )
    assert yt_allowed["inserted"] is True
    assert yt_allowed["field_name"] == "Search"
    type_mock.assert_called_once()


# ---------------------------------------------------------------------------
# Engine Integration: Narrowed literal regex, IDE/Terminal direct_type, Providers
# ---------------------------------------------------------------------------


def test_engine_narrows_unquoted_write_and_supports_targeted_field_phrases(monkeypatch):
    engine.clear_pending_whatsapp_draft()
    monkeypatch.setattr(
        engine.skydive_win32,
        "get_foreground_window_info",
        lambda: {"hwnd": 11, "title": "Untitled - Notepad", "process_name": "notepad.exe"},
    )
    # Unquoted generative compose prompts must NOT route to literal direct_type or open_and_type
    for generative in (
        "write a thank you email to Sarah in Notepad",
        "write me a summary of this document",
        "compose an email to my manager",
        "draft a reply to Alex",
        "open Notepad and write a thank you note",
    ):
        assert engine._parse_fast_path_intent(generative) is None, f"Should not fast-type: {generative}"

    # Quoted / literal commands still parse cleanly
    p_lit = engine._parse_fast_path_intent('write "Meeting in room 5"')
    assert p_lit == {"kind": "direct_type", "text": "Meeting in room 5", "press_enter": False}

    p_colon = engine._parse_fast_path_intent("write: hello world")
    assert p_colon == {"kind": "direct_type", "text": "hello world", "press_enter": False}

    p_field = engine._parse_fast_path_intent('write "quarterly report" into Subject field in Outlook')
    assert p_field == {
        "kind": "target_field_write",
        "text": "quarterly report",
        "field_hint": "Subject field",
        "app_hint": "Outlook",
        "press_enter": False,
    }

    # WhatsApp social routes remain ahead of generic typing
    p_wa = engine._parse_fast_path_intent("Write Hello there in the chat with Sam Reed on WhatsApp")
    assert p_wa is not None and p_wa["kind"] == "whatsapp_send"


def test_engine_direct_type_works_in_vscode_and_terminal_via_gui_focus(monkeypatch):
    monkeypatch.setattr(engine.settings, "gemini_api_key", "")
    monkeypatch.setattr(engine.settings, "openai_api_key", "")
    monkeypatch.setattr(engine, "capture_uia_controls_sync", lambda *a, **k: [])
    monkeypatch.setattr(engine, "capture_desktop_frame", Mock(return_value=SimpleNamespace(png_bytes=b"", sha256="")))
    monkeypatch.setattr(engine, "_persist_skydive_step_record", Mock(return_value={}))
    monkeypatch.setattr(
        engine.skydive_win32,
        "get_foreground_window_info",
        lambda: {"hwnd": 808, "title": "", "process_name": "code.exe"},
    )
    monkeypatch.setattr(
        engine.skydive_win32,
        "get_gui_focus_info",
        lambda _h=0: {"hwnd": 808, "caret_active": True, "hwnd_focus": 809},
    )
    type_mock = Mock(return_value={"typed": True, "method": "unicode_sendinput", "length": 11})
    monkeypatch.setattr(engine.skydive_win32, "send_unicode_text", type_mock)

    async def no_sleep(*_a):
        return False

    monkeypatch.setattr(engine, "_async_abortable_sleep", no_sleep)

    res = asyncio.run(
        engine._try_fast_path_v2(
            "s1",
            engine.ActiveSessionRuntime("s1", None),
            goal='write "print(123)"',
            mode="act",
            screen_w=1920,
            screen_h=1080,
            verify_against_vault=False,
            require_safety_confirmations=True,
            show_overlay=False,
        )
    )
    assert res is not None
    assert res["step_count"] == 1
    type_mock.assert_called_once()


def test_engine_provider_isolation_ollama_only_and_zero_key_openai_compat(monkeypatch):
    # Strict ai_provider == "ollama" must NOT fall back to Gemini or OpenAI-compat
    monkeypatch.setattr(engine.settings, "ai_provider", "ollama", raising=False)
    monkeypatch.setattr(engine.settings, "gemini_api_key", "fake-gemini-key")
    monkeypatch.setattr(engine.settings, "openai_api_key", "fake-openai-key")
    monkeypatch.setattr(
        engine,
        "probe_local_ollama",
        lambda: {"available": False, "base_url": "http://127.0.0.1:11434", "vision_models": [], "chat_models": []},
    )
    with pytest.raises(RuntimeError, match="AI_PROVIDER=ollama"):
        engine._generate_computer_use_step_sync([], "", "fast", latest_png_bytes=b"img", goal="click ok")

    # Zero-key OPENAI_BASE_URL is accepted when ai_provider == "openai_compat"
    monkeypatch.setattr(engine.settings, "ai_provider", "openai_compat", raising=False)
    monkeypatch.setattr(engine.settings, "openai_api_key", "")
    monkeypatch.setattr(engine.settings, "openai_base_url", "http://127.0.0.1:1234/v1", raising=False)
    monkeypatch.setattr(engine, "get_primary_screen_size", lambda: (1920, 1080))
    monkeypatch.setattr(
        grounding,
        "collect_grounded_screen_elements",
        lambda *a, **k: {"prompt_text": "controls", "elements": [{"name": "OK"}]},
    )
    planner_mock = Mock(return_value=(SimpleNamespace(candidates=[]), "openai-uia/local-llama"))
    monkeypatch.setattr(engine, "_generate_openai_compat_uia_step_sync", planner_mock)
    resp, model_used = engine._generate_computer_use_step_sync(
        [], "", "fast", latest_png_bytes=b"img", goal="click ok"
    )
    assert model_used == "openai-uia/local-llama"
    planner_mock.assert_called_once()
