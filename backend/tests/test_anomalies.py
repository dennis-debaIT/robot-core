from datetime import datetime, timedelta, timezone

import pytest

from app.services.insight_service import InsightService


@pytest.fixture(autouse=True)
def _db(temp_db):
    yield


def _st(eid, state, minutes, now, **attrs):
    return {"entity_id": eid, "state": state, "attributes": {"friendly_name": attrs.pop("name", eid), **attrs},
            "last_changed": (now - timedelta(minutes=minutes)).isoformat()}


def test_anomalies_once_per_incident():
    now = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
    svc = InsightService.__new__(InsightService)
    cfg = {"lights": {"selected_entities": ["light.flur"]}}
    states = [
        _st("cover.garage", "open", 45, now, device_class="garage", name="Garagentor"),
        _st("binary_sensor.fenster", "on", 60, now, device_class="window", name="Bad-Fenster"),   # < 2 h
        _st("light.flur", "unavailable", 200, now, name="Flurlicht"),
        _st("light.fremd", "unavailable", 500, now),                                           # nicht in Erika
    ]
    msgs = [e["message"] for e in svc._check_anomalies(cfg, states, now)]
    assert msgs == ["Garagentor ist seit 45 Minuten offen.", "Flurlicht ist seit 3 Stunden nicht erreichbar."]
    assert svc._check_anomalies(cfg, states, now + timedelta(minutes=5)) == []
    # Tor zu und wieder auf → neuer Vorfall
    states[0] = _st("cover.garage", "open", 31, now + timedelta(hours=2), device_class="garage", name="Garagentor")
    again = svc._check_anomalies(cfg, states, now + timedelta(hours=2))
    # Fenster ist inzwischen 3 Stunden offen → jetzt auch gemeldet
    assert [e["entity_id"] for e in again] == ["cover.garage", "binary_sensor.fenster"]
