"""Anzeige-Karten (done-Event "card") für Wetter, Termine, Müll und Fahrzeug.

Die gesprochene Antwort bleibt wie sie ist — die Karte kommt nur dazu."""
from __future__ import annotations

import json
from datetime import date, timedelta

from app.search.providers import cards


def _weather_data():
    today = date.today()
    iso = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731

    def day(n, label, code, lo, hi, rain):
        return {"label": label, "iso_date": iso(n), "date": "x", "temp_min": lo, "temp_max": hi,
                "weathercode": code, "description": f"code {code}", "precipitation": rain}
    return {
        "location": "Neustadt",
        "current": {"temperature": 4.4, "feels_like": 1, "humidity": 88, "windspeed": 23,
                    "precipitation": 0, "weathercode": 61, "description": "leichter Regen"},
        "today": day(0, "Heute", 61, 2, 6, 3.24),
        "tomorrow": day(1, "Morgen", 3, 1, 5, 0),
        "forecast_days": [day(n, f"Tag{n}", 0, 0, 4, 0) for n in range(2, 8)],
    }


# ── Wetter ──────────────────────────────────────────────────────────────────

def test_weather_card_has_current_and_days():
    card = cards.weather_card(_weather_data(), "Neustadt")
    assert card["type"] == "weather" and card["title"] == "Wetter Neustadt"
    assert card["current"] == {"temp": 4, "feels_like": 1, "code": 61, "text": "leichter Regen",
                               "wind": 23, "humidity": 88}
    assert [d["label"] for d in card["days"]][:2] == ["Heute", "Morgen"]
    assert len(card["days"]) == 5
    assert card["days"][0] == {"label": "Heute", "code": 61, "text": "code 61", "min": 2, "max": 6, "precip_mm": 3.2}
    assert "focus" not in card
    json.dumps(card)  # muss als SSE-JSON durchgehen


def test_weather_card_marks_asked_day():
    card = cards.weather_card(_weather_data(), "Neustadt", (date.today() + timedelta(days=1)).isoformat())
    assert card["focus"] == 1


def test_weather_provider_attaches_card_and_keeps_text(monkeypatch):
    import app.search.providers.weather as w
    monkeypatch.setattr(w, "get_weather_display_data", lambda settings, location: _weather_data())
    monkeypatch.setattr(w, "_get_device_location", lambda: "Neustadt")
    raw = w.WeatherProvider().search("Wie ist das Wetter?")
    assert raw["snippet"].startswith("Aktuelles Wetter in Neustadt: leichter Regen.")
    assert raw["card"]["type"] == "weather" and raw["card"]["current"]["temp"] == 4

    raw = w.WeatherProvider().search("Wie wird das Wetter morgen?")
    assert raw["snippet"].startswith("Wetter morgen in Neustadt")
    assert raw["card"]["focus"] == 1


# ── Termine ─────────────────────────────────────────────────────────────────

DAYS = [
    {"label": "Heute", "date": "19. Dez", "events": [
        {"time": "Ganztags", "title": "Urlaub", "is_allday": True},
        {"time": "09:00", "end_time": "10:00", "title": "Zahnarzt", "location": "Neustadt"},
        {"time": "09:00", "end_time": "10:00", "title": "Zahnarzt"},          # doppelt (zwei Kalender)
    ]},
    {"label": "Morgen", "date": "20. Dez", "events": [{"time": "18:00", "title": "Kino"}]},
    {"label": "Montag", "date": "22. Dez", "events": [{"time": "07:30", "title": "Arbeit"}]},
]


def test_calendar_card_today_includes_tomorrow():
    card = cards.calendar_card(DAYS, "today")
    assert card["type"] == "list" and card["title"] == "Termine heute"
    assert card["items"] == [
        {"group": "Heute", "when": "ganztägig", "title": "Urlaub", "icon": "event"},
        {"group": "Heute", "when": "09:00–10:00", "title": "Zahnarzt", "detail": "Neustadt", "icon": "event"},
        {"group": "Morgen", "when": "18:00", "title": "Kino", "icon": "event"},
    ]


def test_calendar_card_tomorrow_and_week():
    assert [i["title"] for i in cards.calendar_card(DAYS, "tomorrow")["items"]] == ["Kino"]
    week = cards.calendar_card(DAYS, "week")
    assert week["items"][-1]["group"] == "Montag, 22. Dez"
    assert cards.calendar_card([], "today") is None


