"""Freie Sätze vom 30.12.2026, an denen Gedächtnis und Persönlichkeit scheiterten."""
from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace

import pytest

from app.memory import told

note, about = import_module("app.skills.120_note"), import_module("app.skills.019_about_me")


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    c = RobotCore()
    for name in ("Tobias", "Lina"):
        c.profile.ensure_person(name)
    monkeypatch.setattr(type(c), "_person_names", staticmethod(lambda: ["Tobias", "Lina"]))

    def say(text, person="Tobias"):
        ctx = SimpleNamespace(message=text, captured=text, person_name=person, core=c, client_id=None)
        return about._handle(ctx)[0] or note._handle(ctx)[0]
    c.say = say
    c.facts = lambda person="Tobias": [(f["trait_type"], f["value"]) for f in c.profile.get_person(person)["facts"]]
    return c


@pytest.mark.parametrize("text,fact", [
    ("Speicher dir, dass ich Höhenangst habe", "Ich habe Höhenangst"),
    ("Vergiss nicht, dass ich gern früh aufstehe", "Ich stehe gern früh auf"), ("Merke: ich habe Schuhgröße 44", "Ich habe Schuhgröße 44"),
    ("Du sollst dir merken, dass ich kein Frühaufsteher bin", "Ich bin kein Frühaufsteher"), ("Merk dir das: ich fahre gern Motorrad", "Ich fahre gern Motorrad"),
    ("Merk dir, dass ich Feuerwehrmann bin und gern angle", "Ich bin Feuerwehrmann und ich angle gern"),
    ("Merk dir, dass ich Rückenschmerzen habe, wenn ich lange sitze", "Ich habe Rückenschmerzen, wenn ich lange sitze"),
    ("Merk dir, dass wir am liebsten in Dänemark Urlaub machen", "Wir machen am liebsten in Dänemark Urlaub"),
    ("Merk dir, dass ich 1,85 groß bin", "Ich bin 1,85 groß"), ("Merk dir, dass ich Hunde und Katzen habe", "Ich habe Hunde und Katzen")])
def test_every_way_of_asking(core, text, fact):
    said = core.say(text)
    assert said == f"Gemerkt: „{fact}.“" and core.facts() == [("personal", fact)]


@pytest.mark.parametrize("told_,ask,answer", [
    ("Merke: ich habe Schuhgröße 44", "Welche Schuhgröße habe ich?", "44"), ("Merk dir, dass meine Schwester Renate heißt und in Lübeck lebt", "Was weißt du über meine Schwester?", "Renate"),
    ("Merk dir, dass ich dienstags immer Homeoffice habe", "Wann habe ich Homeoffice?", "dienstags"), ("Merk dir, meine Kleidergröße ist L", "Was ist meine Kleidergröße?", "Deine Kleidergröße ist L."),
    ("Merk dir, dass wir am liebsten in Dänemark Urlaub machen", "Wo machen wir am liebsten Urlaub?", "Dänemark"),
    ("Merk dir, mein Lieblingsessen ist Gulasch", "Was ist mein Lieblingsessen?", "Dein Lieblingsessen ist Gulasch.")])
def test_finds_it_again_without_a_model(core, told_, ask, answer):
    assert core.say(told_).startswith("Gemerkt")
    assert answer in (core.say(ask) or "")


def test_unknown_favourite_is_admitted(core):
    assert "noch nicht verraten" in core.say("Was ist mein Lieblingsessen?")


@pytest.mark.parametrize("ask", ["Wann ist mein nächster Termin?", "Wie voll ist mein Auto?", "Was soll ich heute kochen?", "Bin ich zu Hause?", "Was mache ich morgen?", "Wie wird das Wetter?"])
def test_other_questions_go_their_way(core, ask):
    core.say("Merk dir, dass ich gern koche")
    assert about._handle(SimpleNamespace(message=ask, captured=ask, person_name="Tobias", core=core))[0] is None


@pytest.mark.parametrize("ask", ["Was hast du dir über mich gemerkt?", "Was weißt du alles über mich?", "Kennst du mich?", "Was weißt du von mir?"])
def test_tells_everything(core, ask):
    assert "Merk dir" in core.say(ask)
    core.say("Merk dir, dass ich gern früh aufstehe")
    assert "früh auf" in core.say(ask)


def test_changed_mind(core):
    core.say("Merk dir, ich mag Tee")
    core.say("Merk dir, ich mag keinen Tee")
    assert core.facts() == [("dislike", "Tee")]
    core.say("Merk dir, meine Schuhgröße ist 43")
    core.say("Merk dir, meine Schuhgröße ist 44")
    assert [v for t, v in core.facts() if t == "personal"] == ["Meine Schuhgröße ist 44"]


