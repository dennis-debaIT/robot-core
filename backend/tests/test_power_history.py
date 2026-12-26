"""Strom richtig rechnen: selten meldende Zähler, echte Zählerstände, falsche Einheiten, ungleiche Zeiträume (Rückmeldung 26.12.2026)."""
from __future__ import annotations

import asyncio
import importlib
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.energy import normalize_config
from app.modules.pv import stats as ps
from app.services import power_history as ph
from app.services.pv_service import PvService

er = importlib.import_module("app.modules.energy.router")
UTC = timezone.utc


def _row(v, t):
    return {"state": str(v), "last_changed": t}


class HA:
    def __init__(self, history=None, stats=None, states=None):
        self.h, self.s, self.st = history or {}, stats or {}, states or {}

    def get_state(self, e):
        v = self.st.get(e)
        return {"entity_id": e, "state": str(v[0]), "attributes": {"unit_of_measurement": v[1]}} if v else None

    def get_history(self, e, *a, **k):
        return self.h.get(e, [])

    async def get_pv_statistics(self, ids, start, end, period, types):
        return {i: self.s.get(i, []) for i in ids}


def _kwh(rows, end=None):
    out = {}
    for d, s, w in ph.segments(rows, end):
        out[d] = round(out.get(d, 0) + w * s / 3.6e6, 3)
    return out


def test_constant_value_counts_until_now():
    now = datetime(2026, 6, 14, 12, tzinfo=UTC)
    assert _kwh([_row(1000, "2026-06-14T10:00:00+00:00"), _row(2000, "2026-06-14T11:00:00+00:00")], now) == {"2026-06-14": 3.0}


def test_unavailable_ends_and_midnight_splits():
    assert _kwh([_row(1000, "2026-06-14T10:00:00+00:00"), _row("unavailable", "2026-06-14T10:30:00+00:00"), _row(500, "2026-06-14T20:00:00+00:00"), _row(0, "2026-06-14T21:00:00+00:00")]) == {"2026-06-14": 1.0}
    # 23:30 bis 0:30 Uhr deutscher Zeit
    assert _kwh([_row(1000, "2026-06-14T21:30:00+00:00"), _row(0, "2026-06-14T22:30:00+00:00")]) == {"2026-06-14": 0.5, "2026-06-15": 0.5}


@pytest.mark.parametrize("unit,factor", [("W", 1), ("kW", 1000), ("Wh", 1), ("", 1), (None, 1)])
def test_units(unit, factor):
    assert ph.scale(unit) == factor


def test_counter_reset_and_live_value():
    now = datetime(2026, 6, 14, 12, tzinfo=UTC)
    ha = HA({"sensor.z": [_row(100, "2026-06-13T22:00:00+00:00"), _row("unavailable", "2026-06-14T01:00:00+00:00"), _row(104, "2026-06-14T08:00:00+00:00")]}, states={"sensor.z": (105.5, "kWh")})
    assert ph.counter_today(ha, "sensor.z", now) == 5.5
    ha.h["sensor.z"].append(_row(0, "2026-06-14T09:00:00+00:00"))
    ha.st["sensor.z"] = (1, "kWh")
    assert ph.counter_today(ha, "sensor.z", now) == 5.0


