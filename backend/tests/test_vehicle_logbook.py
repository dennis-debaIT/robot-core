"""Kilometer, Zeiten unterwegs, Ladeverlauf und die genauen Autoantworten (27.12.2026)."""
from __future__ import annotations

from datetime import datetime, timedelta
from importlib import import_module
from types import SimpleNamespace

import pytest

CAR = {"id": "zoe1", "label": "Zoe", "enabled": True, "ev_profile_enabled": True, "battery_entity": "sensor.akku", "odometer_entity": "sensor.km", "location_entity": "device_tracker.zoe",
       "battery_capacity_kwh": 40, "start_charging_button_entity": "button.start", "stop_charging_button_entity": "button.stop"}
CFG = {"vehicles": {"enabled": True, "items": [CAR]}}


@pytest.fixture
def car(temp_db, monkeypatch):
    from app.modules.vehicles import logbook as L
    router = import_module("app.modules.vehicles.router")
    from app.modules.vehicles.service import VehicleService
    from app.services.integration_config_service import IntegrationConfigService
    L._filled.clear(), L._repair_tried.clear(), L._stamps.clear()
    v = {"id": "zoe1", "label": "Zoe", "battery": {"state": "60"}, "range": {"state": "150", "unit": "km"}, "charging": {"state": "off"}, "plug": {"state": "off"}, "battery_capacity_kwh": 40,
         "location": {"state": "home"}, "ev_profile_enabled": True}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(router, "current_vehicles", lambda cfg: {"vehicles": [v]})
    monkeypatch.setattr(VehicleService, "_reverse_geocode", staticmethod(lambda lat, lon: "Hauptstraße, 5, Neustadt"))
    return v


def ask(text):
    skill = import_module("app.skills.067_car_details")
    core = SimpleNamespace(audit=SimpleNamespace(log_warn=lambda **k: pytest.fail(k["message"])), _try_vehicle_query=lambda t: "AKKU")
    return skill.SKILL.handle(SimpleNamespace(message=text, person_name="Tobias", core=core))[0]


def _odo(rows):
    from app.database.db import get_connection
    from app.modules.vehicles.logbook import _keep
    with get_connection() as conn:
        for day, km in rows:
            _keep(conn, "zoe1", day.isoformat(), km)


def _loc(rows):
    from app.database.db import get_connection
    with get_connection() as conn:
        for at, state in rows:
            conn.execute("INSERT INTO vehicle_location_history(vehicle_id, vehicle_label, source_entity_id, latitude, longitude, state, recorded_at, imported_at) VALUES ('zoe1','Zoe','device_tracker.zoe',54,9,?,?,?)",
                         (state, at.isoformat(), at.isoformat()))


def _today():
    from app.services.situation_service import now_local
    return now_local().date()


@pytest.mark.parametrize("text,part", [
    ("Lädt das Auto gerade?", "Nein, die Zoe lädt gerade nicht, sie ist nicht angesteckt"),
    ("Steckt das Kabel?", "nicht angesteckt"), ("Wie groß ist der Akku vom Zoe?", "40 Kilowattstunden, gerade sind etwa 24 drin"),
    ("Sind die Fenster vom Auto zu?", "nicht gemeldet"), ("Wer ist mit dem Auto unterwegs?", "steht zu Hause"),
    ("Was verbraucht das Auto?", "etwa 16 Kilowattstunden auf 100 Kilometer"), ("Muss ich das Auto heute noch laden?", "Nein: "),
])
def test_direct_answers(car, text, part):
    said = ask(text)
    assert part.lower().replace("sie ist", "er ist").replace("die zoe", "zoe") in said.lower().replace("sie ist", "er ist").replace("die zoe", "zoe")


@pytest.mark.parametrize("text", ["Muss ich das Handy laden?", "Ist das HDMI-Kabel eingesteckt?", "Wann ist der Zug losgefahren?", "Wo war ich gestern?", "Das Auto ist dreckig", "Das Auto muss in die Werkstatt",
                                  "Wie weit ist es nach Neustadt?", "Erinnere mich daran, das Auto zu laden", "Wie voll ist das Auto?", "Wann haben wir das Auto zuletzt geladen?"])
def test_not_mine(car, text):
    assert ask(text) is None


def test_kilometres(car):
    t = _today()
    assert "noch nicht aufgezeichnet" in ask("Wie viele Kilometer sind wir heute gefahren?")
    _odo([(t - timedelta(days=3), 1000), (t - timedelta(days=1), 1010), (t - timedelta(days=1), 1042.4), (t, 1042.4)])
    assert "42 Kilometer" in ask("Wie viele Kilometer sind wir gestern gefahren?")      # ab dem Stand davor
    assert "nicht gefahren" in ask("Wie viele Kilometer ist das Auto heute gefahren?")


def test_where_and_since(car):
    from app.modules.vehicles.logbook import _tz
    t = _today()
    day = datetime(t.year, t.month, t.day, tzinfo=_tz()) - timedelta(days=1)
    _loc([(day - timedelta(days=1), "home"), (day.replace(hour=8), "not_home"), (day.replace(hour=9, minute=30), "home")])
    assert "gestern unterwegs: von 08:00 bis 09:30 Uhr (Hauptstraße, Neustadt)" in ask("Wo war das Auto gestern?")
    assert "seit gestern um 09:30 Uhr" in ask("Seit wann ist das Auto zu Hause?")
    assert "um 08:00 Uhr losgefahren" in ask("Wann ist das Auto losgefahren?")


