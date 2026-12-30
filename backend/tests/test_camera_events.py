"""Kameraprotokoll: Bewegung, Person, Fahrzeug, Klingeln; Push nur an die Person, die ihn wollte."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.cameras import app_view, events as E, push, vision, watch

NOW = datetime.now(timezone.utc).replace(microsecond=0)
HOF, TUR = "camera.hof_live_ansicht", "camera.haustur_live_ansicht"
CFG = {"cameras": {"selected_entities": [HOF, TUR], "camera_configs": {TUR: {"name": "Haustur"}}}}


def st(eid, state="off", **attrs):
    return {"entity_id": eid, "state": state, "attributes": attrs, "last_changed": NOW.isoformat()}


STATES = [st(HOF, friendly_name="Hof Live-Ansicht"), st("camera.hof_snapshot", timestamp=1), st("binary_sensor.hof_motion", personDetected=False),
          st("binary_sensor.hof_tor_motion"), st("switch.hof_motion_detection"), st(TUR, friendly_name="Haustür Live-Ansicht"),
          st("binary_sensor.haustur_motion"), st("binary_sensor.haustur_ding"), st("event.haustur_klingeln")]


@pytest.fixture()
def house(temp_db, monkeypatch):
    from app.services import door_events, integration_config_service as ics
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(door_events, "states", lambda: STATES)
    monkeypatch.setattr(vision, "wanted", lambda cfg, camera="": True)
    push._sent.clear()
    sent = []
    from app.services import push_service
    monkeypatch.setattr(push_service, "send_notification", lambda title, body, **k: sent.append((title, body, k)) or 1)
    return sent


def test_sensors_belong_to_their_camera():
    hof, door = E.cameras(CFG, STATES)
    assert hof["sensors"] == {"binary_sensor.hof_motion": "motion"}
    assert hof["name"] == "Hof" and hof["image_entity"] == "camera.hof_snapshot" and hof["dated"]
    assert door["name"] == "Haustür"                    # „Haustur“ aus der Einrichtung ist dieselbe Kamera
    assert set(door["sensors"].values()) == {"motion", "ring"}


@pytest.mark.parametrize("word,kind", [("person", "person"), ("person_detected", "person"), ("fahrzeug", "vehicle"), ("vehicle_detected", "vehicle"),
                                       ("person_occupancy", "person"), ("tier", "animal"), ("besucher", "ring"), ("bewegung", "motion")])
def test_other_makers(word, kind):
    cams = E.cameras({"cameras": {"selected_entities": ["camera.einfahrt_fluent"]}}, [st("camera.einfahrt_fluent"), st(f"binary_sensor.einfahrt_{word}")])
    assert cams[0]["sensors"] == {f"binary_sensor.einfahrt_{word}": kind}


def test_offered_kinds_depend_on_the_camera():
    hof, door = E.cameras(CFG, STATES)
    assert E.possible(hof, STATES, True) == ["person", "vehicle", "animal", "motion"]
    assert E.possible(hof, STATES, False) == ["person", "motion"]
    assert E.possible(door, STATES, True) == ["ring", "motion"]


def test_one_visit_is_one_entry(temp_db):
    first = E.add(HOF, "motion", NOW - timedelta(minutes=10))
    again = E.add(HOF, "person", NOW - timedelta(minutes=9))
    assert first[1] and not again[1] and again[2] and first[0] == again[0]
    assert E.add(HOF, "ring", NOW - timedelta(minutes=9))[1]
    assert E.add(HOF, "motion", NOW)[1]
    assert [r["kinds"] for r in E.rows(HOF)] == [["motion"], ["ring"], ["person", "motion"]]


def test_old_entries_disappear(temp_db):
    E.add(HOF, "motion", NOW - timedelta(days=20))
    E.add(HOF, "motion", NOW)
    assert len(E.rows(HOF, NOW - timedelta(days=60))) == 1


def test_person_comes_later_as_attribute():
    at = NOW - timedelta(seconds=5)
    old = E.read("binary_sensor.hof_motion", "motion", "on", NOW, {"lastMotionTime": (NOW - timedelta(hours=2)).isoformat(), "personDetected": True})
    assert (NOW, "motion") in old and (NOW, "person") not in old
    assert (at, "person") in E.read("binary_sensor.hof_motion", "motion", "on", at, {"lastMotionTime": at.isoformat(), "personDetected": True})


def test_titles():
    assert E.title({"motion"}) == "Bewegung" and E.title({"motion", "person", "vehicle"}) == "Person und Fahrzeug"
    assert push.text({"ring"}) == "Es hat geklingelt." and push.text({"person", "motion"}) == "Person erkannt."


def test_nobody_gets_a_push_without_asking(house):
    push.notify(E.add(HOF, "person", NOW)[0], HOF, "Hof")
    assert house == []


def test_push_once_per_visit_and_only_to_this_person(house):
    push.change("Tobias", HOF, "vehicle", True)
    eid = E.add(HOF, "motion", NOW)[0]
    push.notify(eid, HOF, "Hof")
    assert house == []                                  # Bewegung wollte Tobias nicht
    E.add(HOF, "vehicle", NOW)
    push.notify(eid, HOF, "Hof")
    push.notify(eid, HOF, "Hof")
    assert [(t, b) for t, b, _ in house] == [("Hof", "Fahrzeug erkannt.")]
    assert house[0][2]["person"] == "Tobias" and house[0][2]["only_own"] and house[0][2]["data"]["open"] == "cameras"
    push.change("Tobias", HOF, "vehicle", False)
    push._sent.clear()
    push.notify(eid, HOF, "Hof")
    assert len(house) == 1


def test_every_visit_and_every_ring(house):
    for k in ("motion", "ring"):
        push.change("Tobias", TUR, k, True)
    for m in (9, 6, 3, 3):
        push.notify(E.add(TUR, "motion", NOW - timedelta(minutes=m))[0], TUR, "Haustür")
    assert len(house) == 3                              # keine Sperrzeit, aber derselbe Besuch nur einmal
    for m in (8, 5):
        push.notify(E.add(TUR, "ring", NOW - timedelta(minutes=m))[0], TUR, "Haustür")
    assert [b for _, b, _ in house] == ["Bewegung erkannt."] * 3 + ["Es hat geklingelt."] * 2


@pytest.mark.parametrize("home,count", [(True, 0), (False, 1), (None, 1)])
def test_only_when_away(house, monkeypatch, home, count):
    from app.modules.presence import service as presence
    monkeypatch.setattr(presence, "is_home", lambda p: home)
    push.change("Tobias", HOF, "motion", True)
    push.change("Tobias", away=True)
    push.notify(E.add(HOF, "motion", NOW)[0], HOF, "Hof")
    assert len(house) == count


def test_unknown_phone_reaches_nobody_else(monkeypatch):
    from app.services import push_service as P
    monkeypatch.setattr(P, "_get_firebase_app", lambda: None)
    monkeypatch.setattr(P, "_get_device_targets", lambda: [{"name": "Martina", "token": "x"}])
    assert P.own_tokens("Tobias") == [] and P.tokens_for("Tobias") == ["x"]
    import sys, types
    fake = types.ModuleType("firebase_admin"); fake.messaging = object()
    monkeypatch.setitem(sys.modules, "firebase_admin", fake)
    assert P.send_notification("a", "b", person="Tobias", only_own=True) == 0


def test_app_view_and_change(house):
    from app.services import app_info
    E.add(HOF, "person", NOW - timedelta(minutes=20))
    all_ = app_info.view("camera_log", "Tobias", {}, cloud=True)
    assert [c["name"] for c in all_["cameras"]] == ["Hof", "Haustür"] and all_["cameras"][0]["last"]["title"] == "Person" and all_["events"] == []
    one = app_info.view("camera_log", "Tobias", {"entity_id": HOF})
    assert len(one["events"]) == 1
    new = app_info.action("camera_push", "Tobias", {"entity_id": HOF, "kind": "person", "on": True})
    assert next(p for p in new["cameras"][0]["push"] if p["kind"] == "person")["on"]
    assert push.wishes("Martina")["cameras"] == {}
    for who, args in ((None, {}), ("Tobias", {"entity_id": "camera.fremd", "kind": "person", "on": True}), ("Tobias", {"entity_id": HOF, "kind": "quatsch", "on": True})):
        with pytest.raises(app_info.AppInfoError):
            app_info.action("camera_push", who, args)
    with pytest.raises(app_info.AppInfoError):
        app_info.view("camera_log", None, {})


def test_without_plus_nothing_leaks(house, free_tier):
    from app.services import app_info
    E.add(HOF, "person", NOW)
    v = app_info.view("camera_log", "Tobias", {"entity_id": HOF})
    assert v["locked"] and v["events"] == [] and all("last" not in c for c in v["cameras"])
    assert push.notify(1, HOF, "Hof") == 0
    with pytest.raises(app_info.AppInfoError):
        app_info.action("camera_push", "Tobias", {"entity_id": HOF, "kind": "person", "on": True})


def test_live_message_to_push(house, monkeypatch):
    """Bewegung, kurz danach „Person erkannt“, dann ein Auto auf dem Bild: ein Eintrag, zwei passende Meldungen."""
    push.change("Tobias", HOF, "person", True)
    push.change("Tobias", HOF, "vehicle", True)
    monkeypatch.setattr(watch, "SETTLE_S", 0.05)

    async def look(setup, cam, at):
        await asyncio.sleep(0.15)
        return {"vehicle"}
    monkeypatch.setattr(watch, "_look", look)
    setup = {"cams": E.cameras(CFG, STATES), "vision": [HOF]}

    async def run():
        await watch._take(setup, "binary_sensor.hof_motion", "on", NOW, {"lastMotionTime": (NOW - timedelta(hours=1)).isoformat(), "personDetected": True})
        await watch._take(setup, "binary_sensor.hof_motion", "on", NOW, {"lastMotionTime": NOW.isoformat(), "personDetected": True})
        while watch._running:
            await asyncio.gather(*watch._running)
    asyncio.run(run())
    assert [r["kinds"] for r in E.rows(HOF)] == [["person", "vehicle", "motion"]]
    assert [b for _, b, _ in house] == ["Person erkannt.", "Person und Fahrzeug erkannt."]


def test_nothing_is_lost_when_two_arrive_at_once(house):
    """30.12.2026: „Person“ und „Fahrzeug“ im selben Augenblick lasen beide den alten Stand, eines ging verloren."""
    from concurrent.futures import ThreadPoolExecutor
    kinds = ["motion", "person", "vehicle", "animal"]
    for i in range(12):
        at = NOW - timedelta(hours=i + 1)
        with ThreadPoolExecutor(4) as pool:
            got = list(pool.map(lambda k: E.add(HOF, k, at), kinds))
        assert len({g[0] for g in got}) == 1 and sum(g[1] for g in got) == 1
        assert E.kinds_of(got[0][0]) == set(kinds)


def test_catch_up_fills_the_log_without_push(house, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    t = [NOW - timedelta(hours=h) for h in (5, 3)]
    hist = [st("x", "on", lastMotionTime=(NOW - timedelta(days=9)).isoformat(), personDetected=True) | {"last_changed": t[0].isoformat()},
            st("x", "off", lastMotionTime=t[0].isoformat(), personDetected=True) | {"last_changed": (t[0] + timedelta(minutes=3)).isoformat()},
            st("x", "on", lastMotionTime=t[0].isoformat(), personDetected=True) | {"last_changed": t[1].isoformat()}]
    monkeypatch.setattr(HomeAssistantProvider, "_get", lambda self, path: [hist] if "hof_motion" in path else [[]])
    cams = E.cameras(CFG, STATES)
    assert watch.catch_up(cams, NOW) == 2
    assert [r["kinds"] for r in E.rows(HOF)] == [["motion"], ["person", "motion"]]
    assert watch.catch_up(cams, NOW) == 0 and house == []


def test_picture_stays_on_the_own_pc(monkeypatch):
    from app.brain import home_llm
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": False})
    assert not vision.wanted({"cameras": {}})
    monkeypatch.setattr(home_llm, "status", lambda *a, **k: (True, ""))
    monkeypatch.setattr(vision, "_ask", lambda a, b: "nichts" if a == b"1" else "Fahrzeug")
    assert vision.compare(b"1", b"2") == {"vehicle"}    # weggefahren: nur andersherum zu sehen
    monkeypatch.setattr(vision, "_ask", lambda a, b: "Mensch, Tier")
    monkeypatch.setattr(vision, "ask", lambda parts, q, n: "Ja." if parts == [b"2"] else "nein")
    assert vision.compare(b"1", b"3") == {"person"}     # ein Tier wird nachgefragt
    assert vision.compare(b"1", b"2") == {"person", "animal"} and vision.compare(b"1", b"1") == set()


def test_loading_is_no_doorbell(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import integration_config_service as ics
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: {"cameras": {"camera_configs": {TUR: {"doorbell_sensor": "binary_sensor.taster_vorn"}}}})
    rows = [st("binary_sensor.washer_loading", "on"), st("binary_sensor.building_door", "on"), st("binary_sensor.haustur_ding"), st("binary_sensor.taster_vorn")]
    monkeypatch.setattr(HomeAssistantProvider, "_get", lambda self, path: rows)
    assert [r["entity_id"] for r in HomeAssistantProvider().get_doorbell_sensors()] == ["binary_sensor.haustur_ding", "binary_sensor.taster_vorn"]


def test_live_picture_starts_fresh(tmp_path, monkeypatch):
    from app.modules.cameras.stream import CameraStreamService as C
    monkeypatch.setattr(C, "_HLS_DIR", tmp_path)
    old = tmp_path / "camera_hof"
    old.mkdir()
    (old / "stream.m3u8").write_text("alt")
    C.kill_ffmpeg("camera.hof")
    assert not old.exists()


def test_only_camera_ids_reach_home_assistant():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.modules.cameras.router import router
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert c.get("/ha/cameras/light.flur/snapshot").status_code == 404
    assert c.get("/ha/cameras/camera.hof/hls/geheim.txt").status_code == 404


def test_display_list_works_for_any_camera_name(house):
    E.add(HOF, "vehicle", NOW)
    row = E.for_display(CFG, STATES)[0]
    assert (row["name"], row["type"], row["label"]) == ("Hof", "vehicle", "Fahrzeug")


def test_voice_uses_the_log(house, monkeypatch):
    from importlib import import_module
    from app.services import door_events, equipment
    M = import_module("app.skills.161_door_and_cameras")
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(door_events, "last", lambda rows: (NOW - timedelta(minutes=5), True))
    E.add(HOF, "person", NOW - timedelta(minutes=5))
    assert "Person erkannt" in M.motion("hof") and "Wer es war" in M.seen()


RECORD = "sensor.haustur_letzte_aktivitat"


def _door():
    return E.cameras(CFG, STATES + [st(RECORD, device_class="timestamp", category="motion"), st("sensor.hof_last_activity", device_class="timestamp"), st("sensor.haustur_letzte_aktivitat_text")])


def test_record_only_is_a_source_too():
    """Ring schickt für „nur aufnehmen“ keine Meldung, die Aufnahme steht nur in der letzten Aktivität."""
    hof, door = _door()
    assert RECORD in door["sensors"] and "sensor.hof_last_activity" in hof["sensors"]
    at = NOW - timedelta(seconds=70)
    assert [E.read(RECORD, "motion", at.isoformat(), NOW, {"category": c}) for c in ("motion", "ding", "on_demand", None)] == [[(at, "motion")], [(at, "ring")], [], []]
    assert E.read(RECORD, "motion", "unavailable", NOW, {}) == []


def test_late_recording_is_logged_once(house, monkeypatch):
    monkeypatch.setattr(watch, "SETTLE_S", 0)
    push.change("Tobias", TUR, "motion", True)
    setup = {"cams": _door(), "vision": []}

    async def run():
        for sec, what in ((70, "motion"), (70, "motion"), (3 * 3600, "motion"), (9 * 86400, "motion"), (60, "on_demand")):
            await watch._take(setup, RECORD, (NOW - timedelta(seconds=sec)).isoformat(), NOW, {"category": what})
        while watch._running:
            await asyncio.gather(*watch._running)
    asyncio.run(run())
    assert [r["at"] for r in E.rows(TUR)] == [NOW - timedelta(seconds=70), NOW - timedelta(hours=3)]
    assert len(house) == 1                              # die alte Aufnahme kommt still dazu


def test_second_recording_soon_after_counts_again(house, monkeypatch):
    """Einmal durchgelaufen, anderthalb Minuten später noch einmal mit Kisten: zwei Einträge, zwei Meldungen. Beide Quellen nennen jede Aufnahme."""
    monkeypatch.setattr(watch, "SETTLE_S", 0)
    monkeypatch.setattr(watch, "_look", lambda *a: asyncio.sleep(0, set()))
    push.change("Tobias", TUR, "motion", True)
    setup = {"cams": _door(), "vision": []}
    first, second = NOW - timedelta(seconds=104), NOW - timedelta(seconds=10)

    async def run():
        for sensor, at, late in (("binary_sensor.haustur_motion", first, 8), ("binary_sensor.haustur_motion", second, 9), (RECORD, first, 0), (RECORD, second, 0)):
            at += timedelta(seconds=late)
            if sensor == RECORD:
                await watch._take(setup, sensor, at.isoformat(), NOW, {"category": "motion"})
            else:
                await watch._take(setup, sensor, "on", first, {"lastMotionTime": at.isoformat(), "personDetected": False})
        while watch._running:
            await asyncio.gather(*watch._running)
    asyncio.run(run())
    assert [r["at"] for r in E.rows(TUR)] == [second, first] and len(house) == 2


def test_same_ring_from_both_sources_is_one(temp_db):
    E.add(TUR, "ring", NOW)
    assert not E.add(TUR, "ring", NOW - timedelta(seconds=12))[1]


def test_ring_in_the_middle_of_a_recording_is_one(house, monkeypatch):
    """Die Aufnahme läuft schon 40 Sekunden, dann wird geklingelt. Wer wirklich zweimal klingelt, steht zweimal da."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    begin = NOW - timedelta(minutes=5)
    live = begin + timedelta(seconds=40)
    hist = {RECORD: [st(RECORD, begin.isoformat(), category="ding")],
            "binary_sensor.haustur_ding": [st("x", "on") | {"last_changed": live.isoformat()}]}
    monkeypatch.setattr(HomeAssistantProvider, "_get", lambda self, path: [next((v for k, v in hist.items() if k in path), [])])
    assert watch.catch_up(_door(), NOW) == 1 and watch.catch_up(_door(), NOW) == 0
    assert [(r["at"], r["last_at"]) for r in E.rows(TUR)] == [(begin, live)]
    assert not E.add(TUR, "ring", begin, recording=True)[1] and not E.add(TUR, "ring", live)[1]
    assert E.add(TUR, "ring", live + timedelta(seconds=40))[1]
    assert E.add(TUR, "ring", begin - timedelta(seconds=95), recording=True)[1]


