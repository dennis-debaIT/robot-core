"""Regressionstests für Fehlerbehebungen in den Fachmodulen."""
from __future__ import annotations

import asyncio
import importlib
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.database.db import get_connection, read_state

TZ = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))


# ── B1 Unwetter-Signatur wird zurückgesetzt ──────────────────────────

class _HAStates:
    def __init__(self, states):
        self.states = states

    def get_state(self, entity_id):
        return self.states.get(entity_id)


class _Notes:
    def create_manual_notification(self, *a, **k):
        pass


def test_severe_weather_signature_reset_and_refire(temp_db, monkeypatch):
    from app.services.insight_service import InsightService

    class FakeRouter:
        def generate(self, payload, timeout_seconds=15):
            return {"reply": "Warnung."}
    monkeypatch.setattr("app.brain.llm_client.LLMRouter", FakeRouter)

    warn = {"state": "3", "attributes": {"warning_1_headline": "Sturm"}}
    ha = _HAStates({"sensor.warn": warn})
    svc = InsightService(ha=ha, notifications=_Notes())
    cfg = {"severe_weather_entity_id": "sensor.warn"}
    assert svc._check_severe_weather(cfg) is not None
    assert svc._check_severe_weather(cfg) is None          # gleiche Warnung nicht doppelt
    ha.states["sensor.warn"] = {"state": "0", "attributes": {}}
    assert svc._check_severe_weather(cfg) is None
    with get_connection() as conn:
        assert read_state(conn, "insight_severe_weather_last_signature", "x") is None
    ha.states["sensor.warn"] = warn                         # gleiche Warnung später erneut
    assert svc._check_severe_weather(cfg) == "Warnung."


def test_severe_weather_signature_kept_when_state_missing(temp_db, monkeypatch):
    # HA kurz weg: Signatur bleibt, sonst käme die laufende Warnung erneut
    from app.services.insight_service import InsightService
    with get_connection() as conn:
        from app.database.db import write_state
        write_state(conn, "insight_severe_weather_last_signature", "3|Sturm")
    svc = InsightService(ha=_HAStates({}), notifications=_Notes())
    assert svc._check_severe_weather({"severe_weather_entity_id": "sensor.warn"}) is None
    with get_connection() as conn:
        assert read_state(conn, "insight_severe_weather_last_signature", "x") == "3|Sturm"


# ── B2 / kW: PV-Statistik Vorzeichen (positiv = Einspeisung) ─────────

class _PvHA:
    def __init__(self, history=None, stats=None, unit="W"):
        self.history, self.stats, self.unit = history or [], stats or {}, unit

    def get_history(self, entity_id, start, end, chunk_hours=24):
        return self.history

    def get_state(self, entity_id):
        return {"state": "0", "attributes": {"unit_of_measurement": self.unit}}

    async def get_pv_statistics(self, ids, start, end, period, types):
        return {i: self.stats.get(i, []) for i in ids}


def _st(v, iso):
    return {"state": str(v), "last_changed": iso}


def test_pv_signed_history_positive_is_feed_in():
    from app.modules.pv import stats as mod
    ha = _PvHA(history=[
        _st(2000, "2026-06-14T10:00:00+00:00"),    # Einspeisung
        _st(-1000, "2026-06-14T10:30:00+00:00"),   # Netzbezug
        _st(0, "2026-06-14T11:00:00+00:00"),
    ])
    imp, exp = mod._integrate_signed_power_to_daily_kwh_from_history("sensor.grid", None, None, ha)
    assert exp["2026-06-14"] == 1.0
    assert imp["2026-06-14"] == 0.5


def test_pv_signed_stats_positive_is_feed_in_and_kw_scaled():
    from app.modules.pv import stats as mod
    ha = _PvHA(stats={"sensor.grid": [
        {"start": "2026-06-14T10:00:00+00:00", "mean": 3.0},
        {"start": "2026-06-14T11:00:00+00:00", "mean": -1.5},
    ]}, unit="kW")
    imp, exp = asyncio.run(mod._integrate_signed_power_to_daily_kwh_from_stats("sensor.grid", None, None, ha))
    assert exp["2026-06-14"] == 3.0
    assert imp["2026-06-14"] == 1.5


