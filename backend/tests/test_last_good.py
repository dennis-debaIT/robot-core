"""Letzter gültiger Stand für Wetter/Kraftstoff/News bei Internet-Ausfall."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.db import get_connection, init_db, write_state  # noqa: E402
from app.services import last_good  # noqa: E402



def _reset() -> None:
    last_good._written.clear()
    last_good._outages = None
    last_good._never_good.clear()


def _offline_log() -> list[tuple[str, str]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT level, summary FROM audit_log WHERE action='offline' ORDER BY id").fetchall()
    return [(r[0], r[1]) for r in rows]


def test_recall_returns_data_marked_stale(temp_db):
    _reset()
    last_good.remember("t1", {"temp": 3})
    got = last_good.recall("t1", max_age_s=60)
    assert got["temp"] == 3
    assert got["stale"] is True
    assert datetime.fromisoformat(got["as_of"]).tzinfo is not None


def test_recall_respects_max_age(temp_db):
    _reset()
    old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat(timespec="seconds")
    with get_connection() as conn:
        write_state(conn, "last_good:t2", {"at": old, "data": {"x": 1}})
    assert last_good.recall("t2", max_age_s=6 * 3600) is None
    assert last_good.recall("t2", max_age_s=8 * 3600)["x"] == 1


def test_unknown_key_is_none(temp_db):
    _reset()
    assert last_good.recall("does-not-exist", max_age_s=60) is None


def test_lists_are_returned_unchanged(temp_db):
    _reset()
    last_good.remember("t3", [{"title": "a"}])
    assert last_good.recall("t3", max_age_s=60) == [{"title": "a"}]


def test_unchanged_data_is_not_rewritten(temp_db):
    _reset()
    last_good.remember("t4", {"v": 1})
    with get_connection() as conn:  # extern ändern → würde Neuschreiben sichtbar machen
        write_state(conn, "last_good:t4", {"at": "2000-01-01T00:00:00+00:00", "data": {"v": 0}})
    last_good.remember("t4", {"v": 1})  # gleich + < 10 Min → kein Schreiben
    assert last_good.recall("t4", max_age_s=60) is None
    last_good.remember("t4", {"v": 2})  # geändert → wird geschrieben
    assert last_good.recall("t4", max_age_s=60)["v"] == 2


if __name__ == "__main__":
    # Immer eine frische Wegwerf-DB — NIE setdefault: im Container zeigt
    # ROBOT_CORE_DB_PATH auf die echte Datenbank (/data/robot_core.db).
    os.environ["ROBOT_CORE_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db()
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(None)
                print("PASS", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FAIL", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)


# ── Ausfall-Protokoll ─────────────────────────────────────────

def test_outage_logged_once_and_closed_with_duration(temp_db):
    _reset()
    last_good.remember("weather:", {"t": 1})
    for _ in range(5):
        last_good.mark_failed("weather:", "Wetter", "api.open-meteo.com", "Timeout")
    log = _offline_log()
    assert len(log) == 1
    assert log[0][0] == "warning"
    assert "Wetter" in log[0][1] and "api.open-meteo.com" in log[0][1] and "Timeout" in log[0][1]
    assert "weather:" in last_good.open_outages()

    # Beginn künstlich 75 Minuten zurück → Dauer im Abschluss-Eintrag
    with get_connection() as conn:
        entry = dict(last_good.open_outages()["weather:"])
        entry["since"] = (datetime.now(timezone.utc) - timedelta(minutes=75)).isoformat(timespec="seconds")
        write_state(conn, "outage:weather:", entry)
    last_good._outages = None  # wie nach Neustart: aus DB laden

    last_good.remember("weather:", {"t": 2})
    log = _offline_log()
    assert len(log) == 2
    level, msg = log[1]
    assert level == "info"
    assert "Wieder online: Wetter" in msg and "api.open-meteo.com" in msg
    assert "offline von" in msg and " bis " in msg and "Dauer 1 Std 15 Min" in msg
    assert last_good.open_outages() == {}
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM system_state WHERE key LIKE 'outage:%'").fetchone()[0] == 0


def test_no_outage_for_never_configured_source(temp_db):
    _reset()
    last_good.mark_failed("fuel", "Kraftstoffpreise", "Tankerkönig über Home Assistant")
    last_good.mark_failed("fuel", "Kraftstoffpreise", "Tankerkönig über Home Assistant")
    assert _offline_log() == []
    assert last_good.open_outages() == {}


def test_outage_survives_restart(temp_db):
    _reset()
    last_good.remember("news", [{"x": 1}])
    last_good.mark_failed("news", "News", "www.tagesschau.de")
    _reset()  # Prozess neu: Speicher leer, DB-Eintrag bleibt
    assert "news" in last_good.open_outages()
    last_good.mark_failed("news", "News", "www.tagesschau.de")
    assert len(_offline_log()) == 1  # kein zweiter Beginn-Eintrag


def test_duration_format():
    assert last_good._fmt_duration(20) == "unter 1 Min"
    assert last_good._fmt_duration(45 * 60) == "45 Min"
    assert last_good._fmt_duration(3 * 3600) == "3 Std"
    assert last_good._fmt_duration(26 * 3600 + 5 * 60) == "1 Tg 2 Std 5 Min"


def test_vehicle_falls_back_to_last_values_when_sensors_unavailable(temp_db):
    _reset()
    import importlib
    _vehicle_with_last_good = importlib.import_module("app.modules.vehicles.router")._vehicle_with_last_good
    live = {"id": "dacia_spring", "label": "Dacia", "battery": {"state": "36", "unit": "%"},
            "range": {"state": "51", "unit": "km"}}
    assert _vehicle_with_last_good(dict(live)) == live

    # Hersteller-Cloud weg: HA meldet alles "unavailable" → keine Werte mehr
    got = _vehicle_with_last_good({"id": "dacia_spring", "label": "Dacia"})
    assert got["battery"]["state"] == "36" and got["range"]["state"] == "51"
    assert got["stale"] is True and got["as_of"]
    log = _offline_log()
    assert len(log) == 1 and "Fahrzeug Dacia" in log[0][1]

    _vehicle_with_last_good(dict(live))  # wieder da
    assert "Wieder online: Fahrzeug Dacia" in _offline_log()[-1][1]


def test_outage_report_lists_open_and_closed(temp_db):
    _reset()
    last_good.remember("weather:", {"t": 1})
    last_good.mark_failed("weather:", "Wetter", "api.open-meteo.com")
    last_good.remember("weather:", {"t": 2})           # beendet
    last_good.mark_failed("llm", "Sprachmodell (m)", "api.groq.com", require_history=False)  # offen
    rep = last_good.outage_report()
    assert rep["count"] == 1 and rep["closed"][0]["module"] == "Wetter"
    assert rep["closed"][0]["seconds"] >= 0 and rep["closed"][0]["until"]
    assert [o["module"] for o in rep["open"]] == ["Sprachmodell (m)"]
    assert rep["open"][0]["until"] is None


def test_llm_router_records_outage_and_recovery(temp_db, monkeypatch):
    _reset()
    from app.brain import llm_client
    monkeypatch.setattr(llm_client.ExternalLLMClient, "_load_db_config",
                        staticmethod(lambda: {"api_url": "https://api.example.test/v1/chat", "model": "m1"}))
    monkeypatch.setattr(llm_client.LLMRouter, "_fallback_model", staticmethod(lambda: None), raising=False)
    monkeypatch.setattr(llm_client.MockLLMClient, "generate", lambda self, payload: {"reply": "mock", "provider": "mock"})

    def boom(self, payload, timeout_seconds=15):
        raise RuntimeError("Network is unreachable")
    monkeypatch.setattr(llm_client.ExternalLLMClient, "generate", boom)
    llm_client.LLMRouter().generate({"message": "hi", "messages": []})
    assert "llm" in last_good.open_outages()
    assert "Sprachmodell (m1)" in _offline_log()[-1][1] and "api.example.test" in _offline_log()[-1][1]

    monkeypatch.setattr(llm_client.ExternalLLMClient, "generate",
                        lambda self, payload, timeout_seconds=15: {"reply": "ok", "provider": "external"})
    llm_client.LLMRouter().generate({"messages": []})
    assert last_good.open_outages() == {}
    assert "Wieder online: Sprachmodell (m1)" in _offline_log()[-1][1]


def test_llm_not_configured_is_no_outage(temp_db, monkeypatch):
    _reset()
    from app.brain import llm_client
    monkeypatch.setattr(llm_client.ExternalLLMClient, "_load_db_config", staticmethod(lambda: {}))
    monkeypatch.delenv("LLM_API_URL", raising=False)
    monkeypatch.setattr(llm_client.MockLLMClient, "generate", lambda self, payload: {"reply": "mock", "provider": "mock"})
    llm_client.LLMRouter().generate({"message": "hi", "messages": []})
    assert last_good.open_outages() == {}


def test_outage_nobody_asks_about_any_more_disappears(temp_db):
    from app.modules.outage_alerts import normalize_config, service
    _reset()
    now = datetime.now(timezone.utc)
    ago = lambda **k: (now - timedelta(**k)).isoformat(timespec="seconds")  # noqa: E731
    with get_connection() as conn:
        write_state(conn, "outage:weather:musterdorf", {"since": ago(days=12), "module": "Wetter (Musterdorf)", "target": "x"})
        write_state(conn, "outage:fuel", {"since": ago(days=12), "last": ago(hours=2), "module": "Kraftstoffpreise", "target": "x"})
        write_state(conn, "outage_alerts_sent", {"weather:musterdorf": {"since": ago(days=12), "alerted": True, "module": "Wetter (Musterdorf)"}})
    sent = []
    service.check({"outage_alerts": normalize_config({})}, send=lambda t, b: sent.append(t) or 1)
    assert sent == ["⚠️ Kraftstoffpreise nicht erreichbar"]          # keine falsche Entwarnung für Musterdorf
    assert [o["key"] for o in last_good.outage_report()["open"]] == ["fuel"]
    last_good.mark_failed("fuel", "Kraftstoffpreise", "x")          # dauert an: bestätigt, Beginn bleibt
    _reset()
    fuel = last_good.open_outages()["fuel"]
    assert fuel["last"] >= ago(minutes=1) and fuel["since"] == ago(days=12)


def test_weather_elsewhere_is_no_outage(temp_db, monkeypatch):
    from app.modules.weather import router as _  # noqa: F401
    from importlib import import_module
    from app.search.providers import weather
    from app.services.integration_config_service import IntegrationConfigService
    _reset()
    R = import_module("app.modules.weather.router")
    monkeypatch.setattr(IntegrationConfigService, "get_weather_config", lambda self: {"enabled": True})
    monkeypatch.setattr(weather, "get_weather_display_data", lambda c, l: {"current": 1})
    R.get_weather_display("Musterdorf"), R.get_weather_display()
    monkeypatch.setattr(weather, "get_weather_display_data", lambda c, l: None)
    assert R.get_weather_display("Musterdorf")["stale"] and R.get_weather_display()["stale"]
    assert list(last_good.open_outages()) == ["weather:"]