def test_gap_before_the_newest_entry_is_filled(house, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    E.add(TUR, "ring", NOW - timedelta(hours=1))
    old = st(RECORD, (NOW - timedelta(hours=9)).isoformat(), category="motion")
    monkeypatch.setattr(HomeAssistantProvider, "_get", lambda self, path: [[old]] if RECORD in path else [[]])
    assert watch.catch_up(_door(), NOW) == 1 and watch.catch_up(_door(), NOW) == 0 and house == []


def test_renamed_camera_finds_its_sensors():
    """Zwei Kameras hießen einmal gleich, danach wurde eine umbenannt."""
    a, b = "camera.garten_live_ansicht", "camera.garten_live_ansicht_2"
    states = [st(a, friendly_name="Garten Live-Ansicht"), st(b, friendly_name="Einfahrt Süd Live-Ansicht", video_url="https://x"), st("binary_sensor.garten_motion"),
              st("binary_sensor.einfahrt_sud_motion"), st("camera.einfahrt_sud_snapshot", timestamp=1)]
    one, two = E.cameras({"cameras": {"selected_entities": [a, b]}}, states)
    assert list(one["sensors"]) == ["binary_sensor.garten_motion"] and list(two["sensors"]) == ["binary_sensor.einfahrt_sud_motion"]
    assert two["entity_id"] == b and two["image_entity"] == "camera.einfahrt_sud_snapshot" and two["clips"] == [b]
