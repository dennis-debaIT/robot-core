"""Letzter guter Stand für Kalender und PV (HA-Aussetzer)."""
from __future__ import annotations

import importlib
from datetime import date, datetime, timedelta

from app.services import last_good, pv_service

cal_router = importlib.import_module("app.modules.calendar.router")


def _reset() -> None:
    last_good._written.clear()
    last_good._outages = None
    last_good._never_good.clear()


def _day(d: date, events):
    return {"date_key": d.isoformat(), "label": "x", "date": f"{d.day:02d}. X",
            "weekday": "Wochentag", "events": events}


def test_calendar_relabels_and_drops_past_days(temp_db):
    _reset()
    today = date.today()
    later = datetime.combine(today + timedelta(days=1), datetime.min.time()).replace(hour=14)
    last_good.remember("calendar", {"date": "x", "total_count": 3, "next_event": {"start": "2000-01-01T10:00:00"},
                                    "days": [
                                        _day(today - timedelta(days=1), [{"title": "alt", "is_allday": True}]),
                                        _day(today, [{"title": "Advent", "is_allday": True, "start": today.isoformat()}]),
                                        _day(today + timedelta(days=1), [{"title": "Quiz", "is_allday": False,
                                                                          "time": "14:00",
                                                                          "start": later.isoformat()}]),
                                    ]})
    got = cal_router._calendar_from_last_good()
    assert [d["label"] for d in got["days"]] == ["Heute", "Morgen"]
    assert got["next_event"]["title"] == "Quiz"        # alter, vergangener Termin ersetzt
    assert got["total_count"] == 2 and got["stale"] is True


def test_calendar_failed_fetch_uses_last_good(temp_db, monkeypatch):
    _reset()
    from app.search.providers import homeassistant as ha

    good = {"date": "x", "days": [_day(date.today(), [{"title": "A", "is_allday": True}])],
            "next_event": None, "total_count": 1}
    monkeypatch.setattr(cal_router.IntegrationConfigService, "get_config", lambda self: {})

    def ok(self, **kw):
        self.last_fetch_ok = True
        return dict(good)

    def broken(self, **kw):
        self.last_fetch_ok = False
        return {"date": "x", "days": [], "next_event": None, "total_count": 0}

    monkeypatch.setattr(ha.HomeAssistantProvider, "get_display_data", ok)
    assert cal_router.get_calendar()["total_count"] == 1
    monkeypatch.setattr(ha.HomeAssistantProvider, "get_display_data", broken)
    got = cal_router.get_calendar()
    assert got["total_count"] == 1 and got["stale"] is True


def test_pv_missing_sensor_filled_with_last_good(monkeypatch):
    pv_service._pv_last.clear()
    monkeypatch.setattr(pv_service, "_pv_last_from_history", lambda e, n: None)
    t = [1000.0]
    import time as _time
    monkeypatch.setattr(_time, "time", lambda: t[0])
    sensors = {"power": "sensor.pv", "battery": "sensor.bat"}
    res = {"power": {"value": "120"}, "battery": {"value": "4"}}
    pv_service._fill_from_last_good(res, sensors)

    t[0] += 60
    res = {"power": {"value": "130"}}                   # Akku kurz weg
    pv_service._fill_from_last_good(res, sensors)
    assert res["battery"]["value"] == "4" and res["power"]["value"] == "130"

    t[0] += 10 * 60                                    # länger weg → als alt markiert
    res = {"power": {"value": "140"}, "battery": {"value": "unavailable", "unit": "%"}}
    pv_service._fill_from_last_good(res, sensors)
    assert res["battery"]["value"] == "4" and res["battery"]["stale"] is True and res["battery"]["as_of"]

    t[0] += 7 * 60 * 60                                # zu alt → ehrlich „nicht verfügbar"
    res = {"power": {"value": "140"}, "battery": {"value": "unavailable", "unit": "%"}}
    pv_service._fill_from_last_good(res, sensors)
    assert res["battery"]["value"] == "unavailable"


def test_pv_after_restart_uses_ha_history(monkeypatch):
    pv_service._pv_last.clear()
    pv_service._pv_history_tried.clear()
    calls = []

    class FakeProvider:
        def get_history(self, entity_id, start, end, chunk_hours=2):
            calls.append(entity_id)
            from datetime import datetime, timedelta, timezone
            old = (datetime.now(timezone.utc) - timedelta(minutes=70)).isoformat()
            t = (datetime.now(timezone.utc) - timedelta(minutes=12)).isoformat()
            return [{"state": "192", "last_changed": old}, {"state": "unavailable", "last_changed": t}]
    import app.search.providers.homeassistant as ha
    monkeypatch.setattr(ha, "HomeAssistantProvider", FakeProvider)
    res = {"power": {"value": "unavailable", "unit": "W", "entity_id": "sensor.pv"}}
    pv_service._fill_from_last_good(res, {"power": "sensor.pv"})
    assert res["power"]["value"] == "192" and res["power"]["unit"] == "W" and res["power"]["stale"] is True
    from datetime import datetime, timezone
    age_min = (datetime.now(timezone.utc) - datetime.fromisoformat(res["power"]["as_of"])).total_seconds() / 60
    assert 11 <= age_min <= 13      # galt bis zum Ausfall, nicht seit der letzten Änderung
    # zweiter Aufruf: aus dem Speicher, keine neue HA-Abfrage
    res = {"power": {"value": "unavailable", "unit": "W"}}
    pv_service._fill_from_last_good(res, {"power": "sensor.pv"})
    assert res["power"]["value"] == "192" and calls == ["sensor.pv"]
