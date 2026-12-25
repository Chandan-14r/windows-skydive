"""Regression tests for real-world v1.2.1 -> v1.2.2 user-reported desktop & voice fixes."""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, Mock, patch

from app.services import (
    skydive_browser,
    skydive_engine,
    skydive_grounding,
    skydive_os_skills,
    skydive_overlay,
)


def test_physics_wallah_and_stt_noise_deepseek_routing():
    pw = skydive_browser.parse_browser("Open Physics Wallah.")
    assert pw is not None and pw["kind"] == "browser_search"
    assert pw["url"] == "https://www.pw.live/"

    ds = skydive_browser.parse_browser("Open DP DeepSeek.")
    assert ds is not None and ds["kind"] == "browser_search"
    assert ds["url"] == "https://chat.deepseek.com/"

    # Explicit "on my desktop" must NOT open a browser tab
    assert skydive_browser.parse_browser("Open YouTube on my desktop.") is None
    desk_skill = skydive_os_skills._parse_rules_os_skill("Open YouTube on my desktop.")
    assert desk_skill is not None
    assert desk_skill["skill"] == "focus_window"
    assert desk_skill["args"]["target"] == "youtube"
    assert desk_skill["args"]["prefer_standalone"] is True


def test_pause_it_and_close_edge_youtube_tab_vs_desktop_pwa():
    for phrase in ("Pause it.", "Pause the video.", "Resume it.", "Unpause", "Stop the video"):
        sk = skydive_os_skills._parse_rules_os_skill(phrase)
        assert sk is not None and sk["skill"] == "play_pause", f"Failed for {phrase!r}: {sk}"

    cv = skydive_os_skills._parse_rules_os_skill("Close the video.")
    assert cv is not None and cv["skill"] == "close_tab" and cv["args"]["target"] == "youtube"

    edge_yt = {"hwnd": 201, "process_name": "msedge.exe", "title": "My Video - YouTube - Microsoft Edge"}
    pwa_yt = {"hwnd": 302, "process": "msedge.exe", "title": "YouTube", "minimized": False}

    # Closing "YouTube" while Edge YouTube tab is active MUST send Ctrl+W, never Alt+F4 the paused PWA!
    with patch.object(skydive_os_skills.skydive_win32, "get_foreground_window_info", return_value=edge_yt), \
         patch.object(skydive_os_skills.skydive_perception, "list_open_windows_sync", return_value=[pwa_yt]), \
         patch.object(skydive_os_skills.skydive_win32, "send_hotkey") as send_hk, \
         patch.object(skydive_os_skills.skydive_win32, "window_show_command") as show_cmd:
        res = skydive_os_skills.execute_os_skill_sync({"skill": "close_window", "args": {"target": "youtube"}})
        assert res["ok"] is True
        send_hk.assert_called_once_with(["ctrl", "w"])
        show_cmd.assert_not_called()

    # "Pause it." on YouTube focuses YouTube and sends 'k'
    with patch.object(skydive_os_skills.skydive_win32, "get_foreground_window_info", return_value=edge_yt), \
         patch.object(skydive_os_skills.skydive_win32, "window_show_command") as show_cmd, \
         patch.object(skydive_os_skills.skydive_win32, "press_key") as press_key:
        res = skydive_os_skills.execute_os_skill_sync({"skill": "play_pause", "args": {"target": "", "verb": "pause"}})
        assert res["ok"] is True
        show_cmd.assert_called_once_with("focus", hwnd=201)
        press_key.assert_called_once_with("k")


def test_verified_model_target_picks_tightest_bookmark_inside_toolbar():
    toolbar = {
        "name": "Bookmarks",
        "control_type": "toolbar",
        "source": "foreground",
        "enabled": True,
        "norm_x": 500,
        "norm_y": 80,
        "norm_bounds": [0, 60, 1000, 100],
    }
    bookmark = {
        "name": "Physics Wallah",
        "control_type": "button",
        "source": "foreground",
        "enabled": True,
        "norm_x": 310,
        "norm_y": 80,
        "norm_bounds": [280, 66, 340, 94],
    }
    hit = skydive_grounding.verified_model_target([toolbar, bookmark], 312, 82)
    assert hit is not None
    assert hit["name"] == "Physics Wallah"


