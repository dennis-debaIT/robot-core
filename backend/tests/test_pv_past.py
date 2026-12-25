"""Rückblick aus der Langzeitstatistik: „letzte Woche“ und „im November“ gaben „keine Aufzeichnungen“."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.modules.pv import past

TODAY = date(2026, 12, 25)
CFG = {"pv": {"enabled": True, "sensors": {"power": "sensor.p", "daily": "sensor.d", "grid": "sensor.g"}},
       "energy": {"enabled": True, "tariffs": {"grid_price_ct": 30.0, "feed_in_ct": 8.0, "base_price_eur_year": 0}},
       "vehicles": {"enabled": True, "items": []}}
METER = {"energy": {"enabled": True, "sensors": [{"role": "grid", "entity_id": "sensor.z"}], "tariffs": {"grid_price_ct": 30.0}}}


def _data(start=date(2026, 5, 28)):
    out = {"pv": {}, "imp": {}, "exp": {}, "batt": {}}
    d = start
    while d <= TODAY:
        k = d.isoformat()
        out["pv"][k], out["imp"][k], out["exp"][k] = (20.0 if d.month == 11 else 10.0), 5.0, 4.0
        d += timedelta(days=1)
    out["pv"]["2026-07-04"] = 61.5
    out["pv"]["2026-12-18"] = 12.0
    return out


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.modules.energy import router as _r  # noqa: F401
    box = {"data": _data(), "asked": []}
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(past, "load", lambda cfg, a, b: box["asked"].append((a, b)) or box["data"])
    return box


def ask(text, cfg=CFG):
    return past.answer(text, cfg, TODAY)


@pytest.mark.parametrize("text,words", [
    ("Was hat die Solaranlage letzte Woche gebracht?", ["Letzte Woche", "72 Kilowattstunden", "am Freitag mit 12"]),
    ("Wie viel hat die PV im November erzeugt?", ["Im November", "600 Kilowattstunden", "doppelt so viel wie im Monat davor"]),
    ("Wie viel Strom habe ich gestern mit meiner PV produziert?", ["Gestern", "10,0"]),
    ("Wie viel haben wir im November ins Netz gegeben?", ["120 Kilowattstunden", "20 Prozent von dem"]),
    ("Wie viel haben wir im Juli erzeugt?", ["Im Juli", "Kilowattstunden"]), ("Sag mir den Ertrag von gestern", ["Gestern", "10,0"]),
    ("Wie viel haben wir gestern eingespeist?", ["Gestern sind 4,0"]),
    ("Wie autark sind wir?", ["Diesen Monat bisher", "Prozent eures Stroms"]),
    ("Was war unser bester Tag mit der Solaranlage?", ["4. Juli", "62 Kilowattstunden", "ab dem 28. Mai"]),
    ("Wie viel Geld haben wir mit der Sonne im November gespart?", ["Im November", "153,60 Euro", "9,60 Euro"]),
    ("Wie viel Strom haben wir letzte Woche verbraucht?", ["Letzte Woche", "79 Kilowattstunden", "11,3 am Tag", "eigenen Anlage"]),
    ("Was hat der Strom im November gekostet?", ["150 Kilowattstunden aus dem Netz", "45,00 Euro"]),
    ("Was hat die Solaranlage dieses Jahr gebracht?", ["Dieses Jahr bisher", "erst ab dem 28. Mai"]),
])
def test_answers_come_from_the_records(house, text, words):
    said = ask(text)
    assert said and all(w in said for w in words), said


@pytest.mark.parametrize("text", ["Wie viel Strom haben wir heute verbraucht?", "Wie viel Strom haben wir gestern verbraucht?", "Was kostet eine Solaranlage im Jahr 2026?", "Wie viel Strom hat die Waschmaschine letzte Woche verbraucht?",
                                  "Wie viel Strom hat das Auto letzte Woche geladen?", "Erinnere mich gestern an den Strom", "Warum haben wir letzte Woche so viel Strom verbraucht?", "Was machen wir nächste Woche?", "Wie viel Strom macht die Solaranlage gerade?"])
def test_leaves_other_questions_alone(house, text):
    assert ask(text) is None


def test_missing_records_are_said_and_nothing_is_guessed(house):
    house["data"] = {"pv": {}, "imp": {}, "exp": {}, "batt": {}}
    assert "keine Aufzeichnungen" in ask("Was hat die Solaranlage letzte Woche gebracht?")
    house["data"] = {}
    assert "gleich noch einmal" in ask("Was hat die Solaranlage letzte Woche gebracht?")
    house["data"] = None
    assert ask("Wie viel Strom haben wir letzte Woche verbraucht?") is None


def test_free_tier_gets_consumption_only(house, free_tier):
    said = ask("Wie viel Strom haben wir letzte Woche verbraucht?")
    assert "79 Kilowattstunden" in said and "Anlage" not in said and "Prozent" not in said
    for text in ("Was hat die Solaranlage letzte Woche gebracht?", "Wie viel haben wir im November eingespeist?", "Wie autark sind wir?", "Wie viel haben wir im Juli erzeugt?", "Was hat der Strom im November gekostet?", "Wie viel haben wir gestern ins Netz gegeben?"):
        said = ask(text)
        assert "Erika Plus" in said and not any(c.isdigit() for c in said), said


def test_house_with_meter_only(house, monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: METER)
    house["data"] = {"pv": {}, "imp": {k: 9.0 for k in _data()["imp"]}, "exp": {}, "batt": {}}
    assert "63 Kilowattstunden Strom" in ask("Wie viel Strom haben wir letzte Woche verbraucht?", METER)
    for text in ("Was hat die Solaranlage letzte Woche gebracht?", "Wie viel haben wir im November ins Netz gegeben?", "Wie autark waren wir im Sommer?", "Wie viel haben wir dieses Jahr mit der Sonne gespart?", "Wie viel haben wir im Juli erzeugt?"):
        assert ask(text, METER) == "Eine Solaranlage ist bei mir nicht eingerichtet."
    assert "kein Stromzähler" in ask("Wie viel Strom haben wir letzte Woche verbraucht?", {})
    assert ask("Was kostet eine Solaranlage im Jahr 2026?", METER) in (None, "Eine Solaranlage ist bei mir nicht eingerichtet.") and ask("Scheint morgen die Sonne?", METER) is None
