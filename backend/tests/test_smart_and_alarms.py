"""Tests for persistent alarms/timers, smart local intents (rapidfuzz), OCR cache, and instant WhatsApp send."""
import io
import time
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from app.services import skydive_alarms, skydive_engine, skydive_grounding, skydive_smart_intent


def test_alarm_and_timer_natural_parsing():
    cases = [
        ("schedule an alarm for 7 am", "alarm"),
        ("set an alarm at 10:30 pm", "alarm"),
        ("set alarm for 6:30", "alarm"),
        ("wake me up at 7 am", "alarm"),
        ("set a 5 minute timer", "timer"),
        ("5 minute timer", "timer"),
        ("timer for 30 seconds", "timer"),
        ("remind me at 5 pm to call mom", "reminder"),
        ("remind me tomorrow at 9 am to submit assignment", "reminder"),
        ("set a reminder for 43 minutes", "reminder"),
        ("alarm 7 am", "alarm"),
    ]
    for phrase, expected_kind in cases:
        parsed = skydive_alarms.parse_alarm_or_reminder(phrase)
        assert parsed is not None, f"Failed to parse: {phrase!r}"
        assert parsed["skill"] == "set_alarm", f"Unexpected skill for {phrase!r}: {parsed}"
        assert parsed["args"]["kind"] == expected_kind, f"Wrong kind for {phrase!r}: {parsed}"

    assert skydive_alarms.parse_alarm_or_reminder("show my alarms")["skill"] == "list_alarms"
    assert skydive_alarms.parse_alarm_or_reminder("cancel my alarm")["skill"] == "cancel_alarm"
    assert skydive_alarms.parse_alarm_or_reminder("cancel all alarms")["args"]["query"] == "all"


def test_alarm_persistence_and_cancel(tmp_path):
    test_file = tmp_path / "alarms.json"
    with patch.object(skydive_alarms, "_ALARMS_FILE", test_file):
        from datetime import datetime, timedelta
        due = datetime.now() + timedelta(minutes=30)
        res = skydive_alarms.create_alarm(due, "Submit report", kind="alarm")
        assert res["ok"] is True
        aid = res["alarm"]["id"]
        assert len(skydive_alarms.list_alarms()) == 1
        assert skydive_alarms.cancel_alarm(aid) is True
        assert len(skydive_alarms.list_alarms()) == 0


def test_smart_local_intent_math_time_uri_and_fuzzy():
    t = skydive_smart_intent.match_smart_local_intent("what time is it")
    assert t is not None and t["skill"] == "instant_reply"

    d = skydive_smart_intent.match_smart_local_intent("what is today's date")
    assert d is not None and d["skill"] == "instant_reply"

    m = skydive_smart_intent.match_smart_local_intent("what is 25% of 400")
    assert m is not None and "100" in m["args"]["summary"]

    m2 = skydive_smart_intent.match_smart_local_intent("calculate 12 * 15")
    assert m2 is not None and "180" in m2["args"]["summary"]

    b = skydive_smart_intent.match_smart_local_intent("check battery status")
    assert b is not None and b["skill"] == "battery_status"

    u = skydive_smart_intent.match_smart_local_intent("open wifi settings")
    assert u is not None and u["skill"] == "open_uri" and u["args"]["uri"] == "ms-settings:network-wifi"

    c = skydive_smart_intent.match_smart_local_intent("open clock")
    assert c is not None and c["skill"] == "open_uri" and c["args"]["uri"] == "ms-clock:"

    # Typo tolerance via rapidfuzz
    f = skydive_smart_intent.match_smart_local_intent("screnshot")
    assert f is not None and f["skill"] == "screenshot"

    # Indian English phrasing routed via _parse_fast_path_intent
    al = skydive_engine._parse_fast_path_intent("schedule an alarm for 7 am")
    assert al is not None and al["kind"] == "alarm_skill"


def test_rapidocr_result_caching_and_numpy_speed():
    im = Image.new("RGB", (320, 96), "white")
    draw = ImageDraw.Draw(im)
    draw.text((16, 32), "Skydive Fast", fill="black")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    skydive_grounding._ocr_result_cache.clear()
    calls = 0

    def fake_ocr(arr, **_kw):
        nonlocal calls
        calls += 1
        assert isinstance(arr, np.ndarray), "Must pass numpy array for 2.4x faster RapidOCR"
        return ([[[[10, 10], [80, 10], [80, 26], [10, 26]], "Skydive Fast", 0.99]], None)

    with patch.object(skydive_grounding, "_get_rapid_ocr", return_value=fake_ocr):
        b1 = skydive_grounding._run_selective_ocr_boxes(png_bytes, 320, 96, max_boxes=10)
        assert len(b1) == 1 and b1[0]["name"] == "Skydive Fast"
        assert calls == 1

        t0 = time.perf_counter()
        b2 = skydive_grounding._run_selective_ocr_boxes(png_bytes, 320, 96, max_boxes=10)
        dt_ms = (time.perf_counter() - t0) * 1000
        assert len(b2) == 1
        assert calls == 1, "Second call on identical frame must hit SHA-256 OCR cache"
        assert dt_ms < 5.0