def test_verify_planner_action_allows_tab_title_tick_same_hwnd():
    obs = {"hwnd": 77, "process_name": "msedge.exe", "title": "Home - YouTube - Microsoft Edge"}
    ticked = {"hwnd": 77, "process_name": "msedge.exe", "title": "(1) Home - YouTube - Microsoft Edge"}
    other = {"hwnd": 99, "process_name": "notepad.exe", "title": "Untitled - Notepad"}

    with patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value=ticked), \
         patch.object(skydive_engine, "capture_uia_controls_sync", return_value=[
             {"name": "Pause", "control_type": "button", "source": "foreground", "enabled": True, "norm_x": 100, "norm_y": 800}
         ]):
        assert skydive_engine._verify_planner_action("click", {"x": 100, "y": 800}, "Pause video", obs) == ""

    with patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value=other):
        assert "changed" in skydive_engine._verify_planner_action("click", {"x": 100, "y": 800}, "Pause video", obs).lower()


def test_whatsapp_delete_last_message_gives_honest_explanation():
    wa_fg = {"hwnd": 55, "process_name": "WhatsApp.exe", "title": "WhatsApp"}
    rt = skydive_engine.ActiveSessionRuntime("wa-del", None)
    with patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value=wa_fg):
        res = asyncio.run(skydive_engine._try_fast_path_v2(
            "wa-del", rt,
            goal="Delete the last message you sent for everyone.",
            mode="act", screen_w=1920, screen_h=1080,
            verify_against_vault=False, require_safety_confirmations=True,
            show_overlay=False,
        ))
    assert res is not None
    assert res["ok"] is False
    assert "unattended deletion" in res["final_summary"].lower()
    assert "delete for everyone" in res["final_summary"].lower()


def test_fast_path_screen_click_drives_ghost_cursor_and_clean_skydive_pill():
    fg = {"hwnd": 11, "process_name": "notepad.exe", "title": "Notes - Notepad"}
    rt = skydive_engine.ActiveSessionRuntime("ov-fast", None)
    target = {
        "name": "Save",
        "control_type": "button",
        "source": "foreground",
        "enabled": True,
        "norm_x": 400,
        "norm_y": 300,
        "score": 1.0,
    }
    ov_mock = MagicMock()
    with patch.object(skydive_engine, "overlay_controller", ov_mock), \
         patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value=fg), \
         patch.object(skydive_engine.skydive_win32, "click_mouse") as click_mouse, \
         patch.object(skydive_engine.skydive_grounding, "find_screen_target_sync", return_value=target), \
         patch.object(skydive_engine, "capture_desktop_frame", return_value=Mock(png_bytes=b"png", sha256="abc")), \
         patch.object(skydive_engine, "_persist_skydive_step_record", return_value={"step_index": 1}):
        res = asyncio.run(skydive_engine._try_fast_path_v2(
            "ov-fast", rt,
            goal="Click Save", mode="act",
            screen_w=1920, screen_h=1080,
            verify_against_vault=False, require_safety_confirmations=True,
            show_overlay=True,
        ))
    assert res is not None and res["step_count"] == 1
    click_mouse.assert_called_once()
    ov_mock.move_cursor.assert_called_once()
    ov_mock.pulse_click.assert_called_once()
    status_calls = [str(c.args[0]) for c in ov_mock.show_status.call_args_list]
    assert status_calls
    assert all("VERITAS" not in s.upper() for s in status_calls)


def test_overlay_pill_renders_rounded_without_veritas_text():
    # Smoke-test Tkinter overlay drawing routines directly (withdrawn window, zero visible flash)
    hud = skydive_overlay.SkydiveOverlayHUD(parent_pid=0)
    try:
        assert "VERITAS" not in hud._status_text.upper()
        hud._status_visible = True
        hud._status_text = "VERITAS SKYDIVE · Opening Physics Wallah…"
        hud._draw_status_pill()
        hud._glide_cursor_to(500, 300, label="Physics Wallah", color="#10b981")
        hud._draw_ai_cursor(0.0)
        texts = [
            hud.canvas.itemcget(item, "text")
            for item in hud.canvas.find_withtag("status_pill")
            if hud.canvas.type(item) == "text"
        ]
        assert "Skydive" in texts
        assert all("VERITAS" not in t.upper() for t in texts)
    finally:
        hud.root.destroy()


