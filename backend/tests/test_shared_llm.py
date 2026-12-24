"""Sprachmodell als Dienst des Sync-Servers (app/brain/shared_llm.py)."""
import io
import json
import time

import pytest

from app.brain import home_llm, shared_llm
from app.brain.llm_client import ExternalLLMClient, LLMRouter

PAYLOAD = {"message": "hallo", "messages": [{"role": "user", "content": "hallo"}]}
SSE = b'data: {"choices":[{"delta":{"content":"vom Dienst"}}]}\n\ndata: [DONE]\n\n'


@pytest.fixture
def net(temp_db, monkeypatch):
    """Falscher Sync-Server und falscher externer Anbieter."""
    state = {"status": 200, "sent": [], "extern": 0, "extern_down": False}

    class Conn:
        def request(self, method, path, body=None, headers=None):
            state["sent"].append((method, path, json.loads(body) if body else None, headers))

        def getresponse(self):
            stream = (state["sent"][-1][2] or {}).get("stream")
            data = SSE if stream else json.dumps({"choices": [{"message": {"content": "vom Dienst"}}]}).encode()
            r = io.BytesIO(data if state["status"] == 200 else b'{"detail":"nein"}')
            r.status, r.headers = state["status"], {}
            return r

        def close(self):
            pass
    monkeypatch.setattr(shared_llm, "_connect", lambda t: Conn())
    monkeypatch.setattr(shared_llm, "_headers", lambda: {"X-Erika-Device": "d"})
    monkeypatch.setattr(ExternalLLMClient, "is_configured", lambda self: True)
    real = ExternalLLMClient._open_request

    def extern(self, body, timeout_seconds):
        if type(self) is not ExternalLLMClient:
            return real(self, body, timeout_seconds)
        state["extern"] += 1
        if state["extern_down"]:
            raise RuntimeError("weg")
        r = io.BytesIO(SSE.replace(b"vom Dienst", b"extern") if body.get("stream") else b'{"choices":[{"message":{"content":"extern"}}]}')
        r.headers = {}
        return r
    monkeypatch.setattr(ExternalLLMClient, "_open_request", extern)
    shared_llm._pause.update(until=0.0, reason="")
    yield state
    shared_llm._pause.update(until=0.0, reason="")


def _both():
    provider, frags, _ = LLMRouter().stream_generate(PAYLOAD)
    return LLMRouter().generate(PAYLOAD)["reply"], provider, "".join(frags)


def test_off_by_default(net):
    assert _both() == ("extern", "external", "extern") and not net["sent"]


def test_first_uses_the_service_and_sends_only_needed_fields(net):
    shared_llm.save("zuerst")
    assert _both() == ("vom Dienst", "shared", "vom Dienst") and net["extern"] == 0
    method, path, body, _ = net["sent"][0]
    assert (method, path) == ("POST", "/llm/chat") and set(body) <= {"messages", "temperature", "max_tokens", "stream", "tools", "tool_choice"}


@pytest.mark.parametrize("status,pause", [(503, 60), (403, 600), (429, 600)])
def test_refusal_goes_external_and_is_not_repeated(net, status, pause):
    shared_llm.save("zuerst")
    net["status"] = status
    assert "".join(LLMRouter().stream_generate(PAYLOAD)[1]) == "extern"
    assert LLMRouter().generate(PAYLOAD)["reply"] == "extern" and len(net["sent"]) == 1
    assert shared_llm._pause["until"] - time.monotonic() == pytest.approx(pause, abs=2)


def test_reserve_only_when_external_fails(net):
    shared_llm.save("ersatz")
    assert _both()[0] == "extern" and not net["sent"]
    net["extern_down"] = True
    assert _both() == ("vom Dienst", "shared", "vom Dienst")


def test_not_both_roles(temp_db):
    shared_llm.save("zuerst")
    with pytest.raises(ValueError):
        shared_llm.save(share=True)
    with pytest.raises(ValueError):
        shared_llm.save("quatsch")


# ------------------------------------------------------------- Bereitstellen

