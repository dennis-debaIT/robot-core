"""Erika-Relay (modules/sync/erika_relay.py): App-Befehle, Gespräch und
Snapshots über den Sync-Server. Der Sync-Server wird hier durch eine
Attrappe von ``_sync_request`` ersetzt — es geht nichts ins Netz."""
from __future__ import annotations

import time
from typing import Any

import pytest


def _cfg(**mods: bool) -> dict[str, Any]:
    return {
        "sync": {"enabled": True, "modules": mods},
        "vehicles": {"items": [{"id": "dacia", "climate_button_entity": "button.dacia_klima"}]},
    }


@pytest.fixture()
def relay(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import sync_service

    calls: list[tuple[str, str, Any]] = []
    responses: dict[str, Any] = {}

    def fake_request(method: str, path: str, body: Any = None) -> Any:
        calls.append((method, path, body))
        return responses.get(f"{method} {path}", {"ok": True})

    monkeypatch.setattr(sync_service, "_sync_request", fake_request)
    sync_service.reset_push_cache()
    erika_relay._notifications_dirty.clear()
    erika_relay._last_enabled.clear()
    erika_relay._executed.clear()                # andere Tests benutzen dieselben Befehlskennungen
    return erika_relay, calls, responses


def _add_notification(message: str) -> int:
    from app.database.db import get_connection
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO notifications(rule_id, message, entity_id, read, created_at, silent) "
            "VALUES (NULL, ?, NULL, 0, '2026-12-16T08:00:00+00:00', 0)",
            (message,),
        )
        return int(cur.lastrowid)


def test_all_areas_default_off():
    from app.modules.sync import SYNC_AREAS, erika_relay, normalize_config
    for area in erika_relay.RELAY_AREAS:
        assert SYNC_AREAS[area] is False
    cfg = {"sync": normalize_config({"enabled": True})}
    assert erika_relay.active_areas(cfg) == set()
    # Sync insgesamt aus → Relay aus, auch wenn Bereiche an sind
    assert erika_relay.active_areas({"sync": {"enabled": False, "modules": {"chat": True}}}) == set()


def test_poll_does_nothing_when_off(relay):
    erika_relay, calls, _ = relay
    assert erika_relay.poll(_cfg()) == 0
    assert calls == []


def test_notification_commands(relay):
    erika_relay, calls, responses = relay
    nid = _add_notification("Waschmaschine fertig")
    _add_notification("Müll rausbringen")
    responses["GET /erika/pending"] = {"commands": [
        {"id": "c1", "type": "notification_read", "payload": {"id": nid}},
        {"id": "c2", "type": "notification_delete", "payload": {"id": 9999}},
    ], "chats": []}
    erika_relay.poll(_cfg(notifications=True))

    from app.services.notification_service import NotificationService
    unread = [n["message"] for n in NotificationService().list_notifications(unread_only=True)]
    assert unread == ["Müll rausbringen"] and NotificationService().unread_count() == 1
    done = [b for m, p, b in calls if p == "/erika/done"][0]
    assert done["ids"] == ["c1", "c2"] and done["results"]["c1"] == {"ok": True}
    # Änderung → Snapshot wird im selben Abruf neu hochgeladen
    snap = [b for m, p, b in calls if p == "/erika/snapshot/notifications"][-1]
    assert snap["data"]["unread"] == 1 and len(snap["data"]["notifications"]) == 2


def test_commands_rejected_for_inactive_area_or_unknown_button(relay, monkeypatch):
    erika_relay, calls, responses = relay
    pressed: list[str] = []
    from app.modules.lights import service as light_service
    monkeypatch.setattr(light_service.LightService, "press_button",
                        lambda self, e: pressed.append(e) or {"ok": True})
    responses["GET /erika/pending"] = {"commands": [
        {"id": "a", "type": "button_press", "payload": {"entity_id": "button.dacia_klima"}},
        {"id": "b", "type": "button_press", "payload": {"entity_id": "button.garagentor_auf"}},
        {"id": "c", "type": "notification_read_all", "payload": {}},
    ], "chats": []}
    erika_relay.poll(_cfg(vehicles=True))
    done = [b for m, p, b in calls if p == "/erika/done"][0]
    assert pressed == ["button.dacia_klima"]
    assert done["results"]["a"] == {"ok": True}
    assert done["results"]["b"]["ok"] is False   # nicht in der Fahrzeug-Konfiguration
    assert done["results"]["c"]["ok"] is False   # Benachrichtigungen sind aus