def test_universal_site_resolver_direct_spoof_cache_ddg_and_fallback():
    # Lookalike spoof host rejected
    assert skydive_browser.is_lookalike_spoof_host("github.com.example.net") is True
    assert skydive_browser.is_lookalike_spoof_host("linear.app") is False
    assert skydive_browser.direct_url("github.com.example.net") is None
    assert skydive_browser.direct_url("linear.app") == "https://linear.app"

    # OS/local commands must NOT become universal_site candidates
    for local in ("open notepad", "open downloads", "open notes.txt", "open popup", "open settings", "open file:///a"):
        assert skydive_browser.parse_universal_site_request(local) is None

    # Any unknown brand name becomes a universal_site candidate
    assert skydive_browser.parse_universal_site_request("Open ExampleBrandPortal!") == "ExampleBrandPortal"

    # Live DDG resolution unwraps uddg redirect and validates hostname/title tokens
    fake_html = (
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexamplebrandportal.org%2F">'
        'ExampleBrandPortal Official Site</a>'
    )
    fake_resp = MagicMock()
    fake_resp.status = 200
    fake_resp.read.return_value = fake_html.encode("utf-8")
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = False

    skydive_browser._RESOLVED_SITE_CACHE.clear()
    skydive_browser._CACHE_LOADED = True
    with patch("urllib.request.urlopen", return_value=fake_resp), \
         patch.object(skydive_browser, "_save_site_cache") as save_cache:
        url, src = skydive_browser.resolve_official_site_url("ExampleBrandPortal")
        assert url == "https://examplebrandportal.org/"
        assert src == "live_search"
        save_cache.assert_called_once()

    # CAPTCHA page must bail out cleanly to search_fallback (never bypass!)
    cap_resp = MagicMock()
    cap_resp.status = 200
    cap_resp.read.return_value = b"<html>anomaly-modal captcha verification</html>"
    cap_resp.__enter__.return_value = cap_resp
    cap_resp.__exit__.return_value = False
    with patch("urllib.request.urlopen", return_value=cap_resp):
        url, src = skydive_browser.resolve_official_site_url("SomeRareUnseenSiteXYZ")
        assert url is None
        assert src == "search_fallback"


def test_direct_answer_routing_and_on_screen_answer_card():
    # General questions MUST route to direct_answer (never hijack browser clicking)
    for q in ("What is quantum computing?", "Explain recursion simply", "Who is Alan Turing?", "Difference between RAM and ROM"):
        p = skydive_engine._parse_fast_path_intent(q)
        assert p is not None and p["kind"] == "direct_answer", f"Failed for {q!r}: {p}"

    # Desktop commands MUST stay desktop actions, never direct_answer
    for cmd in ("Open YouTube", "Click Save", "Scroll down", "Close tab", "Pause it", "Write hello in Notepad"):
        p = skydive_engine._parse_fast_path_intent(cmd)
        assert p is None or p["kind"] != "direct_answer", f"Misrouted {cmd!r}: {p}"

    ov_mock = MagicMock()
    prov_mock = MagicMock()
    prov_mock.compose_text_sync.return_value = {
        "ok": True,
        "text": "Recursion is when a function calls itself until a base case stops it.",
        "provider": "groq",
        "model": "qwen/qwen3.8-27b",
        "latency_ms": 180,
    }
    rt = skydive_engine.ActiveSessionRuntime("ans-1", None)
    with patch.object(skydive_engine, "overlay_controller", ov_mock), \
         patch.object(skydive_engine, "_get_providers_module", return_value=prov_mock), \
         patch.object(skydive_engine, "capture_desktop_frame", return_value=Mock(png_bytes=b"png", sha256="abc")), \
         patch.object(skydive_engine, "_persist_skydive_step_record", return_value={"step_index": 1}):
        res = asyncio.run(skydive_engine._try_fast_path_v2(
            "ans-1", rt, goal="Explain recursion simply", mode="act",
            screen_w=1920, screen_h=1080, verify_against_vault=False,
            require_safety_confirmations=True, show_overlay=True,
        ))
    assert res is not None and res["ok"] is True
    assert "base case" in res["final_summary"]
    ov_mock.show_answer.assert_called_once()

    # Verify Answer Card drawing invokes rounded card + header + body text without spinning a 2nd Tk root
    hud = skydive_overlay.SkydiveOverlayHUD.__new__(skydive_overlay.SkydiveOverlayHUD)
    hud.width = 1920
    hud.height = 1080
    hud.origin_x = 0
    hud.origin_y = 0
    hud.primary_w = 1920
    hud.canvas = MagicMock()
    hud.canvas.bbox.return_value = (100, 70, 500, 120)
    hud._create_rounded_rect = MagicMock(return_value=1)
    hud._answer_title = "Explain recursion"
    hud._answer_body = "Recursion is when a function calls itself until a base case stops it."
    hud._answer_tone = "#38bdf8"
    hud._answer_visible = True
    hud._draw_answer_card()
    hud._create_rounded_rect.assert_called_once()
    assert hud.canvas.create_text.call_count >= 2