def test_request_is_cleaned():
    c = shared_llm.clean_request
    out = c({"messages": [{"role": "user", "content": "x"}], "model": "anderes", "max_tokens": 9999, "temperature": 7, "url": "http://x"})
    assert out == {"messages": [{"role": "user", "content": "x"}], "max_tokens": 400, "temperature": 1.0, "stream": False, "reasoning_effort": "none"}
    assert c({"messages": []}) is None and c("x") is None and c({"messages": [1], "max_tokens": "viel"}) is None


@pytest.fixture
def giver(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(home_llm, "status", lambda cfg=None, start_load=True: (True, ""))
    home_llm.save(True, "http://127.0.0.1:1", "gemma")
    home_llm._slow.update(count=0, until=0.0)

    def urlopen(req, timeout=0):
        calls.append(json.loads(req.data))
        return io.BytesIO(b"data: a\n\ndata: [DONE]\n\n")
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return calls


ASK = json.dumps({"messages": [{"role": "user", "content": "geheim"}], "stream": True, "model": "fremd"})


def test_serves_only_when_shared(giver, caplog):
    out = []
    shared_llm.serve(ASK, out.append)
    assert out == ['{"status": 503}'] and not giver
    shared_llm.save(share=True)
    out.clear()
    shared_llm.serve(ASK, out.append)
    assert out[0] == '{"status": 200}' and b"".join(o for o in out if isinstance(o, bytes)).startswith(b"data: a") and out[-1] == '{"end": true}'
    assert giver[0]["model"] == "gemma" and "geheim" not in caplog.text


def test_busy_card_refuses_instead_of_queueing(giver, monkeypatch):
    shared_llm.save(share=True)
    monkeypatch.setattr(shared_llm, "BUSY_WAIT_S", 0.05)
    out = []
    with shared_llm._slot:
        shared_llm.serve(ASK, out.append)
    assert out == ['{"status": 503}'] and not giver


def test_caller_gone_frees_the_card(giver):
    shared_llm.save(share=True)

    def send(part):
        if isinstance(part, bytes):
            raise OSError("weg")
    shared_llm.serve(ASK, send)
    assert shared_llm._slot.acquire(blocking=False)
    shared_llm._slot.release()


def test_operator_switches_on_but_owner_decides(temp_db):
    from app.brain import shared_llm as SL
    assert SL.set_from_operator("zuerst") == {"use": "zuerst", "by": "betreiber"}
    assert SL.set_from_operator("aus") == {"use": "aus", "by": "betreiber"}
    assert SL.set_from_operator("zuerst")["use"] == "zuerst"
    SL.save("aus")                                                      # Besitzer schaltet ab
    assert SL.set_from_operator("zuerst") == {"use": "aus", "by": "besitzer"}
    SL.save("ersatz")                                                   # selbst eingeschaltet
    assert SL.set_from_operator("aus") == {"use": "ersatz", "by": "besitzer"} == SL.set_from_operator("zuerst")
    assert SL.set_from_operator("quatsch")["use"] == "ersatz"


def test_provider_never_uses_itself(temp_db):
    from app.brain import shared_llm as SL
    SL.save(share=True)
    assert SL.set_from_operator("zuerst")["use"] == "aus" and SL.load()["share"]


def test_only_the_portal_switches_sharing(giver, monkeypatch):
    from unittest.mock import MagicMock
    from app.api.routers import system
    monkeypatch.setattr(system, "get_core", MagicMock())
    assert shared_llm.share_from_operator(True) is True and shared_llm.load()["share"]
    system.save_llm_shared({"share": False})                            # am Gerät wirkungslos
    assert shared_llm.load()["share"] and system.get_llm_shared()["share"]
    home_llm.save(False, "http://127.0.0.1:1", "gemma")
    assert system.get_llm_shared()["share"] is False
    assert shared_llm.share_from_operator(True) is False                # ohne eigenes Modell nichts zu teilen
    home_llm.save(True, "http://127.0.0.1:1", "gemma")
    shared_llm.save("zuerst")
    assert shared_llm.share_from_operator(True) is False and shared_llm.share_from_operator("ja") is False
