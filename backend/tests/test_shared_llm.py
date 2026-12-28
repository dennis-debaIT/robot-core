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


def test_unknown_setting(temp_db):
    with pytest.raises(ValueError):
        shared_llm.save("quatsch")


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


def test_old_provider_flag_is_ignored(temp_db):
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, shared_llm.STATE_KEY, {"use": "aus", "share": True})
    assert "share" not in shared_llm.load() and shared_llm.set_from_operator("zuerst")["use"] == "zuerst"


def test_license_switches_on_but_keeps_an_own_model(temp_db, monkeypatch):
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True})
    assert shared_llm.set_from_operator("zuerst", auto=True) == {"use": "aus", "by": ""}
    assert shared_llm.set_from_operator("zuerst")["use"] == "zuerst"                # von Hand im Portal
    assert shared_llm.set_from_operator("aus")["use"] == "aus"
    monkeypatch.setattr(home_llm, "load", lambda: {})
    assert shared_llm.set_from_operator("zuerst", auto=True) == {"use": "zuerst", "by": "betreiber"}


def test_reported_license_has_only_signed_fields(monkeypatch):
    from app.modules.remote import agent
    from app.services.license_service import LicenseService
    doc = {"plan": "plus", "device_id": "d", "signature": "s", "sync_password": "x", "sync_device_token": "y", "sync_email": "z"}
    monkeypatch.setattr(LicenseService, "load", lambda self: doc)
    monkeypatch.setattr(LicenseService, "status", lambda self: {"valid": True})
    assert agent._license() == {"plan": "plus", "device_id": "d", "signature": "s"}
    monkeypatch.setattr(LicenseService, "status", lambda self: {"valid": False, "reason": "expired"})
    assert agent._license() == {}


def test_without_release_the_service_is_no_model(temp_db, monkeypatch):
    from app.brain import local_llm, no_llm
    monkeypatch.setattr(ExternalLLMClient, "__init__", lambda self, *a, **k: setattr(self, "api_url", "") or setattr(self, "api_key", ""))
    monkeypatch.setattr("app.brain.llm_client.secondary_client", lambda **k: None)
    monkeypatch.setattr(local_llm, "mode", lambda: "off")
    shared_llm.save("zuerst")
    assert no_llm._detect() is False
    shared_llm.failed("nicht freigegeben")
    assert no_llm._detect() is True
    shared_llm._pause.update(until=0.0, reason="")


def test_pictures_have_their_own_way(net, monkeypatch):
    class Sock:
        def settimeout(self, s):
            pass
    real = shared_llm._connect
    monkeypatch.setattr(shared_llm, "_connect", lambda t: type("C", (), {"sock": Sock(), **{n: staticmethod(getattr(c, n)) for c in [real(t)] for n in ("request", "getresponse", "close")}})())
    assert shared_llm.ask_pictures([{"role": "user", "content": "x"}], 8) == "vom Dienst"
    assert net["sent"][-1][1] == "/llm/bild" and net["sent"][-1][2]["stream"] is False
    net["status"] = 429
    with pytest.raises(shared_llm.PictureRefused) as e:
        shared_llm.ask_pictures([], 8)
    assert e.value.status == 429 and shared_llm._pause["until"] == 0.0          # Gespräche laufen weiter
