"""Was ein Lauf gekostet hat, was eine Ladung kostet, und das Rechnen mit Watt und Stunden."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.modules.plugs import runs, service
from app.services import power_history as ph

NOW = datetime(2026, 11, 20, 15, 0, tzinfo=ph.TZ).astimezone(timezone.utc)
DRYER, METER = "sensor.trockner_power", "sensor.netz"
SOLAR = {"pv": {"enabled": True, "sensors": {"power": "sensor.pv"}}, "energy": {"sensors": [{"entity_id": METER, "role": "grid"}], "tariffs": {"grid_price_ct": 30.0, "feed_in_ct": 8.0}}}
PLAIN = {"energy": {"tariffs": {"grid_price_ct": 30.0}}}


def rows(*pts):
    return [{"state": str(v), "last_changed": (NOW - timedelta(minutes=m)).isoformat()} for m, v in pts]


class HA:
    def __init__(self, **hist):
        self.hist = {DRYER: hist.get("dryer", []), METER: hist.get("meter", [])}

    def get_history(self, entity, start, end, chunk_hours=24):
        return [r for r in self.hist.get(entity, []) if start <= datetime.fromisoformat(r["last_changed"]) <= end]

    def get_state(self, entity):
        return {"state": "0", "attributes": {"unit_of_measurement": "W"}}

    def _get(self, path):
        return []


@pytest.fixture
def solar(monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "solar", lambda cfg: bool((cfg.get("pv") or {}).get("enabled")))


RUN = rows((200, 2), (130, 2000), (70, 1), (60, 2000), (30, 2), (0, 2))          # 60 min, 10 min Pause, 30 min


def test_one_run_with_pause_and_price(solar):
    run = runs.last(PLAIN, HA(dryer=RUN), DRYER, 1.0, NOW)
    assert round(run["kwh"], 2) == 3.0 and round(run["cost"], 2) == 0.90 and run["sun"] is None
    assert not run["running"] and run["end"] == NOW - timedelta(minutes=30) and run["start"] == NOW - timedelta(minutes=130)
    assert runs.sentence(run) == "Gekostet hat der Lauf etwa 90 Cent."


def test_sun_pays_what_the_house_did_not_buy(solar):
    meter = rows((200, 500), (130, -500), (60, 300))                             # erst 500 W Bezug, dann Einspeisung trotz Trockner
    run = runs.last(SOLAR, HA(dryer=RUN, meter=meter), DRYER, 1.0, NOW)
    assert run["sun"] == 83 and round(run["cost"], 2) == 0.15
    assert runs.sentence(run, True) == "Gekostet hat der Lauf etwa 15 Cent, 83 Prozent vom Strom kamen von der Sonne."
    full = runs.last(SOLAR, HA(dryer=RUN, meter=rows((200, 900))), DRYER, 1.0, NOW)
    assert runs.sentence(full, True) in ("Der Strom dafür kam ganz von der Sonne.",) or full["sun"] is None


def test_meter_silent_means_full_price(solar):
    run = runs.last(SOLAR, HA(dryer=RUN), DRYER, 1.0, NOW)
    assert run["sun"] is None and runs.sentence(run, True) == "Gekostet hat der Lauf bis zu 90 Cent."
    assert runs.sentence(runs.last({}, HA(dryer=RUN), DRYER, 1.0, NOW)) == "Gebraucht hat der Lauf etwa 3,0 Kilowattstunden."


def test_still_running_and_nothing(solar):
    run = runs.last(PLAIN, HA(dryer=rows((90, 1), (30, 2000), (1, 2000))), DRYER, 1.0, NOW)
    assert run["running"] and round(run["kwh"], 2) == 1.0
    assert runs.last(PLAIN, HA(dryer=rows((90, 1), (0, 1))), DRYER, 1.0, NOW) is None
    assert runs.last(PLAIN, HA(), DRYER, 1.0, NOW) is None


def test_done_message_carries_the_cost(temp_db, monkeypatch, solar):
    from app.modules.appliances import service as appliances
    from app.services import premium
    from app.services.notification_service import NotificationService
    from app.services import narration
    sent = []
    monkeypatch.setattr(narration, "generate", lambda *a, **k: "Der Trockner ist fertig.")
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, text, **k: sent.append(text))
    cfg = {**PLAIN, "appliances": appliances.normalize_config({"enabled": True, "devices": [{"name": "Trockner", "power_entity": DRYER}]})}
    for plus, said in ((True, "Der Trockner ist fertig. Gekostet hat der Lauf etwa 90 Cent."), (False, "Der Trockner ist fertig.")):
        monkeypatch.setattr(premium, "has", lambda f, p=plus: p)
        ha = HA(dryer=RUN)
        for minute, watt in ((130, 2000), (70, 2000), (30, 1), (0, 1)):
            monkeypatch.setattr(ha, "get_state", lambda e, w=watt: {"state": str(w), "attributes": {"unit_of_measurement": "W"}})
            appliances.check(cfg, ha=ha, now=NOW - timedelta(minutes=minute))
        assert sent.pop() == said and not sent
    assert runs.kept()[DRYER] == {"at": (NOW - timedelta(minutes=30)).isoformat(timespec="seconds"), "kwh": 3.0, "cost": 0.9, "sun": None}


skill = import_module("app.skills.009_what_costs")


@pytest.mark.parametrize("text,said", [
    ("Was kostet ein Heizlüfter mit 2000 Watt pro Stunde?", "Mit 2.000 Watt sind das in der Stunde 2 Kilowattstunden, also etwa 60 Cent."),
    ("Was kostet ein 1,5 kW Staubsauger in einer halben Stunde?", "Mit 1.500 Watt sind das in einer halben Stunde 0,75 Kilowattstunden, also etwa 23 Cent."),
    ("Was kostet es, wenn der Heizlüfter mit 2.000 Watt drei Stunden am Tag läuft?", "Mit 2.000 Watt sind das bei 3 Stunden am Tag 6 Kilowattstunden am Tag, also etwa 1,80 Euro. Im Monat wären es 55 Euro, im Jahr 657 Euro."),
    ("Was kostet ein Gerät mit 5 Watt rund um die Uhr?", "Mit 5 Watt sind das rund um die Uhr 0,12 Kilowattstunden am Tag, also etwa 4 Cent. Im Monat wären es 1,09 Euro, im Jahr 13,14 Euro."),
    ("Was kosten 10 Kilowattstunden?", "10 Kilowattstunden kosten 3,00 Euro, gerechnet mit 30,0 Cent."),
    ("Was kosten 300 Watt in 8 Stunden?", "Mit 300 Watt sind das in 8 Stunden 2,4 Kilowattstunden, also etwa 72 Cent.")])
def test_calculator(text, said):
    assert skill.calculate(text, 30.0) == said
    assert skill.NO_PRICE in skill.calculate(text, 0.0)


@pytest.fixture
def home(monkeypatch, solar, temp_db):
    from app.services import equipment, premium
    there = [{"id": DRYER, "name": "Trockner", "kind": "program", "named": True}, {"id": "sensor.tk", "name": "Gefrierschrank", "kind": "cool", "named": True}]
    monkeypatch.setattr(equipment, "config", lambda: PLAIN)
    monkeypatch.setattr(service, "found", lambda cfg=None: list(there))
    monkeypatch.setattr(service, "_ha", lambda: HA(dryer=RUN))
    monkeypatch.setattr(premium, "has", lambda f: True)
    monkeypatch.setattr(runs, "last", lambda cfg, ha, e, s, _f=runs.last: _f(cfg, ha, e, s, NOW))
    return there


def test_last_run_by_voice(home):
    for text in ("Was hat der Trockner gerade gekostet?", "Was hat der letzte Lauf vom Trockner gekostet?", "Wie teuer war der Trockner?", "Was hat das Trocknen gekostet?"):
        said = skill.answer(text)
        assert said and "hat etwa 90 Cent gekostet, bei 3 Kilowattstunden." in said, text
    for text in ("Was hat der Trockner gestern gekostet?", "Was hat der Trockner im November gekostet?", "Was kostet der Gefrierschrank?", "Was hat der Gefrierschrank gekostet?",
                 "Was kostet ein neuer Trockner?", "Was kostet eine Waschmaschine?", "Was hat das Auto gekostet?", "Was kostet der Diesel gerade?", "Was kostet eine Kilowattstunde?", "Wie teuer war der Urlaub?"):
        assert skill.answer(text) is None, text


def test_load_is_estimated_or_measured(home, monkeypatch):
    said = skill.answer("Was kostet eine Ladung Wäsche?")
    assert said.startswith("Eine Ladung Wäsche braucht üblicherweise etwa 0,9 Kilowattstunden, das sind etwa 27 Cent mit Strom aus dem Netz.") and said.endswith("wenn die Waschmaschine an einer Steckdose mit Strommessung hängt.")
    assert skill.answer("Was hat die letzte Wäsche gekostet?").startswith("Die Waschmaschine wird bei mir nicht einzeln gemessen")
    hours = {NOW.astimezone(ph.TZ) - timedelta(hours=24 * i): (1500.0, 0.0, 2200.0) for i in range(1, 6)}
    monkeypatch.setattr(service, "rows", lambda cfg=None: [{**home[0], "hours": hours}])
    assert skill.answer("Was kostet einmal trocknen?") == "Ein Trocknergang braucht bei euch etwa 1,5 Kilowattstunden, das sind etwa 45 Cent mit Strom aus dem Netz."


def test_without_licence(home, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: False)
    assert "Erika Plus" in skill.answer("Was hat der Trockner gerade gekostet?")
    assert "60 Cent" in skill.answer("Was kostet ein Heizlüfter mit 2000 Watt pro Stunde?")
