"""Bilder zum Kameraprotokoll: Quellen mehrerer Hersteller, Ablage, Löschen, Weg zu App und Display."""
from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.cameras import events as E, pictures as P

NOW = datetime.now(timezone.utc).replace(microsecond=0)
HOF = "camera.hof_live_ansicht"
CFG = {"cameras": {"selected_entities": [HOF], "pictures": True}}
BIG, SMALL = b"\xff\xd8gross", b"\xff\xd8klein"


def st(eid, state="off", **attrs):
    return {"entity_id": eid, "state": state, "attributes": attrs, "last_changed": NOW.isoformat()}


@pytest.fixture()
def house(temp_db, monkeypatch):
    from app.services import door_events, integration_config_service as ics
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(door_events, "states", lambda: [st(HOF, friendly_name="Hof"), st("binary_sensor.hof_motion")])
    P._busy.clear(), P._last.clear(), P._told.clear()
    return temp_db


def shot(at=NOW, main=False, big=BIG):
    return at, big, SMALL, main


def cam(*states, eid=HOF):
    return E.cameras({"cameras": {"selected_entities": [eid]}}, [st(eid), *states])[0]


def test_ring_id_carries_the_time():
    assert P.ring_time(str(1798463855 << 32 | 77)) == datetime.fromtimestamp(1798463855, timezone.utc)
    assert P.ring_time("abc") is None and P.ring_time(12) is None


def test_sources_of_different_makers():
    ring = cam(st("select.hof_event_select", recordingUrl="x"), st("camera.hof_letzte_aufnahme", video_url="x"), st("select.hof_snapshot_mode"))
    assert ring["clips"] == ["camera.hof_letzte_aufnahme", "select.hof_event_select"]
    assert cam(st("image.einfahrt_person"), st("image.einfahrt_karte"), st("image.anders_car"), eid="camera.einfahrt")["images"] == ["image.einfahrt_person"]
    assert cam(st("image.tor_event_image"), eid="camera.tor")["images"] == ["image.tor_event_image"]


@pytest.mark.parametrize("camera,sensor,kind", [
    ("camera.tor_high_resolution_channel", "tor_person_detected", "person"), ("camera.tor_hochauflosung", "tor_besucher", "ring"),
    ("camera.tor_standardauflosung", "tor_fahrzeug", "vehicle"), ("camera.tor_hd_stream", "tor_cell_motion_detection", "motion"),
    ("camera.tor", "tor_person_occupancy", "person"), ("camera.tor", "tor_field_detection", "motion"), ("camera.tor_schnappschusse_in_hochauflosung", "tor_tier", "animal"),
    ("camera.blink_tor", "blink_tor_motion_detected", "motion")])
def test_names_of_other_makers(camera, sensor, kind):
    assert cam(st(f"binary_sensor.{sensor}"), eid=camera)["sensors"] == {f"binary_sensor.{sensor}": kind}


def test_a_setting_is_no_detector():
    c = cam(st("binary_sensor.tor_person_erkannt"), st("binary_sensor.tor_personenerkennung", "on"), st("event.tor_chime"), eid="camera.tor")
    assert c["sensors"] == {"binary_sensor.tor_person_erkannt": "person", "event.tor_chime": "ring"}


def test_better_source_replaces_the_worse(house):
    eid = E.add(HOF, "motion", NOW)[0]
    assert P.save(eid, "still", [shot(), shot(NOW + timedelta(seconds=5), True)]) == 2
    old = [p["id"] for p in P.of([eid])[eid]]
    assert P.save(eid, "clip", [shot(NOW + timedelta(seconds=s), s == 4) for s in (1, 4)]) == 2
    assert P.save(eid, "still", [shot()]) == 0
    got = P.of([eid])[eid]
    assert [p["main"] for p in got] == [False, True] and P.load(old[0]) is None and not P._file(old[0]).exists()
    assert P.load(got[0]["id"]) == BIG and P.load(got[0]["id"], True) == SMALL
    assert P.save(eid, "clip", [shot()] * 20) == P.MAX_PER_EVENT - 2
    assert P.save(9999, "clip", [shot()]) == 0


def test_pictures_go_with_the_entry_and_the_switch(house):
    keep, old = E.add(HOF, "motion", NOW)[0], E.add(HOF, "motion", NOW - timedelta(days=3))[0]
    for i in (keep, old):
        P.save(i, "clip", [shot()])
    from app.database.db import get_connection
    with get_connection() as c:
        c.execute("UPDATE camera_events SET last_at=? WHERE id=?", (E._iso(NOW - timedelta(days=20)), old))
    assert P.sweep(CFG, True) == 1 and P.of([keep, old]).keys() == {keep}
    assert P.sweep({"cameras": {}}, True) == 1 and list(P.folder().glob("*.jpg")) == []