def test_pv_power_kw_sensor_is_scaled():
    from app.modules.pv import stats as mod
    ha = _PvHA(history=[
        _st(2, "2026-06-14T10:00:00+00:00"),
        _st(2, "2026-06-14T10:30:00+00:00"),
        _st(0, "2026-06-14T11:00:00+00:00"),
    ], unit="kW")
    res = mod._integrate_power_to_daily_kwh_from_history("sensor.pv", None, None, ha)
    assert res["2026-06-14"] == 2.0


# ── B7 laufender Monat nur mit vergangenen Stunden ───────────────────

def test_pv_month_hours_current_month_only_until_now():
    from app.modules.pv import stats as mod
    now = datetime(2026, 12, 17, 12, 0, tzinfo=mod._LOCAL_TZ)
    assert mod._month_hours(datetime(2026, 12, 1), now) == 16 * 24 + 12
    assert mod._month_hours(datetime(2026, 1, 1), now) == 31 * 24
    if str(mod._LOCAL_TZ) == "Europe/Berlin":
        assert mod._month_hours(datetime(2026, 3, 1), now) == 31 * 24 - 1   # Zeitumstellung


# ── B3 Tageszusammenfassung: Wetter über Display-Funktion ────────────

def test_summary_weather_uses_display_current(monkeypatch):
    from app.services import summary_service
    router = importlib.import_module("app.modules.weather.router")
    monkeypatch.setattr(router, "get_weather_display", lambda: {
        "current": {"temperature": 4.6, "description": "bedeckt"}})
    assert summary_service._module_weather({}) == "Das Wetter: bedeckt, 5 Grad."
    monkeypatch.setattr(router, "get_weather_display", lambda: {"enabled": True, "error": "unavailable"})
    assert summary_service._module_weather({}) is None


# ── B4/B5 Kalender-Lagebild ──────────────────────────────────────────

def test_calendar_highlight_finds_today_not_first_day(monkeypatch):
    from app.services import situation_service
    ctx = importlib.import_module("app.modules.calendar.context")
    router = importlib.import_module("app.modules.calendar.router")
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2026, 12, 17, 9, 0, tzinfo=TZ))
    monkeypatch.setattr(router, "get_calendar", lambda: {"days": [
        {"label": "Mittwoch", "events": [{"title": "Urlaub", "is_allday": True}]},
        {"label": "Heute", "events": [{"title": "Zahnarzt", "time": "10:00", "end_time": "11:00"}]},
    ]})
    assert ctx.highlight({"calendar": {"enabled": True}}) == "Termine gleich: 10:00 Zahnarzt."


def test_calendar_line_uses_configured_window(monkeypatch):
    ctx = importlib.import_module("app.modules.calendar.context")
    router = importlib.import_module("app.modules.calendar.router")
    monkeypatch.setattr(router, "get_calendar", lambda: {"days": []})
    assert ctx.situation_line({"calendar": {"enabled": True, "days_count": 14}}) == \
        "Termine: keine in den nächsten 14 Tagen."
    monkeypatch.setattr(router, "get_calendar", lambda: {"days": [
        {"label": "Heute", "weekday": "Donnerstag", "date": "17. Dezember",
         "events": [{"title": "Kino", "time": "20:00"}]}]})
    line = ctx.situation_line({"calendar": {"enabled": True, "days_count": 14}})
    assert line.startswith("Termine der nächsten 14 Tage: Heute")


# ── B8 Termin-Werkzeug / -Endpunkt rechnen in lokale Zeit um ─────────

