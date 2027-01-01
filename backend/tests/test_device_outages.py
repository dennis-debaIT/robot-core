"""Ausfälle von Robotern und Kameras (Modul outage_alerts, devices.py)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.outage_alerts import devices, normalize_config

NOON = datetime(2027, 5, 19, 10, 0, tzinfo=timezone.utc)
NAMES = {"vacuum.berta": "Berta", "vacuum.putzi": "Putzi", "lawn_mower.willi": "Willi"}


class Home:
    def __init__(self):
        self.states = {**{e: "docked" for e in NAMES}, "camera.hof": "idle"}
        self.changed: dict[str, datetime] = {}
        self.sent: list[tuple[str, str]] = []
        self.works, self.start = 1, NOON
        self.cfg = {"cameras": {"enabled": True, "selected_entities": ["camera.hof"], "camera_configs": {"camera.hof": {"name": "Hof"}}},
                    "outage_alerts": normalize_config({})}

    def at(self, minutes):
        now = self.start + timedelta(minutes=minutes)
        return devices.check(self.cfg, send=lambda t, b: self.sent.append((t, b)) or self.works, now=now,
                             states=[{"entity_id": e, "state": s, "last_changed": self.changed.get(e, now).isoformat()} for e, s in self.states.items()])

    def off(self, *ids):
        self.states.update({i: "unavailable" for i in ids})


@pytest.fixture()
def home(temp_db, monkeypatch):
    from app.services import equipment
    h = Home()
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [{"entity_id": e, "name": n} for e, n in NAMES.items() if e.startswith(d + ".")])
    h.at(-5)
    return h


def test_one_message_and_one_all_clear(home):
    home.off("vacuum.berta")
    assert home.at(0) == home.at(59) == []
    assert home.at(60) == ["⚠️ Berta nicht erreichbar"] and "1 Std" in home.sent[0][1]
    assert home.at(61) == home.at(600 - 120) == []
    home.states["vacuum.berta"] = "docked"
    assert home.at(481) == home.at(490) == []
    assert home.at(491) == ["✅ Berta wieder erreichbar"] and "8 Std" in home.sent[1][1]
    assert home.at(492) == [] and len(home.sent) == 2


def test_short_gaps_stay_silent(home):
    for start in range(0, 600, 30):
        home.off("vacuum.berta", "camera.hof")
        home.at(start)
        home.states.update({"vacuum.berta": "docked", "camera.hof": "idle"})
        home.at(start + 5), home.at(start + 16)
    assert home.sent == []


def test_a_flicker_does_not_restart_the_clock(home):
    home.off("vacuum.berta")
    home.at(0)
    home.states["vacuum.berta"] = "docked"
    home.at(50)
    home.off("vacuum.berta")
    assert home.at(51) == [] and home.at(61) == ["⚠️ Berta nicht erreichbar"]


def test_three_minutes_back_is_no_all_clear(home):
    home.off("vacuum.berta")
    home.at(0), home.at(60)
    home.states["vacuum.berta"] = "idle"
    for m in (94, 95, 96):
        assert home.at(m) == []
    home.off("vacuum.berta")
    assert home.at(97) == home.at(200) == [] and len(home.sent) == 1
    home.states["vacuum.berta"] = "docked"
    home.at(210)
    assert home.at(220) == ["✅ Berta wieder erreichbar"] and "3 Std 30 Min" in home.sent[1][1]


def test_together_in_one_message(home):
    home.off("vacuum.berta")
    home.at(0)
    home.off("vacuum.putzi", "camera.hof")
    home.at(2)
    assert home.at(61) == ["⚠️ Berta, Putzi und Kamera Hof nicht erreichbar"] and "zusammen" in home.sent[0][1]
    home.states.update({"vacuum.berta": "docked", "vacuum.putzi": "docked", "camera.hof": "idle"})
    home.at(70)
    assert home.at(80) == ["✅ Berta, Putzi und Kamera Hof wieder erreichbar"]


def test_robots_wait_for_the_morning_cameras_do_not(home):
    home.start = datetime(2027, 5, 19, 21, 0, tzinfo=timezone.utc)              # nachts, in jeder Zeitzone Mitteleuropas
    home.off("vacuum.berta", "camera.hof")
    home.at(0)
    assert home.at(61) == ["⚠️ Kamera Hof nicht erreichbar"]
    assert home.at(11 * 60) == ["⚠️ Berta nicht erreichbar"] and "gestern" in home.sent[1][1]


def test_not_for_removed_devices_winter_mower_or_silent_home_assistant(home):
    home.off("lawn_mower.willi")
    home.start = datetime(2027, 12, 1, 11, 0, tzinfo=timezone.utc)
    home.at(0)
    assert home.at(300) == []                                                   # Winter
    home.start = datetime(2028, 4, 1, 10, 0, tzinfo=timezone.utc)
    assert home.at(0) == ["⚠️ Willi nicht erreichbar"]
    home.states = {}
    assert home.at(900) == []                                                   # Home Assistant antwortet nicht


def test_never_seen_is_no_outage(temp_db, monkeypatch, home):
    monkeypatch.setitem(NAMES, "vacuum.neu", "Neu")
    home.off("vacuum.neu")
    home.at(0)
    assert home.at(500) == []


def test_failed_push_is_repeated_and_switches(home):
    home.off("vacuum.berta")
    home.at(0)
    home.works = 0
    assert home.at(60) == []
    home.works = 1
    assert home.at(61) == ["⚠️ Berta nicht erreichbar"]
    home.cfg["outage_alerts"] = normalize_config({"devices": False})
    home.states["vacuum.berta"] = "docked"
    assert home.at(70) == home.at(90) == []
    assert normalize_config({"device_minutes": "1"})["device_minutes"] == 15 and normalize_config({"device_minutes": "x"})["device_minutes"] == 60


def test_own_task_replaces_the_all_clear(home):
    from app.modules.watches import service as ws
    home.off("vacuum.berta")
    home.at(0), home.at(60)
    ws.create("device_online", {"entity_id": "vacuum.berta", "name": "Berta"}, "Berta ist wieder erreichbar", "Tobias")
    home.states["vacuum.berta"] = "docked"
    assert home.at(90) == home.at(101) == [] and len(home.sent) == 1


def test_household_without_devices(temp_db, monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [])
    assert devices.check({}, send=lambda *a: 1, now=NOON, states=[{"entity_id": "light.flur", "state": "unavailable"}]) == []
    assert "welches Gerät" in devices.spoken({})
