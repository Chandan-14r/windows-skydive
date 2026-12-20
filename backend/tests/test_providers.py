"""Tests for OpenAI-compatible & open-source provider resolution, probing, compose, planning, and env security."""

from __future__ import annotations

import io
import json
import urllib.error
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.config import settings
from app.services import skydive_app_packs, skydive_providers


@pytest.fixture(autouse=True)
def _clean_provider_state(monkeypatch, tmp_path):
    """Isolate settings, env vars, caches, cooldowns, and .env file per test."""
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
    skydive_providers.invalidate_provider_cache()
    with skydive_providers._cooldown_lock:
        skydive_providers._model_cooldowns.clear()
    yield
    skydive_providers.invalidate_provider_cache()
    with skydive_providers._cooldown_lock:
        skydive_providers._model_cooldowns.clear()


def test_resolve_openai_compat_configs(monkeypatch):
    # Unconfigured by default
    assert skydive_providers.is_openai_compat_configured() is False
    cfg_none = skydive_providers.resolve_openai_compat_config()
    assert cfg_none["configured"] is False

    # Groq gsk_* auto-detection preserved when OPENAI_BASE_URL is empty
    monkeypatch.setattr(settings, "openai_api_key", "gsk_test_secret_12345")
    cfg_groq = skydive_providers.resolve_openai_compat_config()
    assert cfg_groq["configured"] is True
    assert cfg_groq["base_url"] == "https://api.groq.com/openai/v1"
    assert cfg_groq["is_groq"] is True
    assert cfg_groq["is_local"] is False

    # Standard OpenAI key
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-openai-9999")
    cfg_oai = skydive_providers.resolve_openai_compat_config()
    assert cfg_oai["configured"] is True
    assert cfg_oai["base_url"] == "https://api.openai.com/v1"
    assert cfg_oai["is_groq"] is False

    # Custom endpoint with API key (e.g. OpenRouter)
    monkeypatch.setattr(settings, "openai_base_url", "https://openrouter.ai/api/v1/")
    monkeypatch.setattr(settings, "openai_model", "meta-llama/llama-3.3-70b-instruct")
    cfg_or = skydive_providers.resolve_openai_compat_config()
    assert cfg_or["configured"] is True
    assert cfg_or["base_url"] == "https://openrouter.ai/api/v1"
    assert cfg_or["model"] == "meta-llama/llama-3.3-70b-instruct"
    assert cfg_or["is_local"] is False

    # Zero-key local open-source server (LM Studio / vLLM / llama.cpp)
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "openai_base_url", "http://127.0.0.1:1234/v1")
    monkeypatch.setattr(settings, "openai_model", "")
    cfg_local = skydive_providers.resolve_openai_compat_config()
    assert skydive_providers.is_openai_compat_configured() is True
    assert cfg_local["configured"] is True
    assert cfg_local["base_url"] == "http://127.0.0.1:1234/v1"
    assert cfg_local["api_key"] == skydive_providers.LOCAL_NO_KEY_PLACEHOLDER
    assert cfg_local["is_local"] is True
    assert cfg_local["is_groq"] is False

    # Unsafe scheme rejected cleanly
    monkeypatch.setattr(settings, "openai_base_url", "javascript:alert(1)")
    assert skydive_providers.is_openai_compat_configured() is False


def test_probe_openai_compat_caching_and_invalidation(monkeypatch):
    monkeypatch.setattr(settings, "openai_base_url", "http://127.0.0.1:1234/v1")
    calls = 0

    class _FakeResp:
        def __init__(self, body: bytes):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0.4):
        nonlocal calls
        calls += 1
        assert req.full_url == "http://127.0.0.1:1234/v1/models"
        assert "Authorization" not in req.headers
        return _FakeResp(json.dumps({"data": [{"id": "qwen2.5-7b-instruct"}, {"id": "llama-3.2-3b"}]}).encode())

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        first = skydive_providers.probe_openai_compat_sync()
        second = skydive_providers.probe_openai_compat_sync()
        assert first["configured"] is True
        assert first["online"] is True
        assert first["is_local"] is True
        assert first["model"] == "qwen2.5-7b-instruct"
        assert first["models"] == ["qwen2.5-7b-instruct", "llama-3.2-3b"]
        assert calls == 1, "Second probe should hit cache"

        skydive_providers.invalidate_provider_cache()
        third = skydive_providers.probe_openai_compat_sync()
        assert third["online"] is True
        assert calls == 2

        fourth = skydive_providers.probe_openai_compat_sync(force=True)
        assert fourth["online"] is True
        assert calls == 3