def test_oldest_go_first_when_full(house, monkeypatch):
    ids = [E.add(HOF, "motion", NOW - timedelta(hours=h))[0] for h in (3, 2, 1)]
    for i in ids:
        P.save(i, "clip", [shot()])
    monkeypatch.setattr(P, "MAX_TOTAL_BYTES", 2 * len(BIG + SMALL))
    P.sweep(CFG, True)
    assert set(P.of(ids)) == set(ids[1:])


def test_moments_with_something_in_the_picture():
    def pic(*boxes):
        p = bytearray([90]) * (P._W * P._H)
        for x, y, w, h in boxes:
            for r in range(y, y + h):
                p[r * P._W + x:r * P._W + x + w] = bytes([200]) * w
        return bytes(p)
    film = [pic((0, 0, 18, 6 if i % 2 else 3)) for i in range(60)]                  # links flackert dauernd Laub
    film[20], film[21], film[40] = pic((150, 60, 5, 8)), pic((150, 60, 6, 14)), pic((200, 60, 5, 8))    # hinten geht jemand
    assert P.best_moments(b"".join(film)) == ([10.5, 20.0], 10.5)
    even, first = P.best_moments(pic() * 40)
    assert len(even) == 4 and first == even[0]
    assert P.best_moments(b"") == ([], 0.0)


@pytest.fixture()
def fake(house, monkeypatch):
    """Home Assistant und ffmpeg nachgestellt, Wartezeiten übersprungen."""
    real = asyncio.sleep
    world = {"t": 0.0, "states": {}, "image": lambda t: b"a"}

    async def sleep(s):
        world["t"] += s
        await real(0)
    monkeypatch.setattr(P.asyncio, "sleep", sleep)
    monkeypatch.setattr(P, "shrink", lambda b: (b"\xff\xd8" + b, SMALL))
    monkeypatch.setattr(P, "_get", lambda setup, path: json.dumps(world["states"][path.rsplit("/", 1)[1]](world["t"])).encode() if "/api/states/" in path else world["image"](world["t"]))
    monkeypatch.setattr(P, "_download", lambda url: b"film")
    monkeypatch.setattr(P, "frames", lambda film, start: [(start, b"\xff\xd8clip", SMALL, True)])
    world["run"] = lambda c, at=NOW: asyncio.run(P.collect({"pictures": True, "url": "", "token": ""}, c, world["event"], at))
    world["event"] = E.add(HOF, "motion", NOW)[0]
    world["big"] = lambda: [P.load(p["id"]) for p in P.of([world["event"]]).get(world["event"], [])]
    return world


def test_ring_recording_of_this_visit(fake):
    vid = lambda at: str(int(at.timestamp()) << 32)
    fake["states"] = {"select.hof_event_select": lambda t: st("x", recordingUrl="https://x/y", eventId=vid(NOW if t > 60 else NOW - timedelta(hours=1)))}
    fake["run"]({**cam(), "clips": ["select.hof_event_select"]})
    assert fake["big"]() == [b"\xff\xd8clip"]


def test_the_same_recording_is_kept_once(fake):
    """Die zweite Quelle meldet dieselbe Aufnahme später noch einmal; vorher füllte sie die zehn Plätze mit Doppelten."""
    fake["states"] = {"select.hof_event_select": lambda t: st("x", recordingUrl="https://x/y", eventId=str(int(NOW.timestamp()) << 32))}
    c = {**cam(), "clips": ["select.hof_event_select"]}
    for sec in (0, 90, 0, 8):
        fake["run"](c, NOW + timedelta(seconds=sec))
    P._last.clear()                                     # auch nach einem Neustart
    fake["run"](c)
    assert fake["big"]() == [b"\xff\xd8clip"]
    from app.database.db import get_connection
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM camera_pictures").fetchone()["c"] == 1


def test_foreign_recording_is_ignored(fake):
    fake["states"] = {"select.hof_event_select": lambda t: st("x", recordingUrl="https://x/y", eventId=str(int((NOW - timedelta(minutes=5)).timestamp()) << 32))}
    fake["run"]({**cam(), "clips": ["select.hof_event_select"]})
    assert fake["big"]() == [] and not P._busy


