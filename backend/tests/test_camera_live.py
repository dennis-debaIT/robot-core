"""Live-Video fürs Handy: Erika vermittelt nur (Angebot, Antwort, Wege), das Bild läuft nie hier durch."""
import asyncio
import json
import time

import pytest

from app.modules.cameras import live

SDP = "v=0\r\nm=audio 9 X\r\na=mid:0\r\nm=video 9 X\r\na=mid:1\r\na=candidate:1 1 udp 5 192.0.2.7 5000 typ host\r\n"
HOF = "camera.hof_live_ansicht"


class Ha:
    """Home Assistant zum Nachspielen."""
    def __init__(self, events):
        self.sent, self.closed = [], False
        self.queue = [{"type": "auth_required"}, {"type": "auth_ok"}, *events]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        self.closed = True

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def recv(self):
        while not self.queue:
            await asyncio.sleep(0.01)
        return json.dumps(self.queue.pop(0))


@pytest.fixture
def ha(monkeypatch):
    import websockets

    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(equipment, "camera_entities", lambda cfg: [HOF])

    def play(*events):
        h = Ha(events)
        monkeypatch.setattr(websockets, "connect", lambda *a, **k: h)
        return h
    yield play
    for s in list(live._sessions.values()):
        s.stop.set()


def ev(**e):
    return {"id": 1, "type": "event", "event": e}


def wait(check):
    end = time.time() + 4
    while not check() and time.time() < end:
        time.sleep(0.02)
    assert check()


def test_start_keep_and_stop(ha):
    h = ha({"id": 1, "type": "result", "success": True}, ev(type="session", session_id="s9"), ev(type="answer", answer="v=0 antwort"))
    got = live.handle({"do": "start", "entity_id": HOF, "sdp": SDP})
    assert got["answer"] == "v=0 antwort" and got["ok"]
    offer, way = h.sent[1], h.sent[2]
    assert offer["type"] == "camera/webrtc/offer" and offer["entity_id"] == HOF and offer["offer"] == SDP
    assert way["session_id"] == "s9" and way["candidate"]["sdpMid"] == "1" and way["candidate"]["candidate"].startswith("candidate:1")
    h.queue.append(ev(type="candidate", candidate={"candidate": "candidate:2", "sdpMid": "0"}))
    wait(lambda: live.keep(got["session"])["candidates"])
    assert live.keep(got["session"], 1)["candidates"] == [] and live.keep(got["session"])["open"]
    live.handle({"do": "stop", "session": got["session"]})
    wait(lambda: h.closed)                      # erst das beendet das Video bei der Kamera
    assert live.keep(got["session"]) == {"ok": True, "open": False, "candidates": []}


def test_silent_phone_ends_the_video(ha, monkeypatch):
    h = ha(ev(type="answer", answer="v=0"))
    monkeypatch.setattr(live, "SILENT_S", 0.5)
    live.start(HOF, SDP)
    wait(lambda: h.closed)
    assert not live._sessions


def test_errors_are_said(ha):
    ha({"id": 1, "type": "result", "success": False})
    with pytest.raises(live.LiveError, match="kein Live-Bild"):
        live.start(HOF, SDP)
    ha(ev(type="error", code="x", message="geheim"))
    with pytest.raises(live.LiveError, match="antwortet gerade nicht"):
        live.start(HOF, SDP)
    for entity, sdp in (("camera.fremd", SDP), (HOF, "quatsch"), (HOF, None), (HOF, "v=0" + "x" * 40000)):
        with pytest.raises(live.LiveError):
            live.start(entity, sdp)
    for body in ({}, {"do": "start", "entity_id": "camera.x/../y", "sdp": SDP}):
        with pytest.raises(live.LiveError):
            live.handle(body)


def test_display_knows_how_to_show_each_maker(monkeypatch):
    """Ring läuft wie bisher, alle anderen über Home Assistant; was kein Video kann, zeigt laufend neue Bilder."""
    import importlib
    R = importlib.import_module("app.modules.cameras.router")
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    cam = lambda name, state="idle", f=0: {"entity_id": f"camera.{name}", "name": name, "state": state, "supported_features": f}
    monkeypatch.setattr(P, "get_cameras", lambda self: [cam("ring", f=2), cam("reolink", f=2), cam("esp"), cam("weg", "unavailable", 2), cam("fremd", f=2)])
    monkeypatch.setattr(R.CameraStreamService, "_get_cameras_db_config", classmethod(lambda cls: {
        "selected_entities": ["camera.ring", "camera.reolink", "camera.esp", "camera.weg"], "camera_configs": {"camera.ring": {"ring_device_id": "abc"}}}))
    got = {c["entity_id"][7:]: (c["live_kind"], c["has_live_stream"]) for c in R.get_ha_cameras()["cameras"]}
    assert got == {"ring": ("hls", True), "reolink": ("webrtc", True), "esp": ("pictures", True), "weg": ("pictures", False)}


def test_only_real_streams_offer_video():
    assert live.able({"state": "idle", "attributes": {"supported_features": 2}})
    for s in (None, {"state": "idle", "attributes": {}}, {"state": "unavailable", "attributes": {"supported_features": 2}}, {"state": "idle", "attributes": {"supported_features": "x"}}):
        assert not live.able(s)