def test_calendar_tool_converts_to_local_before_dropping_zone(monkeypatch):
    from app.brain.tools import ToolContext  # noqa: F401  (Signatur-Check)
    from app.modules.calendar import service as csvc
    tools = importlib.import_module("app.modules.calendar.tools")
    seen = {}
    monkeypatch.setattr(csvc.CalendarWriteService, "__init__", lambda self, ha=None: None)
    monkeypatch.setattr(csvc.CalendarWriteService, "resolve_entity", lambda self, p: "calendar.x")
    monkeypatch.setattr(csvc.CalendarWriteService, "create_event",
                        lambda self, e, t, s, en, d="": seen.update(start=s) or True)

    class Ctx:
        person_name = None
    out = tools._add_event({"titel": "Test", "beginn": "2026-12-18T08:30:00Z"}, Ctx())
    assert out.startswith("OK")
    expected = datetime(2026, 12, 18, 8, 30, tzinfo=timezone.utc).astimezone(TZ).replace(tzinfo=None)
    assert seen["start"] == expected and seen["start"].tzinfo is None


def test_calendar_create_endpoint_naive_is_local(monkeypatch):
    from app.modules.calendar import service as csvc
    router = importlib.import_module("app.modules.calendar.router")
    seen = {}
    monkeypatch.setattr(csvc.CalendarWriteService, "__init__", lambda self, ha=None: None)
    monkeypatch.setattr(csvc.CalendarWriteService, "create_event",
                        lambda self, e, t, s, en, d="": seen.update(start=s) or True)
    router.create_calendar_event({"entity_id": "calendar.x", "summary": "A",
                                  "start_datetime": "2026-12-18T09:30"})
    assert seen["start"].strftime("%Y-%m-%d %H:%M") == "2026-12-18 09:30"
    router.create_calendar_event({"entity_id": "calendar.x", "summary": "B",
                                  "start_datetime": "2026-12-18T08:30:00+00:00"})
    assert seen["start"].strftime("%H:%M") == \
        datetime(2026, 12, 18, 8, 30, tzinfo=timezone.utc).astimezone(TZ).strftime("%H:%M")


# ── B6 Wochensieger über den Jahreswechsel ───────────────────────────

def test_hall_of_fame_iso_week_across_new_year(temp_db, monkeypatch):
    from app.modules.chores.service import ChoreService
    monkeypatch.setattr(ChoreService, "_local_tz", staticmethod(lambda: TZ))
    svc = ChoreService()
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        a = conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Anna', ?, ?)", (now, now)).lastrowid
        b = conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Ben', ?, ?)", (now, now)).lastrowid
    tid = svc.create_task("Müll", points=1)["id"]

    def done(pid, local):
        with get_connection() as conn:
            conn.execute("INSERT INTO chore_completions(task_id, person_id, completed_at) VALUES (?, ?, ?)",
                         (tid, pid, local.astimezone(timezone.utc).isoformat()))

    # KW 53/2026 läuft Mo 28.12.2026 – So 03.01.2027 (eine Woche!)
    done(a, datetime(2026, 12, 29, 10, 0, tzinfo=TZ))
    done(a, datetime(2026, 12, 30, 10, 0, tzinfo=TZ))
    done(b, datetime(2027, 1, 1, 10, 0, tzinfo=TZ))
    done(b, datetime(2027, 1, 2, 10, 0, tzinfo=TZ))
    done(b, datetime(2027, 1, 3, 10, 0, tzinfo=TZ))
    # Montag 00:30 lokal = Sonntag 23:30 UTC → gehört lokal zu KW 52
    done(a, datetime(2026, 12, 21, 0, 30, tzinfo=TZ))

    fake_now = datetime(2027, 1, 6, 12, 0, tzinfo=TZ)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now.astimezone(tz) if tz else fake_now.replace(tzinfo=None)
    import app.modules.chores.service as mod
    monkeypatch.setattr(mod, "datetime", _DT)

    res = svc.weekly_hall_of_fame()
    weeks = {w["week_label"]: w for w in res["weeks"]}
    assert set(weeks) == {"KW 53 / 2026", "KW 52 / 2026"}
    assert weeks["KW 53 / 2026"]["winner"]["name"] == "Ben"
    assert weeks["KW 53 / 2026"]["winner"]["total_completions"] == 3
    assert weeks["KW 52 / 2026"]["winner"]["name"] == "Anna"


