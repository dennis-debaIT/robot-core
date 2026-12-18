"""Schlüssel je Anbieter, zweiter KI-Anbieter und Rückfall."""
from __future__ import annotations

import pytest

from app.api.routers import system
from app.brain import llm_client
from app.database.db import get_connection, init_db, read_state, write_state


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    init_db()
    from types import SimpleNamespace
    monkeypatch.setattr(system, "get_core", lambda: SimpleNamespace(audit=SimpleNamespace(log=lambda **k: None)))
    monkeypatch.setattr(system, "_run_llm_test", lambda: {"ok": True, "reply": "Hallo"})
    monkeypatch.setattr(system, "_run_secondary_test", lambda: {"ok": True, "reply": "Hallo", "model": "x", "ms": 1})
    with get_connection() as conn:
        write_state(conn, "llm_config", None)
        write_state(conn, llm_client.SECONDARY_STATE_KEY, None)
    yield


def _cfg():
    with get_connection() as conn:
        return read_state(conn, "llm_config", {}) or {}


def _save(**kw):
    payload = {"api_provider": "groq", "api_url": "https://groq/x", "model": "m1", "api_key": ""}
    payload.update(kw)
    return system.save_llm_config(payload)


def test_switching_provider_keeps_each_key():
    _save(api_provider="groq", api_key="gsk_groqkey1234")
    _save(api_provider="gemini", api_url="https://gem/x", model="gemini-3.8-flash", api_key="AIzaGeminiKey9876")
    assert _cfg()["api_key"] == "AIzaGeminiKey9876"
    # zurück zu Groq ohne Key-Eingabe → alter Groq-Key wieder aktiv
    _save(api_provider="groq")
    cfg = _cfg()
    assert cfg["api_key"] == "gsk_groqkey1234"
    assert cfg["api_keys"]["gemini"] == "AIzaGeminiKey9876"


def test_legacy_single_key_is_kept_for_its_provider():
    with get_connection() as conn:
        write_state(conn, "llm_config", {"api_provider": "groq", "api_url": "u", "api_key": "gsk_legacy_abcd", "model": "m"})
    _save(api_provider="gemini", api_key="AIzaNew_5555")
    _save(api_provider="groq")
    assert _cfg()["api_key"] == "gsk_legacy_abcd"


def test_masked_placeholder_does_not_overwrite_key():
    _save(api_provider="groq", api_key="gsk_realkey_1234")
    _save(api_provider="groq", api_key="••••••••1234")
    assert _cfg()["api_key"] == "gsk_realkey_1234"


def test_get_config_masks_keys():
    _save(api_provider="groq", api_key="gsk_groqkey1234")
    _save(api_provider="gemini", api_url="https://gem/x", api_key="AIzaGeminiKey9876")
    d = system.get_llm_config()
    assert "AIzaGeminiKey9876" not in str(d) and "gsk_groqkey1234" not in str(d)
    assert d["keys_set"]["groq"].endswith("1234")
    assert d["keys_set"]["gemini"].endswith("9876")


def test_secondary_uses_shared_key_store_and_keeps_main():
    _save(api_provider="groq", api_key="gsk_groqkey1234")
    system.save_llm_secondary({"api_provider": "gemini", "model": "gemini-3.8-flash", "api_key": "AIzaGeminiKey9876"})
    cfg = _cfg()
    assert cfg["api_provider"] == "groq" and cfg["api_key"] == "gsk_groqkey1234"
    sec = llm_client.secondary_client()
    assert sec is not None
    assert sec.api_key == "AIzaGeminiKey9876"
    assert "generativelanguage" in sec.api_url
    assert sec.model == "gemini-3.8-flash"
    d = system.get_llm_secondary()
    assert d["api_key_set"] and "AIzaGeminiKey9876" not in str(d)
    # Haupt-KI später auf Gemini → nutzt denselben gespeicherten Schlüssel
    _save(api_provider="gemini", api_url="https://gem/x")
    assert _cfg()["api_key"] == "AIzaGeminiKey9876"


def test_secondary_not_used_as_fallback_unless_enabled():
    _save(api_provider="groq", api_key="gsk_groqkey1234")
    system.save_llm_secondary({"api_provider": "gemini", "model": "g", "api_key": "AIzaK_1234", "use_as_fallback": False})
    assert llm_client.secondary_client(require_fallback=True) is None
    system.save_llm_secondary({"api_provider": "gemini", "model": "g", "use_as_fallback": True})
    assert llm_client.secondary_client(require_fallback=True) is not None


