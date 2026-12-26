"""Licht und Saugroboter im Alltag: Ausnahmen, Mengen, Uhrzeiten in Worten und Fragen, die nichts schalten dürfen (26.12.2026)."""
import pytest

from tests.test_floors import DOWN, UP, house, _light  # noqa: F401 — Haus mit zwei Etagen
from tests.test_households import home  # noqa: F401


@pytest.fixture
def h(house, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    house.sent = []
    monkeypatch.setattr(P, "call_service", lambda self, d, s, data: house.sent.append((s, {k: v for k, v in data.items()})) or True)
    return house


def say(h, text):
    from app.skills.base import SkillContext
    return h.core._dispatch_skills(SkillContext(message=text, captured=text, person_name=None, core=h.core))[0]


@pytest.mark.parametrize("text,jobs", [
    ("Saug oben außer im Bad", [(UP, [2, 3])]), ("Saug alles außer oben", [(DOWN, [1, 2])]),
    ("Saug mit Max alles außer Linas Zimmer", [(UP, [1, 2])]), ("Saug oben alles, aber nicht das Bad", [(UP, [2, 3])]),
    ("Saug alles außer der Garage", []), ("Saug heute nicht", []), ("Saug nicht bei Lina", []),
    ("Saug bei Lima", [(UP, [3])]),
])
def test_exceptions_are_left_out(h, text, jobs):
    assert say(h, text) and h.jobs == jobs


def test_exception_survives_the_question_which_robot(h):
    assert "beide" in say(h, "Saug alles außer Linas Zimmer") and h.jobs == []
    say(h, "beide")
    assert sorted(h.jobs) == [(UP, [1, 2]), (DOWN, [1, 2])]


@pytest.mark.parametrize("text", ["Saug das Bad um halb neun", "Saug das Bad übermorgen", "Saug morgen früh das Bad", "Saug das Bad heute Abend"])
def test_later_never_starts_now(h, text):
    assert say(h, text) and h.jobs == []


def test_named_weekday_is_not_now(h):
    from datetime import datetime, timedelta
    day = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")[(datetime.now() + timedelta(days=3)).weekday()]
    assert say(h, f"Saug das Bad am {day}") == "Um wie viel Uhr soll es losgehen?" and h.jobs == []


def test_not_the_other_mode(h):
    say(h, "Saug das Bad, aber nicht wischen")
    assert h.jobs == [(UP, [1])]


def test_not_so_bright_means_darker(h):
    next(s for s in h.states if s["entity_id"] == "light.bad")["attributes"]["brightness"] = 204
    say(h, "Mach das Licht im Bad bitte nicht so hell")
    assert h.sent[0][1] == {"entity_id": "light.bad", "brightness_step_pct": -25}


def test_missing_time_is_asked_and_understood(h):
    assert say(h, "Saug morgen das Bad") == "Um wie viel Uhr soll es losgehen?"
    assert "morgen um 09:00 Uhr fährt Max los" in say(h, "um neun") and h.jobs == []


def test_greeting_is_no_date(h):
    say(h, "Guten Morgen, saug bitte das Bad")
    assert h.jobs == [(UP, [1])]


def test_two_floors_two_modes(h, monkeypatch):
    from app.services.robot_service import RobotService
    got = []
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, b: got.append((b["entity_id"], b["cleaning_mode_option"])) or {"ok": True})
    h.cfg["robots"]["vacuum_configs"][UP]["modes"] = [{"key": "sweeping"}, {"key": "mopping"}]
    say(h, "Saug unten und wisch oben")
    assert got == [(DOWN, "sweeping"), (UP, "mopping")]


@pytest.mark.parametrize("text,data", [
    ("Mach das Licht im Bad auf die Hälfte", {"brightness_pct": 50}), ("Bad Licht auf 40", {"brightness_pct": 40}),
    ("Mach das Licht im Bad ganz hell", {"brightness_pct": 100}), ("Licht im Bad auf zwanzig Prozent", {"brightness_pct": 20}),
    ("Mach das Licht im Bad 10 Prozent dunkler", {"brightness_step_pct": -10}), ("Mach das Bad heller", {"brightness_step_pct": 25}),
    ("Mach das Licht im Bad viel dunkler", {"brightness_step_pct": -50}),
])
def test_amounts(h, text, data):
    next(s for s in h.states if s["entity_id"] == "light.bad")["attributes"]["brightness"] = 204
    say(h, text)
    assert h.sent == [("turn_on", {"entity_id": "light.bad", **data})]


def test_darker_never_switches_off(h):
    next(s for s in h.states if s["entity_id"] == "light.bad")["attributes"]["brightness"] = 51
    assert say(h, "Mach das Licht im Bad dunkler") == "Licht Bad auf 10%." and h.sent[0][1]["brightness_pct"] == 10


def test_white_only_lamp_can_do_warm(h):
    next(s for s in h.states if s["entity_id"] == "light.bad")["attributes"].update(supported_color_modes=["color_temp"], min_color_temp_kelvin=2900)
    assert "warmweiß" in say(h, "Mach das Licht im Bad warmweiß") and h.sent[0][1]["color_temp_kelvin"] == 2900
    h.sent.clear()
    assert "nur eine Lichtfarbe" in say(h, "Mach das Licht in der Küche kaltweiß") and h.sent == []


@pytest.mark.parametrize("text", ["Seit wann ist das Licht im Bad an?", "Wer hat das Licht im Bad angemacht?", "Wie lange war heute das Licht im Bad an?",
                                  "Wie hell ist das Licht im Bad?", "Wie viele Lichter sind an?", "Welche Farbe hat das Licht im Bad?", "Warum ist das Licht im Bad an?"])
def test_questions_never_switch(h, text):
    say(h, text)
    assert h.sent == []


@pytest.mark.parametrize("text", ["Licht im Bad morgen früh an", "Mach das Licht im Bad heute Abend aus", "Licht im Bad um 23:59 Uhr auf 20 Prozent"])
def test_light_later_never_now(h, text):
    assert say(h, text) and h.sent == []


def test_good_night_still_switches_now(h):
    say(h, "Gute Nacht, mach das Licht im Bad aus")
    assert [s for s, _ in h.sent] == ["turn_off"]


def test_unknown_place_is_said(h):
    assert say(h, "Mach das Licht im Keller an").startswith("Im Keller kenne ich kein Licht") and h.sent == []
    say(h, "Mach das Licht bei Lima aus")
    assert h.sent == [("turn_off", {"entity_id": "light.lina"})]


def test_robot_tells_room_water_and_parts(h):
    next(s for s in h.states if s["entity_id"] == UP)["state"] = "cleaning"
    h.states += [{"entity_id": "sensor.max_current_room", "state": "Bad", "attributes": {}},
                 {"entity_id": "sensor.max_low_water_warning", "state": "no_water_left", "attributes": {}},
                 {"entity_id": "sensor.max_main_brush_left", "state": "40", "attributes": {"unit_of_measurement": "%"}}]
    assert say(h, "Welchen Raum macht Max gerade?") == "Max macht gerade das Bad."
    assert say(h, "Muss ich Wasser nachfüllen?") == "Max hat kein Wasser mehr."
    assert "Hauptbürste noch 40 %" in say(h, "Wie lange halten die Bürsten noch?")
    assert "Willi" in say(h, "Warum fährt Willi nicht?")
    assert say(h, "Ist genug Wasser im Pool?") is None