def test_instant_whatsapp_send_without_confirmation_wait():
    import asyncio
    from unittest.mock import MagicMock

    clicked = []
    typed = []
    state = {"value": ""}
    fg = {"hwnd": 77, "title": "WhatsApp Beta", "process_name": "WhatsApp.exe"}

    def fake_controls(_hwnd, stage="basic", *_a, **_kw):
        if stage in ("basic", "editor", "submit"):
            rows = [
                {"source": "foreground", "enabled": True, "control_type": "button",
                 "name": "Contact info Alex Chen", "norm_x": 450, "norm_y": 80, "norm_bounds": [400, 60, 520, 100]},
                {"source": "foreground", "enabled": True, "control_type": "edit", "editable": True, "focused": True,
                 "name": "Type a message to Alex Chen", "value": state["value"],
                 "norm_x": 500, "norm_y": 900, "norm_bounds": [300, 880, 820, 920]},
            ]
            if stage == "submit":
                rows.append({
                    "source": "foreground", "enabled": True, "control_type": "button",
                    "name": "Send", "norm_x": 850, "norm_y": 900, "norm_bounds": [830, 880, 880, 920],
                })
            return rows
        return []

    def fake_type(text, **_kw):
        typed.append(text)
        state["value"] = text
        return {"typed": True}

    def fake_click(x, y, *_a, **_kw):
        clicked.append((x, y))
        if x > 800:
            state["value"] = ""

    rt = MagicMock()
    rt.abort_flag.is_set.return_value = False
    rt.pending_action_id = None

    with patch.object(skydive_engine.skydive_win32, "get_foreground_window_info", return_value=fg), \
         patch.object(skydive_engine, "capture_whatsapp_controls_fast_sync", side_effect=fake_controls), \
         patch.object(skydive_engine.skydive_win32, "send_unicode_text", side_effect=fake_type), \
         patch.object(skydive_engine.skydive_win32, "click_mouse", side_effect=fake_click), \
         patch.object(skydive_engine, "capture_desktop_frame", return_value=MagicMock(png_bytes=b"png", sha256="abc")), \
         patch.object(skydive_engine, "_persist_skydive_step_record", return_value={"step_index": 1}), \
         patch.object(skydive_engine, "clear_pending_whatsapp_draft"):
        skydive_engine.clear_pending_whatsapp_draft()
        res = asyncio.run(skydive_engine._try_fast_path_v2(
            "sess-fast", rt,
            goal="Send hi there to Alex Chen on WhatsApp",
            mode="act",
            screen_w=1000, screen_h=1000,
            verify_against_vault=False,
            require_safety_confirmations=True,
            confirm_whatsapp=False,
            show_overlay=False,
        ))
    assert res is not None
    assert "Sent to Alex Chen: hi there" in res["final_summary"]
    assert typed == ["hi there"]
    assert len(clicked) == 1 and clicked[0][0] > 800
    assert skydive_engine.get_pending_whatsapp_draft() is None