def test_router_falls_back_to_secondary(monkeypatch):
    _save(api_provider="groq", api_key="gsk_groqkey1234", model="main-model")
    system.save_llm_secondary({"api_provider": "gemini", "model": "gem-model", "api_key": "AIzaK_1234", "use_as_fallback": True})

    def fake_generate(self, payload, timeout_seconds=15):
        if self.model == "gem-model":
            return {"reply": "von gemini", "provider": "external"}
        raise llm_client.RateLimitError("429")

    monkeypatch.setattr(llm_client.ExternalLLMClient, "generate", fake_generate)
    res = llm_client.LLMRouter().generate({"message": "hi", "messages": [{"role": "user", "content": "hi"}]})
    assert res["reply"] == "von gemini"


def test_test_endpoint_uses_form_values_without_saving(monkeypatch):
    _save(api_provider="groq", api_key="gsk_groqkey1234")
    seen = {}

    def fake_run(client=None):
        seen["client"] = client
        return {"ok": True}

    monkeypatch.setattr(system, "_run_secondary_test", fake_run)
    system.test_llm_secondary({"api_provider": "gemini", "model": "gemini-3.8-flash", "api_key": "AIzaTyped_5678"})
    c = seen["client"]
    assert c.api_key == "AIzaTyped_5678" and c.model == "gemini-3.8-flash"
    assert "generativelanguage" in c.api_url
    assert "gemini" not in (_cfg().get("api_keys") or {})   # nichts gespeichert


def test_gemini_body_has_only_one_token_limit():
    c = llm_client.ExternalLLMClient(config={
        "api_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "api_key": "k", "model": "gemini-3.8-flash", "max_tokens": 300})
    body = c._build_request_body({"messages": [{"role": "user", "content": "hi"}]})
    assert body["max_tokens"] == 300 and "max_completion_tokens" not in body
    g = llm_client.ExternalLLMClient(config={"api_url": "https://api.groq.com/openai/v1/chat/completions",
                                             "api_key": "k", "model": "m", "max_tokens": 300})
    assert "max_completion_tokens" in g._build_request_body({"messages": []})


def test_key_with_spaces_or_dashes_is_rejected():
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        _save(api_provider="gemini", api_key="Mein Schlüssel — AIzaXYZ")
    with pytest.raises(HTTPException):
        system.save_llm_secondary({"api_provider": "gemini", "model": "g", "api_key": "AIza abc"})


def test_reasoning_value_is_learned_per_model(monkeypatch):
    import io
    from urllib import error as uerr
    llm_client._REASONING_LEARNED.clear()
    c = llm_client.ExternalLLMClient(config={
        "api_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "api_key": "k", "model": "gemini-3.5-flash-lite", "max_tokens": 300})
    sent = []

    class _Resp:
        headers = {}

    def fake_urlopen(req, timeout=0):
        import json
        body = json.loads(req.data)
        sent.append(body.get("reasoning_effort"))
        if body.get("reasoning_effort") != "minimal":
            raise uerr.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"Request contains an invalid argument."}'))
        return _Resp()

    monkeypatch.setattr(llm_client.request, "urlopen", fake_urlopen)
    body = c._build_request_body({"messages": [{"role": "user", "content": "hi"}]})
    assert isinstance(c._open_request(body, 5), _Resp)
    assert sent == ["none", "minimal"]
    body2 = c._build_request_body({"messages": [{"role": "user", "content": "hi"}]})
    assert body2["reasoning_effort"] == "minimal"


def test_tool_call_without_tools_is_retried_with_hint(monkeypatch):
    import io
    import json
    from urllib import error as uerr
    c = llm_client.ExternalLLMClient(config={
        "api_url": "https://api.groq.com/openai/v1/chat/completions",
        "api_key": "k", "model": "openai/gpt-oss-20b", "max_tokens": 300})
    sent = []

    class _Resp:
        headers = {}

    def fake_urlopen(req, timeout=0):
        body = json.loads(req.data)
        sent.append(body["messages"])
        if len(sent) == 1:
            raise uerr.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(
                b'{"error":{"message":"Tool choice is none, but model called a tool","code":"tool_use_failed"}}'))
        return _Resp()

    monkeypatch.setattr(llm_client.request, "urlopen", fake_urlopen)
    body = c._build_request_body({"messages": [{"role": "user", "content": "Wetter?"}]})
    assert isinstance(c._open_request(body, 5), _Resp)
    assert len(sent) == 2
    assert sent[1][-1]["role"] == "system" and "ohne Werkzeugaufruf" in sent[1][-1]["content"]