def test_probe_openai_compat_redacts_secrets_on_auth_error(monkeypatch):
    secret = "sk-very-secret-key-987654"
    monkeypatch.setattr(settings, "openai_api_key", secret)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.example.com/v1")

    err = urllib.error.HTTPError(
        url="https://api.example.com/v1/models",
        code=401,
        msg=f"Unauthorized for {secret}",
        hdrs=None,
        fp=io.BytesIO(b"invalid_api_key"),
    )
    with patch("urllib.request.urlopen", side_effect=err):
        res = skydive_providers.probe_openai_compat_sync(force=True)
    assert res["configured"] is True
    assert res["online"] is False
    assert secret not in res["error"]
    assert "401" in res["error"] or "Authentication" in res["error"]


def test_compose_text_routing_and_strict_ollama_isolation(monkeypatch):
    # 1. All unconfigured + Ollama offline -> actionable no_provider_configured
    with patch.object(skydive_providers, "probe_ollama_sync", return_value={"available": False, "models": []}):
        res = skydive_providers.compose_text_sync("Write a short thank you note")
    assert res["ok"] is False
    assert res["error_code"] == "no_provider_configured"

    # 2. Strict ai_provider="ollama" privacy isolation: even with cloud keys configured, NEVER calls cloud when Ollama is offline
    monkeypatch.setattr(settings, "ai_provider", "ollama")
    monkeypatch.setattr(settings, "openai_api_key", "sk-cloud-key-123456")
    monkeypatch.setattr(settings, "gemini_api_key", "AIzaSyCloudKey1234567890")
    with patch.object(skydive_providers, "probe_ollama_sync", return_value={"available": False, "models": []}), \
         patch.object(skydive_providers, "_compose_via_openai_compat", side_effect=AssertionError("Must not call OpenAI in ollama mode")), \
         patch.object(skydive_providers, "_compose_via_gemini", side_effect=AssertionError("Must not call Gemini in ollama mode")):
        isolated = skydive_providers.compose_text_sync("Draft email")
    assert isolated["ok"] is False
    assert isolated["provider"] == "ollama"
    assert isolated["error_code"] == "provider_unreachable"

    # 3. "auto" local-first: Ollama succeeds first when online
    monkeypatch.setattr(settings, "ai_provider", "auto")
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:3b")

    class _OllamaResp:
        def read(self):
            return json.dumps({"message": {"content": "Thanks so much, Alex!"}}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    with patch.object(skydive_providers, "probe_ollama_sync", return_value={
        "available": True, "base_url": "http://127.0.0.1:11434",
        "models": ["qwen2.5:3b"], "vision_models": [], "chat_models": ["qwen2.5:3b"], "preferred_model": "qwen2.5:3b",
    }), patch("urllib.request.urlopen", return_value=_OllamaResp()):
        auto_local = skydive_providers.compose_text_sync("Thank Alex", tone="friendly")
    assert auto_local["ok"] is True
    assert auto_local["provider"] == "ollama"
    assert auto_local["model"] == "qwen2.5:3b"
    assert "Thanks so much" in auto_local["text"]

    # 4. "auto" falls back to zero-key openai_compat when Ollama is offline
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "openai_base_url", "http://127.0.0.1:1234/v1")
    monkeypatch.setattr(settings, "openai_model", "llama-3.2-3b-instruct")
    fake_client = MagicMock()
    fake_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Local vLLM draft"))]
    )
    with patch.object(skydive_providers, "probe_ollama_sync", return_value={"available": False, "models": []}), \
         patch("openai.OpenAI", return_value=fake_client) as mock_oai:
        auto_compat = skydive_providers.compose_text_sync("Draft note")
    assert auto_compat["ok"] is True
    assert auto_compat["provider"] == "openai_compat"
    assert auto_compat["model"] == "llama-3.2-3b-instruct"
    assert auto_compat["text"] == "Local vLLM draft"
    assert mock_oai.call_args.kwargs["api_key"] == skydive_providers.LOCAL_NO_KEY_PLACEHOLDER
    assert mock_oai.call_args.kwargs["base_url"] == "http://127.0.0.1:1234/v1"

    # 5. Explicit Gemini compose
    fake_genai_client = MagicMock()
    fake_genai_client.models.generate_content.return_value = SimpleNamespace(text="Gemini summary text")
    with patch("google.genai.Client", return_value=fake_genai_client):
        gem_res = skydive_providers.compose_text_sync("Summarize", mode="summarize", provider="gemini")
    assert gem_res["ok"] is True
    assert gem_res["provider"] == "gemini"
    assert gem_res["text"] == "Gemini summary text"