def test_impossible_values_do_not_count():
    ha = HA({"sensor.akku": [_row(500, "2026-06-14T10:00:00+00:00"), _row(720897000, "2026-06-14T11:00:00+00:00"), _row(500, "2026-06-14T11:05:00+00:00"), _row(0, "2026-06-14T12:05:00+00:00")]})
    end = datetime(2026, 6, 14, 13, tzinfo=UTC)
    assert ps._integrate_power_to_daily_kwh_from_history("sensor.akku", None, end, ha) == {"2026-06-14": 1.0}
    assert er._integrate_power_daily_from_history("sensor.akku", None, end, ha, signed=False)["2026-06-14"]["netzbezug"] == 1.0
    ha.s["sensor.akku"] = [{"start": "2026-06-14T10:00:00+00:00", "mean": 7299353.0}, {"start": "2026-06-14T11:00:00+00:00", "mean": 500.0}]
    assert asyncio.run(ps._integrate_power_to_daily_kwh_from_stats("sensor.akku", None, end, ha)) == {"2026-06-14": 0.5}
    # Zähler fällt kurz auf 0 und kommt zurück
    ha.h["sensor.z"] = [_row(1930, "2026-06-14T08:00:00+00:00"), _row(0, "2026-06-14T09:00:00+00:00"), _row(1931, "2026-06-14T09:05:00+00:00"), _row(1933, "2026-06-14T10:00:00+00:00")]
    assert ph.counter_today(ha, "sensor.z", end) == 2.0
    assert ps._calc_savings(100, 5, {"grid_price_ct": 40, "feed_in_ct": 8}, 7000)["savings_eur"] == 38.4


def test_counter_days_from_statistics():
    t0 = datetime(2026, 6, 10, 22, tzinfo=UTC)          # 0 Uhr am 11. deutscher Zeit
    rows = [{"start": int((t0 + timedelta(hours=h)).timestamp() * 1000), "sum": 10 + h * 0.5} for h in range(-1, 48)]
    got = asyncio.run(ph.counter_days(HA(stats={"sensor.z": rows}, states={"sensor.z": (1, "kWh")}), "sensor.z", t0, t0 + timedelta(days=2)))
    assert got == {"2026-06-11": 12.0, "2026-06-12": 12.0}


CFG = {"energy": {"enabled": True, "sensors": [{"label": "Netz", "entity_id": "sensor.netz", "role": "grid", "import_counter": " sensor.z ", "export_counter": ""}, {"label": "Trockner", "entity_id": "sensor.t", "import_counter": "sensor.x"}]}}


def test_setting_is_kept_for_the_meter_only():
    grid, dryer = normalize_config(dict(CFG["energy"]))["sensors"]
    assert grid["import_counter"] == "sensor.z" and "import_counter" not in dryer
    assert ph.counter(CFG) == "sensor.z" and ph.counter(CFG, export=True) == "" and ph.counter({}) == ""


def test_counter_beats_estimate(monkeypatch):
    async def days(*a):
        return {"2026-06-11": 12.3}
    monkeypatch.setattr(ph, "counter_days", days)
    got = asyncio.run(er._with_counters(CFG, {"2026-06-10": {"einspeisung": 0.0, "netzbezug": 7.0}, "2026-06-11": {"einspeisung": 0.4, "netzbezug": 9.0}}, None, None, None))
    assert got == {"2026-06-10": {"einspeisung": 0.0, "netzbezug": 7.0}, "2026-06-11": {"einspeisung": 0.4, "netzbezug": 12.3}}


def test_autarkie_only_from_common_days(monkeypatch):
    async def pv(*a):
        return {"2026-05-20": 200.0, "2026-12-16": 1.0, "2026-12-17": 1.0}

    async def grid(*a):
        return {"2026-12-16": 9.0, "2026-12-17": 9.0}, {"2026-12-16": 0.0, "2026-12-17": 0.0}
    monkeypatch.setattr(ps, "_pv_days", pv)
    monkeypatch.setattr(ps, "_grid_days", grid)
    savings, autarkie, since = asyncio.run(ps._balance({}, {"grid": "sensor.netz"}, None, None, None, {"grid_price_ct": 28}, True, True))
    assert autarkie["autarkie_pct"] == 10.0 and savings["savings_eur"] == 0.56 and since == "2026-12-16"


