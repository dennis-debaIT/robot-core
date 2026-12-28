"""Dritter Probelauf vom 28.12.2026: halbe Antworten, Laden „erst heute Nacht“, neue Aufgabe."""
from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

from app.brain import no_llm
from app.integrations.robot_core import RobotCore
from app.services.rephrase import smooth
from app.skills.base import SkillContext


def _skill(name):
    return importlib.import_module(f"app.skills.{name}")


class Core:
    """Beantwortet nur, was in ``known`` steht."""
    def __init__(self, **known):
        self.known, self.asked = known, []

    def _dispatch_skills(self, ctx):
        self.asked.append(ctx.message)
        return next((v for k, v in self.known.items() if k in ctx.message.lower()), None), "", None

    def _try_template_search(self, text, person):
        return None, None


def _two(core, text):
    return _skill("003_two_commands").two_questions(SkillContext(message=text, captured=text, person_name="Lina", core=core))


def test_both_halves_are_answered():
    core = Core(steht="Morgen: Musikschule.", wetter="Morgen 20 Grad.")
    assert _two(core, "Was steht morgen an und wie wird das Wetter?") == "Morgen: Musikschule. Morgen 20 Grad."
    assert core.asked == ["Was steht morgen an?", "Wie wird das Wetter morgen?"]


def test_unknown_half_keeps_the_sentence_whole():
    core = Core(steht="Morgen: Musikschule.")
    assert _two(core, "Was steht morgen an und wie alt ist der Papst?") is None
    for text in ("Wann kommt Lina und wie lange bleibt sie?", "Wie viele Äpfel und Birnen haben wir?", "Mach das Licht an und spiel Radio", "Wie ist das Wetter und wann ist es am wärmsten, wenn die Sonne scheint?"):
        assert _two(Core(steht="x", wie="x", wann="x"), text) is None, text


@pytest.mark.parametrize("said,meant", [
    ("Was muss diese Woche geputzt werden?", "Welche Aufgaben sind diese Woche dran?"),
    ("Wer hat mir geschrieben?", "Habe ich neue Nachrichten?"),
    ("Hat jemand eine Nachricht hinterlassen?", "Habe ich neue Nachrichten?"),
    ("Wer hat am Samstag gewonnen?", "Wie sind die Spiele am Samstag ausgegangen?"),
    ("Lade nur mit Sonnenstrom", "Lade das Auto nur bei Sonne"),
    ("Lade den Zoe mit Sonnenstrom", "Lade den Zoe nur bei Sonne"),
    ("Mach das Auto bis morgen früh um 7 voll", "Lade das Auto"),
    ("Wie viel Kilometer hat der Kombi?", "Wie viele Kilometer ist der Kombi gelaufen?"),
    ("Wie viele Kilometer hat der Kombi noch?", "Wie viele Kilometer hat der Kombi noch?"),
    ("Schreib Tobias, ich komme später", "Schick Tobias eine Nachricht: Ich komme später"),
    ("Schreib Butter, Milch und Eier auf die Einkaufsliste", "Schreib Butter, Milch und Eier auf die Einkaufsliste"),
    ("Lade das Auto bis 80 Prozent", "Lade das Auto bis 80 Prozent"),
    ("Lade das Auto morgen um 7 Uhr", "Lade das Auto morgen um 7 Uhr"),
])
def test_same_meaning(said, meant):
    assert smooth(said) == meant


def test_stop_charging_words():
    rx = RobotCore._VEHICLE_STOP_PATTERN
    assert rx.search("lade das auto nicht mehr") and rx.search("lade das auto nicht weiter")
    assert not rx.search("lade das auto nicht über 80 prozent") and not rx.search("lade das auto")


def test_new_chore_is_not_a_robot_job():
    ctx = SimpleNamespace(message="Neue Aufgabe: Fenster putzen alle vier Wochen", captured="", person_name="Lina", core=None)
    assert _skill("029_later_and_regular")._handle(ctx) == (None, None)
    rx = _skill("155_chores")._NEW_TASK
    assert rx.search("neue aufgabe: fenster putzen") and rx.search("lege die aufgabe fenster putzen an") and not rx.search("welche aufgaben sind dran?")


def test_where_is_someone(monkeypatch):
    P = _skill("016_presence")
    monkeypatch.setattr(P, "people", lambda: {"jonas": False, "lina": True})
    ask = lambda t: P._handle(SimpleNamespace(message=t, person_name=None, core=SimpleNamespace(_person_names=lambda: ["Jonas", "Lina", "Max"])))[0]  # noqa: E731
    assert ask("Wo ist Jonas?") == "Jonas ist gerade unterwegs. Wo genau, weiß ich nicht."
    assert ask("Wo ist Lina?") == "Lina ist zu Hause." and ask("Ist Lina zu Hause?") == "Ja, Lina ist zu Hause."
    assert ask("Wo ist Berlin?") is None


def test_small_ones():
    assert _skill("036_voice_volume")._handle(SimpleNamespace(message="Sprich langsamer"))[0].startswith("Wie schnell ich spreche")
    assert _skill("036_voice_volume")._handle(SimpleNamespace(message="Der Mäher fährt schneller"))[0] is None
    assert "Weich nach" in _skill("054_everyday").measure("Wie lange müssen Eier kochen?")
    assert _skill("054_everyday").measure("Wie viel ml hat eine Tasse?").startswith("Als Maß")
    assert _skill("054_everyday").measure("Wie viele Gramm sind eine Tasse Mehl?") is None      # beantwortet cups()
    assert no_llm.weather("Lade nur mit Sonnenstrom") is None and no_llm.weather("Mir ist kalt") is None
    assert no_llm.smalltalk("Mir ist kalt")