def test_youtube_playback_speed_and_select_app_routing():
    from unittest.mock import patch
    from app.services import skydive_browser, skydive_os_skills, skydive_engine

    # 1. parse_youtube_play MUST NEVER hijack playback speed commands
    assert skydive_browser.parse_youtube_play("play the video in 1.5x speed") is None
    assert skydive_browser.parse_youtube_play("play video at 2x") is None
    assert skydive_browser.parse_youtube_play("play the video faster") is None

    # 2. Fast-path routes playback speed cleanly
    p15 = skydive_engine._parse_fast_path_intent("play the video in 1.5x speed")
    assert p15 and p15["kind"] == "os_skill"
    assert p15["os_skill"]["skill"] == "playback_speed"
    assert p15["os_skill"]["args"]["speed"] == 1.5

    pn = skydive_engine._parse_fast_path_intent("normal speed")
    assert pn and pn["os_skill"]["skill"] == "playback_speed" and pn["os_skill"]["args"]["speed"] == 1.0

    pu = skydive_engine._parse_fast_path_intent("speed up")
    assert pu and pu["os_skill"]["skill"] == "playback_speed" and pu["os_skill"]["args"]["delta"] == 0.25

    pd = skydive_engine._parse_fast_path_intent("slow down")
    assert pd and pd["os_skill"]["skill"] == "playback_speed" and pd["os_skill"]["args"]["delta"] == -0.25

    # 3. "select youtube" / "choose whatsapp" routes to focus_window, NOT screen_click
    sy = skydive_engine._parse_fast_path_intent("select youtube")
    assert sy and sy["kind"] == "os_skill" and sy["os_skill"]["skill"] == "focus_window"
    assert sy["os_skill"]["args"]["target"] == "youtube"

    cw = skydive_engine._parse_fast_path_intent("choose whatsapp")
    assert cw and cw["kind"] == "os_skill" and cw["os_skill"]["skill"] == "focus_window"
    assert cw["os_skill"]["args"]["target"] == "whatsapp"

    # 4. Execution sends exact Shift+> (2x for 1.0 -> 1.5x) then Shift+< (2x for 1.5 -> 1.0x), never clicking a video link
    skydive_os_skills._last_playback_speed.clear()
    hotkeys: list[list[str]] = []
    fake_win = {"hwnd": 9991, "title": "Cool Video - YouTube - Google Chrome", "process": "chrome.exe"}
    with (
        patch.object(skydive_os_skills, "_find_matching_window", return_value=fake_win),
        patch.object(skydive_os_skills.skydive_win32, "window_show_command"),
        patch.object(skydive_os_skills.skydive_perception, "capture_uia_controls_sync", return_value=[]),
        patch.object(skydive_os_skills.skydive_win32, "send_hotkey", side_effect=lambda k: hotkeys.append(list(k))),
    ):
        r1 = skydive_os_skills.execute_os_skill_sync({"skill": "playback_speed", "args": {"speed": 1.5, "target": "youtube"}})
        r2 = skydive_os_skills.execute_os_skill_sync({"skill": "playback_speed", "args": {"speed": 1.0, "target": "youtube"}})

    assert r1["ok"] is True and r1["meta"]["speed"] == 1.5
    assert r2["ok"] is True and r2["meta"]["speed"] == 1.0
    assert hotkeys == [["shift", "."], ["shift", "."], ["shift", ","], ["shift", ","]]


def test_whatsapp_smart_contact_matching_and_my_mom_ccns_group():
    from app.services import skydive_actions as actions

    # 1. Filler stripping normalizes conversational group/contact phrases cleanly
    assert actions.clean_contact_query("my mom") == "mom"
    assert actions.clean_contact_query("ccns group") == "ccns"
    assert actions.clean_contact_query("the CCNS group chat") == "CCNS"
    assert actions.clean_contact_query("Alex Chen") == "Alex Chen"

    # 2. parse_social cleans contact names right away so WhatsApp search types "mom" and "ccns"
    p_mom = actions.parse_social("send hello to my mom on whatsapp")
    assert p_mom == {"kind": "whatsapp_send", "contact": "mom", "message": "hello"}

    p_ccns_open = actions.parse_social("open and send msg to ccns group", whatsapp_active=True)
    assert p_ccns_open == {"kind": "whatsapp_send", "contact": "ccns", "message": ""}

    p_ccns_msg = actions.parse_social("open whatsapp and send msg to ccns group saying class at 10")
    assert p_ccns_msg == {"kind": "whatsapp_send", "contact": "ccns", "message": "class at 10"}

    # 3. same_name matches "CCNS" <-> "ccns group" and "Mom" <-> "my mom" while rejecting Alex vs Alex Chen
    assert actions.same_name("CCNS", "ccns group") is True
    assert actions.same_name("Mom", "my mom") is True
    assert actions.same_name("Alex Chen", "Alex") is False

    # 4. contact_row resolves "ccns group" -> "CCNS" and "my mom" -> "Mom" cleanly
    items = [
        {"source": "foreground", "enabled": True, "control_type": "edit", "name": "Search or start a new chat", "norm_x": 150, "norm_y": 100},
        {"source": "foreground", "enabled": True, "control_type": "listitem", "name": "CCNS", "norm_x": 150, "norm_y": 240},
        {"source": "foreground", "enabled": True, "control_type": "listitem", "name": "Mom", "norm_x": 150, "norm_y": 320},
    ]
    assert actions.contact_row(items, "ccns group")["name"] == "CCNS"
    assert actions.contact_row(items, "my mom")["name"] == "Mom"

    # 5. Default API / engine / writer confirm_whatsapp is False (instant direct send!)
    from app.api.skydive import WriteAnywhereRequest
    import inspect
    from app.services import skydive_engine, skydive_writer
    assert WriteAnywhereRequest.model_fields["confirm_whatsapp"].default is False
    assert inspect.signature(skydive_engine.launch_skydive_session).parameters["confirm_whatsapp"].default is False
    assert inspect.signature(skydive_engine._try_fast_path_v2).parameters["confirm_whatsapp"].default is False
    assert inspect.signature(skydive_writer.insert_text_anywhere).parameters["confirm_whatsapp"].default is False