def test_hours_from_the_counter_when_the_power_sensor_has_none(monkeypatch):
    from app.modules.plus import forecast, power_check
    from app.search.providers import homeassistant
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(days=12)
    rows = lambda per: [{"start": (start + timedelta(hours=h)).isoformat(), "sum": 100 + h * per} for h in range(12 * 24)]  # noqa: E731
    cfg = {"pv": {"sensors": {"grid": "sensor.netz"}}, "energy": {"sensors": [{"role": "grid", "entity_id": "sensor.netz", "import_counter": "sensor.z", "export_counter": "sensor.e"}]}}
    monkeypatch.setattr(homeassistant, "HomeAssistantProvider", lambda: HA(stats={"sensor.z": rows(0.4), "sensor.e": rows(0.1)}, states={"sensor.z": (1, "kWh"), "sensor.e": (1, "kWh"), "sensor.netz": (-300, "Wh")}))
    hist = forecast.history(cfg)
    assert len(hist["grid"]) == 12 * 24 - 1 and all(abs(v + 0.3) < 1e-6 for v in hist["grid"].values())
    base = power_check.baseload(power_check.house_hours(cfg, UTC), 28)
    assert base["watt"] == 300
    gap = [{"start": (start + timedelta(hours=h)).isoformat(), "sum": s} for h, s in ((0, 1), (1, 2), (5, 9), (6, 9.5))]
    assert list(ph.hourly_growth(gap, HA(states={"x": (1, "kWh")}), "x").values()) == [1.0, 0.5]


def test_outage_is_spread_over_the_missing_days():
    t0 = datetime(2026, 11, 30, 23, tzinfo=UTC)          # 0 Uhr am 1.12.
    rows = [{"start": (t0 + timedelta(hours=h)).isoformat(), "sum": s} for h, s in ((-1, 100.0), (0, 101.0), (47, 195.0), (48, 196.0))]
    got = asyncio.run(ph.counter_days(HA(stats={"sensor.z": rows}, states={"sensor.z": (1, "kWh")}), "sensor.z", t0, t0 + timedelta(days=3)))
    assert got["2026-12-01"] == pytest.approx(1 + 23 * 2) and got["2026-12-02"] == pytest.approx(48) and got["2026-12-03"] == 1.0


@pytest.mark.parametrize("rows,current,want", [
    ([(8.02, 0), (0, 8), (0.9, 12), (1.59, 16)], None, 1.59),        # Rest von gestern, Rücksprung am Morgen
    ([(0, 0), (3.1, 12)], None, 3.1), ([(8.02, 0)], None, 0.0), ([(1.0, 9), (0, 10), (1.5, 11)], None, 1.5), ([(2.0, 9), (3.0, 12)], None, 3.0), ([], None, None)])
def test_daily_counter_of_a_past_day(rows, current, want):
    from app.modules.pv import today as T
    start = datetime(2026, 12, 24, 23, tzinfo=UTC)
    ha = HA({"sensor.tag": [_row(v, (start + timedelta(hours=h)).isoformat()) for v, h in rows]})
    assert T._daily_max(ha, "sensor.tag", start, start + timedelta(days=1), datetime(2026, 12, 26, 12, tzinfo=UTC), current) == want


def test_before_sunrise_yesterday_is_not_today():
    from app.modules.pv import today as T
    start = datetime(2026, 12, 25, 23, tzinfo=UTC)
    ha = HA({"sensor.tag": [_row(8.02, start.isoformat())]})
    assert T._daily_max(ha, "sensor.tag", start, start + timedelta(days=1), start + timedelta(hours=4), 8.02) == 0.0


