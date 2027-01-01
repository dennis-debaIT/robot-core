"""Prognosen: Sonne für Auto und Geräte, günstige Zeiten zum Tanken. Nur Plus, ehrlich bei Unsicherheit."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.modules.fuel import history as fh
from app.modules.plus import forecast as fc

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 7, 14, 7, 15, tzinfo=TZ)       # Dienstag
CFG = {"pv": {"enabled": True, "sensors": {"power": "sensor.p", "daily": "sensor.d", "grid": "sensor.g"}}, "energy": {"enabled": True, "tariffs": {"grid_price_ct": 30.0, "feed_in_ct": 8.0}},
       "vehicles": {"enabled": True, "items": [{"id": "z", "label": "Zoe", "enabled": True, "battery_entity": "sensor.z", "battery_capacity_kwh": 50}]}, "plus": {}}


def _sun(hour: int, best: float = 800.0) -> float:
    return max(0.0, best * (1 - abs(hour - 13) / 7))


@pytest.fixture()
def house(monkeypatch, temp_db):
    """30 Tage: 0,01 kW je W/m², Haus braucht immer 0,5 kW. ``weather``: Faktor je kommendem Tag."""
    from app.services import equipment, situation_service
    from app.services.homeassistant_service import HomeAssistantService as H
    box = {"weather": {}, "car": "60", "cfg": CFG}

    def radiation():
        out, t = {}, (NOW - timedelta(days=31)).replace(hour=0, minute=0)
        while t < NOW + timedelta(days=5):
            out[t.astimezone(timezone.utc)] = _sun(t.hour) * (box["weather"].get((t.date() - NOW.date()).days, 1.0) if t.date() >= NOW.date() else 1.0)
            t += timedelta(hours=1)
        return out

    def history(cfg):
        past = {t: v for t, v in radiation().items() if t < NOW}
        return {"pv": {t: v * 0.01 for t, v in past.items()}, "grid": {t: v * 0.01 - 0.5 for t, v in past.items()}, "batt": {}}
    monkeypatch.setattr(fc, "radiation", radiation)
    monkeypatch.setattr(fc, "history", history)
    monkeypatch.setattr(equipment, "config", lambda: box["cfg"])
    monkeypatch.setattr(situation_service, "now_local", lambda: NOW)
    monkeypatch.setattr(H, "get_state", lambda self, e: {"state": box["car"]})
    fc._tried["score"] = -1e9
    return box


def tips(now=NOW):
    return {t["id"]: t for t in fc.report(CFG, now)["solar"]["tips"]}


def test_learns_the_house_and_predicts(house):
    model = fc.learn(fc.history(CFG), fc.radiation(), NOW.date(), TZ)
    assert 0.0095 < model["factor"][13] < 0.0105 and model["house"][3] == pytest.approx(0.5)
    d = fc.report(CFG, NOW)["solar"]
    assert [x["name"] for x in d["days"]] == ["Heute", "Morgen", "Übermorgen", "Freitag"] and d["days"][1]["kwh"] == pytest.approx(56, abs=2) and d["days"][1]["level"] == "good"


def test_best_window_is_soon_and_in_the_sun(house):
    wash = tips()["wash"]
    assert wash["level"] == "good" and wash["when"].startswith("heute zwischen") and wash["saved"] == pytest.approx(0.22, abs=0.03)
    house["weather"] = {0: 0.02}
    assert tips()["wash"]["when"].startswith("morgen zwischen")
    house["weather"] = {0: 0.02, 1: 0.02, 2: 0.02, 3: 0.02}
    none = tips()["wash"]
    assert none["level"] == "none" and none["when"] == "" and "reicht die Sonne dafür nicht" in none["text"] and none["saved"] == 0


def test_same_answer_is_one_card(house):
    house["weather"] = {0: 0.02, 1: 0.02, 2: 0.02, 3: 0.02}
    cards = fc.report(CFG, NOW)["solar"]["cards"]
    assert len(cards) == 1 and cards[0]["name"] == "Zoe, Waschmaschine, Trockner und Geschirrspüler" and "Freitag" in cards[0]["text"]
    assert [d["name"] for d in fc.report(CFG, NOW.replace(hour=22))["solar"]["days"]][0] == "Morgen"


def test_car_need_and_full_car(house):
    car = tips()["car"]
    assert car["name"] == "Zoe" and "10 Kilowattstunden" in car["text"] and car["level"] == "good"
    house["car"] = "82"
    assert tips()["car"]["level"] == "full"
    house["car"] = "unavailable"
    assert "car" not in tips()


def test_too_little_history_or_no_forecast(house, monkeypatch):
    monkeypatch.setattr(fc, "history", lambda cfg: {"pv": {NOW - timedelta(days=1): 1.0}, "grid": {}, "batt": {}})
    assert "lerne" in fc.report(CFG, NOW)["solar"]["missing"]
    monkeypatch.setattr(fc, "radiation", lambda: None)
    assert "nicht erreichbar" in fc.report(CFG, NOW)["solar"]["missing"]


@pytest.mark.parametrize("text,what", [("Wann soll ich das Auto laden?", "car"), ("Wann lade ich die Zoe am besten?", "car"), ("Wann ist der beste Zeitpunkt für die Waschmaschine?", "wash"), ("Wann kann ich Wäsche waschen?", "wash"),
                                       ("Wann soll ich den Trockner anmachen?", "dryer"), ("Wann sollte die Spülmaschine laufen, am besten?", "dish"), ("Wann soll ich tanken?", "fuel"), ("Solarprognose", "solar"), ("Lohnt es sich jetzt zu tanken?", "fuel"), ("Soll ich heute noch tanken?", "fuel"), ("Wie teuer ist der Diesel?", None),
                                       ("Wie viel macht die Solaranlage morgen?", "solar"), ("Wann soll ich mein Auto waschen?", None), ("Wann hat die Zoe zuletzt geladen?", None), ("Wann ist die Waschmaschine fertig?", "wash"),
                                       ("Erinnere mich morgen an die Solaranlage", None), ("Wann soll ich mein Handy laden?", None), ("Sag Bescheid, wenn der Trockner fertig ist", None), ("Wie wird das Wetter morgen?", None)])
def test_questions(text, what):
    if text == "Wann ist die Waschmaschine fertig?":
        what = None
    assert fc.wanted(text, ["Zoe"]) == what


def test_spoken(house):
    assert fc.handle("Wann soll ich die Waschmaschine anmachen?").startswith("Die Waschmaschine: Am besten heute zwischen")
    assert "Morgen erwarte ich etwa 5" in fc.handle("Wie viel macht die Solaranlage morgen?")
    assert fc.handle("Solarprognose").startswith("Erwartete Kilowattstunden: heute noch")


def test_only_plus(house, free_tier):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import app_info
    d = fc.report(CFG, NOW)
    assert set(d) == {"licensed", "message"}
    assert app_info.view("forecast", "Alex", {}, cloud=True) == d and TestClient(app).get("/plus/forecast").status_code == 403
    assert "Erika Plus" in fc.handle("Wann soll ich das Auto laden?") and fc.handle("Wann soll ich tanken?") is None and fc.morning_line(CFG, NOW) is None


def test_house_without_solar(house):
    house["cfg"] = {}
    assert fc.report({}, NOW) == {"licensed": True, "solar": None, "fuel": [], "empty": True}
    assert fc.handle("Wann soll ich die Waschmaschine anmachen?") is None


def test_morning_line_only_when_worth_it(house):
    house["car"] = "82"
    assert fc.morning_line(CFG, NOW).startswith("Heute zwischen") and "Waschmaschine" in fc.morning_line(CFG, NOW)
    house["car"] = "60"
    assert "für die Zoe" in fc.morning_line(CFG, NOW)
    house["weather"] = {0: 0.02}
    assert fc.morning_line(CFG, NOW) is None and fc.morning_line({**CFG, "plus": {"forecast_morning": False}}, NOW) is None


def test_now_answer_fits_the_forecast(house, monkeypatch):
    """„Warte auf Sonne“ passte nicht dazu, dass bis Freitag keine kommt."""
    from importlib import import_module
    from types import SimpleNamespace
    from app.services.integration_config_service import IntegrationConfigService as I
    skill = import_module("app.skills.063_power_advice")
    monkeypatch.setattr(I, "get_config", lambda self: CFG)
    monkeypatch.setattr(import_module("app.modules.pv.router"), "get_pv_state", lambda: {"state": {"power": {"value": 0}, "grid": {"value": -900}}})
    ask = lambda: skill._handle(SimpleNamespace(message="Soll ich das Auto jetzt laden?", person_name=None))[0]  # noqa: E731
    assert "Besser heute zwischen" in ask() and "warte auf Sonne" not in ask()
    house["weather"] = {0: 0.02, 1: 0.02, 2: 0.02, 3: 0.02}
    assert "du musst also nicht warten" in ask()
    monkeypatch.setattr("app.services.premium.has", lambda f: False)
    assert "Freitag" not in ask() and "Besser" not in ask()


def test_keeps_score(house, monkeypatch):
    monkeypatch.setattr("app.modules.pv.today.today_energy", lambda cfg: {"pv_kwh": 50.0})
    for i in range(7):
        fc._tried["score"] = -1e9
        monkeypatch.setattr(fc, "solar", lambda cfg, now: {"days": [{"date": (now.date() + timedelta(days=1)).isoformat(), "kwh": 54.0}]})
        fc.keep_score(CFG, NOW.replace(hour=21) + timedelta(days=i))
    assert fc.accuracy() == {"days": 6, "off": 4.0, "text": "In den letzten 6 Tagen lag die Prognose im Schnitt 4,0 Kilowattstunden daneben."}


# ── Tanken ──────────────────────────────────────────────────────────────

def _days(n: int) -> dict[date, dict[int, float]]:
    """Mittags springt der Preis um 25 Cent hoch und fällt bis zum nächsten Vormittag."""
    row = {h: 1.80 for h in range(0, 12)} | {h: 2.05 - (h - 12) * 0.02 for h in range(12, 24)}
    return {NOW.date() - timedelta(days=i + 1): row for i in range(n)}


def ask(hour, price, n=30):
    return fh.advise("Diesel", "Tanke", price, _days(n), NOW.replace(hour=hour))


def test_fuel_waits_after_the_jump_and_not_before():
    late = ask(13, 2.03)
    assert late["level"] == "wait" and late["when"] == "morgen vor 12 Uhr" and "Cent günstiger" in late["text"] and "vorläufig" not in late["text"]
    early = ask(9, 1.80)
    assert early["level"] == "now" and "Um 12 Uhr springt der Preis meist um etwa 25 Cent hoch" in early["text"]


def test_fuel_says_when_it_is_still_learning():
    assert ask(13, 2.03, 3)["level"] == "learning" and "3 von 5 Tagen" in ask(13, 2.03, 3)["text"]
    assert "vorläufig" in ask(13, 2.03, 8)["text"]


def test_flat_prices_give_no_advice_to_wait():
    flat = {NOW.date() - timedelta(days=i + 1): dict.fromkeys(range(24), 1.9) for i in range(30)}
    assert fh.advise("Diesel", "", 1.9, flat, NOW)["level"] == "now" and fh.benefit(flat) == 0


def test_collects_changes_once(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    from app.services import equipment
    monkeypatch.setattr(equipment, "fuel", lambda cfg: True)
    monkeypatch.setattr(fh, "_cards", lambda cfg: [{"primary": {"entity_id": "sensor.diesel"}, "alternatives": []}])
    now = datetime(2026, 7, 14, 12, 0, tzinfo=timezone.utc)
    rows = [{"state": "1.799", "last_changed": (now - timedelta(days=3)).isoformat()}, {"state": "unavailable", "last_changed": (now - timedelta(days=2)).isoformat()}, {"state": "2.049", "last_changed": (now - timedelta(hours=5)).isoformat()}]
    monkeypatch.setattr(P, "get_history", lambda self, e, a, b, chunk_hours=2: rows)
    assert fh.collect({}, now, force=True) == 2 and fh.collect({}, now, force=True) == 0
    assert fh._series("sensor.diesel")[1] == [1.799, 2.049]
    assert set(fh.full_days("sensor.diesel", now.date(), timezone.utc)) == set()        # Tage ohne eine Änderung zählen nicht


@pytest.fixture()
def machines(house, monkeypatch):
    from app.modules.plugs import service
    box = [{"id": "sensor.wasch", "name": "Waschmaschine Keller", "size": (0.62, 2)}, {"id": "sensor.druck", "name": "3D-Drucker", "size": (1.4, 14)}, {"id": "sensor.ofen", "name": "Backofen", "size": None}]
    monkeypatch.setattr(service, "machines", lambda cfg: box)
    return box


def test_view_lists_only_what_is_set_up(machines):
    cards = {c["name"]: c for c in fc.report(CFG, NOW)["solar"]["cards"]}
    assert set(cards) == {"Zoe", "Waschmaschine Keller", "3D-Drucker", "Backofen"}
    assert "Ein Lauf braucht bei euch etwa 0,62 Kilowattstunden" in cards["Waschmaschine Keller"]["text"] and "Ein Lauf" not in cards["Backofen"]["text"]
    assert cards["Waschmaschine Keller"]["saved"] == pytest.approx(0.14, abs=0.02)


def test_voice_knows_own_and_usual_machines(machines, house):
    assert fc.handle("Wann soll ich die Waschmaschine anmachen?").startswith("Die Waschmaschine Keller: Am besten heute")
    assert fc.handle("Wann soll ich den 3D-Drucker starten?").startswith("Den 3D-Drucker: Am besten heute")
    assert fc.handle("Wann soll ich den Backofen anmachen?").startswith("Den Backofen: ")
    assert fc.handle("Wann soll ich den Trockner anmachen?").startswith("Den Trockner: ")         # nicht eingerichtet, trotzdem eine Antwort
    assert fc.handle("Wann soll ich den Toaster anmachen?") is None
    house["car"] = "82"
    assert "Waschmaschine Keller" in fc.morning_line(CFG, NOW)


def test_home_assistant_trouble_falls_back_to_the_usual_three(house, monkeypatch):
    from app.modules.plugs import service

    def broken(cfg):
        raise OSError("weg")
    monkeypatch.setattr(service, "machines", broken)
    assert {c["name"] for c in fc.report(CFG, NOW)["solar"]["cards"]} == {"Zoe", "Waschmaschine", "Trockner", "Geschirrspüler"}