@pytest.mark.parametrize("err_exc,expected_code,expected_substr", [
    (RuntimeError("Error code: 401 - invalid_api_key sk-secret-abc123456"), "provider_error", "401"),
    (RuntimeError("Error code: 404 - model not found"), "provider_error", "404"),
    (RuntimeError("Error code: 429 - rate limit exceeded"), "provider_error", "429"),
    (TimeoutError("Request timed out"), "provider_unreachable", "timed out"),
])
def test_compose_text_error_handling_and_redaction(monkeypatch, err_exc, expected_code, expected_substr):
    monkeypatch.setattr(settings, "openai_api_key", "sk-secret-abc123456")
    monkeypatch.setattr(settings, "openai_model", "gpt-4o-mini")
    fake_client = MagicMock()
    fake_client.chat.completions.create.side_effect = err_exc
    with patch("openai.OpenAI", return_value=fake_client):
        res = skydive_providers.compose_text_sync("Hello", provider="openai_compat")
    assert res["ok"] is False
    assert res["error_code"] == expected_code
    assert expected_substr.lower() in res["error"].lower()
    assert "sk-secret-abc123456" not in res["error"]


def test_plan_openai_compat_multimodal_and_response_format_fallbacks(monkeypatch):
    monkeypatch.setattr(settings, "openai_base_url", "http://127.0.0.1:8001/v1")
    monkeypatch.setattr(settings, "openai_model", "oss-model-1")
    calls = []

    class _Status400(Exception):
        status_code = 400

    def fake_create(**kwargs):
        calls.append(kwargs)
        msg_content = kwargs["messages"][0]["content"]
        # Call 1: multimodal (list content) + response_format -> reject 400 (model doesn't support image_url)
        if isinstance(msg_content, list):
            raise _Status400("400 image_url not supported by text model")
        # Call 2: text-only + response_format -> reject 422 (endpoint doesn't support response_format)
        if "response_format" in kwargs:
            err = RuntimeError("422 response_format json_object unsupported")
            err.status_code = 422
            raise err
        # Call 3: text-only without response_format -> returns fenced JSON
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='```json\n{"action":"click","x":500,"y":250,"intent":"click Save"}\n```'))]
        )

    fake_client = MagicMock()
    fake_client.chat.completions.create.side_effect = fake_create

    with patch("openai.OpenAI", return_value=fake_client):
        resp, label = skydive_providers.plan_openai_compat_step_sync(
            "#1 [foreground:button] 'Save' @(500,250)",
            "Click Save",
            "act",
            [],
            png_bytes=b"fake-png-bytes",
        )
    assert len(calls) == 3
    assert isinstance(calls[0]["messages"][0]["content"], list)
    assert isinstance(calls[1]["messages"][0]["content"], str) and "response_format" in calls[1]
    assert isinstance(calls[2]["messages"][0]["content"], str) and "response_format" not in calls[2]
    assert label == "openai-compat/oss-model-1"
    fc = resp.candidates[0].content.parts[0].function_call
    assert fc.name == "click"
    assert fc.args["x"] == 500 and fc.args["y"] == 250


