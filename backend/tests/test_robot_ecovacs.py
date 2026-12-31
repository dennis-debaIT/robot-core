"""Ecovacs (31.12.2026): Die Räume stehen am Sauger selbst, der Import fand keine und der Start ging an Dreame."""
from __future__ import annotations

import pytest

from app.services.robot_service import RobotService

ROOMS = {"badezimmer": 0, "flur": 1, "draussen": 3, "kuche": 5, "buro": [6, 8], "zimmer_oben": 7}


class HA:
    def __init__(self, features=29500, extra=()):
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
        return True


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
def test_start_uses_the_ecovacs_command(features, rooms):
    ha = HA(features)
    res = RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [0, 5], "cleaning_mode_option": "standard", "suction_level": 2, "cleaning_times": 2})
    assert res["ok"] and ha.calls == [("vacuum", "set_fan_speed", {"entity_id": "vacuum.putzi", "fan_speed": "max"}),
                                      ("vacuum", "send_command", {"entity_id": "vacuum.putzi", "command": "spot_area", "params": {"rooms": rooms, "cleanings": 2}})]


def test_start_sets_the_mode_where_there_is_one():
    ha = HA(extra=[MODE])
    RobotService(ha=ha).clean_segments({"entity_id": "vacuum.putzi", "segments": [5], "cleaning_mode_option": "mopping"})
    assert ha.calls[0] == ("select", "select_option", {"entity_id": "select.putzi_arbeitsmodus", "option": "mop"}) and ha.calls[-1][1] == "send_command"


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
