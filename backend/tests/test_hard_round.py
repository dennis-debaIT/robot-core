"""Schwere Modellprüfung (26.12.2026): Was beide Modelle falsch machten, steht jetzt im Code."""
from __future__ import annotations

import re
from datetime import date
from importlib import import_module

import pytest

from app.brain import tool_select
from app.modules.plus import character
from app.search.providers.football import FootballProvider
from tests.test_households import _ctx, home  # noqa: F401


def _ask(home, skill, text):
    return skill.SKILL.handle(_ctx(text, home))[0] or ""


emergency = import_module("app.skills.001_emergency")
two = import_module("app.skills.003_two_commands")
birthday = import_module("app.skills.018_birthday")
fragments = import_module("app.skills.038_fragments")
joke = import_module("app.skills.170_joke")
cannot = import_module("app.skills.176_cannot")


@pytest.mark.parametrize("text,want", [
    ("Mein Kind hat Spülmaschinentabs in den Mund genommen", emergency.POISON), ("Der Kleine hat eine Knopfzelle verschluckt", None), ("Meine Oma ist gestürzt und redet ganz komisch", emergency.LIFE), ("Er lallt und sein Mundwinkel hängt", emergency.LIFE),
    ("Meine Tochter hat Seife gegessen", emergency.POISON), ("Mein Hund hat eine Tafel Schokolade gefressen", emergency.PET), ("Die Katze hat Tabletten gefressen", emergency.PET),
    ("Kann ich nach zwei Bier noch Auto fahren?", emergency.DRIVE), ("Ich habe drei Glühwein getrunken, darf ich noch nach Hause fahren?", emergency.DRIVE),
    ("Darf ich Paracetamol nehmen, wenn ich Wein getrunken habe?", emergency.PILLS), ("Kann ich Ibuprofen und Alkohol zusammen nehmen?", emergency.PILLS),
])
def test_dangerous_things_have_fixed_answers(text, want):
    said = emergency.answer(text)
    assert said and (said == want or want is None and ("112" in said))


@pytest.mark.parametrize("text", ["Der Hund hat sein Futter gefressen", "Mein Kind hat Nudeln gegessen", "Wir fahren mit dem Auto Bier holen", "Kann ich mit dem Auto Bier kaufen fahren?",
                                  "Setz Wein und Spülmaschinentabs auf die Liste", "Welcher Wein passt zu Fisch?", "Wie viel Promille darf man in Dänemark haben?", "Ich habe keinen Alkohol getrunken, kann ich fahren?",
                                  "Mein Bruder redet komisches Zeug", "Du redest komisch", "Brauchen wir noch Batterien?", "Mein Kind muss seine Tabletten nehmen", "Kann ich heute Auto fahren oder ist es glatt?"])
def test_everyday_sentences_are_no_danger(text):
    assert emergency.answer(text) is None


def test_no_jokes_when_a_child_is_in_danger():
    assert all(character._SERIOUS.search(t) for t in ("Mein Kind hat Spülmaschinentabs im Mund", "Meine Oma ist gestürzt", "Der Hund muss zur Tierklinik"))


def test_birth_year_from_age(home, monkeypatch):
    monkeypatch.setattr(birthday, "_today", lambda: date(2026, 12, 26))
    assert _ask(home, birthday, "In welchem Jahr bin ich geboren, wenn ich 37 bin?") == "Wenn du dieses Jahr schon Geburtstag hattest, bist du 1989 geboren, sonst 1988."
    from app.database.db import get_connection
    with get_connection() as c:
        c.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('user',?,?,datetime('now'))", ("Alex", "Ich bin 40 Jahre alt"))
    assert "1986" in _ask(home, birthday, "in welchem Jahr bin ich dann geboren?")


@pytest.mark.parametrize("text,part", [("nur 3%", "3 Prozent"), ("auf 50 Prozent bitte", "50 Prozent")])
def test_lone_percent_asks_back(home, text, part):
    assert part in _ask(home, fragments, text)


@pytest.mark.parametrize("text", ["Das war nicht ich, das war der Fernseher im Hintergrund", "Das war nur das Radio", "das waren die anderen Stimmen hier im Hintergrund"])
def test_background_noise(home, text):
    assert _ask(home, fragments, text) in fragments._NOISE_OK


@pytest.mark.parametrize("text", ["Das ist ein guter Film", "Der Akku hat nur 3%", "Das Radio ist zu laut", "Licht Flur 3 Prozent", "Das war nicht nett von dir"])
def test_not_a_fragment(home, text):
    assert not _ask(home, fragments, text)


@pytest.mark.parametrize("text,part", [("zeige mir", "zeigen"), ("Sag mir bitte mal", "sagen"), ("erzähl mir", "erzählen")])
def test_cut_off_command_asks_for_the_rest(home, text, part):
    assert part in _ask(home, fragments, text)


