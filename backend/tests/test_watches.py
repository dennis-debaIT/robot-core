import pytest

from app.brain.tools import ToolContext
from app.database.db import get_connection
from app.modules.watches import service as ws
from app.modules.watches import tools as wt


def _ctx():
    return ToolContext(core=None, person_name="Dennis")


def _run(**args):
    tool = next(t for t in wt.tools({}) if t.name == "erinnern_wenn")
    return tool.run(args, _ctx())


def _reminders():
    with get_connection() as conn:
        return [r["text"] for r in conn.execute("SELECT text FROM reminders ORDER BY id")]


@pytest.fixture(autouse=True)
def _db(temp_db):
    yield


def _clear():
    with ws._conn() as conn:
        conn.execute("DELETE FROM watches")
        conn.execute("DELETE FROM reminders")


def test_fuel_watch_fires_once(monkeypatch):
    _clear()
    prices = [{"label": "Diesel", "key": "diesel diesel", "price": 2.119, "station": "bft"}]
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: prices)
    r = _run(text="tanken", bedingung="spritpreis_unter", sorte="Diesel", preis=1.99)
    assert r.startswith("OK"), r
    assert "Diesel kostet höchstens 1,99 Euro" in ws.situation_line({})
    assert ws.check_all({}) == 0
    prices[0]["price"] = 1.979
    assert ws.check_all({}) == 1
    assert ws.check_all({}) == 0
    assert _reminders() == ["tanken — Diesel kostet jetzt 1,979 Euro bei bft"]
    assert ws.situation_line({}) is None


def test_fuel_already_below(monkeypatch):
    _clear()
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: [{"label": "Diesel", "key": "diesel", "price": 1.8, "station": ""}])
    assert _run(text="tanken", bedingung="spritpreis_unter", sorte="diesel", preis=1.9).startswith("HINWEIS")


def test_appliance_watch(monkeypatch):
    _clear()
    import app.services.integration_config_service as ics
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config",
                        lambda self: {"appliances": {"devices": [{"id": "wm", "name": "Waschmaschine"}]}})
    assert _run(text="Wäsche aufhängen", bedingung="geraet_fertig", geraet="waschmaschine").startswith("OK")
    assert ws.appliance_finished("other", "Trockner") == 0
    assert ws.appliance_finished("wm", "Waschmaschine") == 1
    assert _reminders() == ["Wäsche aufhängen — Waschmaschine ist fertig"]


def test_entity_watch(monkeypatch):
    _clear()
    state = {"entity_id": "cover.garage", "state": "closed", "attributes": {"friendly_name": "Garagentor"}}

    class HA:
        def _get(self, path):
            return [state, {"entity_id": "sensor.gh", "state": "7.5",
                            "attributes": {"friendly_name": "Gewächshaus Temperatur", "unit_of_measurement": "°C"}}]

        def get_state(self, eid):
            return next(s for s in self._get("") if s["entity_id"] == eid)

    real_find = ws.find_entity
    monkeypatch.setattr(ws, "find_entity", lambda name, ha=None: real_find(name, HA()))
    assert _run(text="Tor schließen", bedingung="zustand", geraet="Garagentor", wert="offen").startswith("OK")
    assert _run(text="Heizung an", bedingung="zustand", geraet="gewächshaus", vergleich="unter", wert="5 Grad").startswith("OK")
    assert ws.check_all({}, ha=HA()) == 0
    state["state"] = "open"
    assert ws.check_all({}, ha=HA()) == 1
    assert _reminders() == ["Tor schließen — Garagentor ist jetzt offen"]
    assert ws.cancel("heizung") == ["Heizung an"]

