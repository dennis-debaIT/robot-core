"""„Laden starten“ nur mit Kabel: Der Stecker-Sensor war nicht eingestellt, Home Assistant kannte ihn aber (26.12.2026)."""
from __future__ import annotations

import pytest

from app.modules.house_events import service as he
from app.modules.vehicles import service as vs
from app.search.providers.homeassistant import HomeAssistantProvider as P

CAR = {"id": "a", "label": "Zoe", "enabled": True, "ev_profile_enabled": True, "battery_entity": "sensor.akku", "charging_entity": "binary_sensor.laden", "plug_entity": "", "start_charging_button_entity": "button.start", "stop_charging_button_entity": "button.stop"}


class HA:
    def __init__(self, plug):
        self.s = {"sensor.akku": "61", "binary_sensor.laden": "off", "binary_sensor.stecker": plug}

    def get_state(self, e):
        return {"entity_id": e, "state": self.s[e], "attributes": {}} if e in self.s else None


@pytest.fixture
def found(monkeypatch):
    vs._plugs.clear()
    asked = []
    monkeypatch.setattr(P, "_post", lambda self, path, data: asked.append(data["template"]) or "binary_sensor.stecker")
    yield asked
    vs._plugs.clear()


@pytest.mark.parametrize("plug,button", [("off", ""), ("unplugged", ""), ("on", "button.start"), ("plugged_waiting_for_charge", "button.start"), ("unknown", "button.start"), ("unavailable", "button.start")])
def test_button_needs_a_cable(temp_db, found, plug, button):
    car = vs.VehicleService(HA(plug))._resolve_vehicle(dict(CAR))
    assert car["start_charging_button_entity"] == button and car["stop_charging_button_entity"] == "button.stop"


def test_search_once_and_setting_wins(found):
    assert vs.find_plug_entity(CAR) == vs.find_plug_entity(CAR) == "binary_sensor.stecker" and len(found) == 1 and "binary_sensor.laden" in found[0]
    assert found[0].rstrip().endswith("| tojson }}")          # HomeAssistantProvider._post liest JSON
    assert vs.find_plug_entity({**CAR, "plug_entity": "sensor.mein_stecker"}) == "sensor.mein_stecker"
    assert vs.find_plug_entity({**CAR, "ev_profile_enabled": False}) == ""


def test_no_home_assistant(monkeypatch):
    vs._plugs.clear()
    monkeypatch.setattr(P, "_post", lambda *a: (_ for _ in ()).throw(OSError()))
    assert vs.find_plug_entity(CAR) == ""
    vs._plugs.clear()


def test_charging_tip(found, monkeypatch):
    monkeypatch.setattr(he, "_entity_state", lambda ha, e: ha.s.get(e))
    cfg = {"vehicles": {"enabled": True, "items": [CAR]}}
    text, actions = he.ev_charge_suggestion(cfg, HA("off"))
    assert "anzustecken" in text and not actions
    assert he.ev_charge_suggestion(cfg, HA("on"))[1][0]["entity_id"] == "button.start"