def test_history_needs_plus(car, free_tier):
    for q in ("Wo war das Auto gestern?", "Seit wann ist das Auto zu Hause?", "Wie viele Kilometer sind wir gestern gefahren?", "Wann ist das Auto losgefahren?"):
        said = ask(q)
        assert said and "Plus" in said, q
    assert "nicht angesteckt" in ask("Lädt das Auto?")


def test_winter_is_normal(car, monkeypatch):
    skill = import_module("app.skills.067_car_details")
    monkeypatch.setattr(skill, "_winter", lambda: True)
    assert "liegt am Winter" in ask("Warum ist die Reichweite vom Auto so gering?")
    assert "Im Winter ist das normal" in ask("Was verbraucht das Auto?")
    monkeypatch.setattr(skill, "_winter", lambda: False)
    assert "Winter" not in ask("Warum kommt das Auto nicht mehr so weit?")


def _hours(day, levels):
    from app.modules.vehicles.logbook import _tz
    return [(datetime(day.year, day.month, day.day, h, tzinfo=_tz()), {"min": lo, "max": hi, "mean": (lo + hi) / 2}) for h, (lo, hi) in enumerate(levels)]


def test_hourly_levels_ignores_drives_and_false_reports():
    from app.modules.vehicles.logbook import hourly_levels
    from app.modules.vehicles.service import VehicleService as V
    d = datetime(2026, 11, 10).date()
    sums = lambda rows: V.charged_from_series(next(iter(hourly_levels(_hours(d, rows)).values())))  # noqa: E731
    assert sums([(80, 80), (60, 80), (50, 60), (50, 50)]) == 0                 # nur gefahren
    assert sums([(51, 51), (41, 51), (33, 49), (49, 75), (75, 89), (89, 89)]) == pytest.approx(56, abs=9)
    assert sums([(51, 51), (38, 100), (38, 38), (38, 38)]) == 0                # eine Stunde lang fälschlich 100 %


def test_repair_only_touches_old_formula_and_keeps_old_numbers(car, monkeypatch):
    from app.database.db import get_connection, read_state
    from app.modules.vehicles import logbook as L
    a, b = _today() - timedelta(days=40), _today() - timedelta(days=39)
    with get_connection() as conn:
        for day, lo, hi, c in ((a, 50, 80, 30), (b, 20, 90, 95)):
            conn.execute("INSERT INTO vehicle_charging_daily VALUES ('zoe1',?,?,?,?,'x')", (day.isoformat(), lo, hi, c))
    monkeypatch.setattr(L, "statistics", lambda *a_, **k: None)
    L.repair_charging(CFG)
    with get_connection() as conn:
        assert read_state(conn, "vehicle_daily_repaired:zoe1") is None         # Home Assistant weg: später noch einmal
    L._repair_tried.clear()
    monkeypatch.setattr(L, "statistics", lambda *a_, **k: _hours(a, [(80, 80), (50, 80), (50, 50)]) + _hours(b, [(50, 50), (20, 50), (20, 20)]))
    L.repair_charging(CFG)
    with get_connection() as conn:
        got = {r["day"]: r["charged_pct"] for r in conn.execute("SELECT day, charged_pct FROM vehicle_charging_daily").fetchall()}
        assert got == {a.isoformat(): 0, b.isoformat(): 95}
        assert read_state(conn, "vehicle_daily_before_repair:zoe1") == {a.isoformat(): 30}


def test_tell_me_when(car, monkeypatch):
    from app.modules.vehicles.service import VehicleService
    from app.modules.watches import service as ws
    made = []
    monkeypatch.setattr(ws, "create", lambda kind, params, text, who, **k: made.append(params))
    monkeypatch.setattr(VehicleService, "_read_entity", lambda self, e: {"state": "60"})
    monkeypatch.setattr(type(VehicleService().ha), "get_state", lambda self, e: {"state": "home"})
    f = import_module("app.skills.107_tell_me_when").car_watch
    assert "bei 80 Prozent" in f("wenn das Auto bei 80 Prozent ist", CFG, "Tobias") and made[-1]["op"] == "ge"
    assert "schon" in f("wenn das Auto bei 50 Prozent ist", CFG, "Tobias") and len(made) == 1
    assert "nächsten Fahrt" in f("wenn der Zoe nach Hause kommt", CFG, "Tobias") and made[-1]["busy_first"]
    assert f("wenn die Waschmaschine fertig ist", CFG, "Tobias") is None


def test_stored_month_reports_get_new_car_numbers_only(car):
    from app.database.db import get_connection
    from app.modules.plus import month_report as M
    with get_connection() as conn:
        conn.execute("INSERT INTO vehicle_charging_daily VALUES ('zoe1','2026-11-10',20,70,50,'x')")
    M._save({"done": {"2026-11": {"v": M.VERSION, "sections": [{"title": "Strom", "lines": ["a"]}, {"title": "Auto", "lines": ["alt"]}, {"title": "Haus", "lines": ["b"]}]}}, "first": "x"})
    M.refresh_cars(CFG)
    got = M._state()
    assert [s["title"] for s in got["done"]["2026-11"]["sections"]] == ["Strom", "Auto", "Haus"] and got["first"] == "x"
    assert "an einem Tag geladen, zusammen etwa 20 kWh" in got["done"]["2026-11"]["sections"][1]["lines"][0]
