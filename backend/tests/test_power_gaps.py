"""Ausfälle an Tages- und Monatsgrenzen, freie Zeiträume, Kosten in der App."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from app.services import power_history as ph
from app.services.period import parse
from tests.test_power_history import HA, UTC, _row


def test_gap_over_the_end_of_the_period():
    t0 = datetime(2026, 11, 30, 0, tzinfo=UTC)
    end = datetime(2026, 11, 30, 23, tzinfo=UTC)                # Mitternacht in Deutschland
    rows = [{"start": (t0 + timedelta(hours=h)).isoformat(), "sum": s} for h, s in ((-2, 9), (-1, 10), (0, 10), (12, 22), (36, 46))]
    ha = HA(stats={"sensor.z": rows}, states={"sensor.z": (1, "kWh")})
    got = asyncio.run(ph.counter_days(ha, "sensor.z", datetime(2026, 11, 29, 23, tzinfo=UTC), end))
    assert got == {"2026-11-30": pytest.approx(23.0)}           # 1 + 12 bis mittags, 10 von 24 aus der Lücke danach


def test_day_without_feed_in_is_zero():
    t0 = datetime(2026, 12, 1, 23, tzinfo=UTC)
    rows = [{"start": (t0 + timedelta(hours=h)).isoformat(), "sum": 5} for h in range(-1, 24)]
    assert asyncio.run(ph.counter_days(HA(stats={"e": rows}, states={"e": (1, "kWh")}), "e", t0, t0 + timedelta(days=1))) == {"2026-12-02": 0.0}


def test_level_between_two_values():
    midnight = datetime(2026, 12, 25, 23, tzinfo=UTC)
    ha = HA({"z": [_row(100, "2026-12-25T22:00:00+00:00"), _row("unavailable", "2026-12-25T22:30:00+00:00"), _row(104, "2026-12-26T02:00:00+00:00")]})
    assert ph.level_at(ha, "z", midnight, midnight + timedelta(days=1)) == pytest.approx(101)


@pytest.mark.parametrize("text,first,last,label", [
    ("Strom vom 1. bis 10. Dezember", (2026, 12, 1), (2026, 12, 10), "Vom 1. bis 10. Dezember"),
    ("Strom vom 28. November bis zum 3. Dezember", (2026, 11, 28), (2026, 12, 3), "Vom 28. November bis 3. Dezember"),
    ("Strom vom 1.12. bis 10.12.", (2026, 12, 1), (2026, 12, 10), "Vom 1. bis 10. Dezember"),
])
def test_free_range(text, first, last, label):
    p = parse(text, date(2026, 12, 27))
    assert (p.first, p.last, p.label) == (date(*first), date(*last), label)


def test_tariff_questions(temp_db, monkeypatch):
    from app.modules.plus import power_check as P
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {"energy": {"tariffs": {"base_price_eur_year": 60}}})
    assert P.handle("Wie hoch ist der Grundpreis?")[0] == "Der Grundpreis beträgt 60,00 Euro im Jahr, das sind 5,00 Euro im Monat."
    assert P._PER_DAY.search("Was kostet Strom am Tag bei uns?") and not P._FEED_RATE.search("Wie hoch ist die Einspeisung heute?")


@pytest.mark.parametrize("plus", [True, False])
def test_app_values_for_a_kw_meter(temp_db, monkeypatch, plus):
    from app.search.providers import homeassistant
    from app.services import premium, sync_service as Y
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.pv_service import PvService
    now = datetime.now(timezone.utc)
    cfg = {"pv": {"enabled": True, "sensors": {}}, "energy": {"enabled": True, "tariffs": {"grid_price_ct": 30}, "sensors": [{"id": "n", "label": "Netz", "entity_id": "sensor.netz", "role": "grid"}]}}
    ha = HA({"sensor.netz": [_row(-2, (now - timedelta(minutes=1)).isoformat())]}, states={"sensor.netz": (-2, "kW")})
    monkeypatch.setattr(homeassistant, "HomeAssistantProvider", lambda: ha)
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: cfg)
    monkeypatch.setattr(PvService, "get_state", lambda self, s: {})
    monkeypatch.setattr(premium, "has", lambda f: plus)
    monkeypatch.setattr(Y, "_pv_daily_cache", {"data": None, "ts": 0.0})
    sent = []
    monkeypatch.setattr(Y, "_push_if_changed", lambda *a, **k: sent.append(a[3]["data"]))
    assert Y.push_pv() is True
    assert sent[0]["daily_grid_draw_kwh"] == pytest.approx(0.03, abs=0.02)       # 2 kW eine Minute lang, nicht 0,00003
    assert (sent[0]["daily_cost_eur"] is not None) is plus


def test_weeks_from_the_long_history(monkeypatch):
    from importlib import import_module
    from app.modules.pv import past
    from app.services import equipment, situation_service
    A = import_module("app.skills.063_power_advice")
    monkeypatch.setattr(equipment, "meter", lambda c: True)
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2026, 12, 27, 21, tzinfo=timezone.utc))
    monkeypatch.setattr(past, "load", lambda c, a, b: {"imp": {f"2026-12-{d}": 20.0 if d >= 21 else 10.0 for d in range(14, 28)}, "pv": {}, "exp": {}})
    assert A.compare_weeks({}) == "Pro Tag 100 Prozent mehr: diese Woche im Schnitt 20,0 Kilowattstunden, letzte Woche 10,0."
