"""„Merk dir, dass ich …“ gehört ins Profil. Bis zum 30.12. wurde eine Notiz daraus, und „Was weißt du über mich?“ kannte sie nicht."""
from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace

import pytest

from app.memory import told

note = import_module("app.skills.120_note")


@pytest.fixture
def core(temp_db):
    from app.integrations.robot_core import RobotCore
    c = RobotCore()
    for name in ("Tobias", "Martina"):
        c.profile.ensure_person(name)
    c.say = lambda text, person="Tobias": note._handle(SimpleNamespace(message=text, captured=text, person_name=person, core=c, client_id=None))[0]
    c.about = lambda whom="mich", person="Tobias": c._try_answer_person_knowledge_question(f"Was weißt du über {whom}?", person)
    c.facts = lambda person="Tobias": [(f["trait_type"], f["value"]) for f in c.profile.get_person(person)["facts"]]
    return c


def _notes():
    from app.services.note_service import NoteService
    return NoteService().list_notes(person_id=None) or []


@pytest.mark.parametrize("text,trait,value", [
    ("Merk dir, dass ich gern Kaffee mit Hafermilch trinke", "preference", "Kaffee mit Hafermilch"),
    ("Merk dir dass ich keine Oliven mag", "dislike", "Oliven"),
    ("Bitte merk dir: Ich mag Lasagne", "preference", "Lasagne"),
    ("Erika, merke dir bitte, dass ich als Tischler arbeite", "occupation", "Tischler"),
    ("Kannst du dir merken, dass ich gern früh aufstehe", "personal", "Ich stehe gern früh auf"),
    ("Merk dir, dass meine Schuhgröße 43 ist", "personal", "Meine Schuhgröße ist 43"),
    ("Merk dir, ich bin Linkshänder", "personal", "Ich bin Linkshänder"),
])
def test_goes_into_the_profile(core, text, trait, value):
    said = core.say(text)
    assert said.startswith("Gemerkt: „") and core.facts() == [(trait, value)] and not _notes()
    assert value.split()[-1] in core.about()


@pytest.mark.parametrize("text", [
    "Merk dir, dass ich morgen zum Zahnarzt muss", "Merk dir, dass ich den Schlüssel unter die Matte gelegt habe", "Merk dir, dass meine PIN 4711 ist", "Merk dir, dass mein WLAN-Schlüssel Sonnenblume heißt",
    "Merk dir, dass ich am 3. Mai Urlaub habe", "Merk dir, dass der Monteur am Freitag kommt", "Merk dir, dass wir Milch brauchen", "Merk dir, dass ich um 8 Uhr losfahre",
    "Merk dir, ob ich zu Hause bin", "Merk dir das", "Merk dir, dass mein Auto auf Parkdeck 3 steht"])
def test_everything_else_stays_as_it_was(core, text):
    assert told.parse(text) is None
    core.say(text)
    assert core.facts() == []


def test_without_a_person_it_is_a_note(core):
    assert core.say("Merk dir, dass ich gern früh aufstehe", None).startswith("Notiert") and len(_notes()) == 1


def test_only_the_person_hears_the_own_words(core):
    core.say("Merk dir, dass ich gern früh aufstehe")
    core.say("Merk dir, ich bin Linkshänder")
    assert core.about() == "Du hast mir gesagt: „Ich bin Linkshänder.“ und „Ich stehe gern früh auf.“"
    assert "Linkshänder" not in core.about("Tobias", "Martina")
    assert any("Linkshänder" in line for line in core._profile_facts_for_prompt("Tobias"))
    from app.services import person_memory_view
    assert {p["label"] for p in person_memory_view.view("Tobias")["profile"]} == {"Selbst gesagt"}


def test_forget(core):
    core.say("Merk dir, dass ich gern früh aufstehe")
    core.say("Merk dir, dass ich gern Kaffee mit Hafermilch trinke")
    assert "vergessen" in core.say("Vergiss, dass ich gern Kaffee mit Hafermilch trinke") and core.facts() == [("personal", "Ich stehe gern früh auf")]
    assert "vergessen" in core.say("Vergiss, dass ich früh aufstehe") and core.facts() == []


def test_intolerance_counts_for_cooking_too(core):
    from app.modules.kitchen import service
    said = core.say("Merk dir, dass ich keine Erdnüsse vertrage")
    assert "Erdnüsse" in said and {"who": "Tobias", "what": "Erdnüsse"} in service.prefs()["avoid"]
    assert core.facts() == [("personal", "Ich vertrage keine Erdnüsse")]
