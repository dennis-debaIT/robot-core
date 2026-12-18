"""Laufzeit-Korrekturen: SQLite aus der Event-Loop, Roboter-Loop ruht wenn
aus, Warnungen auf stdout, Kraftstoff-Hinweis für die gewählte Tankstelle,
laufende Mehrtages-Termine in der Morgen-Zusammenfassung, Wikipedia-404 nur
debug, geladene Prozent = Summe der Anstiege."""
from __future__ import annotations

import asyncio
import io
import logging
import sys
import urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.database.db import get_connection, read_state, write_state


def _audit_rows(source_like: str) -> list:
    with get_connection() as conn:
        return conn.execute(
            "SELECT level, summary FROM audit_log WHERE target_id LIKE ? OR action LIKE ?",
            (source_like, source_like),
        ).fetchall()


# ── 5: SQLite im Thread ───────────────────────────────────────────────────

def test_timer_watcher_tick_marks_legacy_timer_finished(temp_db):
    import time
    from app import main
    with get_connection() as conn:
        write_state(conn, "active_timer", {"started_at": time.time() - 100, "duration_seconds": 10})
    main._timer_watcher_tick()
    with get_connection() as conn:
        t = read_state(conn, "active_timer")
    assert t["finished"] is True and t["notified"] is True


def test_timer_watcher_loop_runs_db_in_thread(temp_db, monkeypatch):
    from app import main
    calls = []
    real = asyncio.to_thread

    async def fake_to_thread(fn, *a, **k):
        calls.append(fn)
        return await real(fn, *a, **k)

    async def stop_sleep(_s):
        raise asyncio.CancelledError

    monkeypatch.setattr(main.asyncio, "to_thread", fake_to_thread)
    monkeypatch.setattr(main.asyncio, "sleep", stop_sleep)
    with pytest.raises(asyncio.CancelledError):
        real_run = asyncio.new_event_loop()
        try:
            real_run.run_until_complete(main._timer_watcher_loop())
        finally:
            real_run.close()
    assert main._timer_watcher_tick in calls


def test_sync_stream_items_polls_db_in_thread(temp_db, monkeypatch):
    import importlib
    sync_router = importlib.import_module("app.modules.sync.router")  # Paket exportiert `router` (APIRouter)
    monkeypatch.setattr(sync_router, "_require_sync", lambda: None)
    monkeypatch.setattr(sync_router.svc, "items_max_updated_at", lambda: "t1")
    monkeypatch.setattr(sync_router.svc, "list_items", lambda: [{"id": "a", "text": "Milch"}])

    calls = []
    real = asyncio.to_thread

    async def fake_to_thread(fn, *a, **k):
        calls.append(getattr(fn, "__name__", str(fn)))
        return await real(fn, *a, **k)

    monkeypatch.setattr(sync_router.asyncio, "to_thread", fake_to_thread)

    class FakeRequest:
        async def is_disconnected(self):
            return True

    async def run():
        resp = await sync_router.stream_items(FakeRequest())
        chunks = [c async for c in resp.body_iterator]
        return chunks

    loop = asyncio.new_event_loop()
    try:
        chunks = loop.run_until_complete(run())
    finally:
        loop.close()
    assert "Milch" in chunks[0]
    assert "<lambda>" in calls  # items_max_updated_at/list_items (gepatcht) liefen im Thread
    assert len([c for c in calls if c == "<lambda>"]) >= 3  # _require_sync + max + list


# ── 6: Roboter-Fehlerhistorie ruht, wenn aus ──────────────────────────────

class _FakeRobotService:
    def __init__(self):
        self.calls = 0

    def list_robots(self):
        self.calls += 1
        return []


class _FakeCfg:
    def __init__(self, cfg):
        self.cfg = cfg

    def get_config(self):
        return self.cfg


@pytest.mark.parametrize("robots,expected", [
    ({"enabled": False, "selected_entities": ["vacuum.x"]}, 0),
    ({"enabled": True, "selected_entities": []}, 0),
    ({}, 0),
    ({"enabled": True, "selected_entities": ["vacuum.x"]}, 1),
])
def test_robot_error_history_tick_skips_when_off(robots, expected):
    from app.modules.robots.loop import error_history_tick
    svc = _FakeRobotService()
    ran = error_history_tick(svc, _FakeCfg({"robots": robots}))
    assert svc.calls == expected
    assert ran is bool(expected)


# ── 7: Warnungen auch auf stdout ──────────────────────────────────────────

def test_configure_logging_adds_single_stdout_warning_handler(monkeypatch):
    from app import main
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    try:
        for h in list(root.handlers):
            root.removeHandler(h)
        buf = io.StringIO()
        monkeypatch.setattr(sys, "stdout", buf)
        main._configure_logging()
        main._configure_logging()  # idempotent
        ours = [h for h in root.handlers if getattr(h, "_erika_stdout", False)]
        assert len(ours) == 1
        assert ours[0].level == logging.WARNING
        logging.getLogger("erika.audit").warning("test: Hallo Warnung")
        logging.getLogger("erika.audit").info("test: nur info")
        out = buf.getvalue()
        assert "Hallo Warnung" in out
        assert "nur info" not in out
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
        for h in saved_handlers:
            root.addHandler(h)
        root.setLevel(saved_level)


