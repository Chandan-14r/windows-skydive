"""Tests for latency caching, conversational click memory, popup safety, and expanded OS/viewer skills."""
import time
from unittest.mock import patch

from app.services import skydive_actions, skydive_engine, skydive_os_skills


def test_scroll_down_faster_and_go_back_previous_page():
    fast_scroll = skydive_os_skills.parse_os_skill_intent("scroll down faster", allow_ollama_router=False)
    assert fast_scroll is not None
    assert fast_scroll["skill"] == "scroll"
    assert fast_scroll["args"]["direction"] == "down"
    assert fast_scroll["args"]["magnitude"] == 720

    little_up = skydive_os_skills.parse_os_skill_intent("scroll up a little", allow_ollama_router=False)
    assert little_up is not None
    assert little_up["args"]["direction"] == "up"
    assert little_up["args"]["magnitude"] == 90

    back = skydive_os_skills.parse_os_skill_intent("go back to the previous page", allow_ollama_router=False)
    assert back is not None
    assert back["skill"] == "go_back"


def test_close_this_popup_sets_avoid_window_close():
    parsed = skydive_engine._parse_fast_path_intent("close this popup")
    assert parsed is not None
    assert parsed["kind"] == "screen_click"
    assert parsed["target_text"] == "Close"
    assert parsed["avoid_window_close"] is True


def test_repeat_last_screen_click_context():
    skydive_engine._record_last_screen_click("Download", app_hint="chrome", button="left", clicks=1, hwnd=42)
    parsed = skydive_engine._parse_fast_path_intent("click the same button again")
    assert parsed is not None
    assert parsed["kind"] == "screen_click"
    assert parsed["target_text"] == "Download"
    assert parsed["app_hint"] == "chrome"


def test_viewer_close_supports_video_viewer():
    items = [
        {"source": "foreground", "enabled": True, "control_type": "button", "name": "Close video viewer",
         "norm_x": 920, "norm_y": 80, "in_document": True},
        {"source": "foreground", "enabled": True, "control_type": "button", "name": "Pause",
         "norm_x": 500, "norm_y": 900, "in_document": True},
    ]
    btn = skydive_actions.viewer_close(items)
    assert btn is not None
    assert btn["name"] == "Close video viewer"

    x_only_video = [
        {"source": "foreground", "enabled": True, "control_type": "button", "name": "X",
         "norm_x": 940, "norm_y": 70, "in_document": True},
        {"source": "foreground", "enabled": True, "control_type": "button", "name": "Mute",
         "norm_x": 620, "norm_y": 900, "in_document": True},
    ]
    assert skydive_actions.viewer_close(x_only_video)["name"] == "X"


def test_ollama_probe_is_cached_and_fast():
    skydive_engine.invalidate_ollama_cache()
    with patch("urllib.request.urlopen", side_effect=OSError("offline")) as mock_open:
        first = skydive_engine.probe_local_ollama()
        assert first["available"] is False
        calls_after_first = mock_open.call_count
        assert calls_after_first >= 1

        t0 = time.perf_counter()
        second = skydive_engine.probe_local_ollama()
        dt_ms = (time.perf_counter() - t0) * 1000
        assert second["available"] is False
        assert mock_open.call_count == calls_after_first
        assert dt_ms < 5.0
    skydive_engine.invalidate_ollama_cache()
