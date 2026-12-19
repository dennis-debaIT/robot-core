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
def _db(temp_db, monkeypatch):
    monkeypatch.setattr("app.services.push_service.send_notification", lambda *a, **k: 1)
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


def _feed():
    with get_connection() as conn:
        return [(r["title"], r["message"]) for r in conn.execute("SELECT title, message FROM chat_feed ORDER BY id")]


def test_fired_task_goes_to_chat_feed_and_display_reminder_without_double_push(monkeypatch):
    _clear()
    prices = [{"label": "Diesel", "key": "diesel", "price": 1.7, "station": ""}]
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: prices)
    assert _run(text="tanken", bedingung="spritpreis_unter", sorte="Diesel", preis=1.6).startswith("OK")
    prices[0]["price"] = 1.59
    assert ws.check_all({}) == 1
    assert _feed() == [("📌 Auftrag für Dennis", "tanken — Diesel kostet jetzt 1,59 Euro")]
    with get_connection() as conn:
        assert conn.execute("SELECT notified FROM reminders").fetchone()[0] == 1   # Push kam schon über die Meldung


def test_repeat_rearms_only_after_condition_clears(monkeypatch):
    _clear()
    prices = [{"label": "Diesel", "key": "diesel", "price": 1.7, "station": ""}]
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: prices)
    assert _run(text="tanken", bedingung="spritpreis_unter", sorte="Diesel", preis=1.6, wiederholen=True).startswith("OK")
    prices[0]["price"] = 1.55
    assert ws.check_all({}) == 1
    assert ws.check_all({}) == 0          # noch drunter → nicht nochmal
    prices[0]["price"] = 1.65
    assert ws.check_all({}) == 0          # wieder drüber → scharf
    prices[0]["price"] = 1.58
    assert ws.check_all({}) == 1
    item = ws.list_for_app()[0]
    assert item["status"] == "active" and item["repeat"] and item["fire_count"] == 2
    assert item["last_value"] == "aktuell 1,58 €"


class _Weather:
    def __init__(self, day):
        self.day = day
        self.calls = 0

    def get_display_data(self):
        self.calls += 1
        return {"tomorrow": self.day}


def test_weather_frost_checked_afternoon_once_per_day(monkeypatch):
    _clear()
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Berlin")
    assert _run(text="Auto abdecken", bedingung="wetter", wetter="Nachtfrost").startswith("OK")
    w = _Weather({"temp_min": 2, "temp_max": 6, "weathercode": 3, "description": "bewölkt", "precipitation": 0})
    monkeypatch.setattr(ws, "_local_now", lambda: datetime(2026, 12, 19, 10, 0, tzinfo=tz))
    assert ws.check_all({}, weather=w) == 0 and w.calls == 0            # vormittags nicht
    monkeypatch.setattr(ws, "_local_now", lambda: datetime(2026, 12, 19, 17, 0, tzinfo=tz))
    assert ws.check_all({}, weather=w) == 0 and w.calls == 1            # kein Frost
    w.day["temp_min"] = -3
    assert ws.check_all({}, weather=w) == 0 and w.calls == 1            # heute schon geprüft
    monkeypatch.setattr(ws, "_local_now", lambda: datetime(2026, 12, 20, 17, 0, tzinfo=tz))
    assert ws.check_all({}, weather=w) == 1
    assert _reminders() == ["Auto abdecken — morgen früh bis -3 Grad"]
    assert ws.list_for_app()[0]["status"] == "done"


def test_weather_hit_rules():
    assert ws.weather_hit({"cond": "regen"}, {"weathercode": 61, "precipitation": 3.2, "description": "Regen"})
    assert ws.weather_hit({"cond": "regen"}, {"weathercode": 73, "precipitation": 4}) is None   # Schnee ist kein Regen
    assert ws.weather_hit({"cond": "schnee"}, {"weathercode": 73, "description": "Schneefall"})
    assert ws.weather_hit({"cond": "hitze", "limit": 32}, {"temp_max": 31}) is None
    assert ws.weather_hit({"cond": "sturm"}, {"windspeed_max": 62})
    assert _run(text="x", bedingung="wetter", wetter="Nebel").startswith("FEHLER")


def test_app_list_cancel_and_relay(monkeypatch):
    _clear()
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: [{"label": "Diesel", "key": "diesel", "price": 1.7, "station": ""}])
    _run(text="tanken", bedingung="spritpreis_unter", sorte="Diesel", preis=1.6)
    from app.modules.sync.erika_relay import execute_command
    res = execute_command({"type": "tasks_list", "payload": {}}, {}, {"chat"})
    assert res["ok"] and res["items"][0]["condition"] == "Diesel kostet höchstens 1,60 Euro"
    assert execute_command({"type": "tasks_list", "payload": {}}, {}, set())["ok"] is False
    tid = res["items"][0]["id"]
    assert execute_command({"type": "task_cancel", "payload": {"id": tid}}, {}, {"chat"})["ok"] is True
    assert ws.list_for_app() == [] and ws.active() == []


@pytest.mark.parametrize("in_window, quiet", [(True, 0), (False, 1)])
def test_fired_task_is_quiet_on_display_outside_announce_window(monkeypatch, in_window, quiet):
    _clear()
    from app.api.routers.reminders import get_pending_reminders
    from app.services.notification_service import NotificationService
    monkeypatch.setattr(NotificationService, "_is_within_announce_window", staticmethod(lambda: in_window))
    prices = [{"label": "Diesel", "key": "diesel", "price": 1.7, "station": ""}]
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: prices)
    assert _run(text="tanken", bedingung="spritpreis_unter", sorte="Diesel", preis=1.6).startswith("OK")
    prices[0]["price"] = 1.59
    assert ws.check_all({}) == 1
    rems = get_pending_reminders()["reminders"]
    assert [r["quiet"] for r in rems] == [quiet]


def test_fired_task_pushes_to_owner_and_display_knows_owner(monkeypatch):
    _clear()
    calls = []
    monkeypatch.setattr("app.services.push_service.send_notification",
                        lambda *a, **k: calls.append(k.get("person")) or 1)
    from app.api.routers.reminders import get_pending_reminders
    prices = [{"label": "Diesel", "key": "diesel", "price": 1.7, "station": ""}]
    monkeypatch.setattr(ws, "fuel_prices", lambda cfg: prices)
    assert _run(text="tanken", bedingung="spritpreis_unter", sorte="Diesel", preis=1.6, fuer="Marie").startswith("OK")
    prices[0]["price"] = 1.59
    assert ws.check_all({}) == 1
    assert calls == ["Marie"]
    assert [r["person_name"] for r in get_pending_reminders()["reminders"]] == ["Marie"]