def test_audit_warn_and_error_mirrored_to_logging(temp_db, caplog):
    from app.audit.service import AuditService
    caplog.set_level(logging.WARNING, logger="erika.audit")
    AuditService().log_warn(source="unit_test", message="Sensor weg")
    AuditService().log_warn(source="unit_test", message="Sensor weg")  # gedrosselt → kein 2. Mal
    AuditService().log_error(source="unit_test", message="Kaputt")
    AuditService().log_info(source="unit_test", message="nur info")
    msgs = [(r.levelno, r.getMessage()) for r in caplog.records if r.name == "erika.audit"]
    assert msgs == [(logging.WARNING, "unit_test: Sensor weg"), (logging.ERROR, "unit_test: Kaputt")]


# ── 12: Kraftstoff-Hinweis für die gewählte Tankstelle ────────────────────

def _fuel_prices():
    return {"grouped": {"Diesel": [
        {"entity_id": "sensor.billig_tanke_diesel", "name": "Billig Tanke Diesel", "fuel_type": "Diesel", "price": 1.699},
        {"entity_id": "sensor.meine_tanke_diesel", "name": "Meine Tanke Diesel", "fuel_type": "Diesel", "price": 1.799},
    ], "E10": [
        {"entity_id": "sensor.meine_tanke_super_e10", "name": "Meine Tanke Super E10", "fuel_type": "E10", "price": 1.659},
    ]}}


def test_fuel_entry_uses_selected_station():
    from app.services.insight_service import InsightService
    e = InsightService._select_fuel_entry(
        _fuel_prices(), {"selected_station_id": "meine_tanke"}, "diesel", "Diesel")
    assert e["entity_id"] == "sensor.meine_tanke_diesel"


def test_fuel_entry_assignment_wins():
    from app.services.insight_service import InsightService
    e = InsightService._select_fuel_entry(
        _fuel_prices(),
        {"selected_station_id": "meine_tanke", "fuel_assignments": {"diesel": "sensor.billig_tanke_diesel"}},
        "diesel", "Diesel")
    assert e["entity_id"] == "sensor.billig_tanke_diesel"


def test_fuel_entry_without_station_falls_back_to_cheapest():
    from app.services.insight_service import InsightService
    e = InsightService._select_fuel_entry(_fuel_prices(), {}, "diesel", "Diesel")
    assert e["entity_id"] == "sensor.billig_tanke_diesel"


def test_fuel_entry_selected_station_missing_gives_none():
    from app.services.insight_service import InsightService
    assert InsightService._select_fuel_entry(
        _fuel_prices(), {"selected_station_id": "weg_tanke"}, "diesel", "Diesel") is None


def test_fuel_check_queries_history_of_selected_station(temp_db, monkeypatch):
    import app.services.insight_service as insight_module
    from app.services.insight_service import InsightService

    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            d = datetime(2026, 1, 1, 19, 0, 0)
            return d.replace(tzinfo=tz) if tz else d

    monkeypatch.setattr(insight_module, "datetime", _Fixed)
    insight_module._fuel_history_cache.clear()
    asked = []

    class FakeProvider:
        def get_fuel_prices(self):
            return _fuel_prices()

        def get_history(self, entity_id, start, end, chunk_hours=2):
            asked.append(entity_id)
            return [{"state": "1.900"}, {"state": "1.850"}, {"state": "1.799"}]

    monkeypatch.setattr(insight_module, "HomeAssistantProvider", FakeProvider)
    monkeypatch.setattr(InsightService, "_llm_narrate", lambda self, prompt, kind: None)

    class N:
        def create_manual_notification(self, *a, **k):
            return 1

    msg = InsightService(notifications=N())._check_fuel_price(
        {"fuel_prices": {"fuel_types": ["diesel"], "selected_station_id": "meine_tanke"}})
    assert asked == ["sensor.meine_tanke_diesel"]
    assert msg and "1,799 Euro pro Liter" in msg


# ── 13: Laufende Mehrtages-Termine in der Morgen-Zusammenfassung ──────────

class _FakeCalendarHA:
    def __init__(self, events):
        self.events = events

    def get_events_upcoming(self, days=2, selected_calendars=None):
        return self.events


def _calendar(events, now):
    from app.services.summary_service import _module_calendar
    tz = now.tzinfo
    return _module_calendar({"exclude_calendars": []}, _FakeCalendarHA(events), {}, now, tz)


TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 17, 7, 0, tzinfo=TZ)  # Donnerstag


def test_summary_includes_ongoing_allday_vacation():
    events = [{"summary": "Urlaub", "start": {"date": "2026-12-16"}, "end": {"date": "2027-01-04"}}]
    text = _calendar(events, NOW)
    assert "Heute hast du keine Termine." in text
    assert "Urlaub (läuft noch bis 3. Januar)" in text


