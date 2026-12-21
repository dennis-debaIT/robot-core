"""Lokales Sprachmodell: zuerst lokal / nur lokal / aus (app/brain/local_llm.py)."""
import pytest

from app.brain import llm_client, local_llm
from app.brain.llm_client import ExternalLLMClient, LLMRouter


@pytest.fixture
def calls(temp_db, monkeypatch):
    class Seen(list):
        pass

    seen = Seen()

    def fake_generate(self, payload, timeout_seconds=15):
        seen.append(("local" if self.local else "external", "tools" in payload, timeout_seconds))
        if self.local and getattr(fake_generate, "local_down", False):
            raise RuntimeError("connection refused")
        return {"reply": "lokal" if self.local else "extern", "provider": "external", "used_fallback": False}

    def fake_stream(self, payload, timeout_seconds=15):
        seen.append(("local" if self.local else "external", "tools" in payload, timeout_seconds))
        if self.local and getattr(fake_generate, "local_down", False):
            raise RuntimeError("connection refused")
        yield "lokal" if self.local else "extern"

    monkeypatch.setattr(ExternalLLMClient, "generate", fake_generate)
    monkeypatch.setattr(ExternalLLMClient, "stream_generate", fake_stream)
    monkeypatch.setattr(ExternalLLMClient, "is_configured", lambda self: True)
    seen.fake = fake_generate
    return seen


PAYLOAD = {"message": "hallo", "messages": [{"role": "user", "content": "hallo"}], "tools": [{"type": "function"}]}


def test_off_uses_external_only(calls):
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    assert [c[0] for c in calls] == ["external"]


def test_first_answers_locally_without_tools(calls):
    local_llm.save("first", "Qwen3.5-0.8B-Q4_K_M")
    r = LLMRouter().generate(PAYLOAD)
    assert r["reply"] == "lokal" and r["provider"] == "local"
    assert calls == [("local", False, local_llm.TIMEOUT_SECONDS)]
    provider, frags, fb = LLMRouter().stream_generate(PAYLOAD)
    assert provider == "local" and "".join(frags) == "lokal" and fb is False


def test_first_falls_back_to_external(calls):
    local_llm.save("first", "Qwen3.5-2B-Q4_K_M")
    calls.fake.local_down = True
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    provider, frags, _ = LLMRouter().stream_generate(PAYLOAD)
    assert "".join(frags) == "extern"
    assert [c[0] for c in calls] == ["local", "external", "local", "external"]


def test_only_never_goes_external(calls):
    local_llm.save("only", "Qwen3.5-0.8B-Q4_K_M")
    calls.fake.local_down = True
    r = LLMRouter().generate(PAYLOAD)
    assert r["reply"] == LLMRouter.LOCAL_UNAVAILABLE_REPLY
    provider, frags, fb = LLMRouter().stream_generate(PAYLOAD)
    assert provider == "unavailable" and fb is True
    with pytest.raises(RuntimeError):
        LLMRouter().generate({"messages": []})
    assert all(c[0] == "local" for c in calls)


def test_local_usage_not_counted(temp_db, monkeypatch):
    from app.brain import llm_usage
    seen = []
    monkeypatch.setattr(llm_usage, "record", lambda *a, **k: seen.append(a))
    ExternalLLMClient(config={"api_url": local_llm.DEFAULT_URL, "model": "x"}, local=True)._record_usage({}, {})
    assert seen == []
    body = ExternalLLMClient(config={"api_url": local_llm.DEFAULT_URL, "model": "x"}, local=True)._build_request_body(
        local_llm.without_tools(PAYLOAD))
    assert "tools" not in body and body["chat_template_kwargs"] == {"enable_thinking": False}


def test_install_flag(temp_db, monkeypatch, tmp_path):
    flag = tmp_path / "local-llm.flag"
    monkeypatch.setenv("LOCAL_LLM_FLAG", str(flag))
    with pytest.raises(RuntimeError):
        local_llm.request_install(["Qwen3.5-0.8B-Q4_K_M"])
    flag.write_text("{}")
    local_llm.request_install(["Qwen3.5-0.8B-Q4_K_M"])
    assert "Qwen3.5-0.8B-Q4_K_M" in flag.read_text()
    with pytest.raises(ValueError):
        local_llm.request_install(["../../etc/passwd"])
    with pytest.raises(ValueError):
        local_llm.save("first", "irgendwas")


def test_local_only_skips_web_search(temp_db):
    from app.integrations.robot_core import RobotCore
    assert RobotCore._local_only() is False
    local_llm.save("only", "Qwen3.5-0.8B-Q4_K_M")
    assert RobotCore._local_only() is True