def test_calendar_provider_attaches_card_and_keeps_text(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    p = HomeAssistantProvider()
    monkeypatch.setattr(p, "get_display_data", lambda **kw: {"date": "heute", "days": DAYS})
    raw = p.search("Was steht heute an?")
    assert raw["snippet"] == "Heute: ganztägig Urlaub, 09:00–10:00 Zahnarzt. Morgen: 18:00 Kino."
    assert raw["card"]["title"] == "Termine heute" and len(raw["card"]["items"]) == 3


# ── Müll ────────────────────────────────────────────────────────────────────

def test_waste_card_lists_next_pickups():
    today = date(2026, 12, 19)  # Samstag
    bins = [
        {"label": "Gelbe Tonne", "color": "yellow", "date": "2026-12-20"},
        {"label": "Restmüll", "color": "black", "date": "2026-12-29"},
        {"label": "Alt", "color": "brown", "date": "2026-12-01"},
    ]
    card = cards.waste_card(bins, today)
    assert card == {"type": "list", "title": "Müllabfuhr", "items": [
        {"when": "Morgen", "title": "Gelbe Tonne", "color": "yellow", "icon": "waste"},
        {"when": "Di, 29.12.", "title": "Restmüll", "detail": "in 10 Tagen", "color": "black", "icon": "waste"},
    ]}
    assert cards.waste_card([], today) is None


def test_waste_question_gets_card_on_llm_path(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService
    import importlib
    wr = importlib.import_module("app.modules.waste.router")  # Paket exportiert "router" (APIRouter)
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {"waste": {"enabled": True}})
    monkeypatch.setattr(wr, "get_waste", lambda: {"bins": [
        {"label": "Biotonne", "color": "brown", "date": date.today().isoformat()}]})
    core = RobotCore()
    card = core._topic_card("Wann kommt der Müll?")
    assert card["items"][0] == {"when": "Heute", "title": "Biotonne", "color": "brown", "icon": "waste"}
    assert core._topic_card("Wie spät ist es?") is None
    assert core._topic_card("Bring den Müll mit") is None  # kein Frageanlass

    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {"waste": {"enabled": False}})
    assert core._topic_card("Wann kommt der Müll?") is None


# ── Fahrzeug ────────────────────────────────────────────────────────────────

DACIA = {
    "id": "dacia", "label": "Dacia",
    "battery": {"state": "57.4", "unit": "%"},
    "range": {"state": "121", "unit": "km"},
    "charging": {"state": "charging"},
    "remaining_charge_time": {"state": "95"},
    "location": {"latitude": 54.47, "longitude": 9.05, "state": "home"},
}


def test_vehicle_entry_ev_charging_at_home():
    assert cards.vehicle_entry(DACIA) == {
        "name": "Dacia", "battery": 57, "range_km": 121, "charging": True, "plugged": True,
        "remaining_min": 95, "location": "Zuhause", "lat": 54.47, "lon": 9.05,
    }


def test_vehicle_entry_plugged_not_charging_and_combustion():
    ev = {**DACIA, "charging": {"state": "not_charging"}, "plug": {"state": "plugged"},
          "location": {"latitude": 1.0, "longitude": 2.0, "state": "not_home", "address": "Markt 1, Neustadt"}}
    e = cards.vehicle_entry(ev)
    assert e["charging"] is False and e["plugged"] is True and "remaining_min" not in e
    assert e["location"] == "Markt 1, Neustadt"
    golf = cards.vehicle_entry({"id": "golf", "label": "Golf", "fuel_level": {"state": "40"}, "range": {"state": "380"}})
    assert golf == {"name": "Golf", "fuel": 40, "range_km": 380}


def _vehicle_core(temp_db, monkeypatch, vehicles):
    from app.integrations.robot_core import RobotCore
    from app.modules.vehicles.service import VehicleService
    from app.services.integration_config_service import IntegrationConfigService
    monkeypatch.setattr(VehicleService, "list_vehicles", lambda self, cfg: {"vehicles": vehicles})
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {})
    return RobotCore()


def test_vehicle_query_sets_card_and_keeps_text(temp_db, monkeypatch):
    core = _vehicle_core(temp_db, monkeypatch, [DACIA])
    reply = core._try_vehicle_query("wie viel akku hat der dacia")
    assert reply.startswith("Der Dacia hat gerade 57 Prozent Akku.")
    card = core._take_reply_card()
    assert card["type"] == "vehicle" and card["title"] == "Dacia"
    assert card["vehicles"][0]["battery"] == 57
    assert core._take_reply_card() is None  # nur einmal abholbar


def test_vehicle_card_reaches_chat_and_stream_done(temp_db, monkeypatch):
    from dataclasses import replace
    from app.skills import registry
    core = _vehicle_core(temp_db, monkeypatch, [DACIA])
    monkeypatch.setattr(core, "get_status", lambda: {})
    vehicle = next(s for s in registry.get_skills() if s.name == "vehicle")
    monkeypatch.setattr(registry, "get_skills", lambda: [replace(vehicle, reason="template")])

    result = core.chat("Wie viel Akku hat der Dacia?")
    assert result["reply"].startswith("Der Dacia hat gerade 57 Prozent Akku.")
    assert result["card"]["type"] == "vehicle"

    events = "".join(core.stream_chat("Wie viel Akku hat der Dacia?"))
    done = [e for e in events.split("\n\n") if e.startswith("event: done")][0]
    payload = json.loads(done.split("data:", 1)[1])
    assert payload["card"]["vehicles"][0]["name"] == "Dacia"


def test_skill_without_card_does_not_inherit_old_card(temp_db, monkeypatch):
    core = _vehicle_core(temp_db, monkeypatch, [DACIA])
    core._set_reply_card({"type": "vehicle", "title": "alt"})
    from app.skills.base import SkillContext
    core._dispatch_skills(SkillContext(message="hallo", captured="hallo", person_name=None, core=core))
    assert core._take_reply_card() is None


def test_relay_forwards_new_card_types():
    from app.modules.sync import erika_relay
    card = {"type": "weather", "title": "Wetter", "days": [{"label": "Heute", "code": 3, "min": 1, "max": 5}]}
    chunk = "event: done\ndata: " + json.dumps({"reply": "Bewölkt.", "card": card}) + "\n\n"
    assert erika_relay._parse_sse(chunk) == [{"type": "done", "reply": "Bewölkt.", "card": card}]