def test_lights_fetched_with_relay(relay, monkeypatch):
    erika_relay, calls, responses = relay
    from app.services import sync_service
    seen: list[list] = []
    monkeypatch.setattr(sync_service, "execute_light_commands", lambda cmds: seen.append(cmds) or [c["id"] for c in cmds])
    responses["GET /erika/pending?include_lights=true"] = {
        "commands": [], "chats": [],
        "light_commands": [{"id": "l1", "type": "control", "payload": {"entity_id": "light.flur", "service": "turn_on"}}],
    }
    assert erika_relay.poll(_cfg(robots=True, lights=True)) == 1
    assert seen and seen[0][0]["id"] == "l1"
    done = [b for m, p, b in calls if p == "/erika/done"][0]
    assert done["light_ids"] == ["l1"]


def test_light_loop_yields_to_relay():
    """Läuft das Relay, darf light_command_poll_loop nicht parallel abholen."""
    import inspect
    from app.modules.lights import loop
    src = inspect.getsource(loop.light_command_poll_loop)
    assert "active_areas" in src


def test_chat_runs_through_core(relay, monkeypatch):
    erika_relay, calls, responses = relay

    class FakeCore:
        def stream_chat(self, message, person_name=None):
            assert message == "Wie spät ist es?" and person_name == "Tobias"
            yield 'event: meta\ndata: {"llm_provider": "groq"}\n\n'
            yield 'event: delta\ndata: {"text": "Es ist "}\n\n'
            yield 'event: delta\ndata: {"text": "9 Uhr."}\n\n'
            yield 'event: done\ndata: {"reply": "Es ist 9 Uhr."}\n\n'

    from app.api import deps
    monkeypatch.setattr(deps, "get_core", lambda: FakeCore())
    erika_relay.run_chat({"id": "x1", "message": "Wie spät ist es?", "person_name": "Tobias"})
    events = [e for m, p, b in calls if p == "/erika/chat/x1/events" for e in b["events"]]
    assert [e["type"] for e in events] == ["delta", "delta", "done"]
    assert "".join(e.get("text", "") for e in events) == "Es ist 9 Uhr."
    assert events[-1]["reply"] == "Es ist 9 Uhr."


def test_chat_off_answers_with_error(relay):
    erika_relay, calls, responses = relay
    responses["GET /erika/pending"] = {"commands": [], "chats": [{"id": "x2", "message": "Hallo"}]}
    erika_relay.poll(_cfg(notifications=True))  # chat selbst ist aus
    events = [b for m, p, b in calls if p == "/erika/chat/x2/events"][0]["events"]
    assert events[0]["type"] == "error"


def test_chat_error_is_reported(relay, monkeypatch):
    erika_relay, calls, _ = relay

    class BrokenCore:
        def stream_chat(self, message, person_name=None):
            raise RuntimeError("Groq weg")
            yield ""  # pragma: no cover

    from app.api import deps
    monkeypatch.setattr(deps, "get_core", lambda: BrokenCore())
    erika_relay.run_chat({"id": "x3", "message": "Hallo"})
    events = [e for m, p, b in calls if p == "/erika/chat/x3/events" for e in b["events"]]
    assert events[-1]["type"] == "error"


def test_snapshot_removed_when_area_switched_off(relay, monkeypatch):
    erika_relay, calls, _ = relay
    from app.services import integration_config_service as ics
    state = {"cfg": _cfg(notifications=True)}
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: state["cfg"])
    _add_notification("Test")
    erika_relay.push_snapshots()
    assert any(p == "/erika/snapshot/notifications" and m == "POST" for m, p, b in calls)
    state["cfg"] = _cfg()
    erika_relay.push_snapshots()
    assert ("DELETE", "/erika/snapshot/notifications", None) in calls


