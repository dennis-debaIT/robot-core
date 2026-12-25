"""„Wir mögen Alarm für Cobra 11“ ist ein Fakt und wird sofort gemerkt."""
import pytest

from app.memory.likes import statement


@pytest.mark.parametrize("text,value", [
    ('wir mögen "Alarm für Cobra 11".', "Alarm für Cobra 11"), ("Wir mögen Alarm für Cobra 11", "Alarm für Cobra 11"), ("ich mag Kaffee.", "Kaffee"), ("Ich heiße Alex und ich mag Kaffee.", "Kaffee"),
    ("Ich esse gern Lasagne", "Lasagne"), ("Wir schauen gerne Tatort", "Tatort"), ("Ich höre am liebsten Rammstein", "Rammstein"), ("Unsere Lieblingsserie ist Dark", "Dark"), ("Wir mögen Pizza sehr", "Pizza"),
    ("Wir lieben den Sommer", "den Sommer"), ("Ja, wir mögen Actionfilme", "Actionfilme"), ("Ich mag Bier und Wein", "Bier und Wein"), ("wir lieben camping", "camping"),
    ("Ich mag dich", None), ("ich mag das nicht", None), ("Ich mag keine Oliven", None), ("Ich mag heute nicht aufstehen", None), ("ich mag es sachlich", None), ("Ich mag kurze Antworten", None),
    ("Mögen wir Pizza?", None), ("Ich mag es, wenn es regnet", None), ("Ich mag die Farbe Blau", None), ("Wir möchten Pizza", None), ("Wir essen heute gern Pizza", None), ("ich mag die", None),
    ("ich mag lieber Tee", None), ("Magst du Kaffee", None), ("Erinnere mich daran, dass ich gern Pizza esse", None),
])
def test_statement(text, value):
    assert statement(text) == value


def _core(monkeypatch):
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    core._travel_notes = {}
    return core


def _facts(core, name):
    return {(f["trait_type"], f["value"]) for f in (core.profile.get_person(name) or {"facts": []})["facts"]}


@pytest.mark.parametrize("text,fact", [('wir mögen "Alarm für Cobra 11".', ("preference", "Alarm für Cobra 11")), ("Ich mag keine Oliven", ("dislike", "Oliven"))])
def test_said_once_is_known_at_once(temp_db, monkeypatch, text, fact):
    core = _core(monkeypatch)
    core.profile.ensure_person_stub("Alex")
    _, payload, proposed, _, _ = core._prepare_chat(text, "Alex")
    assert fact in _facts(core, "Alex") and proposed[0]["status"] == "approved"
    assert fact[1] in payload["just_noted"]
    from app.services import person_memory_view as view
    seen = view.view("Alex")
    assert any(p["value"] == fact[1] for p in seen["profile"]) and not seen["proposals"]


def test_unknown_speaker_and_others_stay_proposals(temp_db, monkeypatch):
    core = _core(monkeypatch)
    core._prepare_chat("Ich mag Kaffee", None)
    core._prepare_chat("Kim mag Schokolade", "Alex")
    assert {m["status"] for m in core.memory.list_memories()} == {"pending"}


def test_prompt_and_fallback_confirm(temp_db):
    from app.brain import compact_prompt, no_llm
    out = compact_prompt.adapt({"messages": [{"role": "system", "content": "x"}, {"role": "user", "content": "wir mögen Krimis"}], "context": {}, "just_noted": "Ich habe mir gemerkt, dass du Krimis magst."})
    assert "GERADE GEMERKT" in out["messages"][0]["content"]
    assert "Krimis" in no_llm.reply("Wir mögen Krimis", "Alex")


def test_what_do_you_know_about_me_names_every_preference(temp_db, monkeypatch):
    core = _core(monkeypatch)
    core.profile.ensure_person_stub("Alex")
    for text in ("Ich mag Kaffee", "Ich esse gern Lasagne", "Wir mögen Krimis", "Ich mag Katzen", "Ich mag keine Oliven"):
        core._prepare_chat(text, "Alex")
    said = core._try_answer_person_knowledge_question("Was weißt du über mich?", "Alex")
    assert said.startswith("Über dich weiß ich") and all(x in said for x in ("Du magst", "Katzen", "Krimis", "Lasagne", "Kaffee", "Nicht so gern magst du Oliven"))
    assert "Alex mag" in core._try_answer_person_knowledge_question("Was weißt du über Alex?", "Kim")
