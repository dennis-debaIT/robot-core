"""Sprachbefehle fürs Auto: Laden starten/stoppen, Klima — über die in der
Fahrzeug-Konfiguration hinterlegten HA-Tasten."""
from __future__ import annotations

import pytest

from app.search.providers import cards

CFG = {"vehicles": {"enabled": True, "items": [{
    "id": "dacia_spring", "label": "Dacia", "enabled": True,
    "start_charging_button_entity": "button.ladevorgang_starten",
    "stop_charging_button_entity": "button.ladevorgang_stoppen",
    "climate_button_entity": "button.klimaanlage_einschalten",
}]}}
IDLE = {"id": "dacia_spring", "label": "Dacia", "battery": {"state": "44"}, "range": {"state": "66"},
        "charging": {"state": "off"}, "remaining_charge_time": {"state": "125"}}


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.modules.lights.service import LightService
    from app.modules.vehicles.service import VehicleService
    from app.services.integration_config_service import IntegrationConfigService
    state = {"cfg": CFG, "vehicle": dict(IDLE), "ok": True, "pressed": []}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: state["cfg"])
    monkeypatch.setattr(VehicleService, "list_vehicles", lambda self, cfg: {"vehicles": [state["vehicle"]]})

    def press(self, entity_id):
        state["pressed"].append(entity_id)
        return {"ok": state["ok"], "entity_id": entity_id}
    monkeypatch.setattr(LightService, "press_button", press)
    c = RobotCore()
    c._vc_state = state
    return c


@pytest.mark.parametrize("text", [
    "kannst du das Auto laden", "Lade das Auto", "lad den Dacia", "starte das Laden",
    "Auto laden bitte", "kannst du bitte den Dacia aufladen?", "Starte den Ladevorgang beim Dacia",
])
def test_start_charging_presses_start_button(core, text):
    reply = core._try_vehicle_command(text)
    assert core._vc_state["pressed"] == ["button.ladevorgang_starten"]
    assert reply.startswith("Okay, ich habe beim Dacia das Laden gestartet.")


@pytest.mark.parametrize("text,button", [
    ("stopp das Laden", "button.ladevorgang_stoppen"),
    ("Laden beenden", "button.ladevorgang_stoppen"),
    ("hör auf das Auto zu laden", "button.ladevorgang_stoppen"),
    ("den Dacia nicht mehr laden", "button.ladevorgang_stoppen"),
    ("heiz das Auto vor", "button.klimaanlage_einschalten"),
    ("mach die Klima im Auto an", "button.klimaanlage_einschalten"),
    ("schalte die Klimaanlage vom Dacia ein", "button.klimaanlage_einschalten"),
])
def test_stop_and_climate(core, text, button):
    assert core._try_vehicle_command(text).startswith("Okay")
    assert core._vc_state["pressed"] == [button]


@pytest.mark.parametrize("text", [
    "wird das Auto gerade geladen?", "lädt der Dacia?", "wie viel Akku hat das Auto",
    "soll ich das Auto laden?", "wann lade ich das Auto am besten", "wie lange dauert es das Auto zu laden",
    "lade die Szene Abendlicht", "mach das Licht an", "Klima an",
])
def test_questions_and_other_commands_untouched(core, text):
    assert core._try_vehicle_command(text) is None
    assert core._vc_state["pressed"] == []


def test_already_charging_or_full_does_not_press(core):
    core._vc_state["vehicle"] = {**IDLE, "charging": {"state": "on"}}
    assert core._try_vehicle_command("lade das Auto") == "Der Dacia lädt schon."
    core._vc_state["vehicle"] = {**IDLE, "battery": {"state": "100"}}
    assert core._try_vehicle_command("lade das Auto") == "Der Dacia ist schon voll geladen."
    assert core._vc_state["pressed"] == []


def test_failure_and_missing_button_are_reported(core):
    core._vc_state["ok"] = False
    assert "nicht geklappt" in core._try_vehicle_command("lade das Auto")
    core._vc_state["cfg"] = {"vehicles": {"items": [{"id": "golf", "label": "Golf"}]}}
    reply = core._try_vehicle_command("lade das Auto")
    assert "keine passende Taste" in reply and "Golf" in reply


def test_two_cars_asks_which_unless_named(core):
    second = {**CFG["vehicles"]["items"][0], "id": "zoe", "label": "Zoe",
              "start_charging_button_entity": "button.zoe_laden"}
    core._vc_state["cfg"] = {"vehicles": {"items": [CFG["vehicles"]["items"][0], second]}}
    assert core._try_vehicle_command("lade das Auto") == "Bei welchem Auto soll ich das Laden starten: Dacia oder Zoe?"
    assert core._vc_state["pressed"] == []
    core._try_vehicle_command("kannst du die Zoe laden")
    core._try_vehicle_command("lade den Dacia")
    assert core._vc_state["pressed"] == ["button.zoe_laden", "button.ladevorgang_starten"]


def test_chat_routes_charge_request_to_command(core, monkeypatch):
    monkeypatch.setattr(core, "get_status", lambda: {})
    monkeypatch.setattr(core, "preview_chat_prompt", lambda *a, **k: "")
    result = core.chat("kannst du das Auto laden")
    assert result["reply"].startswith("Okay, ich habe beim Dacia das Laden gestartet.")
    assert core._vc_state["pressed"] == ["button.ladevorgang_starten"]


def test_status_without_plug_sensor_does_not_claim_plugged(core):
    reply = core._format_vehicle_reply(IDLE)
    assert "Das Auto lädt gerade nicht." in reply and "angesteckt" not in reply
    assert "angesteckt, aber" in core._format_vehicle_reply({**IDLE, "plug": {"state": "plugged"}})
    assert "nicht angesteckt" in core._format_vehicle_reply({**IDLE, "plug": {"state": "unplugged"}})
    e = cards.vehicle_entry(IDLE)
    assert e["charging"] is False and "plugged" not in e
    assert cards.vehicle_entry({**IDLE, "plug": {"state": "unplugged"}})["plugged"] is False