@pytest.mark.parametrize("per_day,found", [(12.0, "sensor.zaehler_verbrauch"), (30.0, "")])
def test_counter_is_found_and_checked(temp_db, monkeypatch, per_day, found):
    """Nur ein Zähler, der dasselbe sagt wie die Leistung, wird übernommen (30 statt 12 kWh wäre ein anderer)."""
    async def power(*a):
        return {f"2026-12-{d:02d}": {"netzbezug": 12.0, "einspeisung": 0.0} for d in range(6, 26)}

    async def days(ha, entity, *a):
        return {f"2026-12-{d:02d}": per_day for d in range(6, 26)}
    monkeypatch.setattr(er, "_integrate_power_daily", power)
    monkeypatch.setattr(ph, "counter_days", days)
    ha = HA()
    ha._get = lambda path: [{"entity_id": "sensor.zaehler_verbrauch", "state": "5", "attributes": {"device_class": "energy", "unit_of_measurement": "kWh", "state_class": "total_increasing"}}]
    cfg = {"energy": {"sensors": [{"role": "grid", "entity_id": "sensor.zaehler_leistung"}]}}
    ph.refresh_auto(cfg, ha)
    assert ph.counter(cfg) == found and ph.counter(cfg, export=True) == ""
    assert ph.counter({"energy": {"sensors": [{"role": "grid", "entity_id": "sensor.anderer"}]}}) == ""
    assert ph.counter({"energy": {"sensors": [{"role": "grid", "entity_id": "sensor.zaehler_leistung", "import_counter": "sensor.selbst"}]}}) == "sensor.selbst"


def test_lifetime_counter_of_the_inverter(temp_db):
    t0 = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=20)
    hours = [{"start": (t0 + timedelta(hours=h)).isoformat(), "sum": h * 0.1} for h in range(20 * 24)]
    days = [{"start": (t0 + timedelta(days=d)).isoformat(), "state": 0.0 if d in (5, 6) else 2.4} for d in range(20)]
    ha = HA(stats={"sensor.wr_gesamtertrag": hours, "sensor.wr_tagesertrag": days, "sensor.wr_jahresertrag": hours}, states={"sensor.wr_gesamtertrag": (48, "kWh")})
    e = lambda n: {"entity_id": n, "state": "1", "attributes": {"device_class": "energy", "state_class": "total_increasing", "unit_of_measurement": "kWh"}}  # noqa: E731
    ha._get = lambda path: [e("sensor.wr_jahresertrag_gesamt"), e("sensor.wr_gesamte_dc_eingangsenergie"), e("sensor.wr_gesamtertrag"), e("sensor.anderes_gesamtertrag")]
    cfg = {"pv": {"sensors": {"daily": "sensor.wr_tagesertrag"}}}
    ph.refresh_auto(cfg, ha)
    assert ph.solar_counter(cfg) == "sensor.wr_gesamtertrag" and ph.solar_counter({"pv": {"sensors": {"daily": "sensor.neu"}}}) == ""
    got = asyncio.run(ps._pv_days(cfg, cfg["pv"]["sensors"], t0, t0 + timedelta(days=20), ha))
    gap = (t0 + timedelta(days=5, hours=12)).astimezone(ph.TZ).strftime("%Y-%m-%d")
    assert got[gap] == pytest.approx(2.4, abs=0.11)                 # Tageswert 0, Gesamtzähler weiß es besser


def test_dark_days_without_a_report_count_as_zero(monkeypatch):
    async def pv(*a):
        return {"2026-11-01": 2.0}

    async def grid(*a):
        return {"2026-10-31": 50.0, "2026-11-01": 8.0, "2026-11-02": 10.0}, {}
    monkeypatch.setattr(ps, "_pv_days", pv)
    monkeypatch.setattr(ps, "_grid_days", grid)
    assert asyncio.run(ps._balance({}, {}, None, None, None, {}, False, True))[1]["autarkie_pct"] == 10.0


def test_live_house_use_with_a_kilowatt_meter():
    ha = HA(states={"sensor.pv": (300, "W"), "sensor.netz": (-0.405, "kW")})
    got = PvService(ha).get_state({"power": "sensor.pv", "grid": "sensor.netz"})
    assert got["house_consumption"]["value"] == "705" and got["grid"] == {"value": "-405", "unit": "W", "entity_id": "sensor.netz"}
