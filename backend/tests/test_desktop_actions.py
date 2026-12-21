"""No real desktop input, contacts, audio or network access."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services import skydive_actions as actions, skydive_engine as engine
from app.services import skydive_grounding as grounding, skydive_win32 as win
from app.services import skydive_perception as perception
from app.services import skydive_os_skills as os_skills
from app.services.skydive_live_voice import _voice_action_goal


def item(name, role="button", x=500, y=500, **rest):
    return dict(name=name, control_type=role, source="foreground", enabled=True,
                norm_x=x, norm_y=y, editable=role=="edit", **rest)


def chat(name="Alex", body="", focused=True):
    return [item("Contact info " + name), item("Type a message to " + name, "edit", y=850,
            value=body, focused=focused), item("Send", x=880, y=850), item("Voice call"), item("Video call")]


def video(code="video1", body=""):
    return [item("Address and search bar", "edit", value="https://www.youtube.com/watch?v=" + code),
            item("Add a comment…", "edit", value=body, focused=True), item("Comment", x=630, y=570)]


@pytest.fixture
def desk(monkeypatch, tmp_path):
    engine.clear_pending_whatsapp_draft()
    monkeypatch.setattr(engine.settings, "gemini_api_key", "")
    monkeypatch.setattr(engine.settings, "openai_api_key", "")
    engine.skydive_opensky.local_router.reset()
    api = Mock()
    api.get_foreground_window_info.return_value = {"hwnd": 42, "title": "WhatsApp", "process_name": "WhatsApp.exe"}
    api.send_unicode_text.return_value = {"typed": True}
    scan = Mock()
    monkeypatch.setattr(engine, "skydive_win32", api)
    monkeypatch.setattr(engine, "capture_uia_controls_sync", scan)
    monkeypatch.setattr(engine, "capture_whatsapp_controls_fast_sync", scan)
    monkeypatch.setattr(engine, "SKYDIVE_FRAMES_DIR", tmp_path)
    monkeypatch.setattr(engine, "resolve_app_or_folder_target", lambda name: {"name": name, "launch": "fake"})
    monkeypatch.setattr(engine, "capture_desktop_frame", Mock(return_value=SimpleNamespace(png_bytes=b"", sha256="")))
    monkeypatch.setattr(engine, "_persist_skydive_step_record", Mock(return_value={}))
    async def skip(*args):
        return False
    monkeypatch.setattr(engine, "_async_abortable_sleep", skip)

    def run(command, observations, *, viewer=None):
        observed = iter(observations)
        viewer_rows = iter(viewer or [])
        def next_scan(*args, **kwargs):
            if len(args) > 1 and args[1] == "viewer":
                return next(viewer_rows, [])
            return next(observed)
        scan.side_effect = next_scan
        result = asyncio.run(engine._try_fast_path_v2(
            "test", engine.ActiveSessionRuntime("test", None), goal=command, mode="act",
            screen_w=1920, screen_h=1080, verify_against_vault=False, require_safety_confirmations=True,
            confirm_whatsapp=True, show_overlay=False))
        assert result is not None
        return result["final_summary"]
    yield SimpleNamespace(run=run, api=api, scan=scan)
    engine.clear_pending_whatsapp_draft()


def test_find_draft_confirm_once(desk):
    box = item("Search name, number or @username", "edit", x=130, y=100, focused=True,
               automation_id="_r_12_", value="")
    new = item("New chat", x=280, y=90)
    back = item("Back", x=68, y=90)
    row = item("Alex", "listitem", x=150, y=280)
    matches = [dict(box, name="_r_12_", norm_x=112, value="Alex"), row]
    msg = desk.run("Open WhatsApp and search for Alex and send the msg Hello",
                   [[box, new], [box, back], matches, [matches[0], dict(row, control_type="button")],
                    chat(), chat(), chat(body="Hello")])
    assert "Drafted" in msg
    assert [c.args[0] for c in desk.api.send_unicode_text.call_args_list] == ["Alex", "Hello"]
    assert desk.api.click_mouse.call_count == 2
    desk.api.click_mouse.reset_mock()
    desk.scan.reset_mock()
    assert "Pressed Send" in desk.run("confirm", [chat(body="Hello"), chat()])
    assert not any(len(c.args) > 1 and c.args[1] == "viewer" for c in desk.scan.call_args_list)
    assert "No matching" in desk.run("confirm", [])
    desk.api.click_mouse.assert_called_once()
    desk.api.press_key.assert_not_called()


@pytest.mark.parametrize("send_first", [True, False])
def test_consecutive_whatsapp_recipients(desk, monkeypatch, send_first):
    from app.services import skydive_live_voice as voice
    monkeypatch.setattr(voice, "_recent_voice_dispatches", {})
    monkeypatch.setattr(engine, "resolve_app_or_folder_target",
                        Mock(side_effect=AssertionError("WhatsApp already open")))
    first = desk.run('Type "Hi  one" in WhatsApp chat with Alex', [chat(), chat(body="Hi  one")])
    assert "Drafted WhatsApp message for Alex" in first
    old = engine.get_pending_whatsapp_draft()
    if send_first:
        voice._record_voice_dispatch("confirm", "act", "first")
        assert "Pressed Send for Alex" in desk.run("confirm", [chat(body="Hi  one"), chat()])
        assert "No matching" in desk.run("confirm", [])

    box = item("Search name, number or @username", "edit", x=140, y=130,
               focused=True, value="", automation_id="picker")
    match = [dict(box, name="picker", value="Sam Reed"), item("Sam Reed", "dataitem", x=120, y=310)]
    second = desk.run("Now click on the chat with Sam Reed in WhatsApp Beta and type Hello two",
                      [[item("Back"), item("New chat"), *chat(body="" if send_first else "Hi  one")],
                       [box, item("Back")], match, match, chat("Sam Reed"), chat("Sam Reed", "Hello two")])
    assert "Drafted WhatsApp message for Sam Reed" in second
    assert ("Alex unsent" in second) == (not send_first)
    current = engine.get_pending_whatsapp_draft()
    assert (current["recipient"], current["message"]) == ("Sam Reed", "Hello two")
    assert current["id"] != old["id"]
    assert engine._claim_pending_action(old["id"]) is None
    assert voice._check_recent_voice_duplicate("confirm", "act") is None
    assert [c.args[0] for c in desk.api.send_unicode_text.call_args_list] == ["Hi  one", "Sam Reed", "Hello two"]
    assert desk.api.click_mouse.call_count == 2 + int(send_first)
    assert "Pressed Send for Sam Reed" in desk.run("confirm", [chat("Sam Reed", "Hello two"), chat("Sam Reed")])
    assert "No matching" in desk.run("confirm", [])
    assert desk.api.click_mouse.call_count == 3 + int(send_first)
    assert not engine.get_pending_whatsapp_draft()
    desk.api.press_key.assert_not_called()


@pytest.mark.parametrize("command", [
    "type Hello there in the WhatsApp Beta chat with Sam Reed",
    "Send Hello there to Sam Reed on WhatsApp",
    "Now send Hello there to Sam Reed",
    "Message Sam Reed saying Hello there",
    "Open WhatsApp Beta and type Hello there to Sam Reed",
    "Write Hello there in the chat with Sam Reed on WhatsApp",
])
def test_followup_destination_parsing(desk, command):
    parsed = engine._parse_fast_path_intent(command)
    assert parsed["kind"] == "whatsapp_send"
    assert (parsed["contact"], parsed["message"]) == ("Sam Reed", "Hello there")


def test_unverified_second_chat_cannot_receive_input(desk, monkeypatch):
    async def stop(*args):
        return True
    monkeypatch.setattr(engine, "_async_abortable_sleep", stop)
    engine.set_pending_whatsapp_draft({"hwnd": 42, "recipient": "Alex", "message": "one"})
    assert "exact text" in desk.run("Send it to Sam", [])
    assert "New chat" in desk.run("send two to Sam", [chat(body="one")])
    assert "No matching" in desk.run("confirm", [])
    desk.api.send_unicode_text.assert_not_called()
    desk.api.click_mouse.assert_not_called()


def test_search_field_change_requires_same_identity():
    original = item("Search name, number or @username", "edit", x=290, y=159,
                    focused=True, automation_id="_r_12_", value="")
    filled = dict(original, name="_r_12_", norm_x=271, value="Alex")
    assert actions.verified_search([filled], original, "Alex") == filled
    for changes in (dict(focused=False), dict(value="Alex Chen"), dict(automation_id="_r_13_"),
                    dict(norm_y=890), dict(source="taskbar")):
        assert not actions.verified_search([dict(filled, **changes)], original, "Alex")


@pytest.mark.parametrize("name,body", [("Alex", "edited"), ("Alex Chen", "hello"), ("", "hello")])
def test_confirm_stale_draft(desk, name, body, monkeypatch):
    engine.set_pending_whatsapp_draft({"hwnd":42, "recipient":"Alex", "message":"hello"})
    async def timeout(*args):
        return True
    monkeypatch.setattr(engine, "_async_abortable_sleep", timeout)
    result = desk.run("confirm whatsapp send", [chat(name, body), chat(name, body)])
    assert "Nothing submitted" in result
    desk.api.click_mouse.assert_not_called()
    desk.api.press_key.assert_not_called()


@pytest.mark.parametrize("prefix,mode", [("call","voice"), ("video call","video")])
def test_call(desk, prefix, mode):
    assert "confirm" in desk.run(prefix + " Alex on WhatsApp", [chat(), chat()])
    desk.api.click_mouse.assert_not_called()
    assert "Pressed " + mode in desk.run("confirm", [chat()])
    desk.api.click_mouse.assert_called_once()


def test_ambiguous_contact(desk):
    assert not actions.contact_row([item("Alex"),item("Alex", y=650)],"Alex")
    assert not actions.contact_row([item("Alex Chen")],"Alex")
    assert not actions.recipient([item("Contact info Jay"),item("Type a message to Alex","edit")])
    assert actions.contact_row([item("माँ")],"माँ")
    assert actions.contact_row([item("Mom 12:34 PM preview", "dataitem", x=175, y=340)], "Mom")
    assert not actions.same_name("Mom ❤️", "Mom")
    assert actions.same_name("Mom ❤️", "Mom ❤️")
    assert not actions.contact_row([item("Mommy 12:34 PM preview", "dataitem")], "Mom")


def test_comment(desk):
    desk.api.get_foreground_window_info.return_value = {"hwnd":42,"title":"Python - YouTube","process_name":"msedge.exe"}
    result = desk.run('Add a comment on YouTube saying "Great video!" and send it',
                      [video(),video(),video(body="Great video!")])
    assert "Drafted public" in result
    desk.api.click_mouse.assert_not_called()
    assert "Pressed Comment" in desk.run("confirm", [video(body="Great video!"),video()])
    desk.api.click_mouse.assert_called_once()
    assert not actions.video_id([item("Address and search bar", "edit", value="https://notyoutube.com/watch?v=test")])


def test_comment_changed_page(desk, monkeypatch):
    desk.api.get_foreground_window_info.return_value = {"hwnd":42,"title":"Other - YouTube","process_name":"msedge.exe"}
    engine.set_pending_whatsapp_draft({"hwnd":42,"action":"comment","video":"previous","message":"hi"})
    async def timeout(*args):
        return True
    monkeypatch.setattr(engine,"_async_abortable_sleep",timeout)
    assert "Nothing submitted" in desk.run("confirm", [video(body="hi")])
    desk.api.click_mouse.assert_not_called()


def test_close_whatsapp_media_avoids_window_close(desk):
    assert engine._parse_fast_path_intent("click X")["kind"] == "whatsapp_close_media"
    assert "No WhatsApp media viewer" in desk.run(
        "Click X on WhatsApp photo viewer",
        [], viewer=[[item("Close", x=984, y=18), item("Type a message to Alex", "edit", y=850)]],
    )
    desk.api.click_mouse.assert_not_called()
    assert "Closed the WhatsApp media viewer" in desk.run(
        "Close PDF viewer in WhatsApp",
        [chat()], viewer=[[item("Close media", x=95, y=95)]],
    )
    desk.api.click_mouse.assert_called_once()
    desk.api.press_key.assert_not_called()


def test_message_closes_media_before_drafting(desk):
    result = desk.run("Open WhatsApp and search for Alex and send the msg Hello",
                      [[item("Close media", x=95, y=95), *chat()], chat(), chat(), chat(body="Hello")])
    assert "Drafted WhatsApp message for Alex" in result
    assert desk.api.click_mouse.call_count == 1
    assert desk.api.send_unicode_text.call_args.args[0] == "Hello"
    desk.api.press_key.assert_not_called()


def test_viewer_x_needs_document_and_media_controls(desk):
    close = item("X", x=800, y=80, in_document=True)
    assert not actions.viewer_close([close])
    assert not actions.viewer_close([item("Close", x=980, y=18), item("Download")])
    assert "Closed" in desk.run("Close WhatsApp photo viewer", [chat()],
                                viewer=[[close, item("Zoom in", in_document=True)]])
    desk.api.click_mouse.assert_called_once()


def test_confirm_with_viewer_must_recheck_editor(desk):
    engine.set_pending_whatsapp_draft({"hwnd":42, "recipient":"Alex", "message":"hello"})
    result = desk.run("confirm", [[item("Close media"), *chat(body="hello")], chat(body="changed")])
    assert "Nothing submitted" in result
    desk.api.click_mouse.assert_called_once()
    desk.api.press_key.assert_not_called()


def test_targeted_scan_waits_for_single_consistent_snapshot(monkeypatch):
    queries = []
    def read_control(hwnd, **lookup):
        queries.append(lookup)
        time.sleep(.92)
        return [item("Back"), item("New chat"), *chat()]
    monkeypatch.setattr(perception, "find_uia_control_fast_sync", read_control)
    start = time.perf_counter()
    rows = perception.capture_whatsapp_controls_fast_sync(42, "basic")
    elapsed = time.perf_counter() - start
    assert actions.unique(rows, "New chat")
    assert actions.recipient(rows) == "Alex"
    assert len(queries) == 1 and queries[0]["include_editors"]
    assert {"Back", "New chat", "Close"} <= set(queries[0]["name"])
    assert elapsed < 1.35


def test_search_all_contact_roles_together(monkeypatch):
    seen = []
    def read_control(hwnd, **lookup):
        role = lookup.get("control_type_id")
        seen.append(role)
        if isinstance(role, tuple):
            time.sleep(.08)
            return [item("Alex 12:34 PM preview", "dataitem", x=180, y=300),
                    item("Alexandra", "button", x=180, y=400)]
        if role == 50000:
            time.sleep(.8)
            return None
        time.sleep(.1)
        return item("Search", "edit", x=150, y=100)
    monkeypatch.setattr(perception, "find_uia_control_fast_sync", read_control)
    start = time.perf_counter()
    rows = perception.capture_whatsapp_controls_fast_sync(42, "new_row", "Alex")
    assert time.perf_counter() - start < .5
    assert len(seen) == 2 and (50029, 50007, 50000) in seen
    assert actions.contact_row(rows, "Alex") is not None
    assert actions.contact_row(rows + [item("Alex", "listitem", x=180, y=600)], "Alex") is None


def test_wrapped_editor_and_send_below_it():
    box = item("Type a message to Alex", "edit", x=500, y=620, norm_bounds=[380, 550, 620, 690])
    below = item("Send", x=485, y=750, norm_bounds=[400, 705, 570, 795])
    beside = item("Send message", x=700, y=685, norm_bounds=[675, 675, 725, 695])
    unrelated = item("Send", x=900, y=620, norm_bounds=[880, 600, 920, 640])
    assert actions.submit_button([box, below], box) == below
    assert actions.submit_button([box, beside], box) == beside
    assert not actions.submit_button([box, below, beside], box)
    assert not actions.submit_button([box, unrelated], box)


def test_finished_voice_commands_bypass_planning(desk):
    from app.services.skydive_live_voice import _direct_transcript
    assert _direct_transcript("Click on the second video on the YouTube page")
    assert _direct_transcript("Click the Save button")
    assert _direct_transcript("Now send Hello to Sam")
    assert not _direct_transcript("How do I click the second video?")
    assert not _direct_transcript("Don't click Send")


def test_local_model_precedes_configured_providers(monkeypatch):
    monkeypatch.setattr(engine, "probe_local_ollama", lambda: {
        "available": True, "base_url": "http://127.0.0.1:11434",
        "vision_models": [], "chat_models": ["local-test"],
    })
    monkeypatch.setattr(engine, "get_primary_screen_size", lambda: (1920, 1080))
    monkeypatch.setattr(grounding, "collect_grounded_screen_elements", lambda *a, **k: {"prompt_text": "verified controls"})
    local = Mock(return_value=(object(), "ollama-uia/local-test"))
    monkeypatch.setattr(engine, "_generate_ollama_uia_step_sync", local)
    result = engine._generate_computer_use_step_sync([], "", "fast", latest_png_bytes=b"image", goal="interpret this")
    assert result[1] == "ollama-uia/local-test"
    local.assert_called_once_with("local-test", "http://127.0.0.1:11434", "verified controls",
                                  "interpret this", "act", [])


def test_unrecognized_whatsapp_action_does_not_reach_model(desk):
    summary = desk.run("WhatsApp send someone a message somehow", [])
    assert "could not verify" in summary
    desk.api.click_mouse.assert_not_called()
    desk.api.send_unicode_text.assert_not_called()


def test_live_voice_uses_original_text_and_exact_draft(desk):
    spoken = 'Draft a message to Alex on WhatsApp saying "See  you!"'
    assert _voice_action_goal("Call Bob", "") == ""
    assert _voice_action_goal("Send Bob Hi on WhatsApp", spoken) == spoken
    result = desk.run(spoken, [chat(), chat(), chat(body="See  you!")])
    assert "Drafted" in result
    assert desk.api.send_unicode_text.call_args.args[0] == "See  you!"
    assert "Review" in desk.run("click Send message", [])
    assert "Nothing submitted" in desk.run("confirm", [chat(body="See you!")])
    desk.api.click_mouse.assert_not_called()


def test_model_requires_current_window_and_unique_control(desk):
    fg = dict(hwnd=9, title="Editor", process_name="editor.exe")
    desk.api.get_foreground_window_info.return_value = fg
    proposed = dict(x=500, y=500)
    check = engine._verify_planner_action
    desk.scan.return_value = [item("Save")]
    assert not check("click", proposed, "save file", fg)
    assert check("click", dict(x=250, y=250), "save file", fg)
    assert check("click", proposed, "save file", dict(fg, title="Another file"))
    desk.scan.return_value = [item("Save"), item("Save", y=700)]
    assert check("click", proposed, "save file", fg)
    desk.scan.return_value = [item("Search", "edit", focused=True)]
    assert check("type", dict(text="made-up"), "search for cats", fg)
    assert not check("type", dict(text="cats"), "search for cats", fg)
    fg["process_name"] = "WhatsApp.Root.exe"
    assert check("press_key", dict(key="enter"), "send it", fg)
    desk.api.click_mouse.assert_not_called()


def test_pending_confirmation_is_claimed_once_under_contention(desk):
    from concurrent.futures import ThreadPoolExecutor
    engine.set_pending_whatsapp_draft({"hwnd": 42, "recipient": "Alex", "message": "hi"})
    token = engine.get_pending_whatsapp_draft()["id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(engine._claim_pending_action, [token] * 4))
    assert sum(bool(claim) for claim in claims) == 1
    engine.set_pending_whatsapp_draft({"hwnd": 42, "recipient": "Jay", "message": "hello"})
    assert engine._claim_pending_action(token) is None
    assert engine.get_pending_whatsapp_draft()["recipient"] == "Jay"


def test_command_language_and_confirmation_target(desk):
    parsed = engine._parse_fast_path_intent(
        "Open WhatsApp and search for John and send him a message saying Hello"
    )
    assert parsed["kind"] == "whatsapp_send"
    assert parsed["contact"] == "John"
    assert parsed["message"] == "Hello"
    assert actions.parse_social("Search for WhatsApp on Google") is None
    assert actions.parse_social("Add a comment on YouTube and send it")["kind"] == "social_unclear"
    assert actions.parse_social("Post a comment saying Nice")["active_only"]
    engine.set_pending_whatsapp_draft({"hwnd": 42, "action": "message",
                                       "recipient": "Alex", "message": "hello"})
    assert "does not match" in desk.run("confirm call", [])
    assert engine.get_pending_whatsapp_draft()
    desk.api.click_mouse.assert_not_called()


def test_recent_site_tab_focus(desk):
    fg = {"hwnd": 42, "title": "Windows Skydive", "process_name": "msedge.exe"}
    desk.api.get_foreground_window_info.return_value = fg
    engine._recent_search = (time.monotonic(), 42, "youtube")
    desk.scan.return_value = [item("YouTube - YouTube", "tab", y=20)]
    name = asyncio.run(engine._focus_search_page(engine.ActiveSessionRuntime("test", None),
                                                  fg, 1920, 1080))
    assert name == "YouTube - YouTube"
    desk.api.click_mouse.assert_called_once()
    engine._recent_search = None


def test_click_fast_path(desk, monkeypatch):
    desk.api.get_foreground_window_info.return_value = {"hwnd": 49, "title": "Editor", "process_name": "editor.exe"}
    ocr = Mock(side_effect=AssertionError("unnecessary OCR"))
    monkeypatch.setattr(grounding, "_run_selective_ocr_boxes", ocr)
    monkeypatch.setattr(grounding.skydive_perception, "capture_uia_controls_sync",
                        Mock(return_value=[item("Follow"), item("Following")]))
    assert "Requested click" in desk.run("click the button that says Follow", [])
    desk.api.click_mouse.assert_called_once()
    assert grounding.choose_screen_target([item("Go"),item("Go", x=600)], "Go") == {"ambiguous":True}
    assert not grounding.choose_screen_target([item("Unfollow")], "Follow")


def test_stale_click(desk, monkeypatch):
    monkeypatch.setattr(grounding.skydive_perception,"capture_uia_controls_sync",Mock(return_value=[item("Save")]))
    first = {"hwnd": 49, "title": "Editor", "process_name": "editor.exe"}
    desk.api.get_foreground_window_info.side_effect = [first,first,dict(first, hwnd=99)]
    assert "No click" in desk.run("click Save", [])
    desk.api.click_mouse.assert_not_called()


def test_whatsapp_named_click_is_scoped(desk):
    assert "Requested click" in desk.run("Click New chat", [[item("New chat")]])
    assert desk.scan.call_args.args == (42, "named", "New chat")
    desk.api.click_mouse.assert_called_once()
    assert "confirm" in desk.run("Click the Send message now button", [[item("Send message now")]])
    assert "confirm" in desk.run("Click Audio", [[item("Audio call")]])
    desk.api.click_mouse.assert_called_once()


def test_scroll(monkeypatch):
    monkeypatch.setattr(os_skills, "_scroll_sample", lambda rect: None)
    assert _voice_action_goal("scroll down", "Scroll up") == "Scroll up"
    deltas = []
    monkeypatch.setattr(win,"_send_inputs",lambda batch: deltas.append(batch[0]) or 1)
    monkeypatch.setattr(win,"_make_mouse_input",lambda flag,mouse_data: mouse_data)
    monkeypatch.setattr(win,"get_cursor_pos",lambda: (30,20))
    monkeypatch.setattr(win,"get_foreground_window_info",lambda: {"hwnd":1, "title":"Page",
        "process_name":"chrome.exe","rect":{"left":0,"top":0,"right":1000,"bottom":800}})
    move = Mock()
    monkeypatch.setattr(win,"move_mouse_smooth",move)
    command = engine._parse_fast_path_intent("scroll up 3 notches")
    os_skills.execute_os_skill_sync(command["os_skill"])
    assert deltas == [360]
    win.scroll_mouse(direction="down", magnitude=270, smooth=False)
    assert deltas[1:] == [-120, -120, -120]
    move.assert_called_once()
    assert move.call_args.args == (500,400)
    assert engine._parse_fast_path_intent("a bit more")["opensky"]["direction"] == "up"
    assert engine._parse_fast_path_intent("scroll down a little")["os_skill"]["args"]["magnitude"] == 90


@pytest.mark.parametrize("changes,targets,ok", [
    ([True], [None], True),
    ([False, False, True], [None, 500], True),
    ([False, False, False, False], [None, 500], False),
    ([None], [None], True),
])
def test_scroll_stalled_sidebar(monkeypatch, changes, targets, ok):
    monkeypatch.setattr(win, "get_cursor_pos", lambda: (110, 420))
    monkeypatch.setattr(win, "get_foreground_window_info", lambda: {
        "hwnd": 12, "title": "Test page", "process_name": "chrome.exe",
        "rect": {"left": 0, "right": 1000, "top": 0, "bottom": 800}})
    monkeypatch.setattr(os_skills, "_scroll_sample", lambda rect: object())
    monkeypatch.setattr(os_skills, "_content_changed", Mock(side_effect=changes))
    scroll = Mock()
    monkeypatch.setattr(win, "scroll_mouse", scroll)
    result = os_skills.execute_os_skill_sync(engine._parse_fast_path_intent("Scroll up.")["os_skill"])
    assert result["ok"] == ok
    assert [(c.args[0], c.args[2]) for c in scroll.call_args_list] == [(x, "up") for x in targets]