def test_new_notification_marks_dirty(relay):
    erika_relay, _, _ = relay
    from app.database.db import get_connection
    from app.services.notification_service import NotificationService
    with get_connection() as conn:
        NotificationService()._create_notification(conn, None, "Hallo", None)
    assert erika_relay._notifications_dirty.is_set()


# ── Roboter wie am Display (Räume, Reinigungsart, Durchgänge, Restzeit, Karte) ──

_VC = {
    "map_camera": "camera.krumel_map",
    "rooms": [{"id": 4, "name": "Flur"}, {"id": 7, "name": "Küche"}],
    "modes": [{"key": "sweeping", "label": "Nur saugen", "cleaning_mode_option": "sweeping", "suction_level": 1, "water_volume": 0},
              {"key": "mopping", "label": "Nur wischen", "cleaning_mode_option": "mopping", "suction_level": 3, "water_volume": 3}],
    "default_mode": "sweeping",
}


def _robot_cfg(**mods):
    cfg = _cfg(**mods)
    cfg["robots"] = {"vacuum_configs": {"vacuum.krumel": _VC}}
    return cfg


def test_clean_rooms_maps_mode_and_validates(relay, monkeypatch):
    erika_relay, _, _ = relay
    from app.services import robot_service
    started: list[dict] = []
    monkeypatch.setattr(robot_service.RobotService, "clean_segments", lambda self, body: started.append(body) or {"ok": True})
    cfg = _robot_cfg(robots=True)

    assert erika_relay.clean_rooms(cfg, {"entity_id": "vacuum.krumel", "segments": [7, 4], "mode": "mopping", "cycles": 9}) == {"ok": True}
    assert started[-1] == {"entity_id": "vacuum.krumel", "segments": [7, 4], "cleaning_times": 3,
                           "cleaning_mode_option": "mopping", "suction_level": 3, "water_volume": 3}
    # ohne Modus → Standardmodus aus der Konfiguration
    erika_relay.clean_rooms(cfg, {"entity_id": "vacuum.krumel", "segments": [4]})
    assert started[-1]["cleaning_mode_option"] == "sweeping" and started[-1]["cleaning_times"] == 1
    n = len(started)
    assert erika_relay.clean_rooms(cfg, {"entity_id": "vacuum.krumel", "segments": [99]})["ok"] is False
    assert erika_relay.clean_rooms(cfg, {"entity_id": "vacuum.krumel", "segments": []})["ok"] is False
    assert erika_relay.clean_rooms(cfg, {"entity_id": "vacuum.krumel", "segments": [4], "mode": "rasen"})["ok"] is False
    assert erika_relay.clean_rooms(cfg, {"entity_id": "vacuum.anderer", "segments": [4]})["ok"] is False
    assert len(started) == n


def test_clean_rooms_command_needs_robots_area(relay, monkeypatch):
    erika_relay, _, _ = relay
    from app.services import robot_service
    monkeypatch.setattr(robot_service.RobotService, "clean_segments", lambda self, body: {"ok": True})
    cmd = {"type": "robot_clean_rooms", "payload": {"entity_id": "vacuum.krumel", "segments": [4]}}
    assert erika_relay.execute_command(cmd, _robot_cfg(robots=True), {"robots"}) == {"ok": True}
    assert erika_relay.execute_command(cmd, _robot_cfg(), set())["ok"] is False


