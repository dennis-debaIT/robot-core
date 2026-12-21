"""Sprachmodell auf dem eigenen PC (app/brain/home_llm.py)."""
import pytest

from app.brain import home_llm
from app.brain.llm_client import ExternalLLMClient, LLMRouter

M = "qwen/qwen3.5-9b"
PAYLOAD = {"message": "hallo", "messages": [{"role": "user", "content": "hallo"}], "tools": [{"type": "function"}]}


@pytest.fixture
def pc(temp_db, monkeypatch):
    state = {"models": [{"id": M, "loaded": True, "context": 8192}], "down": False, "probes": 0, "calls": [], "loads": []}

    def models(url):
        state["probes"] += 1
        if state["models"] is None:
            raise OSError("aus")
        return state["models"]

    def gen(self, payload, timeout_seconds=15):
        state["calls"].append(("pc" if self.home else "extern", "tools" in payload))
        if self.home and state["down"]:
            raise RuntimeError("weg")
        return {"reply": "vom PC" if self.home else "extern", "provider": "external", "used_fallback": False}

    def stream(self, payload, timeout_seconds=15):
        yield gen(self, payload)["reply"]
    monkeypatch.setattr(home_llm, "models", models)
    monkeypatch.setattr(home_llm, "_load_model", lambda url, model: state["loads"].append(model))
    monkeypatch.setattr(home_llm, "_loading_at", -1e9)
    monkeypatch.setattr(ExternalLLMClient, "generate", gen)
    monkeypatch.setattr(ExternalLLMClient, "stream_generate", stream)
    monkeypatch.setattr(ExternalLLMClient, "is_configured", lambda self: True)
    home_llm._probe.update(at=0.0, ok=False, key=None)
    yield state
    home_llm._probe.update(at=0.0, ok=False, key=None)


def test_off_by_default(pc):
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    assert pc["probes"] == 0                      # Kunden: PC wird nicht einmal gesucht


def test_pc_first_with_full_payload(pc):
    home_llm.save(True, "http://127.0.0.1:18082/v1", M)
    r = LLMRouter().generate(PAYLOAD)
    assert (r["reply"], r["provider"]) == ("vom PC", "home")
    provider, frags, fb = LLMRouter().stream_generate(PAYLOAD)
    assert (provider, "".join(frags), fb) == ("home", "vom PC", False)
    assert pc["calls"] == [("pc", True), ("pc", True)] and pc["probes"] == 1


def test_pc_off_goes_external_and_is_not_probed_every_time(pc):
    home_llm.save(True, "", M)
    pc["models"] = None
    for _ in range(3):
        assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    assert pc["probes"] == 1


def test_unloaded_model_is_loaded_in_background(pc):
    home_llm.save(True, "", M)
    pc["models"] = [{"id": M, "loaded": False, "context": 0}]
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    import time
    time.sleep(0.1)
    assert pc["loads"] == [M]
    home_llm._probe.update(at=0.0, key=None)
    pc["models"] = [{"id": M, "loaded": True, "context": 4096}]          # Prompt passt nicht hinein
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"


def test_failure_during_request(pc):
    home_llm.save(True, "", M)
    pc["down"] = True
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern"
    provider, frags, _ = LLMRouter().stream_generate(PAYLOAD)
    assert "".join(frags) == "extern"
    assert [c[0] for c in pc["calls"]] == ["pc", "extern", "extern"]      # nicht sofort wieder probieren


def test_thinking_is_off_and_url_checked(temp_db):
    c = ExternalLLMClient(config={"api_url": "http://127.0.0.1:18082/v1/chat/completions", "model": M}, home=True)
    body = c._build_request_body({"messages": [], "tools": [{}]})
    assert body["reasoning_effort"] == "none" and body["tools"] and "enable_thinking" not in body
    for bad in ("ftp://x", "kein-url"):
        with pytest.raises(ValueError):
            home_llm.save(True, bad, M)
    with pytest.raises(ValueError):
        home_llm.save(True, "", "")
