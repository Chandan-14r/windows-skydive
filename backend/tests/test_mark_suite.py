"""Unit & integration tests for all 8 Windows Skydive Mark LVIII Suite capabilities."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
import time
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.pairing import BASE, SITE
from app.services import (
    skydive_engine as engine,
    skydive_files as files_svc,
    skydive_live_voice as voice,
    skydive_memory as mem_svc,
    skydive_os_skills as skills,
    skydive_plugins as plugins_svc,
    skydive_proactive as pro_svc,
    skydive_providers as prov_svc,
    skydive_research as res_svc,
    skydive_routines as rt_svc,
    skydive_suite as suite_svc,
    skydive_wake as wake_svc,
)


@pytest.fixture()
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mem_svc, "MEMORY_PATH", tmp_path / "memory.json")
    monkeypatch.setattr(wake_svc, "WAKE_PATH", tmp_path / "wake.json")
    monkeypatch.setattr(pro_svc, "PROACTIVE_PATH", tmp_path / "proactive.json")
    monkeypatch.setattr(rt_svc, "ROUTINES_PATH", tmp_path / "routines.json")
    monkeypatch.setattr(res_svc, "TASKS_DIR", tmp_path / "research_tasks")
    monkeypatch.setattr(res_svc, "USER_AGENTS_DIR", tmp_path / "agents")
    monkeypatch.setattr(files_svc, "UNDO_PATH", tmp_path / "file_undo.json")
    monkeypatch.setattr(plugins_svc, "USER_PLUGINS_DIR", tmp_path / "user_plugins")
    monkeypatch.setattr(plugins_svc, "PLUGIN_CONFIG_PATH", tmp_path / "plugins_config.json")
    pro_svc._last_metric_alert.clear()
    wake_svc.reset_cooldown()
    rt_svc._startup_fired.clear()
    rt_svc._idle_last.clear()
    plugins_svc._loaded_once = False
    yield tmp_path


# ── 1. Persistent AI Memory & Personalization ────────────────────────────────

def test_memory_crud_search_budget_and_persona(isolated_data):
    saved = mem_svc.remember("identity", "name", "Chandan", tags=["profile"])
    assert saved["category"] == "identity"
    for i in range(10):
        mem_svc.remember("notes", f"note_{i}", f"Project alpha detail number {i} " + ("x" * 90))
    mem_svc.remember("preferences", "editor", "VS Code")

    hits = mem_svc.search_memory("alpha detail 3")
    assert hits and hits[0]["key"] == "note_3"

    persona = mem_svc.update_persona({"assistant_name": "Jarvis", "user_call_name": "Boss", "tone": "jarvis_formal"})
    assert persona["assistant_name"] == "Jarvis"
    with pytest.raises(ValueError):
        mem_svc.update_persona({"tone": "invalid_tone"})

    prompt = mem_svc.format_memory_for_prompt()
    assert "Jarvis" in prompt and "Boss" in prompt and "Additional memories stored" in prompt
    assert len(prompt) < 2200

    assert mem_svc.forget("preferences", "editor") is True
    assert mem_svc.forget("preferences", "editor") is False

    # Runaway storage guard trims oldest entries cleanly
    mem_svc.MEMORY_MAX_CHARS = 1200
    try:
        res = mem_svc.remember("notes", "latest", "Newest entry kept")
        assert res["trimmed"]
        assert any(e["key"] == "latest" for e in mem_svc.snapshot()["entries"])
    finally:
        mem_svc.MEMORY_MAX_CHARS = 200_000


def test_memory_voice_command_routing(isolated_data):
    parsed = mem_svc.parse_command("Hey Skydive, remember my favorite color is cyan")
    assert parsed == {"action": "remember", "category": "preferences", "key": "favorite color", "value": "cyan"}
    out = mem_svc.execute_command(parsed)
    assert out["ok"] and "cyan" in out["summary"]
    recalled = mem_svc.execute_command(mem_svc.parse_command("What do you remember about color?"))
    assert recalled["ok"] and "cyan" in recalled["summary"]
    assert mem_svc.execute_command(mem_svc.parse_command("Forget my favorite color"))["ok"]


# ── 2. Autonomous Background Research Agents ─────────────────────────────────

def test_research_quote_verification_ssrf_and_agent_parser(isolated_data):
    assert res_svc.quote_support("Istanbul is historic", "İstanbul is historic and vibrant.") == "exact"
    long_q = "one two three four five six seven eight nine ten"
    assert res_svc.quote_support(long_q, "intro one two three four five six seven extra tail") == "partial"
    assert res_svc.quote_support("never appeared anywhere", "actual page content here") == "missing"

    assert res_svc.is_safe_public_url("http://127.0.0.1:8000/api") is False
    assert res_svc.is_safe_public_url("http://localhost/admin") is False
    assert res_svc.is_safe_public_url("http://169.254.169.254/latest/meta-data/") is False
    assert res_svc.is_safe_public_url("file:///C:/Windows/win.ini") is False

    title, body = res_svc.html_to_text("<html><head><title>Doc</title><script>evil()</script></head><body><p>Clean text here.</p></body></html>")
    assert title == "Doc" and "Clean text here." in body and "evil" not in body

    prof = res_svc.parse_agent_profile("---\nname: analyst\ntitle: Analyst\nmode: research\ntools: search_web, fetch_page\n---\nInvestigate deeply.")
    assert prof.name == "analyst" and prof.mode == "research"
    with pytest.raises(ValueError):
        res_svc.parse_agent_profile("no frontmatter here")


def test_research_pipeline_end_to_end_mocked(isolated_data):
    def fake_search(q, max_results=4):
        return [{"title": "Example Docs", "url": "https://example.org/doc", "snippet": "WebGPU improves GPU compute."}]

    def fake_fetch(url):
        return {
            "ok": True,
            "url": url,
            "title": "Example Docs",
            "text": "WebGPU improves GPU compute performance across modern desktop browsers significantly for 3D rendering workloads.",
            "error": "",
        }

    with patch.object(res_svc.skydive_providers, "compose_text_sync", return_value={"ok": False}):
        task = res_svc.start_task(
            "Compare WebGPU performance",
            run_async=False,
            search_fn=fake_search,
            fetch_fn=fake_fetch,
        )
    assert task["status"] == "done"
    assert task["verified_count"] == 1
    assert "Verified Sources" in task["report"]
    assert "https://example.org/doc" in task["report"]
    assert res_svc.get_task(task["id"])["status"] == "done"


# ── 3. Custom Voice Wake Words ───────────────────────────────────────────────

def test_wake_word_matching_cooldown_and_config(isolated_data):
    cfg = wake_svc.update_config({"enabled": True, "phrases": ["hey skydive", "hey nova"], "cooldown_seconds": 5.0})
    assert "hey nova" in cfg["phrases"]

    hit1 = wake_svc.match_transcript("Hey Nova open calculator", enforce_cooldown=True)
    assert hit1["detected"] is True and hit1["phrase"] == "hey nova" and hit1["command"] == "open calculator"

    # Second hit inside cooldown is suppressed
    hit2 = wake_svc.match_transcript("Hey Nova show alerts", enforce_cooldown=True)
    assert hit2["detected"] is False and hit2["cooled_down"] is True

    # Fuzzy match still works when cooldown is bypassed
    fuzzy = wake_svc.match_transcript("hey skydve status", enforce_cooldown=False, source="test")
    assert fuzzy["detected"] is True and fuzzy["score"] >= 0.72
    assert len(wake_svc.get_events()) >= 2

    with pytest.raises(ValueError):
        wake_svc.update_config({"phrases": []})


# ── 4. Proactive System Alerts & Monitors ────────────────────────────────────

def test_proactive_thresholds_cooldown_blocked_topics_and_monitors(isolated_data):
    metrics = {"cpu_percent": 96.0, "ram_percent": 94.0, "disk_percent": 50.0, "battery_percent": 15, "ac_plugged": False}
    fired = pro_svc.evaluate_thresholds(metrics, now_mono=1000.0)
    assert len(fired) == 3  # cpu, ram, battery

    # Immediate repeat suppressed by cooldown
    assert pro_svc.evaluate_thresholds(metrics, now_mono=1050.0) == []
    # Fires again after cooldown window
    assert len(pro_svc.evaluate_thresholds(metrics, now_mono=2500.0)) == 3

    with pytest.raises(ValueError):
        pro_svc.add_monitor("bitcoin price")
    added = pro_svc.add_monitor("Python releases")
    assert added["added"] is True

    mon_alerts = pro_svc.check_monitors(force=True, fetcher=lambda t: {"title": "Python 3.15 released", "url": "https://python.org"})
    assert len(mon_alerts) == 1
    # Same headline hash deduped
    assert pro_svc.check_monitors(force=True, fetcher=lambda t: {"title": "Python 3.15 released", "url": "https://python.org"}) == []

    p1 = pro_svc.build_checkin_prompt()
    p2 = pro_svc.build_checkin_prompt()
    assert p1["rotation"] != p2["rotation"] and "Python releases" in p1["prompt"]


# ── 5. Automated Daily Routines ──────────────────────────────────────────────

def test_routines_rules_quiet_hours_grace_and_execution(isolated_data):
    # Monthly day 31 clamps cleanly to Feb 28 on non-leap year
    after = datetime(2026, 2, 1, 10, 0).astimezone()
    nxt = rt_svc.next_fire({"type": "monthly", "day": 31, "time": "09:00"}, after)
    assert nxt is not None and nxt.month == 2 and nxt.day == 28

    assert rt_svc.in_quiet_hours("23:00-07:00", datetime(2026, 12, 25, 2, 30)) is True
    assert rt_svc.in_quiet_hours("23:00-07:00", datetime(2026, 12, 25, 12, 0)) is False

    # Add once routine that is due now
    due_ts = time.time() - 5
    r = rt_svc.add_routine({
        "name": "Test Once",
        "kind": "say",
        "text": "Hydrate now",
        "trigger": {"type": "time", "rule": {"type": "once", "at_ts": time.time() + 60}},
    })
    # Force next_ts slightly in past and tick
    doc = rt_svc._load_doc()
    for row in doc["routines"]:
        if row["id"] == r["id"]:
            row["next_ts"] = due_ts
    rt_svc._save_doc(doc)
    fired = rt_svc.tick(now_ts=time.time())
    assert r["id"] in fired
    # Once routine disables itself after running
    updated = next(x for x in rt_svc.snapshot()["routines"] if x["id"] == r["id"])
    assert updated["enabled"] is False and updated["runs"] == 1

    # System routine cannot be deleted
    with pytest.raises(ValueError):
        rt_svc.delete_routine("r_morning")
    assert "System:" in rt_svc.build_daily_briefing() or "alarms" in rt_svc.build_daily_briefing()


# ── 6. AI-Powered Safe File Management ───────────────────────────────────────

def test_files_sandbox_organize_duplicates_and_undo(isolated_data, monkeypatch):
    sandbox = isolated_data / "home_dl"
    sandbox.mkdir()
    monkeypatch.setattr(files_svc, "safe_roots", lambda: [sandbox.resolve()])

    with pytest.raises(ValueError):
        files_svc.resolve_safe_path(str(isolated_data.parent / "outside.txt"), allow_missing=True)
    with pytest.raises(ValueError):
        files_svc.resolve_safe_path(str(sandbox / ".env"), allow_missing=True)

    (sandbox / "photo.png").write_bytes(b"a" * 2048)
    (sandbox / "photo_copy.png").write_bytes(b"a" * 2048)
    (sandbox / "notes.pdf").write_bytes(b"b" * 1500)
    (sandbox / ".env").write_text("SECRET=1", encoding="utf-8")

    listing = files_svc.list_folder(str(sandbox))
    assert not any(it["name"] == ".env" for it in listing["items"])

    dups = files_svc.find_duplicates(str(sandbox))
    assert len(dups["groups"]) == 1 and dups["reclaimable_bytes"] == 2048

    plan = files_svc.plan_organize(str(sandbox))
    assert plan["total"] == 3 and plan["by_category"]["Images"] == 2 and plan["by_category"]["Documents"] == 1

    applied = files_svc.apply_organize(str(sandbox), moves=plan["moves"])
    assert applied["moved"] == 3
    assert (sandbox / "Images" / "photo.png").exists()
    assert (sandbox / "Documents" / "notes.pdf").exists()

    undone = files_svc.undo_last()
    assert undone["ok"] is True
    assert (sandbox / "photo.png").exists() and (sandbox / "notes.pdf").exists()


# ── 7. Plugin Ecosystem ──────────────────────────────────────────────────────

def test_plugins_bundled_install_toggle_and_timeout(isolated_data):
    plugins = plugins_svc.reload_plugins()
    names = {p["name"] for p in plugins}
    assert {"system_notes", "unit_converter"} <= names
    assert all(p["enabled"] for p in plugins if p["source"] == "bundled")

    conv = plugins_svc.run_plugin("unit_converter", {"value": 10, "from_unit": "km", "to_unit": "mi"})
    assert conv["ok"] and "6.214 mi" in conv["summary"]

    inst = plugins_svc.install_plugin(
        "slow_test",
        'import time\nPLUGIN={"name":"slow_test","description":"slow","parameters":{"type":"OBJECT","properties":{}}}\ndef run(parameters):\n time.sleep(2)\n return "late"\n',
    )
    assert inst["ok"] and inst["enabled"] is False
    assert plugins_svc.run_plugin("slow_test")["ok"] is False  # disabled by default

    plugins_svc.set_enabled("slow_test", True)
    timed_out = plugins_svc.run_plugin("slow_test", timeout_sec=0.5)
    assert timed_out["ok"] is False and "timed out" in timed_out["summary"]

    bad = plugins_svc.install_plugin("bad_meta", "x = 1\n")
    assert bad["ok"] is False


# ── 8. Groq 404 pinned-model fallback fix ────────────────────────────────────

def test_groq_pinned_model_keeps_default_fallbacks():
    cands = prov_svc._select_compat_candidates({"is_groq": True, "model": "llama-3.3-70b-versatile", "base_url": prov_svc.GROQ_DEFAULT_BASE_URL})
    assert cands[0] == "llama-3.3-70b-versatile"
    assert prov_svc.GROQ_DEFAULT_MODELS[0] in cands


# ── Integration Tests (FastAPI, Routing, Engine & Live Voice) ────────────────

def test_api_suite_endpoints_and_origin_boundary(isolated_data):
    with TestClient(app) as client:
        # Cross-origin blocked by DesktopBoundary
        assert client.get(BASE + "/memory", headers={"Origin": SITE}).status_code == 403
        assert client.get(BASE + "/plugins", headers={"Origin": SITE}).status_code == 403

        assert client.post(BASE + "/memory", json={"category": "identity", "key": "city", "value": "Bengaluru"}).json()["ok"]
        assert client.get(BASE + "/memory").json()["total"] == 1
        assert client.post(BASE + "/memory/search", json={"query": "Bengaluru"}).json()["results"]

        assert client.get(BASE + "/research/agents").json()["agents"]
        assert client.put(BASE + "/wake", json={"phrases": ["hey skydive", "hey buddy"]}).json()["ok"]
        assert client.post(BASE + "/wake/test", json={"transcript": "hey buddy status"}).json()["detected"] is True

        assert client.get(BASE + "/proactive").json()["config"]["enabled"] is True
        assert client.post(BASE + "/proactive/monitors", json={"topic": "bitcoin"}).status_code == 400
        assert client.post(BASE + "/proactive/monitors", json={"topic": "NASA Artemis"}).json()["ok"]

        assert client.get(BASE + "/routines").json()["routines"]
        assert client.post(BASE + "/routines/r_morning/run").json()["ok"]

        assert client.get(BASE + "/plugins").json()["plugins"]
        assert client.post(BASE + "/plugins/unit_converter/run", json={"parameters": {"value": 100, "from_unit": "c", "to_unit": "f"}}).json()["ok"]
        assert client.post(BASE + "/voice/intent", json={"transcript": "Remember my name is Alex"}).json()["intent"]["kind"] == "mark_lviii"


def test_engine_routing_and_live_voice_memory_injection(isolated_data):
    mem_svc.remember("identity", "user", "Arjun")
    mem_svc.update_persona({"assistant_name": "Skydive Prime"})
    sys_prompt = voice._build_live_system_prompt()
    assert "Arjun" in sys_prompt and "Skydive Prime" in sys_prompt

    rt = engine.ActiveSessionRuntime("suite-test", None, mode="act")
    with patch.object(engine, "capture_desktop_frame") as capture, \
         patch.object(engine, "_persist_skydive_step_record", return_value={}) as persist:
        res = asyncio.run(engine._try_fast_path_v2(
            "suite-test", rt, goal="Remember my favorite language is Python", mode="act",
            screen_w=800, screen_h=600, verify_against_vault=False,
            require_safety_confirmations=True, show_overlay=False,
        ))
    assert res["ok"] is True
    assert res["used_model"] == "mark-lviii-suite"
    assert persist.call_args.kwargs["frame_url"] == ""
    capture.assert_not_called()