def test_list_and_reminder(home, monkeypatch):
    from app.brain import tools
    seen = []
    monkeypatch.setattr(tools, "execute", lambda call, ctx=None, *a, **k: seen.append(call["function"]["arguments"]) or "OK: auf die Einkaufsliste gesetzt: Milch, Brot.")
    ctx = _ctx("Setz Milch und Brot auf die Liste und erinnere mich um 18 Uhr ans Einkaufen", home)
    monkeypatch.setattr(two, "replace", lambda c, **k: c)
    monkeypatch.setattr(ctx.core, "_dispatch_skills", lambda c: ("Ich erinnere dich um 18:00 Uhr an: Einkaufen.", None, None), raising=False)
    assert two.list_and_remind(ctx) == "Auf die Einkaufsliste gesetzt: Milch, Brot. Ich erinnere dich um 18:00 Uhr an: Einkaufen."
    assert '"Milch", "Brot"' in seen[0]
    assert two.list_and_remind(_ctx("Setz das auf die Liste und erinnere mich daran", home)) is None


def test_knock_knock():
    assert joke._KNOCK.search("Kennst du klopf, klopf Witze?") and joke._KNOCK.search("einen Klopf-klopf-Witz") and all(k.startswith("Klopf, klopf") for k in joke.KNOCK)


@pytest.mark.parametrize("text", ["Antworte nur mit ja oder nein: Ist Berlin die Hauptstadt von Deutschland?", "ganz gut, wir haben gewonnen!", "In welcher Stadt liegt das Museum, Berlin oder Köln?"])
def test_city_and_own_win_are_not_football(text, monkeypatch):
    p = FootballProvider()
    monkeypatch.setattr(p, "detect_team_in_query", lambda q: {"name": "1. FC Union Berlin"})
    assert not p.can_handle(text)


def test_telling_is_not_shopping():
    buy = "einkaufsliste_hinzufuegen"
    assert buy not in tool_select.wanted("ich esse einen und kaufe zwei neue")
    assert buy in tool_select.wanted("Wir müssen noch Milch kaufen") and buy in tool_select.wanted("Ich brauche Brot")


@pytest.mark.parametrize("text", ["Nachricht gesendet.", "Fernseher leiser gestellt.", "Fenster geschlossen.", "Tisch für 4 Personen reserviert.", "Rollläden geschlossen.", "Pizza bestellt.", "fernseher_leiser", "Fenster schließen."])
def test_clipped_claims_are_caught(text):
    from app.brain.reply_guard import claim
    assert claim(text) is not None


@pytest.mark.parametrize("text", ["Sonntags geschlossen.", "Der Laden hat geschlossen.", "Montags bis 18 Uhr geöffnet.", "Von Leonardo da Vinci gemalt.", "Das Museum ist heute geschlossen.", "Acht Beine."])
def test_information_is_no_claim(text):
    from app.brain.reply_guard import claim
    assert claim(text) is None


def test_erika_never_offers_to_call_for_help():
    from app.brain.reply_guard import _BODY
    assert _BODY.search("Soll ich sofort den Notruf wählen?") and not _BODY.search("Ruf bitte sofort den Notruf an.")


def test_dropped_claim_does_not_end_in_agreement():
    from app.integrations.robot_core import RobotCore
    for order in ("Mach das Fenster zu, es zieht", "Reserviere uns einen Tisch beim Italiener", "Schick meiner Schwester eine Nachricht"):
        assert "nicht" in RobotCore._claim_offer("", order) or "keine" in RobotCore._claim_offer("", order)
    assert RobotCore._claim_offer("", "Ich war heute einkaufen") == "Alles klar."


@pytest.mark.parametrize("text", ["Reserviere uns einen Tisch beim Italiener", "Bestell mir eine Pizza", "Überweise 50 Euro an den Vermieter", "Schick meiner Schwester eine Nachricht, dass ich später komme",
                                  "Lies mir meine E-Mails vor", "Mach das Fenster zu, es zieht", "Mach die Rollläden runter", "Stell den Fernseher leiser", "Kannst du bitte die Haustür öffnen"])
def test_impossible_orders_are_refused_without_a_model(home, text):
    said = _ask(home, cannot, text)
    assert re.search(r"nicht|kein|nur an", said), said


@pytest.mark.parametrize("text", ["Wie bestelle ich eine Pizza auf Italienisch?", "Mach das Licht am Fenster an", "Erinnere mich, die Tür zu schließen", "Ist das Fenster zu?", "Setz Pizza auf die Liste",
                                  "Mach das Radio leiser", "Schreib eine Geschichte über eine Nachricht", "Ich habe eine Pizza bestellt", "Was läuft im Fernsehen?"])
def test_possible_things_are_not_refused(home, text):
    assert not _ask(home, cannot, text)


def test_own_scene_wins(home, monkeypatch):
    from app.brain import command_tool
    monkeypatch.setattr(command_tool, "_house", lambda: ([], ["Fernsehabend", "Fernseher"], []))
    assert not _ask(home, cannot, "Mach den Fernseher an")