def test_overlay_test_cursor_endpoint():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api import skydive as skydive_api

    ov_mock = MagicMock()
    with patch.object(skydive_api, "overlay_controller", ov_mock):
        client = TestClient(app)
        resp = client.post("/api/skydive/overlay/test-cursor")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert len(body["points"]) == 2
    ov_mock.show_status.assert_called_once()
    ov_mock.show_answer.assert_called_once()
    ov_mock.move_cursor.assert_called_once()


def test_systemic_clicking_instagram_articles_handoff_file_manager_and_thought_strip():
    from app.services import skydive_live_voice, skydive_smart_intent

    # 1. Filler stripping + singular/plural + href matching (Instagram Reels / Messages)
    ig_items = [
        {"name": "", "control_type": "hyperlink", "source": "foreground", "enabled": True,
         "norm_x": 60, "norm_y": 420, "href": "https://www.instagram.com/reels/"},
        {"name": "Direct messaging", "control_type": "hyperlink", "source": "foreground", "enabled": True,
         "norm_x": 60, "norm_y": 500, "href": "https://www.instagram.com/direct/inbox/"},
        {"name": "Reels", "control_type": "hyperlink", "source": "foreground", "enabled": True,
         "norm_x": 62, "norm_y": 422, "href": "https://www.instagram.com/reels/"},
        {"name": "Marvel Reveals Avengers: Secret Wars Cast", "control_type": "hyperlink", "source": "foreground", "enabled": True,
         "norm_x": 460, "norm_y": 640, "href": "https://example.com/news"},
        {"name": "Unfollow", "control_type": "button", "source": "foreground", "enabled": True,
         "norm_x": 700, "norm_y": 220},
    ]
    hit_reel = skydive_grounding.choose_screen_target(ig_items, "reel section")
    assert hit_reel is not None and hit_reel["norm_y"] in (420, 422)
    hit_msg = skydive_grounding.choose_screen_target(ig_items, "Messages")
    assert hit_msg is not None and hit_msg["norm_y"] == 500
    hit_news = skydive_grounding.choose_screen_target(ig_items, "Avengers Secret War cast")
    assert hit_news is not None and "Avengers" in hit_news["name"]
    # Safety: "Follow" must NEVER match "Unfollow"
    assert skydive_grounding.choose_screen_target(ig_items, "Follow") is None

    # 2. screen_click hands off (returns None) to AI Vision planner when literal UIA/OCR misses & provider configured
    edge_fg = {"hwnd": 401, "process_name": "msedge.exe", "title": "News - Microsoft Edge"}
    rt = skydive_engine.ActiveSessionRuntime("ai-handoff", None)
    with patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value=edge_fg), \
         patch.object(skydive_engine.skydive_grounding, "find_screen_target_sync", return_value=None), \
         patch.object(skydive_engine, "capture_desktop_frame", return_value=Mock(png_bytes=b"png", sha256="abc")), \
         patch.object(skydive_engine, "_is_openai_compat_configured", return_value=True):
        handoff = asyncio.run(skydive_engine._try_fast_path_v2(
            "ai-handoff", rt, goal="Click on any news article.", mode="act",
            screen_w=1920, screen_h=1080, verify_against_vault=False,
            require_safety_confirmations=True, show_overlay=False,
        ))
    assert handoff is None

    # 3. File Manager / My Files / This PC route deterministically to file_explorer (explorer.exe)
    for phrase in ("Open File Manager.", "File Manager", "Open my files", "Open this PC"):
        sk = skydive_os_skills._parse_rules_os_skill(phrase)
        assert sk is not None and sk["skill"] == "file_explorer", f"Failed for {phrase!r}: {sk}"
    assert skydive_smart_intent.match_smart_local_intent("Open File Manager")["skill"] == "file_explorer"
    with patch.object(skydive_os_skills.subprocess, "Popen") as popen:
        res = skydive_os_skills.execute_os_skill_sync({"skill": "file_explorer", "args": {}})
        assert res["ok"] is True
        popen.assert_called_once_with(["explorer.exe"])

    # 4. Leaked Gemini Live σthought markers are stripped before reaching chat
    leaked = 'I\'ll try clicking the Reels icon on the sideσthought\nGoal: "Click on the Reels icon" Mode: "act"'
    assert skydive_live_voice._clean_live_transcript(leaked) == "I'll try clicking the Reels icon on the side"


