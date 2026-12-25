"""Exercise Mark integration without installing or controlling desktop apps in CI."""
import asyncio
import threading
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.pairing import BASE, SITE
from app.services import (
    mark_lviii_worker as worker, skydive_engine as engine, skydive_live_voice as voice,
    skydive_mark as mark, skydive_os_skills as skills,
)


@pytest.mark.parametrize(("goal", "expected"), [
    ("Hey Skydive, show system status", {"action": "status"}),
    ("What apps are open?", {"action": "list"}),
    ("Snap Notepad to the left", {"action": "snap_left", "target": "notepad"}),
    ("Snap window #121-435 right", {"action": "snap_right", "target": "#121-435"}),
    ("Focus window #121-435", {"action": "focus", "target": "#121-435"}),
    ("Maximize window #121-435", {"action": "maximize", "target": "#121-435"}),
    ("Restore Spotify", {"action": "restore", "target": "spotify"}),
    ("Move Edge to the second monitor", {"action": "move_to_monitor", "target": "edge", "monitor": "2"}),
    ("Move this window to monitor 3", {"action": "move_to_monitor", "target": "", "monitor": "3"}),
    ("Move window #121-435 to the next monitor",
     {"action": "move_to_monitor", "target": "#121-435", "monitor": "next"}),
    ("Mute Discord", {"action": "volume", "target": "discord", "value": "mute"}),
    ("Set volume for chrome to 23%", {"action": "volume", "target": "chrome", "value": "23"}),
    ("Set Spotify's volume to 45 percent", {"action": "volume", "target": "spotify", "value": "45"}),
])
def test_command_routing(goal, expected):
    with patch.object(mark, "execute") as execute:
        parsed = engine._parse_fast_path_intent(goal)
        assert parsed["kind"] == "os_skill"
        assert parsed["os_skill"] == {"skill": "mark_lviii", "args": expected, "routed_by": "mark-lviii"}
        execute.assert_not_called()


@pytest.mark.parametrize("text", [
    "mute", "mute audio", "mute system", "volume up", "volume down", "close everything except Edge",
    "write mute Discord", "snap Edge left and click Send", "restore closed tab", "confirm", "thanks",
    "set volume for spotify to 30% then mute chrome", "move files to downloads", "mute ...",
])
def test_does_not_take_over_unrelated_commands(text):
    assert mark.parse(text) is None


def test_identity_and_stale_handle():
    first = dict(hwnd=123, pid=3, title="Notes — Notepad", process="notepad.exe", product="", minimized=False)
    other = dict(first, hwnd=212, pid=4, title="Note", process="notepad++.exe")
    rows = [other, first]
    assert worker.choose_window(rows, "notepad") is first
    assert worker.choose_window(rows, "#123-3") is first
    assert worker.choose_window(rows, "#123-4") is None
    assert worker.choose_window(rows, "notep") is None
    assert not worker.eligible(dict(first, title="Windows Skydive — dashboard"))
    assert not worker.eligible(dict(first, process="windows-skydive.exe"))
    assert worker.eligible(first)


@pytest.mark.parametrize("skill", ["minimize", "maximize"])
def test_missing_app_never_changes_foreground(skill):
    with patch.object(skills, "_find_matching_window", return_value=None), \
         patch.object(skills.skydive_win32, "window_show_command") as change:
        assert not skills.execute_os_skill_sync({"skill": skill, "args": {"target": "missing"}})["ok"]
        change.assert_not_called()


def test_audio_scope_and_readback():
    sessions = [Mock(), Mock()]
    for session in sessions:
        session.GetMasterVolume.return_value = .25
        session.GetMute.return_value = False
    other = Mock()
    audio = {"msedge": sessions, "msedgewebview2": [other]}
    assert worker.set_volume(audio, "edge", "25")["ok"]
    for session in sessions:
        session.SetMasterVolume.assert_called_once_with(.25, None)
    assert not worker.set_volume(audio, "ms", "mute")["ok"]
    assert not worker.set_volume(audio, "edge", "120")["ok"]
    sessions[1].GetMasterVolume.return_value = .8
    assert not worker.set_volume(audio, "edge", "25")["ok"]
    for session in sessions:
        session.GetMute.return_value = True
    assert worker.set_volume(audio, "edge", "mute")["ok"]
    assert not other.mock_calls


def test_pinned_modules_and_absent_installation():
    with pytest.raises(ValueError):
        worker.verify("actions/window_control.py", b"changed")
    with patch.object(mark, "installed", return_value=False), patch.object(mark.subprocess, "Popen") as spawn:
        assert not mark.execute({"action": "status"})["ok"]
        assert skills.parse_os_skill_intent("snap this window left")["skill"] == "snap_left"
        stopped = threading.Event()
        stopped.set()
        assert mark.execute({"action": "status"}, stopped)["summary"] == "Stopped."
        spawn.assert_not_called()


def test_live_voice_preserves_exact_app_and_value():
    assert voice._voice_action_goal("Mute Chrome", "Set Spotify volume to 15%") == "Set Spotify volume to 15%"


def test_dashboard_is_read_only_and_local_and_intent_never_executes():
    with TestClient(app) as client, patch.object(mark, "execute", return_value={"ok": True}) as execute:
        assert client.get(BASE + "/mark-lviii", headers={"Origin": SITE}).status_code == 403
        assert client.post(BASE + "/mark-lviii", json={"action": "volume"}).status_code == 405
        response = client.post(BASE + "/voice/intent", json={"transcript": "List open windows"})
        assert response.json()["intent"]["kind"] == "mark_lviii"
        execute.assert_not_called()
        assert client.get(BASE + "/mark-lviii").json()["ok"]
        execute.assert_called_once_with({"action": "dashboard"})


def test_failed_mark_command_records_one_step_without_screenshot_or_planner():
    rt = engine.ActiveSessionRuntime("mark-test", None, mode="act")
    failure = {"ok": False, "summary": "No such display.", "action": "mark_move_to_monitor"}
    with patch.object(mark, "execute", return_value=failure) as execute, \
         patch.object(engine, "capture_desktop_frame") as capture, \
         patch.object(engine, "_persist_skydive_step_record", return_value={}) as persist:
        res = asyncio.run(engine._try_fast_path_v2(
            "mark-test", rt, goal="Move Edge to monitor 3", mode="act", screen_w=800, screen_h=600,
            verify_against_vault=False, require_safety_confirmations=True, show_overlay=False,
        ))
        assert not res["ok"] and res["step_count"] == 1
        assert res["used_model"] == "mark-lviii" and res["final_summary"] == "No such display."
        assert persist.call_args.kwargs["frame_url"] == ""
        execute.assert_called_once_with({"action": "move_to_monitor", "target": "edge", "monitor": "3"}, rt.abort_flag)
        capture.assert_not_called()
