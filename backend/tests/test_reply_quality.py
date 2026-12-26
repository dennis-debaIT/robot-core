"""Gespräch vom 21./22.12.: kurzer Prompt, passende Werkzeuge, geprüfte Sätze, Aufträge ohne Modell."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.brain import compact_prompt, reply_guard, tool_select
from app.brain.reply_guard import Gate, claim, raw_call

quick = importlib.import_module("app.skills.165_quick_action")
joke = importlib.import_module("app.skills.170_joke")


@pytest.mark.parametrize("text,tool", [
    ("Milch und Eier sind jetzt auf die Einkaufsliste gesetzt.", "einkaufsliste_hinzufuegen"),
    ("Gerne, ich habe Butter ebenfalls auf die Liste geschrieben.", "einkaufsliste_hinzufuegen"),
    ("Butter ist ebenfalls hinzugefügt, damit du sie nicht vergisst.", ""),
    ("Okay, ich schalte das Licht im Flur ein.", "licht_schalten"),
    ("Licht Arbeitszimmer auf 50%.", "licht_schalten"),
    ("Erinnerung „Koffer“ morgen um 07:00 Uhr angelegt.", "erinnerung_setzen"),
    ("Ich schaue mal in den Kalender nach.", "nachschlagen"),
    ("Gerne, ich melde mich, sobald der Dacia geladen ist.", "erinnern_wenn"),
    ("Soll ich dich daran erinnern?", None), ("Ich stell dir gerne einen Timer.", None),
    ("Morgen ist ein Termin eingetragen: Zahnarzt.", None), ("Ich erinnere mich gut an Oslo.", None),
    ("Licht ist wichtig fürs Lernen.", None), ("Der Eiffelturm ist 330 Meter hoch.", None),
])
def test_claims(text, tool):
    assert claim(text) == tool


def _run(gate, text):
    out = "".join(gate.push(text[i:i + 7]) for i in range(0, len(text), 7))
    return (out + gate.finish()).strip()


def test_gate_holds_claims_and_drops_nonsense():
    g = Gate()
    assert _run(g, "Klar. Milch steht jetzt auf der Einkaufsliste. Noch was?") == "Klar."
    assert g.tool == "einkaufsliste_hinzufuegen" and g.honest_rest() == "Noch was?"
    assert _run(Gate(), "Mir geht es gut. Mein Akku hat 88 %储备. Und dir?") == "Mir geht es gut. Und dir?"
    assert _run(Gate(), "Gute Besserung! Ich habe dir ein Glas Wasser gebracht.") == "Gute Besserung!"
    assert _run(Gate(offers=False), "Das klingt anstrengend. Soll ich dir einen Timer stellen?") == "Das klingt anstrengend."
    assert _run(Gate(offers=False), "Soll ich das Licht dimmen?") == "Soll ich das Licht dimmen?"      # sonst wäre es still
    assert _run(Gate(claims=False, drop_claims=True), "Es sind 5 Grad. Ich habe das Licht gedimmt.") == "Es sind 5 Grad."
    assert _run(Gate(), "Am 22. Dezember um 14 Uhr z.B. geht es los.") == "Am 22. Dezember um 14 Uhr z.B. geht es los."


def test_raw_tool_call_as_text():
    assert raw_call("<|tool_call>call:SUCHE: Wetter Hamburg morgen<tool_call|>") == ("suche", "Wetter Hamburg morgen")
    assert raw_call('nachschlagen{bereiche:[<|"|>weather<|"|>]}<tool_call|>') == ("bereiche", ["weather"])
    assert raw_call("Nachschlagen kann ich das nicht.") is None


def _h(said="", before=""):
    return [{"role": "user", "content": before}, {"role": "assistant", "content": said}]


@pytest.mark.parametrize("text,history,tool,args", [
    ("wir brauchen noch Milch und Eier", [], "einkaufsliste_hinzufuegen", {"artikel": ["Milch", "Eier"]}),
    ("ach und Butter auch", _h("Auf die Einkaufsliste gesetzt: Milch."), "einkaufsliste_hinzufuegen", {"artikel": ["Butter"]}),
    ("setz bitte Klopapier auf die Liste", [], "einkaufsliste_hinzufuegen", {"artikel": ["Klopapier"]}),
    ("ja bitte", _h("Soll ich das Licht im Flur ausmachen?"), "licht_schalten", {"lichter": ["Flur"], "aktion": "aus"}),
    ("sag mir Bescheid, wenn der Dacia voll geladen ist", [], "erinnern_wenn",
     {"text": "Dacia ist voll geladen", "bedingung": "zustand", "geraet": "Dacia Akku", "vergleich": "über", "wert": "99"}),
    ("wir brauchen noch Zeit", [], None, None), ("ich brauche Hilfe", [], None, None),
    ("ja, schon zwei Gläser Wasser", _h("Soll ich das Licht dimmen?"), None, None),
    ("und danach waren wir noch essen", _h("Auf die Einkaufsliste gesetzt: Milch."), None, None),
])
def test_clear_requests(text, history, tool, args):
    assert tool_select.strong(text, history) == tool
    if tool:
        assert quick.arguments(tool, text, history) == args


def test_reminder_time_is_asked_and_understood():
    args = quick.arguments("erinnerung_setzen", "um 7", _h(quick._ASK_TIME, "kannst du mich morgen früh an die Koffer erinnern?"))
    assert args["text"] == "Koffer" and args["zeitpunkt"].endswith("T07:00")


def test_power_sum_counts_days_once(monkeypatch):
    rows = ["Mo 14.12.2026: Verbrauch 56,9 kWh, PV 0,3 kWh, Netzbezug 56,5 kWh", "Di 15.12.2026: Verbrauch 35,4 kWh, PV 0,8 kWh, Netzbezug 34,5 kWh",
            "Summe: Verbrauch 92,3 kWh, PV 1,1 kWh, Netzbezug 91,0 kWh"]
    monkeypatch.setattr(compact_prompt, "_power_history", lambda text: rows)
    assert quick._power("wie viel Strom haben wir letzte Woche verbraucht?") == (
        "Letzte Woche habt ihr 92,3 Kilowattstunden verbraucht, davon 91 aus dem Netz. Die Solaranlage hat 1,1 Kilowattstunden geliefert.")


def _say(role, text, minutes_ago=1, person="Tobias"):
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)",
                     (role, person, text, (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()))


def test_erikas_own_question_stays_in_history(temp_db):
    from app.conversation.service import ConversationService
    _say("user", "wie hat Darmstadt gespielt, gewonnen?", 600)
    _say("assistant", "Darmstadt hat gewonnen.", 599)
    _say("assistant", "Wie ist es gelaufen: NJOY - Mashup?", 2)
    msgs, _ = ConversationService().select_prompt_messages(person_name="Tobias", limit=8,
                                                           current_message="ganz gut, wir haben gewonnen!")
    text = " ".join(m["content"] for m in msgs)
    assert "Wie ist es gelaufen" in text and "Darmstadt" not in text


def test_question_right_after_answer_is_kept(temp_db):
    from app.conversation.service import ConversationService
    _say("user", "Licht an", 5)
    _say("assistant", "Licht an.", 4)
    _say("assistant", "Wie ist es gelaufen: Zahnarzt?", 3)
    msgs, _ = ConversationService().select_prompt_messages(person_name="Tobias", limit=8, current_message="halb so schlimm")
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["content"].endswith("Zahnarzt?")


def test_compact_payload(temp_db, monkeypatch):
    monkeypatch.setattr(compact_prompt, "house_data", lambda *a: [])
    tools = [{"type": "function", "function": {"name": n}} for n in ("nachschlagen", "timer_setzen", "licht_schalten")]
    ctx = {"known_person": "Tobias", "situation": "Jetzt: Dienstag.\nWetter: 4 Grad.", "approved_memories": ["Tobias mag Kaffee"]}
    base = {"context": ctx, "tools": tools, "message": "x", "llm_max_tokens": 320}
    out = compact_prompt.adapt({**base, "messages": [{"role": "system", "content": "lang" * 2000}, {"role": "user", "content": "mir ist langweilig"}]})
    system = out["messages"][0]["content"]
    assert len(system) < 3500 and "Kaffee" not in system and "4 Grad" not in system and "SUCHE" not in system
    assert "tools" not in out                       # eine Bemerkung braucht kein Nachschlagen
    out = compact_prompt.adapt({**base, "messages": [{"role": "system", "content": "lang"}, {"role": "user", "content": "was ist im Haus los?"}]})
    assert [t["function"]["name"] for t in out["tools"]] == ["nachschlagen"]
    out = compact_prompt.adapt({**base, "messages": [{"role": "system", "content": "lang"}, {"role": "assistant", "content": "Wie war es?"},
                                                     {"role": "user", "content": "ganz gut"}]})
    assert "auf deine Frage „Wie war es?“" in out["messages"][0]["content"] and "tools" not in out
    assert out["messages"][1]["role"] == "user"
    narration = {"messages": [{"role": "system", "content": "lang"}], "llm_task": "narration"}
    assert compact_prompt.adapt(narration) is narration
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, compact_prompt.STATE_KEY, "lang")
    payload = {**base, "messages": [{"role": "system", "content": "lang"}, {"role": "user", "content": "hi"}]}
    assert compact_prompt.adapt(payload) is payload               # langer Prompt bleibt abrufbar


def test_followups_without_model(temp_db):
    from app.integrations.robot_core import RobotCore
    core = RobotCore()
    _say("user", "steht am Wochenende irgendwas an?", 2)
    assert core._expand_followup("und nächste Woche?", "Tobias") == "steht nächste Woche irgendwas an?"
    _say("user", "brauche ich morgen einen Regenschirm?", 1)
    assert core._expand_followup("und in Hamburg?", "Tobias") == "Wie wird das Wetter morgen in Hamburg?"
    assert core._expand_followup("und danach waren wir essen", "Tobias") == "und danach waren wir essen"
    assert core._try_template_search("kannst du mich morgen früh an die Koffer erinnern?", "Tobias") == (None, None)


def test_calendar_periods():
    from datetime import date
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    monday = date.today() - timedelta(days=date.today().weekday())
    days = [{"date_key": (monday + timedelta(days=i)).isoformat(), "label": "x", "weekday": f"Tag{i}",
             "events": [{"title": f"T{i}", "time": "10:00"}]} for i in range(14)]
    text, chosen = H._period_snippet(days, "und nächste woche", True)
    assert text.startswith("Nächste Woche: Tag7") and len(chosen) == 7
    text, chosen = H._period_snippet(days, "am wochenende", False)
    assert text.startswith("Am Wochenende: ") and "T4" not in text
    assert H._period_snippet(days, "heute", False) is None


def test_jokes_do_not_repeat(temp_db):
    joke._told.clear()
    ctx = SimpleNamespace(message="Erzähl mir einen Witz", person_name="Tobias")
    told = [joke._handle(ctx)[0] for _ in range(20)]
    assert len(set(told)) == 20
    _say("assistant", told[-1])
    assert joke._handle(SimpleNamespace(message="den kenne ich schon", person_name="Tobias"))[0] not in told
    assert joke._handle(SimpleNamespace(message="erzähl mir einen Witz über Lehrer", person_name="Tobias"))[0] is None
    assert joke._handle(SimpleNamespace(message="noch einen Timer", person_name="Tobias"))[0] is None


def test_narration_rejects_wrong_daytime_and_date():
    from app.services import narration as n
    night = datetime(2026, 12, 21, 23, 59)
    assert n.wrong_daytime("Die Waschmaschine ist nachmittags um 23:59 Uhr fertig.", "", night)
    assert not n.wrong_daytime("Der Elternabend beginnt abends um 19:00 Uhr.", "", night)
    assert n.recites_date("Robert meldet am Dienstag, 22.12., einen Fehler.", "Robert meldet einen Fehler.")
    assert not n.recites_date("Am 24.12. kommt die Tonne.", "Die Tonne kommt am 24.12.")


def test_slow_pc_pauses(monkeypatch):
    from app.brain import home_llm
    monkeypatch.setattr(home_llm, "_slow", {"count": 0, "until": 0.0})
    home_llm.note_speed(6), home_llm.note_speed(0.5), home_llm.note_speed(6), home_llm.note_speed(6)
    assert home_llm._slow["until"] == 0.0
    home_llm.note_speed(6)
    assert home_llm._slow["until"] > 0


def test_spoken_length_is_limited_to_whole_sentences():
    text = "Das ist der erste Satz. " + "Hier kommt noch ein weiterer Satz dazu. " * 10
    out = _run(Gate(limit=100), text)
    assert out.endswith("dazu.") and len(out) <= 100
    assert _run(Gate(limit=20), "Ein einzelner langer Satz bleibt trotzdem vollständig stehen.").endswith("stehen.")