def test_chatgpt_search_followup_destination_and_voice_preservation():
    from app.services import skydive_live_voice

    direct_cgpt = skydive_browser.parse_browser("Search for Virat Kohli in ChatGPT")
    assert direct_cgpt is not None and direct_cgpt["url"] == "https://chatgpt.com/?q=Virat+Kohli"

    direct_pplx = skydive_browser.parse_browser("Search for Virat Kohli on Perplexity")
    assert direct_pplx is not None and direct_pplx["url"] == "https://www.perplexity.ai/search?q=Virat+Kohli"

    assert skydive_live_voice._voice_action_goal("Switch to ChatGPT", "in ChatGPT") == "in ChatGPT"

    skydive_engine._record_recent_query(
        search_term="Virat Kohli",
        url="https://www.google.com/search?q=Virat+Kohli",
        browser_launch="",
    )
    try:
        parsed_cgpt = skydive_engine._parse_fast_path_intent("in ChatGPT")
        assert parsed_cgpt is not None and parsed_cgpt["kind"] == "browser_search"
        assert parsed_cgpt["url"] == "https://chatgpt.com/?q=Virat+Kohli"

        parsed_yt = skydive_engine._parse_fast_path_intent("on YouTube")
        assert parsed_yt is not None and parsed_yt["kind"] == "browser_search"
        assert parsed_yt["url"] == "https://www.youtube.com/results?search_query=Virat+Kohli"
    finally:
        with skydive_engine._recent_query_lock:
            skydive_engine._recent_query_ctx = None


def test_overlay_cursor_suppresses_duplicate_pill_when_target_label_matches():
    hud = skydive_overlay.SkydiveOverlayHUD.__new__(skydive_overlay.SkydiveOverlayHUD)
    hud.width = 1920
    hud.height = 1080
    hud.origin_x = 0
    hud.origin_y = 0
    hud._cursor_visible = True
    hud._cursor_sx = 493.0
    hud._cursor_sy = 120.0
    hud._cursor_tx = 493.0
    hud._cursor_ty = 120.0
    hud._cursor_move_start = 0.0
    hud._cursor_color = "#10b981"
    hud._cursor_label = "Switch to the ChatGPT tab"
    hud._current_target = {"label": "Switch to the ChatGPT tab to work within ChatGPT"}
    hud._create_rounded_rect = MagicMock(return_value=1)
    hud.canvas = MagicMock()
    hud.canvas.bbox.return_value = (100, 100, 260, 120)
    hud._draw_ai_cursor(1.0)
    hud.canvas.create_text.assert_not_called()


def test_stable_local_socket_uses_preferred_port():
    import launcher

    sock, port = launcher._claim_stable_local_socket()
    try:
        assert port in launcher.PREFERRED_PORTS
    finally:
        sock.close()


