"""Ersteinrichtung: Standort (Wetter) wird abgefragt und gespeichert."""
from __future__ import annotations

import io
import json
import urllib.request

import pytest
from fastapi import HTTPException


def test_geocode_lists_places(monkeypatch):
    from app.api.routers import setup
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        return io.BytesIO(json.dumps({"results": [
            {"name": "Darmstadt", "latitude": 49.87167, "longitude": 8.65027, "admin1": "Hessen",
             "country": "Deutschland", "postcodes": ["64283"]},
            {"name": "Darmstadt", "latitude": 38.0, "longitude": -87.0, "country": "USA"},
            {"name": "kaputt"},
        ]}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    items = setup.setup_geocode("Darmstadt")["items"]
    assert "name=Darmstadt" in seen["url"]
    assert items[0] == {"name": "Darmstadt", "detail": "64283, Hessen, Deutschland",
                        "latitude": 49.87167, "longitude": 8.65027}
    assert len(items) == 2
    assert setup.setup_geocode("D") == {"items": []}


def test_location_saved_for_weather(temp_db):
    from app.api.routers import setup
    from app.services.integration_config_service import IntegrationConfigService
    assert setup.setup_location({"location": "Darmstadt", "latitude": 49.87, "longitude": 8.65})["ok"]
    assert IntegrationConfigService().get_site_coords() == (49.87, 8.65, "Darmstadt")
    assert setup._get_setup_state()["location_done"] is True
    with pytest.raises(HTTPException):
        setup.setup_location({"location": "x", "latitude": "abc", "longitude": 1})
    with pytest.raises(HTTPException):
        setup.setup_location({"location": "x", "latitude": 95, "longitude": 1})
