"""Mehrere Lichtwünsche ohne Komma, abgelehnte Befehle und „der Flur ist aber noch an“ (Gespräch vom 27.12.2026)."""
from __future__ import annotations

from datetime import datetime, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

LIGHTS = [{"entity_id": f"light.{n.lower()}", "name": n, "state": "on", "is_group": True, "supports_brightness": True, "supports_color": False}
          for n in ("Flur", "Wohnzimmer", "Küche")] + [{"entity_id": "switch.tresenlicht", "name": "Tresenlicht", "state": "on", "is_group": False}]
FU = import_module("app.skills.034_light_followup")


@pytest.fixture()
def ha(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    calls, bad = [], set()
    monkeypatch.setattr(P, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(P, "get_lights", lambda self: [dict(l) for l in LIGHTS])
    monkeypatch.setattr(P, "call_service", lambda self, d, s, data: calls.append((s, data)) or data["entity_id"] not in bad)
    return SimpleNamespace(p=P(), calls=calls, bad=bad)


def said(role, text, person="Tobias"):
    from app.database.db import get_connection
    with get_connection() as conn:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(conversation_messages)")]
        row = {"role": role, "message": text, "person_name": person, "created_at": datetime.now(timezone.utc).isoformat()}
        for r in conn.execute("PRAGMA table_info(conversation_messages)"):
            if r["notnull"] and r["dflt_value"] is None and not r["pk"] and r["name"] not in row:
                row[r["name"]] = ""
        row = {k: v for k, v in row.items() if k in cols}
        conn.execute(f"INSERT INTO conversation_messages({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def ask(text):
    return FU._handle(SimpleNamespace(message=text, captured=text, person_name="Tobias", core=None))[0]


def test_wishes_without_comma(ha):
    out = ha.p.execute_light_command("schalte bitte im Flur das Licht auf 1 % das tresenlicht aus und das Licht im Wohnzimmer bitte auf 33%")
    assert ha.calls == [("turn_on", {"entity_id": "light.flur", "brightness_pct": 1}), ("turn_off", {"entity_id": "switch.tresenlicht"}),
                        ("turn_on", {"entity_id": "light.wohnzimmer", "brightness_pct": 33})]
    assert out == "Lichter gesetzt: Flur auf 1%, Tresenlicht aus, Wohnzimmer auf 33%."


@pytest.mark.parametrize("text,want", [
    ("mach das Licht im Flur aus in der Küche an", [("turn_off", "light.flur"), ("turn_on", "light.küche")]),
    ("schalte das Licht im Flur und in der Küche aus", [("turn_off", "light.flur"), ("turn_off", "light.küche")]),
    ("mach das Licht im Flur auf 50 Prozent an", [("turn_on", "light.flur")]),
    ("schalte das Licht aus im Flur", [("turn_off", "light.flur")])])
def test_each_light_gets_its_own_wish(ha, text, want):
    ha.p.execute_light_command(text)
    assert [(s, d["entity_id"]) for s, d in ha.calls] == want


def test_off_never_carries_brightness(ha):
    ha.p.execute_light_command("licht im flur von 50 % ganz aus")
    assert ha.calls == [("turn_off", {"entity_id": "light.flur"})]


def test_refused_command_is_not_reported_as_done(ha):
    ha.bad.add("light.flur")
    assert "Flur aus" not in (out := ha.p.execute_light_command("schalte das Licht im Flur aus")) and "Bei Flur hat es nicht geklappt" in out
    out = ha.p.execute_light_command("schalte das Licht im Flur aus und in der Küche aus")
    assert out.startswith("Lichter gesetzt: Küche aus.") and "Bei Flur" in out
    out = ha.p.execute_light_command("schalte alle Lichter aus")
    assert out.startswith("Alle Lichter aus.") and "Bei Flur" in out


def test_still_on_after_off_switches_again(ha):
    said("assistant", "Lichter gesetzt: Flur aus, Tresenlicht aus, Wohnzimmer auf 33%.")
    assert ask("der Flur ist aber noch an") == "Entschuldige, ich schalte noch einmal. Licht Flur aus."
    assert ha.calls == [("turn_off", {"entity_id": "light.flur"})]


def test_still_on_without_order_asks_and_understands_yes(ha):
    said("assistant", "Lichter gesetzt: Flur auf 1%, Tresenlicht aus.")
    assert (q := ask("der Flur ist aber noch an")) == "Soll ich das Licht Flur ausschalten?" and not ha.calls
    said("user", "der Flur ist aber noch an"); said("assistant", q)
    assert ask("ja ausschalten") == "Licht Flur aus."


def test_yes_to_the_vague_question(ha):
    said("user", "der Flur ist aber noch an"); said("assistant", "Soll ich das Licht schalten?")
    assert ask("ja ausschalten") == "Licht Flur aus."


@pytest.mark.parametrize("text, done", [
    ("kannst du das Wohnzimmer bitte ausschalten", ["light.wohnzimmer"]),
    ("nee sorry ich meinte kannst du das Wohnzimmer bitte ausschalten", ["light.wohnzimmer"]),
    ("lichtwohnzimmer aus", ["light.wohnzimmer"]),
    ("kannst du Flur und Küche ausmachen", ["light.flur", "light.küche"]),
    ("du hast es nicht im Wohnzimmer aber noch nicht ausgeschaltet", ["light.wohnzimmer"]),
])
def test_light_by_its_name(ha, text, done):
    assert "aus." in ask(text)
    assert [(s, d["entity_id"]) for s, d in ha.calls] == [("turn_off", e) for e in done]


def test_not_done_means_the_wish_before(ha):
    said("user", "kannst du das Wohnzimmer bitte ausschalten"); said("assistant", "Mache ich.")
    assert ask("du hast es noch nicht ausgeschaltet") == "Stimmt, entschuldige. Licht Wohnzimmer aus."


@pytest.mark.parametrize("text", ["mach den Fernseher aus", "kannst du das Wohnzimmer in 10 Minuten ausschalten", "du hast gestern das Wohnzimmer nicht ausgeschaltet",
                                  "du hast das Radio nicht ausgeschaltet", "Wohnzimmer und Fernseher ausschalten", "kannst du später ausschalten"])
def test_only_exact_light_names(ha, text):
    assert ask(text) is None and not ha.calls


@pytest.mark.parametrize("text, held", [
    ("Kein Problem, das mache ich sofort für dich.", True), ("Klar, ich kümmere mich gleich darum.", True), ("Wird erledigt.", True),
    ("Das mache ich gern.", False), ("Das mache ich nicht.", False), ("Soll ich das sofort machen?", False), ("Ich mache mir Sorgen um dich.", False),
])
def test_empty_promise_is_held_back(text, held):
    from app.brain.reply_guard import claim
    assert (claim(text) is not None) == held


@pytest.mark.parametrize("text", ["Der Herd ist noch an", "Der Film ist noch nicht aus", "ja", "ja bitte ausschalten", "Das Licht im Flur ist an"])
def test_other_sentences_switch_nothing(ha, text):
    assert ask(text) is None and not ha.calls


@pytest.mark.parametrize("text,want", [
    ("schalte das Licht im Wohnzimmer und Flur auf 100% bitte", [("light.wohnzimmer", 100), ("light.flur", 100)]),
    ("Licht im Flur, Wohnzimmer und Küche auf 20 Prozent", [("light.flur", 20), ("light.wohnzimmer", 20), ("light.küche", 20)]),
    ("Licht Flur aus und Wohnzimmer auf 33%", [("light.flur", None), ("light.wohnzimmer", 33)]),
    ("Licht Flur und Küche aus und Wohnzimmer auf 33%", [("light.flur", None), ("light.küche", None), ("light.wohnzimmer", 33)])])
def test_one_brightness_counts_for_all_named_before(ha, text, want):
    ha.p.execute_light_command(text)
    assert [(d["entity_id"], d.get("brightness_pct")) for _, d in ha.calls] == want


def test_contradiction_is_no_refusal():
    from app.integrations.robot_core import RobotCore as C
    for text in ("nein ist es nicht schalte das Licht im Flur auf 100%", "Nein, das ist es nicht. Mach das Licht im Flur an", "stimmt nicht, schalte das Licht im Flur an"):
        assert not C._LIGHT_NEGATION.search(C._LIGHT_CONTRADICTION.sub("", text)), text
    for text in ("mach das Licht im Flur nicht aus", "nein, schalte das Licht nicht aus", "das ist nicht nötig, das Licht nicht ausschalten"):
        assert C._LIGHT_NEGATION.search(C._LIGHT_CONTRADICTION.sub("", text)), text
