"""Warmweiß, wie es der Haushalt je Lampe eingestellt hat"""
from __future__ import annotations

from importlib import import_module

import pytest

from app.modules.lights import warm as W
from app.modules.lights.service import LightService
from app.search.providers.homeassistant import HomeAssistantProvider
from app.skills.base import SkillContext

S = import_module("app.skills.033_light_warm")


class Core:
    def _set_lights_display_intent(self):
        pass


def state(eid, name, on=True, bri=254, modes=("brightness",), **more):
    return {"entity_id": eid, "state": "on" if on else "off", "attributes": {"friendly_name": name, "supported_color_modes": list(modes), "brightness": bri if on else None,
                                                                               "color_mode": more.pop("mode", modes[0]) if on else None, **more}}


@pytest.fixture
def home(temp_db, monkeypatch):
    box = {"states": [state("light.stehlampe_2", "Stehlampe", entity_id=["light.stehlampe"]), state("light.stehlampe", "Stehlampe "),
                      state("light.flur", "Flur", bri=128, modes=("color_temp", "xy"), mode="color_temp", color_temp_kelvin=2400), state("light.keller", "Keller", on=False)], "sent": []}
    monkeypatch.setattr(HomeAssistantProvider, "_get", lambda self, path, *a, **k: box["states"])
    monkeypatch.setattr(HomeAssistantProvider, "call_service", lambda self, d, s, data: box["sent"].append((s, data)) or True)
    monkeypatch.setattr(W, "publish", lambda: box.__setitem__("told", box.get("told", 0) + 1))
    return box


def say(text):
    return S.SKILL.handle(SkillContext(message=text, captured=text, person_name="Tobias", core=Core(), client_id=None))[0]


def warm_of(eid):
    return next(x for x in HomeAssistantProvider().get_lights() if x["entity_id"] == eid)["warm"]


def test_remember_then_button_and_voice(home):
    assert "warm" not in next(x for x in HomeAssistantProvider().get_lights() if x["entity_id"] == "light.stehlampe_2")      # kann nur eine Lichtfarbe: kein Knopf
    assert "100 Prozent" in say("Merk dir die Stehlampe so als Warmweiß")
    assert set(W.saved()) == {"light.stehlampe_2", "light.stehlampe"}
    home["states"][0] = state("light.stehlampe_2", "Stehlampe", bri=60, entity_id=["light.stehlampe"])
    LightService().control_light({"entity_id": "light.stehlampe_2", "service": "turn_on", "warm": "set"})
    assert say("Stell die Stehlampe auf warmweiß") == "Licht Stehlampe auf warmweiß, 100%."
    assert home["sent"] == [("turn_on", {"entity_id": "light.stehlampe_2", "brightness_pct": 100})] * 2


@pytest.mark.parametrize("text", ["Stehlampe warmweiß", "Mach die Stehlampe warm weiß", "Kannst du die Stehlampe auf warmweiß stellen?", "Ich möchte die Stehlampe in warmweiß", "Schalte die Stehlampe warmweiß an",
                                  "Erika, mach bitte die Stehlampe wieder warmweiß", "Stehlampe auf warmes Weiß", "Licht Stehlampe warmweiss"])
def test_many_ways_to_say_it(home, text):
    W.keep("light.stehlampe_2")
    assert say(text) == "Licht Stehlampe auf warmweiß, 100%.", text


def test_brightness_said_wins_and_color_is_kept(home):
    say("Speicher die Einstellung vom Flur als Warmweiß")
    assert W.saved()["light.flur"] == {"brightness_pct": 50, "color_temp_kelvin": 2400}
    assert say("Flur warmweiß mit 20 Prozent") == "Licht Flur auf warmweiß, 20%."
    assert home["sent"][-1][1] == {"entity_id": "light.flur", "brightness_pct": 20, "color_temp_kelvin": 2400}


def test_without_own_setting_as_before(home):
    say("Mach den Flur warmweiß")
    assert home["sent"] == [("turn_on", {"entity_id": "light.flur", "color_temp_kelvin": 2700})]


def test_button_for_every_lamp_that_can_change_its_color(home):
    assert warm_of("light.flur") == {"saved": False, "active": False, "brightness_pct": None}
    LightService().control_light({"entity_id": "light.flur", "service": "turn_on", "warm": "set"})
    assert home["sent"] == [("turn_on", {"entity_id": "light.flur", "color_temp_kelvin": 2700})]
    home["states"][2] = state("light.flur", "Flur", bri=20, modes=("color_temp", "xy"), mode="color_temp", color_temp_kelvin=2702)
    assert warm_of("light.flur")["active"]


def test_lamp_that_mixes_warm_white_from_colors(home):
    home["states"][2] = state("light.flur", "Flur", modes=("hs",), rgb_color=(255, 173, 89))
    assert warm_of("light.flur")["active"]
    home["states"][2] = state("light.flur", "Flur", modes=("hs",), rgb_color=(255, 0, 0))
    assert not warm_of("light.flur")["active"]


def test_all_lights_do_not_take_over_one_lamp(home):
    W.keep("light.stehlampe_2")
    HomeAssistantProvider().execute_light_command("alle Lichter warmweiß an")
    assert all("brightness_pct" not in d for _, d in home["sent"])


def test_off_lamp_forget_and_wrong_entity(home):
    assert "gerade aus" in say("Merk dir den Keller so als Warmweiß")
    W.keep("light.stehlampe_2")
    assert "vergessen" in say("Vergiss das Warmweiß der Stehlampe") and W.saved() == {}
    with pytest.raises(ValueError):
        LightService().control_light({"entity_id": "light.stehlampe_2", "service": "turn_on", "warm": "set"})
    with pytest.raises(ValueError):
        LightService().control_light({"entity_id": "switch.radio", "service": "turn_on", "warm": "keep"})


@pytest.mark.parametrize("text", ["Ist die Stehlampe warmweiß?", "Mach die Stehlampe um 20 Uhr warmweiß", "Wenn es dunkel wird, mach die Stehlampe warmweiß", "Was ist warmweiß?", "Mach die Stehlampe nicht warmweiß",
                                  "Mach die Stehlampe an", "Warmweiß ist schön"])
def test_other_sentences(home, text):
    assert say(text) is None and not home["sent"]
