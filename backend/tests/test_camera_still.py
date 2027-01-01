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
    still._seen.clear()
    monkeypatch.setattr(still, "_access", lambda: ("http://ha", "x"))
    h.content = {}

    class Answer(io.BytesIO):
        headers = {"Content-Type": "image/jpeg"}

    def urlopen(req, timeout=0):
        eid = req.full_url.rsplit("/", 1)[1]
        h.asked.append(eid)
        if eid in h.broken:
            raise OSError("weg")
        return Answer(h.content.get(eid, eid.encode() + str(h.attrs.get(eid, {}).get("timestamp", "")).encode()))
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
    assert data.startswith(b"camera.hof_snapshot") and abs(taken.timestamp() - time.time()) < 25
    assert settle(house, 1) == 0                         # frisch genug, nichts bestellt
    house.attrs[HOF]["last_video_id"] = str(int(time.time()) << 32)
    assert image()[0] == HOF.encode()                    # gerade aufgenommen


def test_old_picture_is_ordered_once(house):
    house.attrs["camera.hof_snapshot"]["timestamp"] -= 3600
    assert image()[0].startswith(b"camera.hof_snapshot")
    image()
    assert settle(house, 2) == 1 and house.pressed == ["button.hof_take_snapshot"]


def test_app_waits_for_the_ordered_picture(house, monkeypatch):
    old = house.attrs["camera.hof_snapshot"]["timestamp"] = time.time() - 9000
    monkeypatch.setattr(still.time, "sleep", lambda s: house.attrs["camera.hof_snapshot"].update(timestamp=old + 9000))
    data, _, taken = image(wait=True)
    assert data.startswith(b"camera.hof_snapshot") and abs(taken.timestamp() - old - 9000) < 1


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


def test_same_picture_keeps_its_first_time(house):
    """Ring gibt nach einer Bewegung minutenlang dasselbe Bild mit neuem Zeitstempel heraus."""
    snap = house.attrs["camera.hof_snapshot"]
    first = snap["timestamp"] = int(time.time()) - 300
    house.content["camera.hof_snapshot"] = b"besuch"
    still._note()
    for late in (270, 240, 10):
        snap["timestamp"] = int(time.time()) - late
        still._note()
    assert image()[2].timestamp() == first
    house.attrs[HOF]["last_video_id"] = str((first + 60) << 32)
    assert image()[0] == HOF.encode()                    # die Aufnahme ist in Wahrheit neuer
    house.content["camera.hof_snapshot"] = b"leer"
    snap["timestamp"] += 5
    assert image()[0] == b"leer" and image()[2].timestamp() == snap["timestamp"]


def test_older_apps_ask_for_the_still_itself(house):
    house.attrs["camera.hof_snapshot"]["timestamp"] -= 3600
    assert image("camera.hof_snapshot")[0].startswith(b"camera.hof_snapshot") and settle(house, 1) == 1


def test_bundle_for_the_app(house, monkeypatch):
    import base64
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {"cameras": {"enabled": True, "selected_entities": [HOF, "camera.tor"]}})
    monkeypatch.setattr(still, "_ffmpeg", lambda args, data, t: b"klein")
    house.broken = {"camera.tor"}
    got = still.bundle(f"{HOF},camera.tor,camera.fremd,light.x", True)
    assert list(got["pictures"]) == list(got["taken"]) == [HOF] and base64.b64decode(got["pictures"][HOF]).startswith(b"camera.hof_snapshot")
    assert "camera.fremd" not in house.asked
    house.content["camera.hof_snapshot"] = b"x" * 70_000
    assert base64.b64decode(still.bundle(HOF, True)["pictures"][HOF]) == b"klein"
    assert len(base64.b64decode(still.bundle(HOF, False)["pictures"][HOF])) == 70_000
    assert still.bundle("camera.fremd", True) == {"pictures": {}, "taken": {}}


def test_live_through_the_sync_server(house, monkeypatch):
    from app.modules.sync import erika_relay as R
    from app.services import sync_service
    put = []
    monkeypatch.setattr(still, "bundle", lambda live, small: {"pictures": {live: "x"}, "taken": {}})
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda m, path, body=None, ct=None: put.append(path) or (b"", ""))
    R._send_pictures("l1", True, {"live": HOF, "small": True})
    R._send_pictures("l2", False, {"live": HOF})
    assert put == ["/erika/pictures/l1"] and R._executed["l1"][1]["count"] == 1 and R._executed["l2"][1]["ok"] is False
