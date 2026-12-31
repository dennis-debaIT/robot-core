"""Ecovacs (31.12.2026): Die Räume stehen am Sauger selbst, der Import fand keine und der Start ging an Dreame."""
from __future__ import annotations

import pytest

from app.services.robot_service import RobotService

ROOMS = {"badezimmer": 0, "flur": 1, "draussen": 3, "kuche": 5, "buro": [6, 8], "zimmer_oben": 7}


class HA:
    def __init__(self, features=29500, extra=(), knows=("spot_area",)):
        self.knows = knows
        self.calls = []
        self.states = [{"entity_id": "vacuum.putzi", "state": "docked", "attributes": {"friendly_name": "Putzi", "fan_speed_list": ["quiet", "normal", "max", "max_plus"], "fan_speed": "normal", "rooms": ROOMS, "supported_features": features}},
                       {"entity_id": "sensor.putzi_batterie", "state": "100", "attributes": {}}, {"entity_id": "image.putzi_karte", "state": "x", "attributes": {}},
                       {"entity_id": "select.putzi_aktive_karte", "state": "Karte 1", "attributes": {"options": ["Karte 1"]}}, *extra]

    def get_states(self):
        return self.states

    def get_state(self, eid):
        return next((s for s in self.states if s["entity_id"] == eid), None)

    def call_service(self, domain, service, data):
        self.calls.append((domain, service, data))
        if data.get("command") in self.knows:
            self.states[0]["state"] = "cleaning"
        return True                                   # HA sagt auch dann „gut“, wenn der Roboter ablehnt


MODE = {"entity_id": "select.putzi_arbeitsmodus", "state": "vacuum", "attributes": {"options": ["vacuum", "mop", "vacuum_and_mop"]}}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("app.services.robot_service.time.sleep", lambda *_: None)


def test_import_finds_rooms_and_map():
    got = RobotService(ha=HA()).detect_vacuum_config("vacuum.putzi")
    assert [(r["id"], r["name"]) for r in got["rooms"]] == [(0, "Badezimmer"), (1, "Flur"), (3, "Draußen"), (5, "Küche"), (6, "Büro"), (7, "Zimmer Oben"), (8, "Büro 2")]
    assert got["map_camera"] == "image.putzi_karte" and [m["key"] for m in got["modes"]] == ["standard"] and got["modes"][0]["suction_level"] == 1
    more = RobotService(ha=HA(extra=[MODE])).detect_vacuum_config("vacuum.putzi")
    assert [m["key"] for m in more["modes"]] == ["sweeping", "mopping", "sweeping_and_mopping"]
    assert "Arbeitsmodus" in got["hint"] and not more["hint"]


def test_saving_keeps_room_zero():
    from app.services.integration_config_service import IntegrationConfigService as C
    got = C._sanitize_vacuum_configs({"vacuum.putzi": {"rooms": [{"id": 0, "name": "Bad"}, {"id": 5, "name": "Küche"}, {"id": "", "name": "x"}, {"name": "y"}]}})
    assert [r["id"] for r in got["vacuum.putzi"]["rooms"]] == [0, 5]


@pytest.mark.parametrize("features, rooms", [(29500, [0, 5]), (13116, "0,5")])
def test_start_uses_the_ecovacs_command(temp_db, features, rooms):
    ha = HA(features)
    res = RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [0, 5], "cleaning_mode_option": "standard", "suction_level": 2, "cleaning_times": 2})
    assert res["ok"] and ha.calls == [("vacuum", "set_fan_speed", {"entity_id": "vacuum.putzi", "fan_speed": "max"}),
                                      ("vacuum", "send_command", {"entity_id": "vacuum.putzi", "command": "spot_area", "params": {"rooms": rooms, "cleanings": 2}})]


def test_start_sets_the_mode_where_there_is_one(temp_db):
    ha = HA(extra=[MODE])
    RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [5], "cleaning_mode_option": "mopping"})
    assert ha.calls[0] == ("select", "select_option", {"entity_id": "select.putzi_arbeitsmodus", "option": "mop"}) and ha.calls[-1][1] == "send_command"


def _commands(ha):
    return [(d["command"], d["params"]) for _, s, d in ha.calls if s == "send_command"]


