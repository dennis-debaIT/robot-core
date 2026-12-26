"""Müllkalender gehören in den Abfall-Bereich, nicht in Kalender und Gespräch;
die Kalender-Antwort bleibt beim gefragten Tag."""
from __future__ import annotations

from app.search.providers.homeassistant import HomeAssistantProvider

CALS = [
    {"name": "Abfallkalender", "entity_id": "calendar.abfallkalender"},
    {"name": "Familie", "entity_id": "calendar.familie"},
    {"name": "Waste Collection Schedule Müllkalender", "entity_id": "calendar.waste_collection_schedule_mullkalender"},
    {"name": "Tobias", "entity_id": "calendar.tobias"},
]


def _provider(monkeypatch, asked):
    p = HomeAssistantProvider()
    monkeypatch.setattr(p, "list_calendars", lambda: list(CALS))

    def fake_get(path):
        asked.append(path.split("?")[0].rsplit("/", 1)[-1])
        return []
    monkeypatch.setattr(p, "_get", fake_get)
    return p


def test_waste_calendars_are_skipped_unless_selected(temp_db, monkeypatch):
    asked: list[str] = []
    p = _provider(monkeypatch, asked)
    p.get_events_upcoming(days=7)
    assert asked == ["calendar.familie", "calendar.tobias"]
    asked.clear()
    p.get_month_events(2026, 12)
    assert asked == ["calendar.familie", "calendar.tobias"]
    asked.clear()
    p.get_events_upcoming(days=42, selected_calendars=["calendar.abfallkalender"])   # Abfall-Bereich
    assert asked == ["calendar.abfallkalender"]


def test_config_waste_entity_is_skipped_by_entity(temp_db, monkeypatch):
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"waste": {"calendar_entity": "calendar.tobias"}})
    asked: list[str] = []
    p = _provider(monkeypatch, asked)
    p.get_events_upcoming(days=7)
    assert asked == ["calendar.familie"]


def test_calendar_snippet_is_short_and_focused():
    days = [
        {"label": "Heute", "events": [
            {"title": "Selbstbehauptungskurs", "time": "07:00", "end_time": "12:00"},
            {"title": "Radio Hamburg", "time": "20:00", "end_time": "20:30"},
            {"title": "Radio Hamburg", "time": "20:00", "end_time": "20:30"},
        ]},
        {"label": "Morgen", "events": [{"title": "Geburtstag: Dirk", "time": ""}]},
        {"label": "Freitag", "events": [{"title": "Zahnarzt", "time": "09:00"}]},
    ]
    s = HomeAssistantProvider.calendar_snippet
    assert s(days, "today") == ("Heute: 07:00–12:00 Selbstbehauptungskurs, 20:00–20:30 Radio Hamburg. "
                                "Morgen: ganztägig Geburtstag: Dirk.")
    assert s(days, "tomorrow") == "Morgen: ganztägig Geburtstag: Dirk."
    assert s(days, "week").endswith("Freitag: 09:00 Zahnarzt.")
    assert s([], "today") == "Heute stehen keine Termine an."