def test_window_changed_during_planning_retries_cleanly():
    from types import SimpleNamespace

    rt = skydive_engine.ActiveSessionRuntime("retry-win-change", None, mode="act")
    fake_frame = Mock(png_bytes=b"fake-png", sha256="sha-fake")

    fc_part = SimpleNamespace(
        function_call=SimpleNamespace(name="click", args={"x": 200, "y": 200, "intent": "Open menu"}),
        text=None,
        thought=False,
    )
    done_part = SimpleNamespace(
        function_call=None,
        text="Done after re-observing.",
        thought=False,
    )
    resp1 = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[fc_part]))])
    resp2 = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[done_part]))])

    db_sess = MagicMock(status="running", final_summary="", error_message="", model_used="", ended_at=None)
    fake_db = MagicMock()
    fake_db.get.return_value = db_sess
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False

    with patch.object(skydive_engine, "ensure_global_escape_listener"), \
         patch.object(skydive_engine, "get_primary_screen_size", return_value=(1920, 1080)), \
         patch.object(skydive_engine, "_try_fast_path_v2", return_value=None), \
         patch.object(skydive_engine, "capture_desktop_frame", return_value=fake_frame), \
         patch.object(skydive_engine, "build_desktop_context_prompt", return_value={"prompt_block": ""}), \
         patch.object(skydive_engine, "_await_model_step_or_abort", side_effect=[(resp1, "groq/test"), (resp2, "groq/test")]) as plan_mock, \
         patch.object(skydive_engine, "_execute_windows_action_sync", return_value=({"blocked": True, "reason": "The active window changed during planning."}, None, None)), \
         patch.object(skydive_engine, "SessionLocal", return_value=fake_db), \
         patch.object(skydive_engine, "_run_with_db_retry", side_effect=lambda fn: fn(fake_db)), \
         patch.object(skydive_engine, "build_skydive_merkle_receipt", return_value={}), \
         patch.object(skydive_engine, "serialize_skydive_session", side_effect=lambda s, include_steps=False: {"status": s.status, "final_summary": s.final_summary}), \
         patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value={"hwnd": 99, "title": "Edge", "process_name": "msedge.exe"}), \
         patch.object(skydive_engine.skydive_win32, "release_all_held_inputs"), \
         patch.object(skydive_engine, "overlay_controller", MagicMock()):
        asyncio.run(skydive_engine.run_skydive_session_loop(
            "retry-win-change", rt,
            goal="Open menu in Edge", mode="act", max_steps=4,
            speed_tier="fast", verify_against_vault=False,
            require_safety_confirmations=False, notify_whatsapp=False,
            show_overlay=False, auto_minimize_browser=False,
        ))

    assert plan_mock.call_count == 2
    assert db_sess.status == "completed"
    assert db_sess.final_summary == "Done after re-observing."


def test_fast_path_completion_writes_result_to_screen_answer_card():
    from types import SimpleNamespace

    rt = skydive_engine.ActiveSessionRuntime("hud-result-1", None, mode="act")
    ov_mock = MagicMock()
    db_sess = MagicMock(status="running", final_summary="", error_message="", model_used="", ended_at=None)
    fake_db = MagicMock()
    fake_db.get.return_value = db_sess
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False

    with patch.object(skydive_engine, "ensure_global_escape_listener"), \
         patch.object(skydive_engine, "get_primary_screen_size", return_value=(1920, 1080)), \
         patch.object(skydive_engine, "_try_fast_path_v2", return_value={
             "used_model": "win32-browser-fast",
             "step_count": 1,
             "ok": True,
             "final_summary": "Requested a new tab for https://chatgpt.com/?q=Virat+Kohli.",
         }), \
         patch.object(skydive_engine, "SessionLocal", return_value=fake_db), \
         patch.object(skydive_engine, "_run_with_db_retry", side_effect=lambda fn: fn(fake_db)), \
         patch.object(skydive_engine, "build_skydive_merkle_receipt", return_value={}), \
         patch.object(skydive_engine, "serialize_skydive_session", side_effect=lambda s, include_steps=False: {"status": s.status, "final_summary": s.final_summary}), \
         patch.object(skydive_engine.skydive_win32, "release_all_held_inputs"), \
         patch.object(skydive_engine, "overlay_controller", ov_mock):
        asyncio.run(skydive_engine.run_skydive_session_loop(
            "hud-result-1", rt,
            goal="in ChatGPT", mode="act", max_steps=4,
            speed_tier="fast", verify_against_vault=False,
            require_safety_confirmations=False, notify_whatsapp=False,
            show_overlay=True, auto_minimize_browser=False,
        ))

    ov_mock.show_status.assert_called()
    ov_mock.show_answer.assert_called_once()
    assert "chatgpt.com/?q=Virat+Kohli" in ov_mock.show_answer.call_args.args[1]