def test_newer_robots_get_the_new_command_and_it_is_remembered(temp_db):
    ask = {"entity_id": "vacuum.putzi", "segments": [0, 5], "cleaning_times": 2}
    new = [("setCleanCount", {"count": 2}), ("clean_V2", {"act": "start", "content": {"type": "freeClean", "value": "1,0;1,5"}})]
    ha = HA(knows=("clean_V2",))
    assert RobotService(ha=ha).clean_segments(ask)["ok"] and _commands(ha) == [("spot_area", {"rooms": [0, 5], "cleanings": 2}), *new]
    ha = HA(knows=("clean_V2",))
    assert RobotService(ha=ha).clean_segments(ask)["ok"] and _commands(ha) == new


def test_not_starting_is_said_and_running_is_left_alone(temp_db):
    ha = HA(knows=())
    res = RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [5]})
    assert not res["ok"] and res["error_kind"] == "not_started" and "nicht losgefahren" in res["error"] and len(_commands(ha)) == 3
    ha = HA(knows=())
    ha.states[0]["state"] = "cleaning"
    assert RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [5]})["ok"] and len(_commands(ha)) == 1


def test_wetting_the_pads_counts_as_started(temp_db):
    station = {"entity_id": "sensor.putzi_zustand_der_station", "state": "washing_mop", "attributes": {}}
    ask = {"entity_id": "vacuum.putzi", "segments": [5]}
    assert not RobotService(ha=HA(knows=(), extra=[station])).clean_segments(ask)["ok"]      # noch vom letzten Mal
    ha = HA(knows=(), extra=[station])
    station["state"], plain = "idle", ha.call_service
    ha.call_service = lambda *a: (station.update(state="washing_mop"), plain(*a))[1]
    assert RobotService(ha=ha).clean_segments(ask)["ok"] and len(_commands(ha)) == 1


def test_failure_names_the_right_maker():
    assert "Ecovacs-Cloud" in RobotService(ha=HA())._explain_start_failure("timeout", "", "Ecovacs")["text"]


def test_running_time_does_not_stumble_over_the_rooms():
    from app.modules.robots.eta import segments_of
    assert segments_of({"rooms": ROOMS}) == {} and segments_of({"rooms": {"Karte": [{"id": 1, "name": "Flur"}]}}) == {1: "Flur"}


