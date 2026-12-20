"""Tests for Global Overlay Bridge, Hotkey Fallback, Overlay/Compose/Write/Setup API routes, Health, and Pairing Boundary."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.pairing import BASE, SITE
from app.services import (
    skydive_app_packs,
    skydive_engine as engine,
    skydive_overlay_bridge as bridge,
    skydive_providers,
    skydive_writer as writer,
)


@pytest.fixture(autouse=True)
def _reset_overlay_and_provider_state(monkeypatch, tmp_path):
    for env_key in (
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_MODEL",
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "AI_PROVIDER",
        "SKYDIVE_OVERLAY_HOTKEY",
    ):
        monkeypatch.delenv(env_key, raising=False)
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "openai_base_url", "")
    monkeypatch.setattr(settings, "openai_model", "")
    monkeypatch.setattr(settings, "ollama_base_url", "http://localhost:11434")
    monkeypatch.setattr(settings, "ollama_model", "")
    monkeypatch.setattr(settings, "ai_provider", "auto")
    monkeypatch.setattr(settings, "overlay_hotkey", "alt+space")
    monkeypatch.setattr(skydive_app_packs, "PROJECT_ROOT", tmp_path)

    bridge.unregister_desktop_overlay()
    with bridge._state_lock:
        bridge._captured_ctx = None
        bridge._visible = False
    with bridge._hotkey_lock:
        bridge._hotkey_active = False
        bridge._hotkey_label = ""
        bridge._hotkey_error = ""
    skydive_providers.invalidate_provider_cache()
    engine.clear_pending_whatsapp_draft()
    yield
    bridge.stop_global_hotkey()
    bridge.unregister_desktop_overlay()
    with bridge._state_lock:
        bridge._captured_ctx = None
        bridge._visible = False
    skydive_providers.invalidate_provider_cache()
    engine.clear_pending_whatsapp_draft()


# ---------------------------------------------------------------------------
# Overlay Bridge & Global Hotkey
# ---------------------------------------------------------------------------


def test_overlay_bridge_pre_focus_capture_before_activation_and_skydive_fallback(monkeypatch):
    events: list[str] = []
    notepad_ctx = {
        "target_hwnd": 4242,
        "hwnd": 4242,
        "title": "notes.txt - Notepad",
        "process_name": "notepad.exe",
        "has_caret": True,
        "is_whatsapp": False,
        "is_youtube": False,
        "text_fields": [{"field_id": "fld_abc", "name": "Text Editor", "control_type": "edit", "norm_x": 500, "norm_y": 500}],
        "captured_at": "2026-12-20T09:00:00Z",
    }

    monkeypatch.setattr(writer, "_is_valid_window", lambda hwnd: hwnd == 4242)
    monkeypatch.setattr(
        bridge.skydive_win32,
        "get_foreground_window_info",
        lambda: {"hwnd": 4242, "title": "notes.txt - Notepad", "process_name": "notepad.exe"},
    )

    def fake_capture(hwnd: int = 0):
        events.append(f"capture:{hwnd}")
        return dict(notepad_ctx)

    monkeypatch.setattr(writer, "capture_target_context", fake_capture)
    monkeypatch.setattr(
        bridge.skydive_win32,
        "_release_stuck_modifiers_before_typing",
        lambda: events.append("release_mods"),
    )
    restore_mock = Mock(return_value=True)
    monkeypatch.setattr(bridge.skydive_win32, "restore_foreground_window", restore_mock)

    bridge.register_desktop_overlay(
        show_cb=lambda: events.append("show_cb"),
        hide_cb=lambda: events.append("hide_cb"),
        resize_cb=lambda w, h: events.append(f"resize:{w}x{h}"),
    )

    shown = bridge.show_overlay_window()
    assert shown["shown"] is True
    assert shown["mode"] == "pywebview"
    assert shown["context"]["desktop_shell"] == "pywebview"
    assert shown["context"]["visible"] is True
    assert shown["context"]["target"]["hwnd"] == 4242
    assert bridge.get_captured_hwnd() == 4242
    assert bridge.is_overlay_visible() is True
    # Context MUST be captured BEFORE releasing modifiers or showing overlay window
    assert events == ["capture:4242", "release_mods", "show_cb"]

    # When foreground becomes Windows Skydive Overlay, keep previously captured non-Skydive HWND
    monkeypatch.setattr(
        bridge.skydive_win32,
        "get_foreground_window_info",
        lambda: {"hwnd": 9999, "title": "Windows Skydive Overlay", "process_name": "python.exe"},
    )
    ctx_while_open = bridge.get_overlay_context(refresh=False)
    assert ctx_while_open["target"]["hwnd"] == 4242
    assert ctx_while_open["target"]["title"] == "notes.txt - Notepad"

    # Toggle via hotkey hides overlay and restores foreground focus to 4242
    toggled = bridge.toggle_overlay_from_hotkey()
    assert toggled == {"hidden": True, "restored": True, "target_hwnd": 4242}
    assert bridge.is_overlay_visible() is False
    restore_mock.assert_called_once_with(4242)

    # Resize clamps bounds cleanly
    assert bridge.resize_overlay_window(200, 999) == {"resized": True, "width": 520, "height": 620}
    assert bridge.resize_overlay_window(1400, 90) == {"resized": True, "width": 960, "height": 150}


def test_overlay_bridge_fallback_to_capture_zero_when_cached_hwnd_invalid(monkeypatch):
    monkeypatch.setattr(
        bridge.skydive_win32,
        "get_foreground_window_info",
        lambda: {"hwnd": 8888, "title": "Windows Skydive", "process_name": "python.exe"},
    )
    monkeypatch.setattr(writer, "_is_valid_window", lambda hwnd: hwnd == 555)
    with bridge._state_lock:
        bridge._captured_ctx = {"hwnd": 111, "title": "Dead Window", "process_name": "notepad.exe"}

    monkeypatch.setattr(
        writer,
        "capture_target_context",
        lambda hwnd=0: {
            "target_hwnd": 555,
            "hwnd": 555,
            "title": "Fallback Code",
            "process_name": "code.exe",
            "has_caret": False,
            "is_whatsapp": False,
            "is_youtube": False,
            "text_fields": [],
            "captured_at": "2026-12-20T09:05:00Z",
        },
    )

    ctx = bridge.capture_pre_focus_context()
    assert ctx["hwnd"] == 555
    assert ctx["process_name"] == "code.exe"
    assert bridge.get_captured_hwnd() == 555


def test_hotkey_parser_and_alt_space_to_ctrl_shift_space_fallback():
    mods, vk, label = bridge.parse_hotkey_spec("Alt + Space")  # type: ignore[misc]
    assert label == "alt+space"
    assert vk == 0x20
    assert mods == (bridge.MOD_ALT | bridge.MOD_NOREPEAT)

    mods2, vk2, label2 = bridge.parse_hotkey_spec("Shift + Ctrl + Space")  # type: ignore[misc]
    assert label2 == "ctrl+shift+space"
    assert vk2 == 0x20
    assert mods2 == (bridge.MOD_CONTROL | bridge.MOD_SHIFT | bridge.MOD_NOREPEAT)

    assert bridge.parse_hotkey_spec("none") is None
    with pytest.raises(ValueError):
        bridge.parse_hotkey_spec("space")
    with pytest.raises(ValueError):
        bridge.parse_hotkey_spec("ctrl+invalidkeyname")

    # Simulate RegisterHotKey failing on Alt+Space and succeeding on Ctrl+Shift+Space
    reg_calls: list[tuple[int, int]] = []

    class _FakeUser32:
        def RegisterHotKey(self, hwnd, hid, modifiers, virt_key):
            reg_calls.append((modifiers, virt_key))
            if modifiers == (bridge.MOD_ALT | bridge.MOD_NOREPEAT):
                return 0
            return 1

    ok, active_label, err = bridge._register_hotkey_with_fallback(_FakeUser32(), "alt+space")
    assert ok is True
    assert active_label == "ctrl+shift+space"
    assert err == ""
    assert reg_calls == [
        (bridge.MOD_ALT | bridge.MOD_NOREPEAT, 0x20),
        (bridge.MOD_CONTROL | bridge.MOD_SHIFT | bridge.MOD_NOREPEAT, 0x20),
    ]

    # Guarded during PYTEST_CURRENT_TEST so tests never spawn blocking message loops
    res = bridge.start_global_hotkey("ctrl+alt+space")
    assert res["hotkey"] == "ctrl+alt+space"
    assert res["hotkey_active"] is False


def test_hotkey_pump_thread_lifecycle_and_reconfigure_with_mocked_win32(monkeypatch):
    events: list[str] = []

    class _FakeUser32:
        def __init__(self):
            self.msg_calls = 0

        def RegisterHotKey(self, hwnd, hid, modifiers, virt_key):
            events.append(f"reg:{modifiers}:{virt_key}")
            return 1

        def UnregisterHotKey(self, hwnd, hid):
            events.append(f"unreg:{hid}")
            return 1

        def GetMessageW(self, msg_ptr, hwnd, fmin, fmax):
            self.msg_calls += 1
            if self.msg_calls == 1:
                msg = msg_ptr._obj
                msg.message = bridge.WM_HOTKEY
                msg.wParam = bridge._HOTKEY_ID
                return 1
            # Block until PostThreadMessageW or stop_global_hotkey
            bridge._hotkey_stop_event.wait(timeout=1.0)
            return 0

        def TranslateMessage(self, _msg_ptr):
            return 1

        def DispatchMessageW(self, _msg_ptr):
            return 0

        def PostThreadMessageW(self, tid, msg, wp, lp):
            events.append(f"post_quit:{tid}:{msg}")
            bridge._hotkey_stop_event.set()
            return 1

    class _FakeKernel32:
        def GetCurrentThreadId(self):
            return 7771

    fake_u32 = _FakeUser32()
    fake_k32 = _FakeKernel32()
    monkeypatch.setattr(bridge, "_get_win32_user32_kernel32", lambda: (fake_u32, fake_k32))
    monkeypatch.setattr(bridge.skydive_win32, "_user32", fake_u32)
    toggled = []
    monkeypatch.setattr(bridge, "toggle_overlay_from_hotkey", lambda: toggled.append(True) or {"shown": True})

    started = bridge.start_global_hotkey("alt+space", _allow_in_test=True)
    assert started["hotkey"] == "alt+space"
    assert started["hotkey_active"] is True

    # Wait briefly for fake WM_HOTKEY dispatch
    for _ in range(50):
        if toggled:
            break
        import time
        time.sleep(0.01)
    assert toggled == [True]

    bridge.stop_global_hotkey()
    assert any(e.startswith("post_quit:7771:") for e in events)
    assert f"unreg:{bridge._HOTKEY_ID}" in events


def test_launcher_overlay_window_creation_and_shutdown_gate(monkeypatch):
    import sys
    import types
    import launcher

    created_windows = []

    class _FakeEvent:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, fn):
            self.handlers.append(fn)
            return self

    class _FakeWindow:
        def __init__(self, title, **kwargs):
            self.title = title
            self.kwargs = kwargs
            self.events = types.SimpleNamespace(closing=_FakeEvent())
            self.urls = []
            self.shown = 0
            self.hidden = 0
            self.destroyed = 0
            self.resized = []
            self.js_evals = []

        def load_url(self, url):
            self.urls.append(url)

        def load_html(self, _html):
            pass

        def show(self):
            self.shown += 1

        def hide(self):
            self.hidden += 1

        def destroy(self):
            self.destroyed += 1

        def resize(self, w, h):
            self.resized.append((w, h))

        def evaluate_js(self, script):
            self.js_evals.append(script)

    class _FakeWebview:
        def create_window(self, title, **kwargs):
            win = _FakeWindow(title, **kwargs)
            created_windows.append(win)
            return win

        def start(self, start_fn, **_kwargs):
            start_fn()

    class _FakeServer:
        def __init__(self, _cfg):
            self.started = False
            self.should_exit = False

        def run(self, **_kwargs):
            self.started = True

    class _FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def bind(self, _addr):
            pass

        def getsockname(self):
            return ("127.0.0.1", 54321)

    fake_uvicorn = types.SimpleNamespace(Config=lambda *a, **k: None, Server=_FakeServer)
    monkeypatch.setitem(sys.modules, "webview", _FakeWebview())
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setattr(launcher, "_acquire_single_instance_mutex", lambda: True)
    monkeypatch.setattr(launcher.socket, "socket", lambda *a, **k: _FakeSocket())
    monkeypatch.setattr(bridge.skydive_win32, "get_work_area", lambda: (0, 0, 1920, 1040))
    restore_mock = Mock(return_value=True)
    monkeypatch.setattr(bridge.skydive_win32, "restore_foreground_window", restore_mock)
    monkeypatch.setattr(bridge.skydive_win32, "_release_stuck_modifiers_before_typing", lambda: None)
    monkeypatch.setattr(writer, "_is_valid_window", lambda h: h == 42)
    with bridge._state_lock:
        bridge._captured_ctx = {"hwnd": 42, "title": "Notepad", "process_name": "notepad.exe"}

    # Capture closing handlers before webview.start exits & destroys
    closing_results = {}
    orig_start = _FakeWebview.start

    def _run_and_test_closing(self, start_fn, **kwargs):
        orig_start(self, start_fn, **kwargs)
        ov = created_windows[1]
        # Before main close: closing overlay cancels close (returns False), hides & restores focus
        closing_results["overlay_user_close"] = ov.events.closing.handlers[0]()
        assert ov.hidden == 1
        # Trigger main window closing: sets shutting_down, allows overlay close (returns True)
        main_win = created_windows[0]
        closing_results["main_close"] = main_win.events.closing.handlers[0]()
        closing_results["overlay_shutdown_close"] = ov.events.closing.handlers[0]()

    monkeypatch.setattr(_FakeWebview, "start", _run_and_test_closing)
    launcher.run()

    assert len(created_windows) == 2
    main_win, overlay_win = created_windows
    assert main_win.title == "Windows Skydive"
    assert overlay_win.title == "Windows Skydive Overlay"
    assert overlay_win.kwargs["frameless"] is True
    assert overlay_win.kwargs["on_top"] is True
    assert overlay_win.kwargs["hidden"] is True
    assert overlay_win.kwargs["width"] == 680
    assert overlay_win.kwargs["height"] == 220
    assert overlay_win.kwargs["min_size"] == (520, 150)
    assert overlay_win.urls == ["http://127.0.0.1:54321/#overlay"]
    assert closing_results["overlay_user_close"] is False
    assert closing_results["main_close"] is True
    assert closing_results["overlay_shutdown_close"] is True
    assert overlay_win.destroyed >= 1


# ---------------------------------------------------------------------------
# FastAPI Overlay, Compose, Write, Setup, Status & Health Endpoints
# ---------------------------------------------------------------------------


def test_overlay_and_compose_api_routes(monkeypatch):
    monkeypatch.setattr(writer, "_is_valid_window", lambda hwnd: hwnd == 777)
    monkeypatch.setattr(
        bridge.skydive_win32,
        "get_foreground_window_info",
        lambda: {"hwnd": 777, "title": "Draft.txt - Notepad", "process_name": "notepad.exe"},
    )
    monkeypatch.setattr(
        writer,
        "capture_target_context",
        lambda hwnd=0: {
            "target_hwnd": 777,
            "hwnd": 777,
            "title": "Draft.txt - Notepad",
            "process_name": "notepad.exe",
            "has_caret": True,
            "is_whatsapp": False,
            "is_youtube": False,
            "text_fields": [],
            "captured_at": "2026-12-20T09:10:00Z",
        },
    )
    monkeypatch.setattr(bridge.skydive_win32, "restore_foreground_window", lambda hwnd, timeout_sec=0.6: hwnd == 777)
    monkeypatch.setattr(bridge.skydive_win32, "_release_stuck_modifiers_before_typing", lambda: None)

    with TestClient(app) as client:
        ctx = client.get("/api/skydive/overlay/context?refresh=true")
        assert ctx.status_code == 200
        assert ctx.json()["target"]["hwnd"] == 777
        assert ctx.json()["target"]["has_caret"] is True

        shown = client.post("/api/skydive/overlay/show", json={})
        assert shown.status_code == 200
        assert shown.json()["shown"] is True
        assert shown.json()["mode"] == "inline"
        assert shown.json()["context"]["visible"] is True

        resized = client.post("/api/skydive/overlay/resize", json={"width": 1200, "height": 100})
        assert resized.status_code == 200
        assert resized.json() == {"resized": False, "width": 960, "height": 150}

        # Compose success
        with patch.object(
            skydive_providers,
            "compose_text_sync",
            return_value={
                "ok": True,
                "text": "Thank you for your help today!",
                "provider": "openai_compat",
                "model": "qwen2.5-7b",
                "latency_ms": 42,
                "error_code": "",
                "error": "",
            },
        ) as mock_compose:
            ok_comp = client.post(
                "/api/skydive/compose",
                json={
                    "prompt": "Thank Sarah",
                    "mode": "compose",
                    "tone": "friendly",
                    "target_hwnd": 777,
                    "target_title": "Draft.txt - Notepad",
                    "provider": "auto",
                },
            )
        assert ok_comp.status_code == 200
        assert ok_comp.json()["ok"] is True
        assert ok_comp.json()["text"] == "Thank you for your help today!"
        mock_compose.assert_called_once()

        # Compose offline / unconfigured returns HTTP 200 with structured error_code
        with patch.object(skydive_providers, "probe_ollama_sync", return_value={"available": False, "models": []}):
            off_comp = client.post("/api/skydive/compose", json={"prompt": "Draft note", "provider": "auto"})
        assert off_comp.status_code == 200
        assert off_comp.json()["ok"] is False
        assert off_comp.json()["error_code"] == "no_provider_configured"

        # Starting a desktop session while overlay is visible hides the overlay first
        with patch("app.api.skydive.launch_skydive_session", side_effect=lambda *a, **kw: asyncio.get_running_loop()), \
                patch("app.api.skydive.serialize_skydive_session", return_value={"status": "running"}):
            sess_res = client.post("/api/skydive/sessions", json={"goal": "Open Calculator"})
        assert sess_res.status_code == 200
        assert bridge.is_overlay_visible() is False

        hidden = client.post("/api/skydive/overlay/hide", json={"restore_focus": True})
        assert hidden.status_code == 200
        assert hidden.json() == {"hidden": True, "restored": True, "target_hwnd": 777}


def test_write_api_cursor_target_field_whatsapp_pending_draft_and_safety_block():
    with TestClient(app) as client:
        # 1. Cursor insertion
        with patch.object(
            writer,
            "insert_text_anywhere",
            return_value={"inserted": True, "mode": "cursor", "target_hwnd": 101, "target_title": "Notepad", "method": "unicode_sendinput"},
        ):
            r_cur = client.post("/api/skydive/write", json={"text": "Hello", "mode": "cursor", "target_hwnd": 101})
        assert r_cur.status_code == 200
        assert r_cur.json()["inserted"] is True

        # 2. Target field insertion
        with patch.object(
            writer,
            "insert_text_anywhere",
            return_value={"inserted": True, "mode": "target_field", "target_hwnd": 102, "field_id": "fld_1", "source": "uia"},
        ) as mock_write:
            r_fld = client.post(
                "/api/skydive/write",
                json={"text": "Report", "mode": "target_field", "target_hwnd": 102, "field_id": "fld_1", "target_hint": "Subject"},
            )
        assert r_fld.status_code == 200
        assert r_fld.json()["field_id"] == "fld_1"
        assert mock_write.call_args.kwargs["mode"] == "target_field"

        # 3. WhatsApp draft gate exposes pending_draft + reason for CommandOverlay
        draft_obj = {
            "id": "wa_draft_1",
            "action": "message",
            "contact": "Alex Chen",
            "recipient": "Alex Chen",
            "message": "See you at 5",
            "hwnd": 610,
        }
        with patch.object(
            writer,
            "insert_text_anywhere",
            return_value={
                "inserted": True,
                "drafted_only": True,
                "requires_confirmation": True,
                "app": "whatsapp",
                "recipient": "Alex Chen",
                "summary": "Drafted WhatsApp message for Alex Chen (not sent). Confirm separately to send.",
            },
        ), patch("app.api.skydive.get_pending_whatsapp_draft", return_value=draft_obj):
            r_wa = client.post("/api/skydive/write", json={"text": "See you at 5", "mode": "cursor", "target_hwnd": 610})
        assert r_wa.status_code == 200
        wa_body = r_wa.json()
        assert wa_body["requires_confirmation"] is True
        assert wa_body["pending_draft"] == draft_obj
        assert "Alex Chen" in wa_body["reason"]

        # 4. Safety block
        r_blk = client.post("/api/skydive/write", json={"text": "rm -rf /", "mode": "cursor", "require_safety_confirmations": True})
        assert r_blk.status_code == 200
        assert r_blk.json()["inserted"] is False
        assert r_blk.json()["safety_blocked"] is True


def test_setup_status_and_health_provider_config_and_secret_redaction(monkeypatch):
    secret_gem = "AIzaTestSecret987654321"
    secret_oai = "sk-TestSecret1234567890"
    monkeypatch.setattr(skydive_providers, "probe_ollama_sync", lambda force_refresh=False: {"available": False, "models": [], "vision_models": [], "chat_models": []})
    monkeypatch.setattr("app.api.skydive.probe_local_ollama", lambda force_refresh=False: {"available": False, "models": [], "vision_models": [], "chat_models": []})
    monkeypatch.setattr("app.api.health.probe_local_ollama", lambda force_refresh=False: {"available": False, "models": [], "vision_models": [], "chat_models": []})
    monkeypatch.setattr(
        skydive_providers,
        "probe_openai_compat_sync",
        lambda force=False: {
            "configured": bool(settings.openai_base_url or settings.openai_api_key),
            "online": bool(settings.openai_base_url == "http://127.0.0.1:1234/v1"),
            "base_url": settings.openai_base_url,
            "model": settings.openai_model,
            "models": ["qwen2.5-7b"] if settings.openai_base_url else [],
            "error": "",
        },
    )

    with TestClient(app) as client:
        # Invalid URL returns HTTP 400
        bad_url = client.post("/api/skydive/setup/keys", json={"openai_base_url": "javascript:alert(1)"})
        assert bad_url.status_code == 400

        # Invalid hotkey returns HTTP 400
        bad_hk = client.post("/api/skydive/setup/keys", json={"overlay_hotkey": "space"})
        assert bad_hk.status_code == 400

        # Valid save updates provider & hotkey and redacts secrets everywhere
        save_res = client.post(
            "/api/skydive/setup/keys",
            json={
                "gemini_api_key": secret_gem,
                "openai_api_key": secret_oai,
                "openai_base_url": "http://127.0.0.1:1234/v1",
                "openai_model": "qwen2.5-7b",
                "ollama_model": "llama3.2",
                "ai_provider": "openai_compat",
                "overlay_hotkey": "ctrl+shift+space",
            },
        )
        assert save_res.status_code == 200
        save_json = save_res.json()
        assert save_json["openai_compat"]["configured"] is True
        assert save_json["openai_compat"]["available"] is True
        assert save_json["ai_provider"] == "openai_compat"
        assert save_json["overlay_hotkey"] == "ctrl+shift+space"
        assert secret_gem not in json.dumps(save_json)
        assert secret_oai not in json.dumps(save_json)

        setup_res = client.get("/api/skydive/setup")
        assert setup_res.status_code == 200
        assert setup_res.json()["openai_compat"]["available"] is True
        assert secret_gem not in setup_res.text
        assert secret_oai not in setup_res.text

        status_res = client.get("/api/skydive/status")
        assert status_res.status_code == 200
        st = status_res.json()
        assert st["ready"] is True
        assert st["openai_compat_configured"] is True
        assert st["ai_provider"] == "openai_compat"
        assert st["overlay_hotkey"] == "ctrl+shift+space"
        assert secret_gem not in status_res.text
        assert secret_oai not in status_res.text

        health_res = client.get("/api/health")
        assert health_res.status_code == 200
        hl = health_res.json()
        assert hl["status"] == "healthy"
        assert hl["providers"]["openai_compat_configured"] is True
        assert hl["providers"]["openai_compat_online"] is True
        assert hl["providers"]["ai_provider"] == "openai_compat"
        assert hl["providers"]["overlay_hotkey"] == "ctrl+shift+space"
        assert secret_gem not in health_res.text
        assert secret_oai not in health_res.text


# ---------------------------------------------------------------------------
# Pairing Boundary Enforcement
# ---------------------------------------------------------------------------


def test_pairing_boundary_blocks_local_only_overlay_compose_and_write_routes():
    web_headers = {"Origin": SITE}
    local_headers = {"Origin": "http://127.0.0.1:8000", "X-Skydive-Local": "1"}

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        code = client.post(f"{BASE}/pair-code", headers=local_headers).json()["code"].split("-")[1]
        token = client.post(f"{BASE}/pair", headers=web_headers, json={"code": code}).json()["token"]
        paired_headers = {**web_headers, "Authorization": f"Bearer {token}"}

        # Allowed paired routes continue working
        assert client.get(f"{BASE}/status", headers=paired_headers).status_code == 200
        with patch("app.api.skydive.launch_skydive_session", side_effect=lambda *a, **kw: asyncio.get_running_loop()), \
                patch("app.api.skydive.serialize_skydive_session", return_value={"status": "running"}):
            assert client.post(f"{BASE}/sessions", headers=paired_headers, json={"goal": "Open Calc"}).status_code == 200

        # New loopback-only overlay/compose/write routes MUST return 403 for paired remote origin
        assert client.get(f"{BASE}/overlay/context", headers=paired_headers).status_code == 403
        for path, body in (
            ("/overlay/show", {}),
            ("/overlay/hide", {"restore_focus": True}),
            ("/overlay/resize", {"width": 680, "height": 240}),
            ("/compose", {"prompt": "hi"}),
            ("/write", {"text": "hi", "mode": "cursor"}),
        ):
            assert client.post(f"{BASE}{path}", headers=paired_headers, json=body).status_code == 403