def test_robots_snapshot_has_rooms_modes_eta(relay, monkeypatch):
    erika_relay, _, _ = relay
    from app.services import robot_service
    from app.modules.robots import eta as eta_mod
    monkeypatch.setattr(robot_service.RobotService, "list_robots_with_config", lambda self, cfg=None: [
        {"entity_id": "vacuum.krumel", "domain": "vacuum", "name": "Krümel", "state": "cleaning", "battery": 80,
         "extras": {"error": {"state": "no_error"}}},
        {"entity_id": "lawn_mower.robert", "domain": "lawn_mower", "name": "Robert", "state": "error", "battery": None,
         "extras": {"fehler": {"state": "battery_temperature_error"}}},
    ])
    monkeypatch.setattr(eta_mod.EtaService, "eta", lambda self, e: {
        "available": True, "remaining_min": 25, "finish_at": "2026-12-16T12:40:00+00:00", "finish_hm": "13:40",
        "partial": False, "rooms": [{"room": "Flur", "status": "done", "x": 1}, {"room": "Küche", "status": "running"}]})
    snap = erika_relay.robots_snapshot(_robot_cfg(robots=True))
    vac, mower = snap["robots"]
    assert [r["name"] for r in vac["rooms"]] == ["Flur", "Küche"]
    assert [m["key"] for m in vac["modes"]] == ["sweeping", "mopping"] and vac["default_mode"] == "sweeping"
    assert vac["eta"]["remaining_min"] == 25 and vac["eta"]["rooms"][1] == {"room": "Küche", "status": "running"}
    assert vac["map_camera"] == "camera.krumel_map" and "error" not in vac
    assert mower["error"].startswith("Akku-Temperatur") and mower["status_kind"] == "error" and "rooms" not in mower and "eta" not in mower
    assert erika_relay._robots_any_active(snap) is True


def test_robot_map_pushed_only_on_change(relay, monkeypatch):
    erika_relay, _, _ = relay
    from app.services import sync_service
    erika_relay._map_digest.clear()
    sent: list[tuple] = []
    monkeypatch.setattr(sync_service, "_sync_request_bytes", lambda m, p, b=None, c=None: sent.append((m, p, len(b), c)) or (b"", "application/json"))
    img = {"data": b"PNG1"}
    monkeypatch.setattr(erika_relay, "_fetch_camera", lambda cam: (img["data"], "image/png"))
    snap = {"robots": [{"entity_id": "vacuum.krumel", "map_camera": "camera.krumel_map"}, {"entity_id": "lawn_mower.robert"}]}
    assert erika_relay.push_robot_maps(snap) == 1
    assert sent[-1] == ("PUT", "/erika/robot-map/vacuum.krumel", 4, "image/png")
    assert erika_relay.push_robot_maps(snap) == 0          # unverändert
    img["data"] = b"PNG22"
    assert erika_relay.push_robot_maps(snap) == 1          # neue Karte


def test_eta_preview_maps_mode_and_command(relay, monkeypatch):
    erika_relay, _, _ = relay
    from app.modules.robots import eta as eta_mod
    seen: list[tuple] = []
    monkeypatch.setattr(eta_mod.EtaService, "preview", lambda self, e, segs, mode, cycles: seen.append((e, segs, mode, cycles)) or {
        "available": True, "remaining_min": 35, "rough": True, "rooms": [{"x": 1}]})
    cfg = _robot_cfg(robots=True)
    res = erika_relay.eta_preview(cfg, {"entity_id": "vacuum.krumel", "segments": [4, 99, 7], "mode": "mopping", "cycles": 2})
    assert res == {"available": True, "remaining_min": 35, "rough": True}
    assert seen[-1] == ("vacuum.krumel", ["4", "7"], "mopping", 2)
    assert erika_relay.eta_preview(cfg, {"entity_id": "vacuum.krumel", "segments": [99]})["available"] is False
    cmd = {"type": "robot_eta_preview", "payload": {"entity_id": "vacuum.krumel", "segments": [4]}}
    out = erika_relay.execute_command(cmd, cfg, {"robots"})
    assert out["ok"] is True and out["preview"]["remaining_min"] == 35 and seen[-1][2] == "sweeping"
    assert erika_relay.execute_command(cmd, cfg, set())["ok"] is False


def test_robots_snapshot_has_error_history(relay, monkeypatch):
    erika_relay, _, _ = relay
    from app.services import robot_service
    monkeypatch.setattr(robot_service.RobotService, "list_robots_with_config", lambda self, cfg=None: [
        {"entity_id": "lawn_mower.robert", "domain": "lawn_mower", "name": "Robert", "state": "docked"}])
    monkeypatch.setattr(robot_service.RobotService, "_read_local_error_history", lambda self, e, limit=20, config=None: [
        {"when": "2026-12-15T08:00:00+00:00", "state": "Angehoben", "raw_state": "lifted", "severity": "warning"}][:limit])
    robert = erika_relay.robots_snapshot(_robot_cfg(robots=True))["robots"][0]
    assert robert["errors"] == [{"when": "2026-12-15T08:00:00+00:00", "state": "Angehoben", "severity": "warning"}]