def test_by_voice(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService as H
    from app.services.integration_config_service import IntegrationConfigService as C
    ha = HA()
    monkeypatch.setattr(H, "get_states", lambda self, *a, **k: ha.states)
    monkeypatch.setattr(H, "get_state", lambda self, eid, *a, **k: ha.get_state(eid))
    monkeypatch.setattr(H, "call_service", lambda self, *a, **k: ha.call_service(*a))
    monkeypatch.setattr(H, "call_service_detail", lambda self, *a, **k: (ha.call_service(*a), "", ""))
    found = RobotService(ha=ha).detect_vacuum_config("vacuum.putzi")
    cfg = C().get_config()
    cfg["robots"] = {**(cfg.get("robots") or {}), "selected_robot_entity_ids": ["vacuum.putzi"], "vacuum_configs": {"vacuum.putzi": found}}
    monkeypatch.setattr(C, "get_config", lambda self, *a, **k: cfg)
    monkeypatch.setattr(equipment, "config", lambda *a, **k: cfg)
    said = RobotCore()._try_robot_command("Putzi soll das Badezimmer saugen", "Alex")
    assert "Badezimmer reinigen" in said and ha.calls[-1][2]["params"]["rooms"] == [0]


def test_only_the_map_of_the_robot_is_a_picture(monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.modules.cameras.router import _only_cameras
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda *a, **k: {"robots": {"vacuum_configs": {"vacuum.putzi": {"map_camera": "image.putzi_karte"}}}})
    ask = lambda eid, what: _only_cameras(SimpleNamespace(path_params={"entity_id": eid}, url=SimpleNamespace(path=f"/ha/cameras/{eid}/{what}")))  # noqa: E731
    ask("image.putzi_karte", "snapshot")
    ask("camera.garten", "mjpeg")
    for eid, what in (("image.haustuer_person", "snapshot"), ("image.putzi_karte", "stream"), ("sensor.x", "snapshot")):
        with pytest.raises(HTTPException):
            ask(eid, what)


# ── Meldungen, Station und Wasser: Erst nach dem Einschalten der ausgeblendeten Felder zu sehen ──

def _robot(state="docked", code=None, station="idle", extra=()):
    from app.services import robot_status
    s = lambda e, v, **a: {"entity_id": e, "state": v, "attributes": a, "last_changed": "2026-12-31T14:00:00+00:00"}  # noqa: E731
    ha = HA(extra=[s("sensor.putzi_zustand_der_station", station, options=["idle", "emptying_dustbin", "washing_mop", "drying_mop"]), *([s("sensor.putzi_fehler", code, description="Dust Bag Full")] if code else []), *extra])
    ha.states[0]["state"] = state
    svc = RobotService(ha=ha)
    r = svc.list_robots_with_config({})[0]
    return r, robot_status.short(svc, r), robot_status.line(svc, r), ha


@pytest.mark.parametrize("state, code, station, text, kind, detail", [
    ("error", "312", "idle", "Bereit", "note", "Staubbeutel voll"), ("docked", "0", "idle", "In der Station", "ok", ""), ("docked", "100", "drying_mop", "Trocknet das Wischpad", "ok", ""),
    ("error", "105", "idle", "Hängt fest", "error", ""), ("error", "777", "idle", "Gerätefehler (Code 777)", "error", ""), ("cleaning", "0", "idle", "Reinigt", "active", ""), ("docked", None, "emptying_dustbin", "Leert den Staubbehälter", "ok", "")])
def test_numbers_become_words(temp_db, state, code, station, text, kind, detail):
    r, short, line, _ = _robot(state, code, station)
    assert (short["status_text"], short["status_kind"], short["status_detail"]) == (text, kind, detail) and "deebot" not in line and "312" not in line
    assert (r["state"] == "error") == (kind == "error")


def test_other_makers_keep_their_numbers(temp_db):
    r, _, _, ha = _robot("docked", "5")
    ha.states[0]["attributes"] = {"friendly_name": "Putzi"}
    r = RobotService(ha=ha).list_robots_with_config({})[0]
    assert r["extras"]["fehler"]["state"] == "5" and "water" not in r


def test_water_is_only_offered_where_it_exists(temp_db):
    assert _robot()[0]["water"] is False
    number = {"entity_id": "number.putzi_wasserdurchfluss", "state": "10", "attributes": {"min": 0, "max": 50}}
    r, _, _, ha = _robot(extra=[number])
    assert r["water"] is True
    RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [5], "cleaning_mode_option": "standard", "water_volume": 2})
    assert ("number", "set_value", {"entity_id": "number.putzi_wasserdurchfluss", "value": 25}) in ha.calls


def test_wear_parts_in_german(temp_db):
    from app.services import robot_care
    s = lambda e, v: {"entity_id": f"sensor.putzi_lebensdauer_{e}", "state": v, "attributes": {"unit_of_measurement": "%"}}  # noqa: E731
    r, _, _, ha = _robot(extra=[s("des_staubbeutels", "0.0"), s("der_hauptburste", "78.09"), s("des_rundwischers", "51.63"), s("der_reinigungslosung", "100.0"), s("der_seitenburste", "51.76"), s("des_filters", "45.24"), s("der_pflegeeinheit", "64.94")])
    got = {p["label"]: (p["left"], p["due"]) for p in robot_care.parts(r, ha.states)}
    assert got == {"Staubbeutel": (0, True), "Hauptbürste": (78, False), "Wischpads": (52, False), "Reinigungsmittel": (100, False), "Seitenbürste": (52, False), "Filter": (45, False), "Pflegeeinheit": (65, False)}


def test_care_menu_of_the_display(temp_db, monkeypatch):
    from fastapi import HTTPException

    import importlib

    router = importlib.import_module("app.modules.robots.router")
    from app.services import robot_care
    r, _, _, ha = _robot(extra=[{"entity_id": "sensor.putzi_lebensdauer_des_filters", "state": "4", "attributes": {"unit_of_measurement": "%"}},
                                {"entity_id": "button.putzi_lebensdauer_des_filters_zurucksetzen", "state": "unknown", "attributes": {}}])
    monkeypatch.setattr(router, "RobotService", lambda: RobotService(ha=ha))
    monkeypatch.setattr(robot_care, "_states", lambda s: ha.states)
    assert router.robot_care_parts("vacuum.putzi") == {"parts": [{"key": "filter", "label": "Filter", "left": 4, "due": True, "note": "noch 4 %", "can_reset": True}]}
    with pytest.raises(HTTPException):
        router.robot_care_parts("vacuum.fremd")