def test_for_someone_else(core):
    assert core.say("Merk dir, dass Lina gern Pferde mag") == "Gemerkt: Lina mag Pferde."
    assert core.facts("Lina") == [("preference", "Pferde")] and core.facts() == []


def test_mentioned_in_passing(core):
    assert "Haselnüsse" in core.say("Ich bin übrigens allergisch gegen Haselnüsse")
    core.say("Ich spiele Gitarre in einer Band")
    assert ("personal", "Ich spiele Gitarre in einer Band") in core.facts() and any("Haselnüsse" in v for _, v in core.facts())
    before = core.facts()
    for text in ("Ich spiele heute Fußball", "Ich habe Hunger", "Ich bin müde", "Ich habe eine Frage", "Ich esse keine Suppe heute"):
        core.say(text)
    assert core.facts() == before


def test_a_promise_is_always_kept(core):
    assert "Notiert" in core.say("Merk dir, dass der Monteur am Freitag kommt")
    assert "Notiert" in core.say("Kannst du dir merken, dass das Paket beim Nachbarn liegt?")


def test_wipe_is_honest(core):
    core.say("Merk dir, dass ich gern früh aufstehe")
    assert "Admin" in core.say("Vergiss alles, was du über mich weißt") and core.facts()


def test_profile_reaches_the_conversation():
    from app.brain import compact_prompt as cp
    ctx = {"known_person": "Tobias", "approved_memories": ["Du hast über dich gesagt: „Ich bin Vegetarier.“"]}
    assert "Vegetarier" in cp.system_prompt(ctx, "Was könnte ich heute Abend essen?", set(), [])
    assert "Vegetarier" not in cp.system_prompt(ctx, "Mach das Licht aus", set(), [])


# ── Persönlichkeit ──────────────────────────────────────────────────────────

LINES = ["- humor: 0.65", "- sarcasm: 0.15", "- curiosity: 0.75", "- talkativeness: 0.45", "- directness: 0.70", "- patience: 0.85"]


def test_sliders_reach_the_model(temp_db):
    from app.brain import nature
    assert nature.tone(LINES, "Ich räume die Garage auf") == ""
    ironic = [x.replace("0.15", "0.95") for x in LINES]
    assert "ironisch" in nature.tone(ironic, "Ich räume die Garage auf")
    assert nature.tone(ironic, "Mein Opa ist gestorben") == "" and nature.tone(ironic, "Ich hatte einen furchtbaren Tag") == ""
    assert "ironisch" not in nature.tone(ironic, "Ich habe die Prüfung bestanden!")


def test_same_taste_every_time():
    from app.brain import nature
    assert "Wall-E" in nature.fixed("Was ist dein Lieblingsfilm?") and "Wall-E" in nature.about_her("Welche Filme magst du?")
    assert nature.fixed("Was ist mein Lieblingsfilm?") is None and nature.fixed("Wie wird das Wetter?") is None


def _mood(monkeypatch, texts):
    from app.profile.relationship import PersonRelationshipService
    from app.profile.service import PersonProfileService
    r, pid = PersonRelationshipService(), PersonProfileService().ensure_person("Tobias")
    for t in texts:
        r.apply_user_message(person_id=pid, message=t)
    return r.get_mood()


def test_politeness_when_switching_counts(temp_db, monkeypatch):
    day = ["Licht Flur aus", "Licht Küche an bitte", "Wie warm ist es?", "Saug bitte das Wohnzimmer", "Licht aus, danke"] + ["Licht an"] * 20 + ["Rollladen runter bitte"]
    assert _mood(monkeypatch, day)["label"] == "gut"


def test_sad_people_do_not_annoy_her(temp_db, monkeypatch):
    assert _mood(monkeypatch, ["Ich bin so traurig", "Ich bin gestresst und müde", "Scheiße, der Schlüssel ist weg"])["score"] == 0
    assert _mood(monkeypatch, ["Du bist doof", "Halt die Klappe"])["score"] < 0


def test_thanks_are_answered(temp_db):
    from app.profile import manners
    manners._last.clear()
    assert manners.touch("Licht Flur aus, danke", "Licht Flur aus.", "Tobias").startswith("Licht Flur aus. ")
    first = manners.touch("Licht Flur an bitte", "Licht Flur an.", "Tobias")
    assert first != "Licht Flur an." and manners.touch("Licht Flur an bitte", "Licht Flur an.", "Tobias") == "Licht Flur an."
    for reply in ("Welches Licht meinst du?", "Das kann ich leider nicht."):
        assert manners.touch("Licht an, danke", reply, "Tobias") == reply
    assert manners.touch("Licht Flur an", "Licht Flur an.", "Tobias") == "Licht Flur an."