def test_weather_pushed_with_notifications_at_most_every_15_min(relay, monkeypatch):
    erika_relay, calls, _ = relay
    from app.services import integration_config_service as ics
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: _cfg(notifications=True))
    n = {"c": 0}
    def fake_weather():
        n["c"] += 1
        return {"location": "Neustadt", "current": {"temperature": n["c"]}}
    monkeypatch.setattr(erika_relay, "weather_snapshot", fake_weather)
    monkeypatch.setattr(erika_relay, "_weather_at", 0.0)
    erika_relay.push_snapshots()
    erika_relay.push_snapshots()
    weather = [c for c in calls if c[1] == "/erika/snapshot/weather"]
    assert len(weather) == 1 and n["c"] == 1 and weather[0][2]["data"]["location"] == "Neustadt"



def test_tts_command_returns_display_voice_audio(relay, monkeypatch):
    import base64
    from types import SimpleNamespace
    from app.api import deps
    from app.database.db import get_connection, read_state
    erika_relay, _, _ = relay
    spoken = []

    def synth(text):
        spoken.append(text)
        return SimpleNamespace(audio_bytes=b"ID3mp3", audio_format="mp3")

    monkeypatch.setattr(deps, "get_core", lambda: SimpleNamespace(tts=SimpleNamespace(synthesize=synth)))
    cmd = {"type": "tts", "payload": {"text": "  Heute  habt ihr\n40 kWh verbraucht. " + "x" * 3000}}
    res = erika_relay.execute_command(cmd, _cfg(chat=True), {"chat"})
    assert res["ok"] and res["format"] == "mp3" and base64.b64decode(res["audio_b64"]) == b"ID3mp3"
    assert spoken[0].startswith("Heute habt ihr 40 kWh") and len(spoken[0]) == erika_relay.TTS_MAX_CHARS
    with get_connection() as conn:   # das Display soll nicht glauben, es spreche selbst
        assert read_state(conn, "last_speech_text") is None
    assert erika_relay.execute_command(cmd, _cfg(), set())["ok"] is False

    def broken(text):
        raise RuntimeError("Edge TTS Fehler")
    monkeypatch.setattr(deps, "get_core", lambda: SimpleNamespace(tts=SimpleNamespace(synthesize=broken)))
    assert erika_relay.execute_command(cmd, _cfg(chat=True), {"chat"})["ok"] is False


def test_live_video_from_away_runs_beside_the_poll(relay, monkeypatch):
    """Die Kamera darf Sekunden brauchen, ohne dass andere Befehle warten; gemeldet wird beim nächsten Abruf."""
    import time

    from app.modules.cameras import live
    erika_relay, calls, responses = relay
    asked = []
    monkeypatch.setattr(live, "handle", lambda body: asked.append(body) or {"ok": True, "answer": "v=0"})
    cmd = {"id": "live1", "type": "camera_live", "payload": {"do": "start", "entity_id": "camera.hof", "sdp": "v=0"}}
    responses["GET /erika/pending"] = {"commands": [cmd], "chats": []}
    for chat, want in ((True, {"ok": True, "answer": "v=0"}), (False, {"ok": False, "error": "Bereich aus"})):
        cmd["id"] = f"live-{chat}"
        calls.clear()
        cfg = _cfg(chat=chat, vehicles=True)
        erika_relay.poll(cfg)
        end = time.time() + 3
        while cmd["id"] not in erika_relay._executed and time.time() < end:
            time.sleep(0.02)
        erika_relay.poll(cfg)
        assert erika_relay._executed[cmd["id"]][1] == want
        assert any("/erika/done" in str(c) and cmd["id"] in str(c) for c in calls)
    assert len(asked) == 1
