"""Laden vormerken, bis das Kabel steckt (27.12.2026). Gedrückt werden nur Attrappen."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

CAR = {"id": "a", "label": "Zoe", "enabled": True, "ev_profile_enabled": True, "battery_entity": "sensor.akku", "start_charging_button_entity": "button.start", "stop_charging_button_entity": "button.stop"}
CFG = {"vehicles": {"enabled": True, "items": [CAR]}}


class Box:
    def __init__(self):
        self.level, self.plug, self.charging, self.ok, self.pressed = 44, "off", "off", True, []

    def set(self, **k):
        self.__dict__.update(k)

    def vehicle(self):
        return {"id": "a", "label": "Zoe", "battery": {"state": str(self.level)}, "charging": {"state": self.charging}, "plug": {"state": self.plug} if self.plug is not None else None}

    def tick(self, minutes=0):
        """Ein Prüfdurchlauf; ``minutes``: so lange ist der letzte Stand schon her."""
        from app.database.db import get_connection
        from app.modules.watches import service as ws
        import json
        if minutes:
            with get_connection() as conn:
                for r in conn.execute("SELECT id, state FROM watches").fetchall():
                    st = json.loads(r["state"] or "{}")
                    if st.get("quiet"):
                        st["quiet"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
                        conn.execute("UPDATE watches SET state=? WHERE id=?", (json.dumps(st), r["id"]))
        return ws.check_all(CFG)


@pytest.fixture
def car(temp_db, monkeypatch):
    from app.modules.lights.service import LightService
    from app.modules.vehicles.service import VehicleService
    from app.services.integration_config_service import IntegrationConfigService
    box = Box()
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(VehicleService, "list_vehicles", lambda self, cfg: {"vehicles": [box.vehicle()]})
    monkeypatch.setattr(LightService, "press_button", lambda self, e: box.pressed.append(e) or {"ok": box.ok})
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    box.say = lambda t: core._try_vehicle_command(t, "Tobias")
    return box


def _tasks():
    from app.modules.watches import service as ws
    return ws.active()


def _told():
    from app.database.db import get_connection
    with get_connection() as conn:
        return [r["text"] for r in conn.execute("SELECT text FROM reminders ORDER BY id").fetchall()]


@pytest.mark.parametrize("text", ["Lade das Auto bis 80 Prozent", "Lade bis 80 Prozent, sobald das Kabel steckt", "Lade die Zoe auf 80%, wenn sie angesteckt ist", "Wenn das Kabel steckt, lade das Auto bis 80 Prozent"])
def test_whole_way(car, text):
    said = car.say(text)
    assert "sobald das Kabel steckt" in said and "bis 80 Prozent" in said and car.pressed == []
    assert car.tick() == 0 and car.pressed == []                       # Kabel steckt nicht
    car.set(plug="on")
    assert car.tick() == 0 and car.pressed == ["button.start"]
    car.set(charging="on", level=60)
    assert car.tick() == 0 and car.tick() == 0 and car.pressed == ["button.start"]
    car.set(level=80)
    assert car.tick() == 1 and car.pressed == ["button.start", "button.stop"]
    assert "80 Prozent" in _told()[0] and "gestoppt" in _told()[0] and len(_told()) == 1
    assert car.tick() == 0 and not _tasks()


def test_car_that_starts_by_itself_is_only_stopped(car):
    car.say("Lade das Auto bis 80 Prozent")
    car.set(plug="on", charging="on")
    car.tick()
    car.set(level=81)
    assert car.tick() == 1 and car.pressed == ["button.stop"]


def test_full_charge_when_plugged(car):
    assert "sobald das Kabel steckt" in car.say("Lade das Auto, sobald das Kabel steckt")
    car.set(plug="on")
    car.tick()
    car.set(charging="on")
    assert car.tick() == 1 and car.pressed == ["button.start"] and "läuft" in _told()[0]


def test_plugged_already_starts_now(car):
    car.set(plug="on")
    assert "jetzt" in car.say("Lade das Auto bis 80 Prozent, wenn das Kabel steckt") and car.pressed == ["button.start"]


def test_time_and_limit_together(car):
    """„um 2 Uhr bis 80 Prozent“ startete sofort."""
    car.set(plug="on")
    said = car.say("Lade das Auto morgen um 2 Uhr bis 80 Prozent")
    assert "morgen ab 02:00 Uhr" in said and "80 Prozent" in said and car.pressed == []
    assert car.tick() == 0 and car.pressed == []
    [w] = _tasks()
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE watches SET params=json_set(params,'$.at',?)", ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    car.tick()
    assert car.pressed == ["button.start"]


def test_tomorrow_without_time(car):
    assert "morgen lade ich" in car.say("Lade das Auto morgen bis 80 Prozent, wenn das Kabel steckt")
    car.set(plug="on")
    car.tick()
    assert car.pressed == []


def test_new_plan_replaces_the_old_one_and_stop_deletes_it(car):
    car.say("Lade das Auto bis 80 Prozent")
    car.say("Lade das Auto bis 90 Prozent")
    [w] = _tasks()
    assert w["params"]["pct"] == 90
    assert "gelöscht" in car.say("Stoppe das Laden") and not _tasks() and car.pressed == []


def test_does_not_charge_two_tries(car):
    car.say("Lade das Auto bis 80 Prozent")
    car.set(plug="on")
    car.tick(), car.tick()
    assert car.tick(5) == 0 and car.pressed == ["button.start"]
    assert car.tick(16) == 0 and car.pressed == ["button.start"] * 2
    assert car.tick(16) == 1 and "zwei Versuchen" in _told()[0]


def test_unplugged_while_charging(car):
    car.say("Lade das Auto bis 80 Prozent")
    car.set(plug="on")
    car.tick()
    car.set(charging="on")
    car.tick()
    car.set(charging="off", plug="off", level=70)
    assert car.tick() == 0 and car.tick(16) == 1
    assert "Kabel wurde gezogen" in _told()[0] and "70 Prozent" in _told()[0] and "button.stop" not in car.pressed


@pytest.mark.parametrize("plug", ["unknown", "unavailable"])
def test_unknown_plug_waits(car, plug):
    car.say("Lade das Auto bis 80 Prozent")
    car.set(plug=plug)
    assert car.tick() == 0 and car.pressed == []


def test_no_plug_sensor_is_said(car):
    car.set(plug=None)
    assert "wird mir nicht gemeldet" in car.say("Lade das Auto, sobald das Kabel steckt") and not _tasks()


def test_already_above_limit(car):
    car.set(level=85)
    assert "schon bei 85" in car.say("Lade das Auto bis 80 Prozent") and not _tasks()


def test_other_things_are_not_the_car(car):
    for t in ("Lade mein Handy bis 80 Prozent", "Soll ich das Auto bis 80 Prozent laden?", "Lade Tobias zum Essen ein"):
        car.say(t)
    assert not _tasks() and car.pressed == []
