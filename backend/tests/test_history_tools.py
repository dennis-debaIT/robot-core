from datetime import datetime, timedelta, timezone

from app.brain import history_tools as H
from app.brain import tools as T

STATES = [
    {"entity_id": "sensor.bad_temperatur", "state": "21.5", "attributes": {"friendly_name": "Bad Temperatur", "unit_of_measurement": "°C"}},
    {"entity_id": "sensor.kuche_temperatur", "state": "20.1", "attributes": {"friendly_name": "Küche Temperatur", "unit_of_measurement": "°C"}},
    {"entity_id": "vacuum.krumel_knecht", "state": "docked", "attributes": {"friendly_name": "Krümel Knecht"}},
    {"entity_id": "light.bad", "state": "on", "attributes": {"friendly_name": "Bad"}},
]
START = datetime(2026, 12, 19, 21, 0, tzinfo=timezone.utc)
END = START + timedelta(hours=10)


def test_find_entities_needs_most_words_and_ignores_lights():
    assert [s["entity_id"] for s in H.find_entities(STATES, "Temperatur im Bad")] == ["sensor.bad_temperatur"]
    assert [s["entity_id"] for s in H.find_entities(STATES, "Krümel")] == ["vacuum.krumel_knecht"]
    assert len(H.find_entities(STATES, "Temperatur")) == 2
    assert H.find_entities(STATES, "Wohnzimmer Fenster") == []


def test_numeric_history_has_min_max_with_times():
    rows = [{"state": "21.0", "last_changed": START.isoformat()},
            {"state": "18.5", "last_changed": (START + timedelta(hours=5)).isoformat()},
            {"state": "unavailable", "last_changed": (START + timedelta(hours=6)).isoformat()},
            {"state": "22.0", "last_changed": (START + timedelta(hours=9)).isoformat()}]
    text = H.describe_history(STATES[0], rows, START, END)
    assert "niedrigster Wert 18.5 °C (20.12. 03:00)" in text and "höchster 22 °C" in text and "zuletzt 22 °C" in text


def test_state_history_lists_changes():
    rows = [{"state": "docked", "last_changed": START.isoformat()},
            {"state": "cleaning", "last_changed": (START + timedelta(hours=1)).isoformat()},
            {"state": "cleaning", "last_changed": (START + timedelta(hours=1, minutes=5)).isoformat()},
            {"state": "returning", "last_changed": (START + timedelta(hours=2)).isoformat()}]
    text = H.describe_history(STATES[2], rows, START, END)
    assert "19.12. 23:00 cleaning; 20.12. 00:00 returning" in text and text.count("cleaning") == 1


def test_range_is_capped_and_not_in_future():
    now = datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc)
    start, end = H._parse_range("2026-12-01", "2026-12-25", now)
    assert end == now and end - start == timedelta(days=7)
    s, e = H._parse_range("2026-12-19", "2026-12-19", now)
    assert (e - s) == timedelta(days=1)


def test_tool_reads_ha(monkeypatch):
    from app.search.providers import homeassistant as HP

    class FakeProv:
        def _get(self, path):
            return STATES

        def get_history(self, eid, start, end, chunk_hours=2):
            return [{"state": "19.0", "last_changed": start.isoformat()}]

    monkeypatch.setattr(HP, "HomeAssistantProvider", FakeProv)
    out = T.execute({"function": {"name": "verlauf_abfragen", "arguments": '{"name": "Bad Temperatur", "von": "2026-12-19T22:00"}'}},
                    T.ToolContext(), tools=[H.SENSOR_HISTORY_TOOL])
    assert out.startswith("DATEN:\nBad Temperatur") and "19 °C" in out
    assert T.only_lookups([({"function": {"name": "verlauf_abfragen"}}, out)])
