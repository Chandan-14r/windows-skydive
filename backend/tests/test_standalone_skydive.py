"""Standalone integration tests for decoupled VERITAS Skydive repository."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.services import camera_rps, skydive_app_packs, skydive_engine, skydive_grounding, skydive_win32


def test_standalone_endpoints_zero_auth_setup_app_packs_and_rps():
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "healthy"

        st = client.get("/api/skydive/status")
        assert st.status_code == 200
        assert st.json()["engine_version"] == "2.6-opensky"

        setup = client.get("/api/skydive/setup")
        assert setup.status_code == 200
        envs = {k["env_var"] for k in setup.json()["keys"]}
        assert "GEMINI_API_KEY" in envs
        assert "OPENAI_API_KEY" in envs
        assert "OLLAMA_BASE_URL" in envs

        packs = client.get("/api/skydive/app-packs")
        assert packs.status_code == 200
        assert packs.json()["count"] >= 6

        c = client.post("/api/skydive/rps/commit")
        assert c.status_code == 200
        assert len(c.json()["commit_hash"]) == 64

        buf = io.BytesIO()
        Image.new("RGB", (120, 90), (2, 2, 2)).save(buf, format="JPEG")
        import base64

        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        res = client.post("/api/skydive/rps/resolve", json={"round_id": c.json()["round_id"], "image_b64": b64})
        assert res.status_code == 200
        assert res.json()["verdict"] == "unclear"
        assert res.json()["proof_valid"] is True


def test_standalone_popup_cancel_whatsapp_draft_and_app_pack_routing():
    assert skydive_engine._parse_fast_path_intent("Click Cancel on the harmful file warning popup")["target_text"] == "Cancel"
    rc = skydive_engine._parse_fast_path_intent("Right click on the API Keys button in Veritas")
    assert rc is not None and rc["button"] == "right" and rc["target_text"] == "API Keys"
    assert skydive_grounding._score_target_match("App Packs (411)", "App Packs") >= 0.88
    wa = skydive_engine._parse_fast_path_intent("type hi in WhatsApp chat")
    assert wa is not None and wa["kind"] == "whatsapp_type_active" and wa["message"] == "hi"
    sp = skydive_engine._parse_fast_path_intent("Next song on Spotify")
    assert sp is not None and sp["kind"] == "app_pack" and sp["pack"]["id"] == "spotify-media"