def test_wired_camera_delivers_at_once(fake):
    n = iter(range(100))
    fake["image"] = lambda t: b"bild%d" % next(n)
    fake["run"](cam())
    assert fake["big"]() == [b"\xff\xd8bild0", b"\xff\xd8bild1", b"\xff\xd8bild2", b"\xff\xd8bild3"]


def test_old_picture_of_a_battery_camera_does_not_count(fake):
    fake["image"] = lambda t: b"neu" if t > 30 else b"alt"
    fake["run"](cam())
    assert fake["big"]() == [b"\xff\xd8neu"]


def test_dated_snapshot_before_and_after(fake):
    fake["states"] = {"camera.hof_snapshot": lambda t: st("x", timestamp=NOW.timestamp() + (5 if t >= 10 else -20))}
    fake["image"] = lambda t: b"danach" if t >= 10 else b"davor"
    fake["run"](cam(st("camera.hof_snapshot", timestamp=1)))
    assert fake["big"]() == [b"\xff\xd8davor", b"\xff\xd8danach"]


def test_event_image(fake):
    fake["states"] = {"image.hof_person": lambda t: st("x", (NOW + timedelta(seconds=2) if t > 8 else NOW - timedelta(days=1)).isoformat())}
    fake["run"](cam(st("image.hof_person")))
    assert fake["big"]() == [b"\xff\xd8a"]


def test_off_means_off(fake):
    asyncio.run(P.collect({"pictures": False}, cam(), fake["event"], NOW))
    assert fake["big"]() == [] and not P.wanted({"cameras": {}})
    from app.modules.cameras import normalize_config
    assert normalize_config({})["pictures"] is False


def test_app_display_and_push_know_the_pictures(house, monkeypatch):
    from importlib import import_module
    from app.modules.cameras import push
    router = import_module("app.modules.cameras.router")
    from app.services import app_info, push_service
    eid = E.add(HOF, "person", NOW)[0]
    P._busy[eid] = 1
    assert app_info.view("camera_log", "Tobias", {"entity_id": HOF}, cloud=True)["events"][0]["pending"]
    P.save(eid, "clip", [shot(), shot(NOW + timedelta(seconds=4), True)])
    e = app_info.view("camera_log", "Tobias", {"entity_id": HOF}, cloud=True)["events"][0]
    assert len(e["pictures"]) == 2 and e["preview"] == e["pictures"][1]["id"] and not e["pending"]
    row = router.get_ha_camera_events()["events"][0]
    assert row["id"] == eid and row["preview"] == e["preview"]
    assert router.get_event_picture(e["preview"]).body == BIG
    assert P.bundle(f"{e['preview']},999,x", True) == {"pictures": {str(e["preview"]): base64.b64encode(SMALL).decode()}}
    sent = []
    monkeypatch.setattr(push_service, "send_notification", lambda *a, **k: sent.append(k["data"]) or 1)
    push._sent.clear()
    push.change("Tobias", HOF, "person", True)
    push.notify(eid, HOF, "Hof")
    at = sent[0].pop("at")                                     # die App öffnet damit bei frischen Meldungen das Live-Bild
    assert sent == [{"open": "cameras", "camera": HOF, "event": str(eid)}] and abs(int(at) - datetime.now().timestamp()) < 60


def test_no_picture_without_plus(house, free_tier):
    from fastapi import HTTPException
    from importlib import import_module
    router = import_module("app.modules.cameras.router")
    eid = E.add(HOF, "person", NOW)[0]
    P.save(eid, "clip", [shot()])
    pid = P.of([eid])[eid][0]["id"]
    assert P.bundle(str(pid), False) == {"pictures": {}} and router.get_ha_camera_events() == {"events": []}
    with pytest.raises(HTTPException):
        router.get_event_picture(pid)


def test_from_outside_through_the_sync_server(house, monkeypatch):
    from app.modules.sync import erika_relay as R
    from app.services import sync_service
    eid = E.add(HOF, "person", NOW)[0]
    P.save(eid, "clip", [shot()])
    pid, put = P.of([eid])[eid][0]["id"], []
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda m, path, body=None, ct=None: put.append((m, path, json.loads(body))) or (b"", ""))
    R._send_pictures("c1", True, {"ids": str(pid), "small": True})
    assert R._executed["c1"][1] == {"ok": True, "count": 1} and put[0][:2] == ("PUT", "/erika/pictures/c1") and str(pid) in put[0][2]["pictures"]
    R._send_pictures("c2", False, {"ids": str(pid)})
    assert R._executed["c2"][1] == {"ok": False, "error": "Bereich aus"} and len(put) == 1
