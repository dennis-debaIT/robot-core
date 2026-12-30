"""Autotür offen: abgeschlossen schlägt offen, eine Meldung je Auto."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.vehicles import doors, normalize_config

NOW = datetime(2026, 12, 30, 14, 32, tzinfo=timezone.utc)


class HA:
    def __init__(self):
        self.s = {}

    def put(self, eid, state, minutes=600, name="", cls=None):
        self.s[eid] = {"entity_id": eid, "state": state, "last_changed": (self.now() - timedelta(minutes=minutes)).isoformat(),
                       "attributes": {"friendly_name": name, **({"device_class": cls} if cls else {})}}

    def get_states(self):
        return list(self.s.values())

    def get_state(self, e):
        return self.s.get(e)


@pytest.fixture
def car(temp_db, monkeypatch):
    from app.services.notification_service import NotificationService
    h = HA()
    clock = [NOW]
    h.now, h.told = lambda: clock[0], []
    monkeypatch.setattr(doors, "_utc", h.now)
    monkeypatch.setattr(doors, "_same_device", lambda anchors: set())
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, text, **k: h.told.append(text))
    doors._found.clear()
    h.put("sensor.garage_kombi_kilometerstand", "145630", name="Der Kombi Kilometerstand")
    h.put("binary_sensor.garage_kombi_tur_vorne_links", "off", name="Der Kombi Tür vorne links", cls="door")
    h.put("binary_sensor.garage_kombi_tur_vorne_rechts", "off", name="Der Kombi Tür vorne rechts", cls="door")
    h.put("binary_sensor.garage_kombi_turen_offen", "off", name="Der Kombi Türen offen", cls="door")
    h.put("binary_sensor.garage_kombi_fenster_vorne_links", "on", name="Der Kombi Fenster vorne links", cls="window")
    h.put("binary_sensor.garage_kombi_ladeklappe", "on", name="Der Kombi Ladeklappe", cls="door")
    h.put("binary_sensor.haustur", "on", name="Haustür", cls="door")
    h.cfg = {"vehicles": normalize_config({"items": [{"id": "kombi", "label": "Kombi", "odometer_entity": "sensor.garage_kombi_kilometerstand"}]})}

    def tick(minutes=1):
        clock[0] += timedelta(minutes=minutes)
        doors._last[0] = -1e9
        return doors.check(h.cfg, h)

    h.tick = tick

    def open_door(minutes=0):
        h.put("binary_sensor.garage_kombi_tur_vorne_links", "on", minutes, "Der Kombi Tür vorne links", "door")
        h.put("binary_sensor.garage_kombi_turen_offen", "on", minutes, "Der Kombi Türen offen", "door")

    h.open_door = open_door
    return h


def test_after_five_minutes_and_only_once(car):
    assert car.tick() == []
    car.open_door()
    assert car.tick(4) == []
    assert car.tick(2) == ["Kombi: Tür vorne links ist seit 6 Minuten offen."] == car.told
    assert car.tick(30) == []
    car.put("binary_sensor.garage_kombi_tur_vorne_links", "off", 0, "Der Kombi Tür vorne links", "door")
    car.put("binary_sensor.garage_kombi_turen_offen", "off", 0, "Der Kombi Türen offen", "door")
    assert car.tick() == []
    car.open_door()
    assert len(car.tick(5)) == 1


def test_own_time_and_switched_off(car):
    car.open_door()
    car.cfg["vehicles"]["door_alert_minutes"] = 20
    assert car.tick(15) == [] and len(car.tick(6)) == 1
    car.cfg["vehicles"]["door_alert"] = False
    car.open_door()
    assert car.tick(60) == []


@pytest.mark.parametrize("entity,state,name,cls", [
    ("binary_sensor.garage_kombi_turen_verriegelt", "on", "Der Kombi Türen verriegelt", None),
    ("binary_sensor.garage_kombi_turen_verriegelt", "on", "Der Kombi Türen verriegelt", "lock"),       # Bedeutung nicht eindeutig: lieber still
    ("binary_sensor.garage_kombi_turschloss", "off", "Der Kombi Türschloss", "lock"),                    # Home Assistant: aus = abgeschlossen
    ("lock.garage_kombi_zentralverriegelung", "locked", "Der Kombi Zentralverriegelung", None)])
def test_locked_beats_open(car, entity, state, name, cls):
    car.put(entity, state, 0, name, cls)
    car.open_door()
    assert car.tick(38) == []


def test_unlocked_is_told_and_time_counts_from_unlocking(car):
    lock = lambda s: car.put("lock.garage_kombi_zentralverriegelung", s, 0, "Der Kombi Zentralverriegelung")  # noqa: E731
    lock("locked")
    car.open_door()
    car.tick(38)
    lock("unlocked")
    assert car.tick(2) == [] and car.tick(5) == ["Kombi: Tür vorne links ist seit 7 Minuten offen."]


def _report(car, minutes):
    car.put("sensor.garage_kombi_fahrzeug_zuletzt_gemeldet", (car.now() - timedelta(minutes=minutes)).isoformat(), 0, "Der Kombi Fahrzeug zuletzt gemeldet")


def test_silent_car_is_no_open_door(car):
    """Der echte Fall: Beim Aussteigen „offen, nicht verriegelt“, danach schwieg der Wagen, die Cloud schickte den Stand weiter."""
    car.put("binary_sensor.garage_kombi_turen_verriegelt", "on", 0, "Der Kombi Türen verriegelt", "lock")
    car.put("binary_sensor.garage_kombi_turschloss_vorne_links", "on", 0, "Der Kombi Türschloss vorne links", "lock")
    car.put("sensor.garage_kombi_letzte_aktualisierung", car.now().isoformat(), 0, "Der Kombi Letzte Aktualisierung")
    car.open_door()
    _report(car, 0)
    assert car.tick(38) == [] and car.tick(60) == []
    _report(car, 0)                            # er spricht wieder, und die Tür ist immer noch offen
    assert car.tick(1) == ["Kombi: Tür vorne links ist seit 99 Minuten offen."]


def test_clear_lock_explains_the_unclear_one(car):
    car.put("binary_sensor.garage_kombi_turen_verriegelt", "on", 0, "Der Kombi Türen verriegelt", "lock")
    car.put("binary_sensor.garage_kombi_turschloss_vorne_links", "off", 0, "Der Kombi Türschloss vorne links", "lock")
    car.open_door()
    assert car.tick(38) == []
    car.put("binary_sensor.garage_kombi_turschloss_vorne_links", "on", 0, "Der Kombi Türschloss vorne links", "lock")
    assert car.tick(1) == [] and len(car.tick(6)) == 1


def test_only_the_boot_is_locked(car):
    car.put("binary_sensor.garage_kombi_kofferraum_verriegelt", "on", 0, "Der Kombi Kofferraum verriegelt")
    car.open_door()
    assert len(car.tick(6)) == 1


def test_who_drives_on_has_closed_the_doors(car):
    car.open_door()
    car.tick(4)
    car.put("sensor.garage_kombi_kilometerstand", "145640", 0, "Der Kombi Kilometerstand")
    assert car.tick(6) == []


def test_restart_does_not_start_over(car):
    car.open_door()
    car.tick(4)
    car.open_door()                            # last_changed steht auf der Startzeit
    assert car.tick(2) == ["Kombi: Tür vorne links ist seit 6 Minuten offen."]


def test_config_limits():
    assert normalize_config({"door_alert_minutes": 900})["door_alert_minutes"] == 120 and normalize_config({})["door_alert"] is True
