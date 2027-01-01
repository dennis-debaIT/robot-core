"""Vorschaubild: das neuere aus Aufnahme und Standbild, bei Akkukameras auf Bestellung."""
from __future__ import annotations

import io
import time

import pytest

from app.modules.cameras import still

HOF = "camera.hof_live_ansicht"


class House:
    def __init__(self):
        now = int(time.time())
        self.attrs = {HOF: {"last_video_id": str((now - 7200) << 32)}, "camera.hof_snapshot": {"timestamp": now - 20}}
        self.extra = {"button.hof_take_snapshot": "unknown"}
        self.pressed, self.broken, self.asked = [], set(), []

    def states(self):
        return [{"entity_id": e, "state": "idle", "attributes": a} for e, a in self.attrs.items()] + \
               [{"entity_id": e, "state": s, "attributes": {}} for e, s in self.extra.items()]

    def _get(self, path):
        return {"attributes": self.attrs.get(path.removeprefix("/states/"), {})}

    def _post(self, path, payload):
        self.pressed.append(payload["entity_id"])


@pytest.fixture()
def house(monkeypatch):
    from app.services import door_events, integration_config_service as ics
    h = House()
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: {"cameras": {"selected_entities": [HOF]}})
    monkeypatch.setattr(door_events, "states", h.states)
    monkeypatch.setattr(still, "_ha", lambda: h)
    still._plans.update(until=0.0, cams={})
    still._watch.clear()

    class Answer(io.BytesIO):
        headers = {"Content-Type": "image/jpeg"}

    def urlopen(req, timeout=0):
        eid = req.full_url.rsplit("/", 1)[1]
        h.asked.append(eid)
        if eid in h.broken:
            raise OSError("weg")
        return Answer(eid.encode())
    monkeypatch.setattr(still.request, "urlopen", urlopen)
    return h


def image(eid=HOF, **k):
    return still.fetch(eid, "http://ha", "x", **k)


def settle(h, n):
    for _ in range(50):
        if len(h.pressed) >= n:
            break
        time.sleep(0.01)
    return len(h.pressed)


def test_newer_picture_wins(house):
    data, _, taken = image()
    assert data == b"camera.hof_snapshot" and abs(taken.timestamp() - time.time()) < 25
    assert settle(house, 1) == 0                         # frisch genug, nichts bestellt
    house.attrs[HOF]["last_video_id"] = str(int(time.time()) << 32)
    assert image()[0] == HOF.encode()                    # gerade aufgenommen


def test_old_picture_is_ordered_once(house):
    house.attrs["camera.hof_snapshot"]["timestamp"] -= 3600
    assert image()[0] == b"camera.hof_snapshot"
    image()
    assert settle(house, 2) == 1 and house.pressed == ["button.hof_take_snapshot"]


def test_app_waits_for_the_ordered_picture(house, monkeypatch):
    old = house.attrs["camera.hof_snapshot"]["timestamp"] = time.time() - 9000
    monkeypatch.setattr(still.time, "sleep", lambda s: house.attrs["camera.hof_snapshot"].update(timestamp=old + 9000))
    data, _, taken = image(wait=True)
    assert data == b"camera.hof_snapshot" and abs(taken.timestamp() - old - 9000) < 1


def test_long_watching_spares_the_battery(house):
    plan = {"button": "button.x", "battery": True}
    at = [t for t in range(0, 3600, 5) if still._order("camera.x", plan, 999, 1000.0 + t)]
    assert at[:3] == [0, 60, 120] and len([t for t in at if t > 660]) <= 5
    assert still._order("camera.x", plan, 999, 1000.0 + 3600 + 700)     # später wieder hingeschaut
    wired = [t for t in range(0, 3600, 5) if still._order("camera.y", {**plan, "battery": False}, 999, 1000.0 + t)]
    assert len(wired) == 60


def test_battery_is_recognised(house):
    assert still._plan(HOF)["battery"] is False
    still._plans["until"] = 0.0
    house.extra["sensor.hof_battery"] = "81"
    assert still._plan(HOF)["battery"] is True


def test_fallbacks(house):
    house.broken = {"camera.hof_snapshot"}
    assert image()[0] == HOF.encode()                    # Standbild fehlt: wie früher
    assert image("image.karte")[0] == b"image.karte" and image("camera.karte")[2] is None
    del house.attrs["camera.hof_snapshot"]
    still._plans["until"] = 0.0
    assert image() [0] == HOF.encode() and settle(house, 1) == 0
    house.broken = {HOF}
    with pytest.raises(OSError):
        image()
