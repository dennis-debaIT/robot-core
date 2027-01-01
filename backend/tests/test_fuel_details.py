"""Tanken-Ansicht: Preise für alle, günstige Uhrzeiten nur mit Plus, Verlauf nur für eingerichtete Tankstellen."""
from __future__ import annotations

from importlib import import_module

import pytest
from fastapi import HTTPException

from app.modules.fuel import details as D
from app.modules.fuel import history
from app.modules.fuel.service import FuelService
from app.services import premium

RAW = {"station_name": "Nord", "updated_at": "x", "cards": [{"id": "diesel", "label": "Diesel", "primary": {"entity_id": "sensor.a", "_station_name": "Nord", "price": 1.659},
                                                             "alternatives": [{"entity_id": f"sensor.{i}", "name": f"T{i}", "price": 1.7} for i in range(7)]}]}


@pytest.fixture
def fuel(temp_db, monkeypatch):
    monkeypatch.setattr(FuelService, "get_display_data", lambda self, cfg: RAW)
    monkeypatch.setattr(history, "advice_all", lambda cfg, now: [{"label": "Diesel", "text": "Gegen 19 Uhr günstiger."}])


def test_prices_free_advice_plus(fuel, monkeypatch):
    monkeypatch.setattr(premium, "has", lambda f: False)
    free = D.details({})
    assert free["cards"][0]["station"] == "Nord" and len(free["cards"][0]["alternatives"]) == 5
    assert free["plus"] is False and free["advice"] == []
    monkeypatch.setattr(premium, "has", lambda f: True)
    assert D.details({})["advice"][0]["label"] == "Diesel"


def test_prices_survive_broken_advice(fuel, monkeypatch):
    monkeypatch.setattr(premium, "has", lambda f: True)

    def broken(cfg, now):
        raise RuntimeError("weg")
    monkeypatch.setattr(history, "advice_all", broken)
    assert D.details({})["cards"] and D.details({})["advice"] == []


def test_history_only_for_own_stations(fuel):
    with pytest.raises(HTTPException) as e:
        import_module("app.modules.fuel.router").get_fuel_history("sensor.fremd", 7)
    assert e.value.status_code == 404
