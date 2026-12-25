"""„Klingel um …“ auf dem Startbildschirm: nur echtes Klingeln, kein zurückgekehrter Sensor."""
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.cameras import router as cam_pkg  # noqa: F401
from app.services import door_events as D

import importlib

cr = importlib.import_module("app.modules.cameras.router")
NOW = datetime.now(timezone.utc)


def _iso(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat()


@pytest.fixture()
def bell(monkeypatch):
    box = {"state": "off", "history": [], "licence": True}
    monkeypatch.setattr(cr.premium, "has", lambda f: box["licence"])
    monkeypatch.setattr(D, "states", lambda: [{"entity_id": "binary_sensor.haustur_ding", "state": box["state"], "last_changed": _iso(10), "attributes": {}}])
    from app.services.homeassistant_service import HomeAssistantService as H

    class P:
        def get_history(self, *a, **k):
            if isinstance(box["history"], Exception):
                raise box["history"]
            return box["history"]
    monkeypatch.setattr(H, "__init__", lambda self, *a, **k: setattr(self, "provider", P()))
    cr._last_ring.update(until=0.0, at=None)
    return box


def test_sensor_back_after_outage_is_no_ring(bell):
    bell["history"] = [{"state": "off", "last_changed": _iso(600)}, {"state": "unavailable", "last_changed": _iso(50)}, {"state": "off", "last_changed": _iso(10)}]
    assert cr.get_last_ring() == {"at": None}


def test_real_ring_before_the_outage_keeps_its_time(bell):
    bell["history"] = [{"state": "on", "last_changed": _iso(90)}, {"state": "off", "last_changed": _iso(89)},
                       {"state": "unavailable", "last_changed": _iso(50)}, {"state": "off", "last_changed": _iso(10)}]
    assert cr.get_last_ring() == {"at": _iso(90)}


def test_no_licence_or_no_history_shows_nothing(bell):
    bell["history"] = OSError("weg")
    assert cr.get_last_ring() == {"at": None}
    bell.update(licence=False, history=[{"state": "on", "last_changed": _iso(5)}])
    cr._last_ring["until"] = 0.0
    assert cr.get_last_ring() == {"at": None}
