"""„und nun bitte wieder auf die Einstellung wie es vorher war“ (26.12.2026): Das Modell behauptete es nur."""
from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace

import pytest

from app.search.providers.homeassistant import HomeAssistantProvider as H
from app.services import light_memory as M

never = import_module("app.skills.004_never_mind")
light = import_module("app.skills.034_light_followup")


def _lamp(eid, name, state="on", pct=0, **more):
    return {"entity_id": eid, "name": name, "state": state, "brightness_pct": pct, "is_group": False, "members": [], "supports_brightness": True, "supports_color": True, "supports_color_temp": True, "color_mode": None, "rgb_color": None, "color_temp_kelvin": None, **more}


@pytest.fixture
def lamps(temp_db, monkeypatch):
    M._last.update(at=0.0, lights=[])
    box = SimpleNamespace(rows=[_lamp("light.flur", "Flur", pct=2), _lamp("light.wohnzimmer", "Wohnzimmer", "off")], calls=[], ok=True, said="")

    def call(self, domain, service, data):
        box.calls.append((service, data))
        if box.ok:
            row = next(r for r in box.rows if r["entity_id"] == data["entity_id"])
            row["state"] = "on" if service == "turn_on" else "off"
            row["brightness_pct"] = data.get("brightness_pct", row["brightness_pct"])
        return box.ok
    monkeypatch.setattr(H, "get_lights", lambda self: [dict(r) for r in box.rows])
    monkeypatch.setattr(H, "call_service", call)
    monkeypatch.setattr(never, "last_reply", lambda p: box.said)
    yield box
    M._last.update(at=0.0, lights=[])


def _say(box, text):
    ctx = SimpleNamespace(message=text, captured=text, person_name="Alex", core=None, client_id=None)
    said = light._handle(ctx)[0]
    box.said = said or box.said
    return said


def test_back_to_two_percent(lamps):
    lamps.said = H().execute_light_command("Licht im Flur bitte 100%")
    assert lamps.said == "Licht Flur auf 100%." and lamps.rows[0]["brightness_pct"] == 100
    assert _say(lamps, "und nun bitte wieder auf die Einstellung wie es vorher war") == "Licht Flur auf 2%."
    assert lamps.rows[0]["brightness_pct"] == 2
    assert _say(lamps, "doch wieder wie eben") == "Licht Flur auf 100%."          # und wieder zurück


def test_off_again_two_rooms_and_one_room(lamps):
    lamps.said = H().execute_light_command("Mach das Licht im Flur und im Wohnzimmer auf 50%")
    assert _say(lamps, "nur im Flur wieder wie vorher") == "Licht Flur auf 2%." and lamps.rows[1]["state"] == "on"
    lamps.said = H().execute_light_command("Licht Wohnzimmer aus")
    lamps.said = H().execute_light_command("Licht Wohnzimmer an")
    assert _say(lamps, "zurück") == "Licht Wohnzimmer aus."


def test_steps_go_back_to_the_start(lamps):
    lamps.rows[0]["brightness_pct"] = 60
    for _ in range(2):
        lamps.said = H().execute_light_command("Licht Flur dunkler an")
        lamps.rows[0]["brightness_pct"] -= 15
    _say(lamps, "wie vorher bitte")
    assert lamps.rows[0]["brightness_pct"] == 60


def test_group_members_and_colour(lamps):
    lamps.rows = [_lamp("light.alle", "Esszimmer", pct=40, is_group=True, members=["light.a", "light.b"]), _lamp("light.a", "A", pct=40, color_mode="color_temp", color_temp_kelvin=2700), _lamp("light.b", "B", "off")]
    lamps.said = H().execute_light_command("Licht Esszimmer aus")
    lamps.calls.clear()
    assert _say(lamps, "stell es wieder wie vorher") == "Licht Esszimmer wie vorher."
    assert lamps.calls == [("turn_on", {"entity_id": "light.a", "brightness_pct": 40, "color_temp_kelvin": 2700}), ("turn_off", {"entity_id": "light.b"})]


def test_honest_when_unknown_or_failed(lamps):
    lamps.said = "Licht Flur auf 100%."
    assert "nicht mehr" in _say(lamps, "wieder wie vorher")
    lamps.said = H().execute_light_command("Licht Flur auf 100%")
    lamps.ok = False
    assert "nicht geklappt" in _say(lamps, "wieder wie vorher")


def test_never_mind_after_a_light(lamps):
    said = H().execute_light_command("Licht Flur auf 100%")
    assert never.undo(said, "Alex") == "Licht Flur auf 2%."


@pytest.mark.parametrize("text,yes", [("mach es wie vorher", True), ("Die alte Einstellung bitte", True), ("und jetzt zurück", True), ("stell den Timer wie vorher", False), ("Wie war es vorher?", False), ("nicht wie vorher", False), ("Wir waren vorher im Garten", False), ("Fahr zurück", False), ("wie eben gesagt, das Radio lauter", False)])
def test_wants_back(text, yes):
    assert M.wants_back(text) is yes


def test_other_topics_stay_out(lamps):
    lamps.said = "Ich spiele N-JOY."
    assert _say(lamps, "wieder wie vorher") is None
