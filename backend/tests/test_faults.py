"""Störungsübersicht: nur echte Störungen, mit Handgriff, ausblendbar, ohne dass eine Quelle die anderen mitreißt."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.database.db import get_connection, write_state
from app.modules.faults import service as F
from app.services import last_good

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
CFG = {"cameras": {"enabled": True, "selected_entities": ["camera.hof_live_view"], "camera_configs": {"camera.hof_live_view": {"name": "Hof"}}}}


def state(eid, value, ago=60, **attrs):
    return {"entity_id": eid, "state": value, "last_changed": (NOW - timedelta(minutes=ago)).isoformat(), "attributes": attrs}


@pytest.fixture
def quiet(temp_db, monkeypatch):
    """Nur die Quellen, um die es geht; alles andere schweigt."""
    monkeypatch.setattr(F, "_self", lambda *a: [])
    monkeypatch.setattr(F, "_carried", lambda ids: set())
    monkeypatch.setattr(last_good, "open_outages", lambda: {})
    monkeypatch.setattr(F, "SOURCES", (F._home, F._devices, F._services, F._pictures, F._batteries))
    F._cache.update(until=0.0, items=[])
    with get_connection() as conn:
        write_state(conn, "device_outages", {"known": ["camera.hof_live_view"], "gone": {}})


def test_offline_device_has_a_next_step(quiet):
    row, = F.collect(CFG, [state("camera.hof_live_view", "unavailable")], NOW)
    assert row["title"] == "Kamera Hof ist nicht erreichbar" and "WLAN" in row["todo"] and row["state"] == "bad" and row["area"] == "cameras"
    assert F.collect(CFG, [state("camera.hof_live_view", "unavailable", 4)], NOW) == []           # kurzer Aussetzer
    assert F.collect(CFG, [state("camera.hof_live_view", "idle")], NOW) == []


def test_never_seen_device_is_no_fault(quiet):
    with get_connection() as conn:
        write_state(conn, "device_outages", {"known": [], "gone": {}})
    assert F.collect(CFG, [state("camera.hof_live_view", "unavailable")], NOW) == []


def test_old_picture(quiet):
    def cam(days):
        return [state("camera.hof_live_view", "idle"), state("camera.hof_snapshot", "idle", timestamp=(NOW - timedelta(days=days)).timestamp())]
    row, = F.collect(CFG, cam(20), NOW)
    assert row["title"] == "Kamera Hof zeigt ein altes Bild" and "31.10.2026" in row["text"] and row["state"] == "warn"
    assert F.collect(CFG, cam(1), NOW) == []


def test_batteries_in_one_row_without_phones_and_cars(quiet, monkeypatch):
    b = {"device_class": "battery", "unit_of_measurement": "%"}
    rows = [state("sensor.flur_batterie", "1", friendly_name="Flur Batterie", **b), state("sensor.bad_battery", "8", friendly_name="Bad Battery", **b), state("sensor.buero_battery", "20", friendly_name="Büro", **b),
            state("sensor.kim_battery", "5", friendly_name="Kims Handy Akku", **b), state("sensor.zoe_battery", "4", friendly_name="Zoe", **b), state("binary_sensor.tuer_battery", "on", friendly_name="Tür Batterie", device_class="battery")]
    monkeypatch.setattr(F, "_carried", lambda ids: {"sensor.zoe_battery"})
    row, = F.collect({}, rows, NOW)
    assert row["title"] == "3 Batterien fast leer" and row["text"] == "Tür, Bad (8 %), Flur (1 %)."
    monkeypatch.setattr(F, "_carried", lambda ids: None)                          # Zuordnung unbekannt: lieber nichts behaupten
    assert F.collect({}, rows, NOW) == []


def outage(module, target, minutes):
    return {"module": module, "target": target, "since": (NOW - timedelta(minutes=minutes)).isoformat()}


def test_services_and_missing_internet(quiet, monkeypatch):
    monkeypatch.setattr(last_good, "open_outages", lambda: {"w": outage("Wetter", "a.example", 50), "n": outage("Nachrichten", "b.example", 5)})
    row, = F.collect({}, [], NOW)
    assert row["title"] == "Wetter nicht erreichbar" and "von selbst" in row["todo"]
    monkeypatch.setattr(last_good, "open_outages", lambda: {"w": outage("Wetter", "a.example", 50), "n": outage("Nachrichten", "b.example", 45), "f": outage("Fußball", "c.example", 40), "old": outage("Anlage", "d.example", 9000)})
    rows = F.collect({}, [], NOW)
    assert [r["id"] for r in rows] == ["internet", "service:old"] and "Zugangsdaten" in rows[1]["todo"]


def test_mower_in_the_shed_is_fine(quiet, monkeypatch):
    from app.services import robot_service, robot_status
    robots = [{"entity_id": "lawn_mower.willi", "name": "Willi"}, {"entity_id": "vacuum.berta", "name": "Berta"}]
    monkeypatch.setattr(robot_service.RobotService, "list_robots_with_config", lambda self, cfg: robots)
    monkeypatch.setattr(robot_status, "cause", lambda svc, r: {"code": "cold", "text": "Akku zu kalt", "advice": "", "care": False})
    monkeypatch.setattr(F, "SOURCES", (F._robots,))
    some = [state("sun.sun", "x")]
    assert [r["title"] for r in F.collect({}, some, NOW)] == ["Berta braucht Hilfe"]
    summer = NOW.replace(month=6)
    assert len(F.collect({}, some, summer)) == 2
    robots[0]["winter"] = {"since": ""}
    assert len(F.collect({}, some, summer)) == 1


def test_one_broken_source_does_not_hide_the_rest(quiet, monkeypatch):
    def broken(*a):
        raise RuntimeError("weg")
    monkeypatch.setattr(F, "SOURCES", (broken, F._devices))
    assert len(F.collect(CFG, [state("camera.hof_live_view", "unavailable")], NOW)) == 1


def test_hide_until_it_is_good_again(quiet, monkeypatch):
    now = {"rows": [F._row("a", "A", "", ""), F._row("b", "B", "", "")]}
    monkeypatch.setattr(F, "items", lambda: list(now["rows"]))
    assert [r["id"] for r in F.hide("a")["items"]] == ["b"] and [r["id"] for r in F.view()["hidden"]] == ["a"]
    assert len(F.hide("a")["items"]) == 2                                          # noch einmal: wieder zeigen
    F.hide("a")
    now["rows"] = [F._row("home_assistant", "HA", "", "")]
    F.view()
    now["rows"] = [F._row("a", "A", "", "")]
    assert F.view()["items"] == []                                                # Home Assistant war weg, A nie gut
    now["rows"] = []
    F.view()
    now["rows"] = [F._row("a", "A", "", "")]
    assert len(F.view()["items"]) == 1                                            # neu aufgetreten
    assert len(F.hide("unbekannt")["items"]) == 1


def test_all_real_sources_run_in_an_empty_house(temp_db):
    F._cache.update(until=0.0, items=[])
    assert isinstance(F.view()["items"], list)


@pytest.mark.parametrize("text", ["Läuft alles?", "Erika, läuft zu Hause alles rund?", "Funktioniert alles?", "Gibt es gerade Störungen?", "Was läuft gerade nicht?", "Zeig mir die Störungen",
                                  "Gibt es irgendwelche Ausfälle?", "Ist gerade was ausgefallen?", "Haben wir gerade eine Störung?", "Welche Störungen gibt es?", "Was funktioniert gerade nicht?", "Geht alles?"])
def test_question(text):
    assert import_module("app.skills.158_home_check")._RUNS.search(text)


@pytest.mark.parametrize("text", ["Läuft die Waschmaschine?", "Hatte der Sauger heute Störungen?", "Wie läuft alles bei dir so?", "Was läuft heute im Fernsehen?", "Was geht?", "Gibt es Störungen bei der Bahn?", "Mach alles aus", "Geht es dir gut?"])
def test_other_questions(text):
    assert not import_module("app.skills.158_home_check")._RUNS.search(text)


def test_spoken(monkeypatch):
    rows = []
    monkeypatch.setattr(F, "view", lambda: {"items": rows, "hidden": []})
    assert F.spoken().startswith("Ja, es läuft alles")
    rows.append(F._row("a", "Kamera Hof ist nicht erreichbar", "Seit 9 Uhr.", "Akku prüfen."))
    assert F.spoken() == "Fast alles. Kamera Hof ist nicht erreichbar. Seit 9 Uhr. Akku prüfen."
    rows.extend(F._row(str(i), f"Ding {i}", "x", "y") for i in range(5))
    assert "6 Dinge" in F.spoken() and "Und 2 weitere." in F.spoken()
