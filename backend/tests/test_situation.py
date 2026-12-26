"""Lagebild für das Sprachmodell (app/services/situation_service.py)."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules import ModuleSpec


@pytest.fixture
def sit(temp_db, monkeypatch):
    from app.services import situation_service
    situation_service.clear_cache()
    yield situation_service
    situation_service.clear_cache()


def _with_modules(monkeypatch, sit, mods):
    import app.modules as modules
    monkeypatch.setattr(modules, "all_modules", lambda: mods)
    monkeypatch.setattr(sit, "_CORE", ())
    monkeypatch.setattr(sit, "_CORE_BRIEF", ())


def test_date_line_is_german(sit):
    line = sit.date_line(datetime(2026, 12, 15, 14, 5))
    assert line == "Jetzt: Dienstag, 15. Dezember 2026, 14:05 Uhr."


def test_relative_day(sit):
    today = date(2026, 12, 15)
    assert sit.relative_day(today, today) == "heute"
    assert sit.relative_day(today + timedelta(days=1), today) == "morgen"
    assert sit.relative_day(today + timedelta(days=2), today) == "übermorgen"
    assert sit.relative_day(date(2026, 12, 19), today) == "Samstag, 19.12."


def test_module_lines_errors_timeouts_and_silence(sit, monkeypatch):
    def boom(cfg):
        raise RuntimeError("kaputt")

    def slow(cfg):
        time.sleep(3)
        return "zu spät"

    _with_modules(monkeypatch, sit, [
        ModuleSpec(id="a", name="A", context=lambda cfg: "Zeile A."),
        ModuleSpec(id="b", name="B", context=boom),
        ModuleSpec(id="c", name="C", context=slow),
        ModuleSpec(id="d", name="D", context=lambda cfg: None),
        ModuleSpec(id="e", name="E"),
        ModuleSpec(id="f", name="F", context=lambda cfg: "x" * 2000),
    ])
    start = time.monotonic()
    lines = sit.collect_lines(budget_s=0.5)
    assert time.monotonic() - start < 2          # wartet nicht auf das langsame Modul
    assert lines[0] == "Zeile A."
    assert len(lines) == 2 and lines[1].endswith("…") and len(lines[1]) <= sit.MAX_LINE

    from app.audit.service import AuditService
    msgs = " | ".join(e.get("summary") or "" for e in AuditService().list_entries(limit=20))
    assert "'b' fehlgeschlagen" in msgs and "zu langsam" in msgs and ": c" in msgs


def test_build_situation_caches_module_lines(sit, monkeypatch):
    calls = []
    _with_modules(monkeypatch, sit, [
        ModuleSpec(id="a", name="A", context=lambda cfg: calls.append(1) or "Zeile A."),
    ])
    first = sit.build_situation()
    second = sit.build_situation()
    assert first.startswith("Jetzt: ") and first.endswith("Zeile A.")
    assert second == first or second.split("\n")[1:] == first.split("\n")[1:]
    assert len(calls) == 1
    sit.build_situation(use_cache=False)
    assert len(calls) == 2


def test_core_lines_timer_and_reminders(sit):
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "active_timers", [
            {"id": 1, "label": "Nudeln", "started_at": time.time() - 60, "duration_seconds": 600},
        ])
        soon = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        far = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
        for text, at in (("Mama anrufen", soon), ("Zu weit weg", far)):
            conn.execute(
                "INSERT INTO reminders (text, fire_at, person_name, notified, dismissed, created_at) "
                "VALUES (?, ?, 'Tobias', 0, 0, ?)", (text, at, soon))
    assert sit._timer_line() in ("Timer: Nudeln noch 9 Min 00 s.", "Timer: Nudeln noch 8 Min 59 s.", "Timer: Nudeln noch 8 Min 58 s.")
    rem = sit._reminder_line()
    assert "Mama anrufen (für Tobias)" in rem and "Zu weit weg" not in rem


def test_prompt_contains_situation(temp_db, monkeypatch):
    from app.brain.prompt_builder import PromptBuilder
    base = dict(
        message="Wie wird das Wetter morgen?", person_name="Tobias",
        personality={k: 0.5 for k in ("friendliness", "humor", "curiosity", "talkativeness",
                                      "caution", "directness", "sarcasm", "patience")},
        approved_memories=[], recent_messages=[],
        runtime_facts={"battery_level": 80, "display_status": "on", "device_state": "idle"},
        response_style="kurz", explain_only_on_request=True,
    )
    with_sit = PromptBuilder().build_chat_payload(**base, situation="Jetzt: Dienstag.\nWetter: 9 °C.")
    prompt = with_sit["system_prompt"]
    assert "Aktuelle Lage" in prompt and "Wetter: 9 °C." in prompt
    assert "anbieten Wetter oder Kalender nachzuschlagen" not in prompt

    without = PromptBuilder().build_chat_payload(**base)["system_prompt"]
    assert "Aktuelle Lage" not in without
    assert "anbieten Wetter oder Kalender nachzuschlagen" in without


def test_core_prompt_gets_situation(temp_db, monkeypatch):
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "collect_lines", lambda *a, **k: ["Müllabfuhr: Restmüll morgen."])
    situation_service.clear_cache()
    from app.integrations.robot_core import RobotCore
    prompt = RobotCore().preview_chat_prompt("Wann kommt der Müll?", person_name=None)["system_prompt"]
    assert "Müllabfuhr: Restmüll morgen." in prompt and "Jetzt: " in prompt


# ------------------------------------------------------------ Modul-Zeilen

def test_weather_line(monkeypatch):
    import importlib
    ctx = importlib.import_module("app.modules.weather.context")
    router = importlib.import_module("app.modules.weather.router")
    monkeypatch.setattr(router, "get_weather_display", lambda: {
        "location": "Musterdorf",
        "current": {"temperature": 9, "feels_like": 6, "description": "leichter Regen", "windspeed": 19},
        "today": {"temp_min": 7, "temp_max": 9, "description": "leichte Schauer", "precipitation": 2.3, "windspeed_max": 28},
        "tomorrow": {"temp_min": 7, "temp_max": 8, "description": "leichte Schauer", "precipitation": 0.0},
        "forecast_days": [{"label": "Donnerstag", "temp_min": 4, "temp_max": 7, "description": "Sturm", "windspeed_max": 70}],
    })
    line = ctx.situation_line({"weather": {"enabled": True}})
    assert line.startswith("Wetter in Musterdorf: jetzt 9 °C (gefühlt 6), leichter Regen, Wind 19 km/h")
    assert "heute 7 bis 9 °C, leichte Schauer, 2,3 mm Niederschlag" in line
    assert "morgen 7 bis 8 °C, leichte Schauer;" in line
    assert "Donnerstag 4 bis 7 °C, Sturm, Wind bis 70 km/h" in line
    assert ctx.situation_line({"weather": {"enabled": False}}) is None


def test_calendar_line_hides_descriptions_and_calendar_names(monkeypatch):
    import importlib
    ctx = importlib.import_module("app.modules.calendar.context")
    router = importlib.import_module("app.modules.calendar.router")
    monkeypatch.setattr(router, "get_calendar", lambda: {"days": [
        {"label": "Heute", "weekday": "Dienstag", "date": "15. Dezember", "events": [
            {"time": "15:30", "end_time": "17:30", "title": "Weihnachtsfeier", "calendar": "geheim@example.com",
             "description": "<html>Link</html>", "is_allday": False}]},
        {"label": "Morgen", "weekday": "Mittwoch", "date": "16. Dezember", "events": []},
        {"label": "Donnerstag", "weekday": "Donnerstag", "date": "17. Dezember", "events": [
            {"title": "Ferien", "is_allday": True}]},
    ]})
    line = ctx.situation_line({"calendar": {"enabled": True, "days_count": 3}})
    assert line == ("Termine der nächsten 3 Tage: Heute (Dienstag 15. Dezember): 15:30–17:30 Weihnachtsfeier; "
                    "Donnerstag 17. Dezember: ganztägig Ferien.")
    assert "example.com" not in line and "html" not in line


def test_chores_line(temp_db, monkeypatch):
    import importlib
    from app.services.situation_service import now_local
    ctx = importlib.import_module("app.modules.chores.context")
    router = importlib.import_module("app.modules.chores.router")
    tomorrow = (now_local().date() + timedelta(days=1)).isoformat()
    monkeypatch.setattr(router, "list_chore_tasks", lambda: {"tasks": [
        {"name": "Treppe saugen", "due_state": "today", "active": True},
        {"name": "Pflanzen", "due_state": "overdue", "days_overdue": 2, "active": True},
        {"name": "Katzenklo", "due_state": "ok", "due_date": tomorrow, "active": True},
        {"name": "Alt", "due_state": "overdue", "active": False},
    ]})
    line = ctx.situation_line({"chores": {"enabled": True}})
    assert line == ("Hausaufgaben – überfällig: Pflanzen (seit 2 Tagen); heute fällig: Treppe saugen; "
                    "morgen fällig: Katzenklo.")


def test_vehicle_and_pv_lines(monkeypatch):
    import importlib
    vctx = importlib.import_module("app.modules.vehicles.context")
    vrouter = importlib.import_module("app.modules.vehicles.router")
    monkeypatch.setattr(vrouter, "get_vehicles", lambda: {"vehicles": [{
        "label": "Dacia", "battery": {"state": "45"}, "range": {"state": "61", "unit": "km"},
        "charging": {"state": "off"}, "location": {"state": "home"},
    }]})
    assert vctx.situation_line({"vehicles": {"enabled": True}}) == \
        "Fahrzeuge – Dacia: Akku 45 %, Reichweite 61 km, steht zu Hause."

    pctx = importlib.import_module("app.modules.pv.context")
    prouter = importlib.import_module("app.modules.pv.router")
    monkeypatch.setattr(importlib.import_module("app.modules.pv.today"), "today_energy", lambda *a, **k: None)
    monkeypatch.setattr(prouter, "get_pv_state", lambda: {"state": {
        "power": {"value": "1234"}, "daily": {"value": "3.4"}, "grid": {"value": "-300"},
        "battery": {"value": "unavailable"}, "house_consumption": {"value": "1534"},
    }})
    assert pctx.situation_line({"pv": {"enabled": True}}) == \
        "PV-Anlage: erzeugt jetzt 1234 W, heute bisher 3,4 kWh, Hausverbrauch jetzt 1534 W, bezieht 300 W aus dem Netz."
    monkeypatch.setattr(prouter, "get_pv_state", lambda: {"state": {"power": {"value": "unavailable"}}})
    assert "keine Messwerte" in pctx.situation_line({"pv": {"enabled": True}})


# ------------------------------------------------- Schalter, Nachlieferung

def test_switches_in_config(sit, monkeypatch):
    from app.services.integration_config_service import IntegrationConfigService
    _with_modules(monkeypatch, sit, [
        ModuleSpec(id="a", name="A", context=lambda cfg: "Zeile A."),
        ModuleSpec(id="b", name="B", context=lambda cfg: "Zeile B."),
    ])
    ics = IntegrationConfigService()
    assert sit.build_situation().endswith("Zeile A.\nZeile B.")
    ics.update_config({"situation": {"enabled": True, "sources": {"b": False}}})
    assert sit.build_situation().endswith("Zeile A.")            # Cache wird bei neuem Schalter ungültig
    assert {s["id"]: s["enabled"] for s in sit.list_sources()} == {"a": True, "b": False}
    ics.update_config({"situation": {"enabled": False}})
    assert sit.build_situation() is None


def test_late_result_is_used_next_time(sit, monkeypatch):
    def slow(cfg):
        time.sleep(0.4)
        return "Wetter: spät."

    _with_modules(monkeypatch, sit, [ModuleSpec(id="w", name="W", context=slow)])
    assert sit.collect_lines(budget_s=0.1) == []
    time.sleep(0.5)                                             # Ergebnis kommt nach
    assert sit.collect_lines(budget_s=0.1) == ["Wetter: spät."]


def test_situation_module_endpoints(temp_db, monkeypatch):
    import importlib
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "collect_lines", lambda *a, **k: ["Zeile."])
    situation_service.clear_cache()
    app = FastAPI()
    app.include_router(importlib.import_module("app.modules.situation.router").router)
    c = TestClient(app)
    ids = {s["id"] for s in c.get("/situation/sources").json()["sources"]}
    assert {"timer", "reminders", "weather", "calendar"} <= ids
    p = c.get("/situation/preview").json()
    assert p["enabled"] and p["text"].startswith("Jetzt: ") and p["text"].endswith("Zeile.")

    from app.modules.situation import normalize_config
    assert normalize_config({"enabled": "x", "sources": {" a ": 1, "": True}}) == \
        {"enabled": True, "sources": {"a": True}, "actions_enabled": True, "actions": {}}
    assert normalize_config({"sources": "kaputt", "actions_enabled": 0, "actions": {"x": 0}}) == \
        {"enabled": True, "sources": {}, "actions_enabled": False, "actions": {"x": False}}


# ------------------------------------------------ Kurzlage und Nachschlagen

def test_brief_uses_highlight_and_lookup_uses_context(sit, monkeypatch):
    seen = []

    def detail(cfg):
        seen.append(sit.is_lookup())
        return "Zeile A, ausführlich."

    _with_modules(monkeypatch, sit, [
        ModuleSpec(id="a", name="A", context=detail, highlight=lambda cfg: "A kurz."),
        ModuleSpec(id="b", name="B", context=lambda cfg: "Zeile B.", highlight=lambda cfg: None),
        ModuleSpec(id="c", name="C", context=lambda cfg: "Zeile C."),
    ])
    assert sit.build_situation(brief=True).split("\n")[1:] == ["A kurz."]
    assert sit.build_situation().split("\n")[1:] == ["Zeile A, ausführlich.", "Zeile B.", "Zeile C."]
    assert sit.lookup(["b", "C"]) == ["Zeile B.", "Zeile C."]
    assert sit.lookup(None) == ["Zeile A, ausführlich.", "Zeile B.", "Zeile C."]
    assert seen == [False, True]           # nur beim Nachschlagen „ausführlich“
    assert [a for a, _ in sit.lookup_areas()] == ["a", "b", "c"]


def test_vehicle_highlight_and_address_on_lookup(sit, monkeypatch):
    import importlib
    vctx = importlib.import_module("app.modules.vehicles.context")
    vrouter = importlib.import_module("app.modules.vehicles.router")
    vservice = importlib.import_module("app.modules.vehicles.service")
    monkeypatch.setattr(vrouter, "get_vehicles", lambda: {"vehicles": [{
        "label": "Dacia", "battery": {"state": "18"}, "location": {
            "state": "not_home", "latitude": 54.47, "longitude": 9.24,
            "recorded_at": "2026-12-16T06:30:00+00:00"},
    }]})
    geo = []
    monkeypatch.setattr(vservice.VehicleService, "_reverse_geocode",
                        staticmethod(lambda lat, lon: geo.append((lat, lon)) or "Hauptstraße 5, Neustadt"))
    cfg = {"vehicles": {"enabled": True}}
    assert vctx.highlight(cfg) == "Fahrzeuge – Dacia: Akku nur noch 18 %."
    assert vctx.situation_line(cfg) == "Fahrzeuge – Dacia: Akku 18 %, ist unterwegs."   # ohne Adresse
    assert geo == []
    _with_modules(monkeypatch, sit, [ModuleSpec(id="vehicles", name="Fahrzeuge", context=vctx.situation_line)])
    line = sit.lookup(["vehicles"])[0]
    assert "ist unterwegs, Standort: Hauptstraße 5, Neustadt (geortet 07:30 Uhr)" in line
    assert geo == [(54.47, 9.24)]


def test_calendar_waste_chores_highlights(sit, monkeypatch):
    import importlib
    cctx = importlib.import_module("app.modules.calendar.context")
    crouter = importlib.import_module("app.modules.calendar.router")
    monkeypatch.setattr(sit, "now_local", lambda: datetime(2026, 12, 16, 17, 30, tzinfo=sit.local_tz()))
    monkeypatch.setattr(crouter, "get_calendar", lambda: {"days": [{"label": "Heute", "events": [
        {"title": "Zahnarzt", "time": "08:00", "end_time": "09:00"},
        {"title": "Elternabend", "time": "17:00", "end_time": "18:00"},
        {"title": "Sport", "time": "19:00", "end_time": "20:00"},
        {"title": "Spät", "time": "22:00"},
        {"title": "Geburtstag", "is_allday": True},
    ]}]})
    assert cctx.highlight({}) == "Termine gleich: Elternabend läuft gerade (bis 18:00), 19:00 Sport."

    wctx = importlib.import_module("app.modules.waste.context")
    wservice = importlib.import_module("app.modules.waste.service")
    monkeypatch.setattr(wservice.WasteService, "get_display_data", lambda self, cfg: {"bins": [
        {"label": "Biotonne", "date": "2026-12-17"}, {"label": "Restmüll", "date": "2026-12-19"}]})
    assert wctx.highlight({"waste": {"enabled": True}}) == "Müllabfuhr: Biotonne morgen."

    hctx = importlib.import_module("app.modules.chores.context")
    hrouter = importlib.import_module("app.modules.chores.router")
    monkeypatch.setattr(hrouter, "list_chore_tasks", lambda: {"tasks": [
        {"name": "Treppe", "due_state": "today"}, {"name": "Bad", "due_state": "ok"}]})
    assert hctx.highlight({"chores": {"enabled": True}}) == "Hausaufgaben – heute fällig: Treppe."
