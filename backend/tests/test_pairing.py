from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from app.main import app
from app.pairing import BASE, SITE, Pairing

WEB = {"Origin": SITE}
LOCAL = {"Origin": "http://127.0.0.1:8000", "X-Skydive-Local": "1"}


def test_code_expires_and_limits_guesses():
    pairing = Pairing()
    code = pairing.generate()
    for _ in range(5):
        with pytest.raises(HTTPException):
            pairing.redeem("wrong")
    with pytest.raises(HTTPException):
        pairing.redeem(code)
    code = pairing.generate()
    pairing.until = -1
    with pytest.raises(HTTPException):
        pairing.redeem(code)
    token = pairing.redeem(pairing.generate())
    assert pairing.valid("Bearer " + token)
    pairing.expires = -1
    assert not pairing.valid("Bearer " + token)


def test_web_pairing():
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post(BASE+"/pair-code", headers=WEB).status_code == 403
        assert client.get(BASE+"/catalog", headers=WEB).status_code == 401
        assert client.get(BASE+"/status", headers={"Origin":"https://fake.example"}).status_code == 403
        assert client.get(BASE+"/status", headers={"Host":"evil.test"}).status_code == 403
        assert client.post(BASE+"/pair-code", headers={"Origin":LOCAL["Origin"]}).status_code == 403
        res = client.options(BASE+"/pair", headers={**WEB, "Access-Control-Request-Method":"POST"})
        assert res.status_code == 204
        assert res.headers["access-control-allow-origin"] == SITE
        code = client.post(BASE+"/pair-code", headers=LOCAL).json()["code"]
        assert code.startswith("8000-")
        payload = {"code":code.split("-")[1]}
        token = client.post(BASE+"/pair", headers=WEB, json=payload).json()["token"]
        assert client.post(BASE+"/pair", headers=WEB, json=payload).status_code == 403
        headers = {**WEB, "Authorization": "Bearer "+token}
        assert client.get(BASE+"/app-packs", headers=headers).json()["count"] >= 7
        for path in ("/setup", "/snapshot", "/stream-desktop", "/rps/cam-stream", "/confirm-token/123"):
            assert client.get(BASE+path, headers=headers).status_code == 403
        for path in ("/setup/keys","/app-packs","/pair-code"):
            assert client.post(BASE+path, headers=headers).status_code == 403
        with patch("app.api.skydive.launch_skydive_session") as launch, \
                patch("app.api.skydive.serialize_skydive_session", return_value={"status":"running"}):
            assert client.post(BASE+"/sessions", headers=headers, json={
                "goal":"simulated", "require_safety_confirmations":False}).status_code == 200
            assert launch.call_args.kwargs["require_safety_confirmations"] is True
        assert client.post(BASE+"/disconnect",headers=headers).status_code == 200
        assert client.get(BASE+"/app-packs",headers=headers).status_code == 401


def test_pair_ping_and_lna_headers():
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        ping = client.get(BASE + "/pair-ping", headers=WEB)
        assert ping.status_code == 200
        assert ping.json()["ok"] is True
        assert ping.json()["app"] == "windows-skydive"
        assert ping.headers["access-control-allow-origin"] == SITE
        assert "access-control-request-private-network" in ping.headers["vary"].lower()
        opt = client.options(
            BASE + "/pair-ping",
            headers={**WEB, "Access-Control-Request-Method": "GET", "Access-Control-Request-Private-Network": "true"},
        )
        assert opt.status_code == 204
        assert opt.headers["access-control-allow-private-network"] == "true"
        assert client.get(BASE + "/pair-ping", headers={"Origin": "https://evil.example"}).status_code == 403
        ipv6_local = {"Origin": "http://[::1]:8000", "X-Skydive-Local": "1"}
        assert client.post(BASE + "/pair-code", headers=ipv6_local).status_code == 200
        state = client.get(BASE + "/pair-state").json()
        assert state["connected"] is False
        assert state["code_expires_in_sec"] > 0


def test_voice_transcribe_paired_and_provider_fallback(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from app.config import settings

    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "openai_base_url", "")

    fake_wav = b"RIFF" + b"\x24\x00\x00\x00" + b"WAVE" + b"fmt " + b"\x00" * 32

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Unpaired remote origin rejected with 401
        assert client.post(
            BASE + "/voice/transcribe",
            headers={**WEB, "Content-Type": "audio/wav"},
            content=fake_wav,
        ).status_code == 401

        # Pair properly
        code = client.post(BASE + "/pair-code", headers=LOCAL).json()["code"].split("-")[1]
        token = client.post(BASE + "/pair", headers=WEB, json={"code": code}).json()["token"]
        headers = {**WEB, "Authorization": "Bearer " + token, "Content-Type": "audio/wav"}

        # With no keys configured -> 503 with actionable message
        r503 = client.post(BASE + "/voice/transcribe", headers=headers, content=fake_wav)
        assert r503.status_code == 503
        assert "Chrome/Edge" in r503.json()["detail"]

        # With Groq key configured -> uses OpenAI-compatible Whisper fallback
        monkeypatch.setattr(settings, "openai_api_key", "gsk_dummy_test_key")
        fake_res = MagicMock(text="open calculator")
        fake_client = MagicMock()
        fake_client.audio.transcriptions.create = AsyncMock(return_value=fake_res)
        with patch("openai.AsyncOpenAI", return_value=fake_client):
            r_ok = client.post(BASE + "/voice/transcribe", headers={**headers, "Content-Type": "audio/wav; charset=binary"}, content=fake_wav)
        assert r_ok.status_code == 200
        assert r_ok.json() == {"transcript": "open calculator", "provider": "groq"}

        client.post(BASE + "/disconnect", headers={**WEB, "Authorization": "Bearer " + token})
