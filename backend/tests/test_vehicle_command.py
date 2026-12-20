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
    "battery_entity": "sensor.batterie",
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


# ── Befehle mit Bedingung → Auftrag, den Erika selbst abarbeitet ──────────────

def _watches():
    from app.modules.watches import service as ws
    return ws.active()


class _HA:
    def __init__(self, value):
        self.value = value

    def get_state(self, entity_id):
        return {"state": str(self.value), "attributes": {"unit_of_measurement": "%"}}


def test_stop_at_percentage_becomes_task_not_immediate(core):
    from app.modules.watches import service as ws
    reply = core._try_vehicle_command("beende das Laden vom Dacia wenn der Akkustand 60% ist", "Dennis")
    assert core._vc_state["pressed"] == []                       # NICHT sofort gestoppt
    assert reply.startswith("Okay, beim Dacia beende ich das Laden, sobald der Akku 60 Prozent erreicht hat")
    [w] = _watches()
    assert w["kind"] == "entity" and w["person_name"] == "Dennis"
    assert w["params"]["op"] == "ge" and w["params"]["value"] == 60
    assert w["params"]["action"]["entity_id"] == "button.ladevorgang_stoppen"
    assert ws.check_all(core._vc_state["cfg"], ha=_HA(59)) == 0 and core._vc_state["pressed"] == []
    assert ws.check_all(core._vc_state["cfg"], ha=_HA(60)) == 1
    assert core._vc_state["pressed"] == ["button.ladevorgang_stoppen"]
    assert ws.check_all(core._vc_state["cfg"], ha=_HA(61)) == 0       # nur einmal
    from app.database.db import get_connection
    with get_connection() as conn:
        text = conn.execute("SELECT text FROM reminders").fetchone()["text"]
    assert "Laden stoppen: erledigt" in text


def test_charge_until_percentage_starts_now_and_stops_later(core):
    reply = core._try_vehicle_command("lade das Auto bis 80 Prozent")
    assert core._vc_state["pressed"] == ["button.ladevorgang_starten"]
    assert "stoppe bei 80 Prozent" in reply
    [w] = _watches()
    assert w["params"]["action"]["entity_id"] == "button.ladevorgang_stoppen" and w["params"]["value"] == 80


def test_condition_already_met_acts_now(core):
    reply = core._try_vehicle_command("stoppe das Laden bei 40 Prozent")
    assert core._vc_state["pressed"] == ["button.ladevorgang_stoppen"] and "schon bei 44 Prozent" in reply
    assert _watches() == []


def test_start_when_below(core):
    core._try_vehicle_command("lade den Dacia wenn der Akku unter 20 Prozent fällt")
    [w] = _watches()
    assert w["params"]["op"] == "le" and w["params"]["action"]["entity_id"] == "button.ladevorgang_starten"
    assert core._vc_state["pressed"] == []


def test_time_condition_becomes_time_task(core):
    from datetime import datetime, timedelta, timezone
    from app.modules.watches import service as ws
    reply = core._try_vehicle_command("heiz das Auto um 7 Uhr vor")
    assert core._vc_state["pressed"] == [] and "07:00 Uhr schalte ich im Dacia die Klimaanlage ein" in reply
    [w] = _watches()
    assert w["kind"] == "time" and w["params"]["action"]["entity_id"] == "button.klimaanlage_einschalten"
    assert "es 07:00 Uhr ist" in ws.describe("time", w["params"])
    assert ws.check_all(core._vc_state["cfg"]) == 0
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE watches SET params=json_set(params, '$.at', ?)",
                     ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    assert ws.check_all(core._vc_state["cfg"]) == 1
    assert core._vc_state["pressed"] == ["button.klimaanlage_einschalten"]
    core._try_vehicle_command("starte das Laden in 30 Minuten")
    assert any(w["kind"] == "time" for w in _watches())


def test_unknown_condition_does_nothing(core):
    reply = core._try_vehicle_command("lade das Auto wenn die Sonne scheint")
    assert core._vc_state["pressed"] == [] and _watches() == []
    assert "nichts gedrückt" in reply


def test_task_action_only_presses_configured_buttons(core):
    from app.modules.watches import service as ws
    ws.create("time", {"at": "2000-01-01T00:00:00+00:00",
                       "action": {"type": "button", "entity_id": "button.garagentor", "label": "Tor"}}, "x", None)
    assert ws.check_all(core._vc_state["cfg"]) == 1
    assert core._vc_state["pressed"] == []
