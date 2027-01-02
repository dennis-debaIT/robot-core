"""Lampen blinken lassen, sofort oder wenn das Auto einen Akkustand erreicht"""
from datetime import timedelta
from importlib import import_module

import pytest

from app.modules.lights import blink as B
from app.modules.watches import routine as RT, service as ws
from app.search.providers.homeassistant import HomeAssistantProvider as H
from app.skills.base import SkillContext
from tests.test_routines import NOW, house  # noqa: F401

D = import_module("app.skills.033_light_blink")
LAMP = {"name": "Stehlampe", "entity_id": "light.steh", "is_group": True, "state": "on", "brightness_pct": 40, "supports_brightness": True}
RUN = ws._run_action


@pytest.fixture
def home(house, monkeypatch):  # noqa: F811
    from app.services.homeassistant_service import HomeAssistantService
    house.level, house.sent = "64", []
    monkeypatch.setattr(H, "get_lights", lambda self: [dict(LAMP), {"name": "Flur", "entity_id": "light.flur", "is_group": True, "state": "off", "supports_brightness": True},
                                                       {"name": "Lichterkette", "entity_id": "switch.kette", "is_group": False, "state": "off"}])
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: house.sent.append((s, data)) or True)
    monkeypatch.setattr(HomeAssistantService, "get_state", lambda self, e: {"state": house.level} if e == "sensor.kombi_akku" else None)
    monkeypatch.setattr(B, "PAUSE_S", 0)
    return house


def now_(home, text):
    return D._handle(SkillContext(message=text, captured=text, person_name="Tobias", core=home.core))[0]


def test_lamp_is_as_before_afterwards(home):
    assert B.run(["light.steh"], 3, wait=True)
    assert [s for s, _ in home.sent] == ["turn_off", "turn_on"] * 3 + ["turn_on"] and home.sent[-1][1] == {"entity_id": "light.steh", "brightness_pct": 40}
    home.sent.clear()
    B.run(["light.flur"], 2, wait=True)
    assert [s for s, _ in home.sent] == ["turn_on", "turn_off"] * 2 + ["turn_off"] and not B._busy


@pytest.mark.parametrize("text", [
    "Lass die Stehlampe blinken, wenn das Auto 80 Prozent hat", "Wenn der Akku vom Auto 80 Prozent hat, soll die Stehlampe flackern", "Wenn das Auto bei 80% ist, lass die Stehlampe blinken",
    "Die Stehlampe soll mehrfach an und ausgehen, wenn der Akku vom Auto 80 Prozent hat", "Die Stehlampe soll mehrmals an- und ausgehen wenn das Auto auf 80 Prozent geladen ist",
    "Kann ich auch sagen das die Stehlampe mehrfach an und ausgehen soll wenn der Akku vom Auto 80 Prozent hat?",
    "Sobald der Kombi 80 Prozent erreicht hat, lass die Stehlampe blinken", "Kannst du die Stehlampe blinken lassen, wenn das Auto 80 Prozent Akku hat?", "Lass die Stehlampe 3 mal blinken sobald der Akku vom Kombi über 80 Prozent ist"])
def test_signal_when_the_car_has_enough(home, text):
    assert home.say(text) == "Nur beim nächsten Mal oder jedes Mal?", text
    said = home.say("jedes Mal")
    assert "mindestens 80 Prozent hat, lasse ich Stehlampe blinken" in said, said
    w, = home.rows()
    assert w["params"]["cond"] == [{"type": "car", "op": "ge", "value": 80, "entity_id": "sensor.kombi_akku", "label": "Kombi"}]
    assert w["params"]["action"]["entities"] == ["light.steh"] and w["params"]["action"]["times"] == (3 if "3" in text else 5)
    assert home.tick(NOW + timedelta(minutes=1)) == 0
    home.level = "unavailable"
    assert home.tick(NOW + timedelta(minutes=2)) == 0
    home.level = "80"
    assert home.tick(NOW + timedelta(minutes=3)) == 1 and home.tick(NOW + timedelta(minutes=4)) == 0
    home.level = "50"
    home.tick(NOW + timedelta(minutes=5))
    home.level = "81"
    assert home.tick(NOW + timedelta(minutes=6)) == 1


def test_other_actions_and_low_battery(home):
    home.say("Schalte das Licht im Flur an, wenn das Auto unter 20 Prozent fällt")
    assert "weniger" not in home.say("nur einmal") and home.rows()[0]["params"]["cond"][0]["op"] == "lt"


def test_already_there_waits_for_next_time(home):
    home.level = "90"
    home.say("Lass die Stehlampe blinken, wenn das Auto 80 Prozent hat")
    assert "ab dem nächsten Mal" in home.say("einmal") and home.tick(NOW + timedelta(minutes=1)) == 0


def test_result_sentence(home, monkeypatch):
    monkeypatch.setattr(B, "run", lambda ids, n: True)
    assert RUN({"type": "blink", "object": "Stehlampe", "entities": ["light.steh"]}) == "ich habe Stehlampe blinken lassen"


def test_at_a_time(home):
    assert "20:30" in home.say("Lass die Stehlampe um 20:30 Uhr blinken") or home.rows()


def test_right_now_and_not_for_sockets(home, monkeypatch):
    seen = []
    monkeypatch.setattr(B, "run", lambda ids, n: seen.append((ids, n)) or True)
    assert now_(home, "Lass die Stehlampe blinken") == "Stehlampe blinkt jetzt."
    assert now_(home, "Die Stehlampe soll dreimal an und ausgehen") == "Stehlampe blinkt jetzt."
    assert "Steckdose" in now_(home, "Lass die Lichterkette blinken")
    assert seen == [(["light.steh"], 5), (["light.steh"], 3)]


@pytest.mark.parametrize("text", ["Warum blinkt die Stehlampe?", "Der Blinker vom Auto soll repariert werden", "Die Stehlampe blinkt", "Was soll ich tun, wenn die Lampe flackert?", "Lass das Display blinken"])
def test_other_sentences(home, text):
    assert now_(home, text) is None and home.say(text) is None


def test_no_car(home, monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {"watches": {"enabled": True}, "vehicles": {"items": []}})
    assert home.say("Lass die Stehlampe blinken, wenn das Auto 80 Prozent hat") == "Ein Auto ist bei mir nicht eingerichtet."


def test_tell_me_is_not_a_question(home):
    assert home.core._try_vehicle_query("Sag mir Bescheid, wenn das Auto 80 Prozent hat") is None


def test_the_other_car_has_no_battery(home, monkeypatch):
    from app.modules.vehicles.service import VehicleService
    from app.services import equipment
    monkeypatch.setattr(equipment, "vehicles", lambda cfg: True)
    monkeypatch.setattr(VehicleService, "_vehicle_configs", lambda self, cfg: [{"id": "a", "label": "Golf"}, {"id": "b", "label": "Kombi", "battery_entity": "sensor.kombi_akku"}])
    monkeypatch.setattr(VehicleService, "_read_entity", lambda self, e: {"state": "64"})
    said = import_module("app.skills.107_tell_me_when").car_watch("das Auto 80 Prozent hat", {}, "Tobias")
    assert "Kombi bei 80 Prozent" in said