def test_summary_allday_end_is_exclusive():
    # Ende 17.12. (exklusiv) = endete gestern → nicht mehr erwähnen
    events = [{"summary": "Messe", "start": {"date": "2026-12-15"}, "end": {"date": "2026-12-17"}}]
    assert _calendar(events, NOW) == "Heute hast du keine Termine."
    # Ende 18.12. (exklusiv) = endet heute
    events = [{"summary": "Messe", "start": {"date": "2026-12-15"}, "end": {"date": "2026-12-18"}}]
    assert "Messe (endet heute)" in _calendar(events, NOW)


def test_summary_ongoing_phrases_tomorrow_weekday_and_timed():
    events = [
        {"summary": "Besuch", "start": {"date": "2026-12-16"}, "end": {"date": "2026-12-19"}},
        {"summary": "Kur", "start": {"date": "2026-12-10"}, "end": {"date": "2026-12-21"}},
        {"summary": "Nachtschicht", "start": {"dateTime": "2026-12-16T22:00:00+01:00"},
         "end": {"dateTime": "2026-12-17T06:30:00+01:00"}},
        {"summary": "Arzt", "start": {"dateTime": "2026-12-17T09:30:00+01:00"},
         "end": {"dateTime": "2026-12-17T10:00:00+01:00"}},
        {"summary": "Morgen", "start": {"dateTime": "2026-12-18T09:30:00+01:00"},
         "end": {"dateTime": "2026-12-18T10:00:00+01:00"}},
    ]
    text = _calendar(events, NOW)
    assert text.startswith("Heute hast du 1 Termin: um 09:30 Uhr Arzt.")
    assert "Besuch (läuft noch bis morgen)" in text
    assert "Kur (läuft noch bis Sonntag)" in text
    assert "Nachtschicht (läuft noch bis heute 06:30 Uhr)" in text
    assert "Morgen" not in text.replace("morgen)", "")


# ── 15: Wikipedia-404 nur debug ───────────────────────────────────────────

def _raise(code):
    def _open(*a, **k):
        raise urllib.error.HTTPError("https://de.wikipedia.org/x", code, "x", {}, None)
    return _open


def test_wikipedia_404_is_debug_not_warning(temp_db, monkeypatch, caplog):
    from app.search.providers import wikipedia
    monkeypatch.setattr(wikipedia.urllib.request, "urlopen", _raise(404))
    caplog.set_level(logging.DEBUG, logger=wikipedia.__name__)
    assert wikipedia.WikipediaProvider()._fetch_summary("aktueller Dieselpreis Deutschland") is None
    assert _audit_rows("wikipedia") == []
    assert any(r.levelno == logging.DEBUG and "404" in r.getMessage() for r in caplog.records)


def test_wikipedia_other_http_error_still_warns(temp_db, monkeypatch):
    from app.search.providers import wikipedia
    monkeypatch.setattr(wikipedia.urllib.request, "urlopen", _raise(503))
    assert wikipedia.WikipediaProvider()._fetch_summary("Berlin") is None
    rows = _audit_rows("wikipedia")
    assert len(rows) == 1 and rows[0]["level"] == "warning"


# ── 16: geladene Prozent = Summe der Anstiege ─────────────────────────────

@pytest.mark.parametrize("series,expected", [
    ([], 0.0),
    ([80, 70, 60, 50], 0.0),                        # nur gefahren
    ([50, 60, 70, 80, 90], 40.0),                   # einmal geladen
    ([50, 90, 70, 60, 80], 60.0),                   # geladen, gefahren, wieder geladen
    ([80, 79.5, 80, 79.6, 80.2, 79.8], 0.0),         # Rauschen
    ([50, 70, 69.5, 90], 40.0),                     # kleiner Zacken unterbricht nicht
    ([50, 50.6, 50.3, 50.8], 0.0),                  # Anstieg < 1 % zählt nicht
    ([90, 60, 61, 60.5, 85], 25.0),                 # erst gefahren, dann geladen
])
def test_charged_from_series(series, expected):
    from app.modules.vehicles.service import VehicleService
    assert VehicleService.charged_from_series(series) == expected


def test_daily_charged_pct_ignores_drives(temp_db):
    from app.modules.vehicles.service import VehicleService
    svc = VehicleService()
    tz = svc._local_tz()
    day = (datetime.now(timezone.utc).astimezone(tz) - timedelta(days=2)).strftime("%Y-%m-%d")
    base = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=tz)
    # Laden 50→90, Fahrt auf 60, Laden auf 80 (Einfügen bewusst nicht in Zeitfolge)
    for hour, pct in [(18, 80), (8, 50), (12, 90), (15, 60)]:
        ts = (base + timedelta(hours=hour)).astimezone(timezone.utc).isoformat()
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO vehicle_charging_history(vehicle_id, battery_pct, is_charging, plug_connected,"
                " recorded_at, imported_at) VALUES ('v', ?, 0, 0, ?, ?)", (pct, ts, ts))
    with get_connection() as conn:
        svc._update_charging_daily(conn, "v", datetime.now(timezone.utc))
        row = conn.execute("SELECT * FROM vehicle_charging_daily WHERE vehicle_id='v' AND day=?", (day,)).fetchone()
    assert row["min_pct"] == 50.0 and row["max_pct"] == 90.0
    assert row["charged_pct"] == 60.0
