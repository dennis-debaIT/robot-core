"""Letzter guter Stand für Abfallkalender und einzelne Fahrzeugwerte (HA-Aussetzer)."""
from __future__ import annotations

import importlib
from datetime import date, timedelta

from app.services import last_good

waste_router = importlib.import_module("app.modules.waste.router")
vehicles_router = importlib.import_module("app.modules.vehicles.router")


def _reset() -> None:
    last_good._written.clear()
    last_good._outages = None
    last_good._never_good.clear()


def _patch_waste(monkeypatch, bins):
    monkeypatch.setattr(waste_router.IntegrationConfigService, "get_config", lambda self: {})
    monkeypatch.setattr(waste_router.WasteService, "get_display_data",
                        lambda self, cfg: {"bins": list(bins), "entity": "calendar.abfall"})


def test_waste_empty_answer_uses_last_good(temp_db, monkeypatch):
    _reset()
    today = date.today()
    good = [
        {"color": "black", "label": "Restmüll", "date": (today + timedelta(days=1)).isoformat(), "days": 1},
        {"color": "yellow", "label": "Gelbe Tonne", "date": (today + timedelta(days=10)).isoformat(), "days": 10},
    ]
    _patch_waste(monkeypatch, good)
    assert waste_router.get_waste()["bins"] == good

    _patch_waste(monkeypatch, [])                      # HA liefert kurz nichts
    got = waste_router.get_waste()
    assert [b["label"] for b in got["bins"]] == ["Restmüll", "Gelbe Tonne"]
    assert got["stale"] is True


def test_waste_last_good_recomputes_days_and_drops_past(temp_db, monkeypatch):
    _reset()
    today = date.today()
    last_good.remember("waste", {"entity": "calendar.abfall", "bins": [
        {"color": "black", "label": "Restmüll", "date": (today - timedelta(days=1)).isoformat(), "days": 0},
        {"color": "brown", "label": "Biotonne", "date": (today + timedelta(days=3)).isoformat(), "days": 5},
    ]})
    _patch_waste(monkeypatch, [])
    got = waste_router.get_waste()
    assert got["bins"] == [{"color": "brown", "label": "Biotonne",
                            "date": (today + timedelta(days=3)).isoformat(), "days": 3}]


def test_waste_without_history_stays_empty(temp_db, monkeypatch):
    _reset()
    _patch_waste(monkeypatch, [])
    got = waste_router.get_waste()
    assert got["bins"] == [] and "stale" not in got


def test_vehicle_single_missing_value_is_filled(temp_db):
    _reset()
    fn = vehicles_router._vehicle_with_last_good
    live = {"id": "dacia", "label": "Dacia", "battery": {"state": "75", "unit": "%"},
            "range": {"state": "106", "unit": "km"}, "activity": {"state": "not_in_charge"}}
    assert fn(dict(live)) == live

    # Nur der Akku fehlt kurz — Rest kommt live
    partial = {k: v for k, v in live.items() if k != "battery"}
    partial["range"] = {"state": "104", "unit": "km"}
    got = fn(dict(partial))
    assert got["battery"]["state"] == "75"           # ersetzt
    assert got["range"]["state"] == "104"            # live bleibt live
    assert "stale" not in got                         # kein Gesamtausfall
    assert not [e for e in last_good._load_outages()]  # kein Ausfall protokolliert


def test_vehicle_field_older_than_limit_is_not_used(temp_db, monkeypatch):
    _reset()
    fn = vehicles_router._vehicle_with_last_good
    t0 = 1_000_000.0
    monkeypatch.setattr(vehicles_router.time, "time", lambda: t0)
    fn({"id": "dacia", "label": "Dacia", "battery": {"state": "75"}, "range": {"state": "100"}})

    monkeypatch.setattr(vehicles_router.time, "time", lambda: t0 + 49 * 3600)
    monkeypatch.setattr(vehicles_router, "_stored_fields",
                        lambda key: {"battery": {"v": {"state": "75"}, "t": t0}})
    got = fn({"id": "dacia", "label": "Dacia", "range": {"state": "90"}})
    assert "battery" not in got