# ── B9 Gerät: verpasste lange Pause → neuer Lauf ─────────────────────

def test_appliance_ending_long_gap_starts_new_run():
    from app.modules.appliances import service
    dev = service.normalize_config({"enabled": True, "devices": [
        {"name": "WM", "power_entity": "sensor.wm", "stop_minutes": 5, "min_run_minutes": 10}]})["devices"][0]
    t0 = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
    st, _ = service.step(dev, {"phase": "idle"}, 500, None, t0)
    st, _ = service.step(dev, st, 1, None, t0 + timedelta(minutes=60))      # Ende beginnt
    assert st["phase"] == "ending"
    # Prüfläufe verpasst, 2 h später läuft das Gerät wieder
    st, fin = service.step(dev, st, 500, None, t0 + timedelta(minutes=180))
    assert fin == 60 * 60
    assert st["phase"] == "running" and st["since"] == (t0 + timedelta(minutes=180)).isoformat(timespec="seconds")
    # kurze Pause bleibt derselbe Lauf
    st, _ = service.step(dev, st, 1, None, t0 + timedelta(minutes=190))
    st, fin = service.step(dev, st, 500, None, t0 + timedelta(minutes=192))
    assert fin is None and st["since"] == (t0 + timedelta(minutes=180)).isoformat(timespec="seconds")


# ── B10 deutsche Wochentage im Ladeverlauf ───────────────────────────

def test_vehicle_charging_history_german_weekdays(temp_db):
    from app.modules.vehicles.service import VehicleService
    res = VehicleService().charging_history("veh1", "7days")
    labels = res["labels"]
    assert len(labels) == 7
    assert all(lbl.split(" ")[0] in {"Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"} for lbl in labels)


# ── B11 Wetter-Kurzlage ignoriert alten Stand von gestern ────────────

def test_weather_highlight_skips_stale_from_yesterday(monkeypatch):
    ctx = importlib.import_module("app.modules.weather.context")
    router = importlib.import_module("app.modules.weather.router")
    data = {"current": {"temperature": 3, "description": "Regen"}}
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1, hours=1)).isoformat()
    monkeypatch.setattr(router, "get_weather_display", lambda: {**data, "stale": True, "as_of": yesterday})
    assert ctx.highlight({"weather": {"enabled": True}}) is None
    just_now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(router, "get_weather_display", lambda: {**data, "stale": True, "as_of": just_now})
    # direkt nach Mitternacht könnte "jetzt" in UTC noch gestern lokal sein — nur prüfen wenn eindeutig
    if ctx._as_of_today(just_now):
        assert ctx.highlight({"weather": {"enabled": True}}).startswith("Wetter: jetzt 3 °C")


# ── Müll: "keine Abholung morgen" für den Abend merken ───────────────

def test_waste_no_pickup_remembered_for_evening():
    from app.modules.waste import push as W
    now = datetime(2026, 12, 16, 18, 5)
    kind, state = W.reminder_step(now, {}, [], "18:00", "20:30", calendar_ok=True)
    assert kind is None and state.get("none")
    assert W.nothing_left_today(state, "2026-12-16", "20:30")
    assert not W.nothing_left_today(state, "2026-12-17", "20:30")
    # Kalender leer/HA-Fehler → nicht merken, später erneut fragen
    _, state2 = W.reminder_step(now, {}, [], "18:00", "20:30", calendar_ok=False)
    assert not W.nothing_left_today(state2, "2026-12-16", "20:30")


# ── HA-Watchdog: alte done-Einträge entfernen ────────────────────────

def test_watchdog_prunes_old_done_entries():
    from app.modules.ha_watchdog import service as W
    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    done = {
        "alt": {"at": (now - timedelta(seconds=W.COOLDOWN_S + 1)).isoformat(), "warned": True},
        "neu": {"at": (now - timedelta(seconds=60)).isoformat(), "warned": False},
        "kaputt": {"at": "x"},
    }
    assert set(W.prune_done(done, now)) == {"neu"}