def test_plan_openai_compat_per_model_cooldown_rotation(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "gsk_test_1234567890")
    tried_models = []

    def fake_create(**kwargs):
        m = kwargs["model"]
        tried_models.append(m)
        if m == skydive_providers.GROQ_DEFAULT_MODELS[0]:
            err = RuntimeError("429 Too Many Requests")
            err.status_code = 429
            raise err
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"action":"done","summary":"Finished"}'))]
        )

    fake_client = MagicMock()
    fake_client.chat.completions.create.side_effect = fake_create

    with patch("openai.OpenAI", return_value=fake_client):
        _, label1 = skydive_providers.plan_openai_compat_step_sync("ui", "Finish", "act", [])
        _, label2 = skydive_providers.plan_openai_compat_step_sync("ui", "Finish", "act", [])

    assert tried_models == [
        skydive_providers.GROQ_DEFAULT_MODELS[0],
        skydive_providers.GROQ_DEFAULT_MODELS[1],
        skydive_providers.GROQ_DEFAULT_MODELS[1],  # first model skipped while in cooldown
    ]
    assert label1 == f"groq-uia/{skydive_providers.GROQ_DEFAULT_MODELS[1]}"
    assert label2 == f"groq-uia/{skydive_providers.GROQ_DEFAULT_MODELS[1]}"


def test_save_api_keys_security_validation_clearing_and_redaction(tmp_path):
    # Reject newline injection in any field
    for bad_kw in (
        {"gemini_api_key": "AIza123\nOPENAI_API_KEY=evil"},
        {"openai_api_key": "sk-123\r\nEVIL=1"},
        {"openai_base_url": "http://127.0.0.1:1234/v1\nEVIL=1"},
        {"openai_model": "qwen\nEVIL=1"},
        {"ollama_model": "qwen2.5\rEVIL=1"},
        {"overlay_hotkey": "alt+space\nEVIL=1"},
    ):
        with pytest.raises(ValueError):
            skydive_app_packs.save_api_keys_to_env(**bad_kw)

    # Reject unsafe URL schemes & missing hosts
    for bad_url in ("javascript:alert(1)", "file:///etc/passwd", "ftp://example.com/v1", "http:///v1", "not-a-url"):
        with pytest.raises(ValueError):
            skydive_app_packs.save_api_keys_to_env(openai_base_url=bad_url)
        with pytest.raises(ValueError):
            skydive_app_packs.save_api_keys_to_env(ollama_base_url=bad_url)

    # Reject invalid ai_provider
    with pytest.raises(ValueError):
        skydive_app_packs.save_api_keys_to_env(ai_provider="unknown_cloud")

    # Valid save persists cleanly and never returns raw secrets
    secret_gem = "AIzaTestSecretValue12345"
    secret_oai = "sk-TestSecretValue67890"
    status = skydive_app_packs.save_api_keys_to_env(
        gemini_api_key=secret_gem,
        openai_api_key=secret_oai,
        openai_base_url="http://127.0.0.1:1234/v1/",
        openai_model="qwen2.5-coder",
        ollama_model="qwen2.5:3b",
        ai_provider="openai_compat",
        overlay_hotkey="ctrl+shift+space",
    )
    serialized = json.dumps(status)
    assert secret_gem not in serialized
    assert secret_oai not in serialized
    assert status["gemini_configured"] is True
    assert status["groq_or_openai_configured"] is True
    assert status["openai_compat_configured"] is True
    assert status["openai_base_url"] == "http://127.0.0.1:1234/v1"
    assert status["openai_model"] == "qwen2.5-coder"
    assert status["ollama_model"] == "qwen2.5:3b"
    assert status["ai_provider"] == "openai_compat"
    assert status["overlay_hotkey"] == "ctrl+shift+space"

    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "OPENAI_BASE_URL=http://127.0.0.1:1234/v1" in env_text
    assert "AI_PROVIDER=openai_compat" in env_text
    assert "SKYDIVE_OVERLAY_HOTKEY=ctrl+shift+space" in env_text

    # Clearing optional non-secret fields works cleanly
    cleared = skydive_app_packs.save_api_keys_to_env(
        clear_openai_base_url=True,
        openai_model="",
        clear_ollama_model=True,
    )
    assert cleared["openai_base_url"] == ""
    assert cleared["openai_model"] == ""
    assert cleared["ollama_model"] == ""