def test_vegetarian_counts_when_cooking(core):
    from app.modules.kitchen import service
    assert core.say("Kannst du dir merken, dass ich Vegetarier bin?") == "Gemerkt, du isst vegetarisch. Ich achte bei den Vorschlägen darauf."
    assert service.prefs()["avoid"] == [{"who": "Tobias", "what": "vegetarisch"}] and ("personal", "Ich bin Vegetarier") in core.facts()
    core.say("Merk dir, dass ich kein Vegetarier mehr bin")
    assert service.prefs()["avoid"] == [] and ("personal", "Ich bin Vegetarier") not in core.facts()


def test_a_promise_of_the_model_is_kept(core):
    def after(user, reply):
        core._log_message("user", user, "Tobias")
        told.honour(reply, "Tobias", core)
    after("Alle nennen mich Alex", "Na gut.")
    after("Ich bin so traurig", "Das merke ich mir.")
    after("Ich gehe morgen zum Arzt", "Das merke ich mir.")
    after("Wie spät ist es?", "Das merke ich mir.")
    assert core.facts() == []
    after("Nein, mein Bruder wohnt in Lübeck", "Oh, das merke ich mir sofort.")
    after("Mein Bruder wohnt in Lübeck", "Das habe ich mir gemerkt.")
    assert core.facts() == [("personal", "Mein Bruder wohnt in Lübeck")]


def test_and_mine(core):
    core.say("Merk dir, mein Lieblingstier ist der Igel")
    core._log_message("user", "Was ist dein Lieblingstier?", "Tobias")
    assert "Igel" in core.say("Und was ist meins?")


def test_human_question_is_answered_honestly(temp_db):
    from app.brain import nature
    assert "kein Mensch" in nature.about_her("Bist du ein Mensch?") and nature.tone(["- sarcasm: 0.95"], "Bist du ein Mensch?") == ""


def test_foreign_letters_are_dropped():
    from app.brain import reply_guard
    assert reply_guard._FOREIGN.search("kein\u0d24\u0d4d\u0d24") and not reply_guard._FOREIGN.search("Größe, Café – 20 °C „ja“ 🙂 €")


def test_idea_is_not_the_forecast(monkeypatch):
    from app.brain import no_llm
    kind = import_module("app.skills.166_weather").kind_of
    monkeypatch.setattr(no_llm, "active", lambda: False)
    assert kind("Was soll ich am Sonntag bei schönem Wetter machen?") is None and kind("Wie wird das Wetter am Sonntag?") == "general"
    assert kind("Ich brauche eine neue Jacke, welche Größe?") is None and kind("Brauche ich heute eine Jacke?") == "jacket"


def test_nickname_and_friends(core):
    core.say("Ich heiße eigentlich Alexander, aber alle nennen mich Alex")
    assert "Alex" in core.say("Wie nennen mich alle?")
    core.say("Merk dir, dass Lena gern Pferde mag")
    assert "Pferde" in core.say("Was mag Lena?") and core.say("Was mag Willi?") is None


def test_without_a_model(core, monkeypatch):
    from app.brain import no_llm
    monkeypatch.setattr(no_llm, "active", lambda: True)
    assert "noch nicht" in core.say("Was ist mein Lieblingsessen?") and core.say("Was mag ich nicht?") is None
    for text in ("Merk dir, meine Mutter heißt Renate", "Merk dir, dass ich 1,85 groß bin", "Merk dir, ich mag keinen Tee", "Merk dir, ich mag Kakao", "Ich spiele Gitarre in einer Band"):
        core.say(text)
    core.profile.upsert_fact(person_name="Tobias", trait_type="pet", value="hund:Balu", source_memory_id=None, confidence=1.0)
    for ask, answer in (("Wie heißt meine Mutter?", "Renate."), ("Wie heißt mein Hund?", "Dein Hund heißt Balu."), ("Wie groß bin ich?", "1,85"), ("Mag ich Tee?", "Nein, du magst Tee nicht."),
                        ("Mag ich Kakao?", "Ja, du magst Kakao."), ("Was mag ich nicht?", "Tee"), ("Welches Instrument spiele ich?", "Gitarre"), ("Was sind meine Hobbys?", "Gitarre")):
        assert answer in (core.say(ask) or ""), ask
