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


def _svc():
    return InsightService.__new__(InsightService)


def test_restart_is_no_new_incident():
    """Home Assistant setzt beim Start überall „last_changed“ neu; jedes offene Fenster kam noch einmal."""
    now = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
    cfg = {"lights": {"selected_entities": ["light.flur"]}}
    rest = lambda m, t: [_st(f"sensor.s{i}", "1", m, t) for i in range(15)]  # noqa: E731
    first = [_st("cover.garage", "open", 45, now, device_class="garage", name="Garagentor"), _st("light.flur", "unavailable", 200, now, name="Flurlicht"),
             _st("binary_sensor.fenster", "on", 100, now, device_class="window", name="Bad-Fenster")]
    assert len(_svc()._check_anomalies(cfg, first + rest(300, now), now)) == 2
    assert _svc()._check_anomalies(cfg, [], now + timedelta(minutes=2)) == []                                # antwortet nicht
    gone = [{**s, "state": "unavailable"} for s in first[:1]]
    assert _svc()._check_anomalies(cfg, gone, now + timedelta(minutes=4)) == []                               # kennt erst einen Teil
    later = now + timedelta(minutes=40)
    after = [{**s, "last_changed": (later - timedelta(minutes=35)).isoformat()} for s in first]
    out = _svc()._check_anomalies(cfg, after + rest(35, later), later)
    assert [e["message"] for e in out] == ["Bad-Fenster ist seit 2 Stunden offen."]                           # Dauer zählt ab dem echten Öffnen
    # wirklich zu und wieder auf: neuer Vorfall
    shut = later + timedelta(minutes=5)
    assert _svc()._check_anomalies(cfg, [_st("cover.garage", "closed", 1, shut, device_class="garage")] + rest(40, shut), shut) == []
    again = shut + timedelta(minutes=50)
    assert [e["entity_id"] for e in _svc()._check_anomalies(cfg, [_st("cover.garage", "open", 40, again, device_class="garage", name="Garagentor")], again)] == ["cover.garage"]


def test_old_format_is_understood():
    from app.database.db import get_connection, write_state
    now = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
    st = _st("cover.garage", "open", 90, now, device_class="garage", name="Garagentor")
    with get_connection() as conn:
        write_state(conn, "insight_anomalies_seen", {"cover.garage": f"cover.garage@{st['last_changed']}"})
    assert _svc()._check_anomalies({}, [st], now) == []
