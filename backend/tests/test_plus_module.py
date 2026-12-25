"""Erika Plus: Charakter, freie Wünsche, Morgensendung, Geschichten, Wochenrückblick."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.plus import character, moderation, stories, week_review, wishes


def lamp(eid, name, state="on", group=True, color=False, dim=True, pct=100):
    return {"entity_id": eid, "name": name, "state": state, "is_group": group, "members": [], "supports_brightness": dim, "supports_color": color, "supports_color_temp": color, "brightness_pct": pct}


@pytest.fixture()
def home(monkeypatch, temp_db):
    calls: list = []
    box = {"lights": [lamp("light.wohnzimmer", "Wohnzimmer"), lamp("light.flur", "Flur"), lamp("light.kind", "Kinderzimmer", color=True)], "covers": [], "radio": None, "calls": calls,
           "states": [{"entity_id": "light.wohnzimmer", "state": "on", "attributes": {"brightness": 200, "color_mode": "brightness"}}, {"entity_id": "light.flur", "state": "off", "attributes": {}}]}
    monkeypatch.setattr(wishes, "_lights", lambda: box["lights"])
    monkeypatch.setattr(wishes, "_covers", lambda: box["covers"])
    from app.modules.radio import service as radio
    from app.services.homeassistant_service import HomeAssistantService as H
    monkeypatch.setattr(radio, "_read_now", lambda: box["radio"])
    monkeypatch.setattr(radio, "stop", lambda: calls.append(("radio", "stop", {})) or True)
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: calls.append((d, s, data)) or True)
    monkeypatch.setattr(H, "get_states", lambda self, *a, **k: box["states"])
    wishes._pending.clear()
    return box


# ── Freie Wünsche ─────────────────────────────────────────────────────

@pytest.mark.parametrize("text,mood", [
    ("Mach's gemütlich, wir schauen einen Film", "film"), ("Wir schauen jetzt einen Film", "film"), ("Filmabend", "film"), ("Mach es im Wohnzimmer gemütlich", "gemuetlich"),
    ("Mach mal romantische Stimmung", "romantisch"), ("Ich möchte lesen", "lesen"), ("Mach Partystimmung", "party"), ("Mach alles bettfertig", "schlafen"),
    ("Mach eine Stimmung wie am Strand", "frei"), ("Zauber uns eine Halloweenstimmung", "frei"), ("Kannst du es gemütlich machen?", "gemuetlich"),
    ("Wir haben gestern einen Film geschaut", None), ("Welchen Film schauen wir?", None), ("Morgen schauen wir einen Film", None), ("Heute Abend ist Party bei Tom", None),
    ("Meine Stimmung ist mies", None), ("Es war sehr gemütlich", None), ("Stell das Licht im Wohnzimmer auf gemütlich", None), ("Setz Partyhüte auf die Liste", None),
    ("Wie ist die Stimmung?", None), ("Mach mir einen Kaffee", None), ("Wir wollen nicht lesen", None), ("Aktiviere die Szene Filmabend", None),
])
def test_moods(text, mood):
    assert wishes.mood_of(text) == mood


def test_proposes_then_waits_for_yes(home):
    home["radio"], home["covers"] = {"player": "erika"}, [{"entity_id": "cover.wz", "name": "Rollladen Wohnzimmer", "state": "open"}, {"entity_id": "cover.bad", "name": "Rollladen Bad", "state": "open"}]
    said = wishes.handle("Wir schauen einen Film", "Alex")
    assert "Wohnzimmer auf 15 Prozent" in said and "Rollladen Wohnzimmer zu" in said and "Radio aus" in said and "Bad" not in said and said.endswith("?")
    assert home["calls"] == []                       # noch nichts passiert
    assert wishes.handle("ja bitte", "Alex") in wishes.DONE["film"]
    assert ("light", "turn_on", {"entity_id": "light.wohnzimmer", "brightness_pct": 15}) in home["calls"] and ("cover", "close_cover", {"entity_id": "cover.wz"}) in home["calls"] and len(home["calls"]) == 3


def test_no_and_other_topics_change_nothing(home):
    wishes.handle("Mach es gemütlich", "Alex")
    assert "bleibt" in (s := wishes.handle("nein", "Alex")) or "lasse" in s
    wishes.handle("Mach es gemütlich", "Alex")
    assert wishes.handle("Wie wird das Wetter?", "Alex") is None and wishes.handle("ja", "Alex") is None
    wishes.handle("Mach es gemütlich", "Alex")
    assert wishes.handle("ja", "Robin") is None      # nur wer gefragt hat
    assert home["calls"] == []


@pytest.mark.parametrize("answer,entity,data", [
    ("ja, aber etwas heller", "light.wohnzimmer", {"brightness_pct": 50}), ("lieber 40 Prozent", "light.wohnzimmer", {"brightness_pct": 40}), ("nein, lieber im Flur", "light.flur", {"brightness_pct": 30}),
    ("dunkler", "light.wohnzimmer", {"brightness_pct": 20}),
])
def test_change_on_the_way(home, answer, entity, data):
    wishes.handle("Mach es gemütlich", "Alex")
    wishes.handle(answer, "Alex")
    assert home["calls"] == [("light", "turn_on", {"entity_id": entity, **data})]


def test_learns_and_stops_asking(home):
    for _ in range(3):
        assert wishes.handle("Mach es gemütlich", "Alex").endswith("?")
        wishes.handle("ja, 25 Prozent" if not home["calls"] else "ja", "Alex")
    said = wishes.handle("Mach es gemütlich", "Alex")
    assert said.startswith("Wie immer: Wohnzimmer auf 25 Prozent") and len(home["calls"]) == 4


def test_undo_restores_only_what_changed(home):
    wishes.handle("Mach es gemütlich", "Alex")
    wishes.handle("ja", "Alex")
    home["calls"].clear()
    assert "wie vorher" in wishes.handle("Mach es wieder wie vorher", "Alex")
    assert home["calls"] == [("light", "turn_on", {"entity_id": "light.wohnzimmer", "brightness": 200})]
    assert wishes.handle("Mach es wieder wie vorher", "Alex") is None


def test_asks_for_room_when_unclear(home):
    home["lights"] = [lamp("light.a", "Küche"), lamp("light.b", "Büro")]
    assert "Wo soll ich" in wishes.handle("Mach es gemütlich", "Alex")
    assert "Im Bad habe ich keine Lampe" in wishes.handle("Mach es im Bad gemütlich", "Alex")
    assert "Küche auf 30 Prozent" in wishes.handle("in der Küche", "Alex")


def test_household_without_lights(home, monkeypatch):
    from app.services import equipment
    home["lights"] = []
    monkeypatch.setattr(equipment, "home_assistant", lambda: "fehlt")
    assert "nicht eingerichtet" in wishes.handle("Mach es gemütlich", "Alex")
    assert wishes.handle("Wir schauen einen Film", "Alex") is None


def test_free_wish_uses_model_only_for_values(home, monkeypatch):
    from app.brain import llm_client, no_llm
    monkeypatch.setattr(no_llm, "active", lambda: False)
    replies = ['Gern! {"name": "Strand", "helligkeit": 900, "farbe": "gelb"}', "keine Ahnung"]
    monkeypatch.setattr(llm_client.LLMRouter, "generate", lambda self, p, timeout_seconds=0: {"reply": replies.pop(0)})
    assert "Kinderzimmer gelb auf 100 Prozent" in wishes.handle("Mach im Kinderzimmer eine Stimmung wie auf dem Mars", "Alex")
    assert "Filmabend" in wishes.handle("Mach eine Stimmung wie in Paris", "Alex")


def test_free_wish_without_model(home, monkeypatch):
    from app.brain import no_llm
    monkeypatch.setattr(no_llm, "active", lambda: True)
    assert "kann ich aber" in wishes.handle("Mach eine Stimmung wie in Paris", "Alex")
    assert "Kinderzimmer grün auf 45 Prozent" in wishes.handle("Mach im Kinderzimmer eine Stimmung wie im Dschungel", "Alex")
    said = wishes.handle("Zauber uns eine Unterwasserstimmung", "Alex")
    assert "Wohnzimmer auf 40 Prozent" in said and "Blau wäre schöner" in said


def test_broken_device_is_reported(home, monkeypatch):
    from app.services.homeassistant_service import HomeAssistantService as H
    monkeypatch.setattr(H, "call_service", lambda self, *a: False)
    wishes.handle("Mach es gemütlich", "Alex")
    assert "nicht geklappt" in wishes.handle("ja", "Alex")
    assert not wishes._state().get("moods")


def test_garage_door_is_never_moved(monkeypatch, temp_db):
    from app.services.homeassistant_service import HomeAssistantService as H
    rows = [{"entity_id": "cover.tor", "state": "open", "attributes": {"device_class": "garage"}}, {"entity_id": "cover.x", "state": "open", "attributes": {}},
            {"entity_id": "cover.r", "state": "open", "attributes": {"device_class": "shutter", "friendly_name": "R"}}]
    monkeypatch.setattr(H, "get_states", lambda self, *a, **k: rows)
    assert [c["entity_id"] for c in wishes._covers()] == ["cover.r"]


# ── Charakter ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,who", [("Sei ein bisschen frecher", "frech"), ("Sprich norddeutsch", "norddeutsch"), ("Kannst du netter sein?", "herzlich"), ("Sei mal trockener", "trocken")])
def test_character_by_voice(temp_db, text, who):
    assert character.command(text) == character.CHARACTERS[who]["sample"]
    assert character.current() == who
    character.command("Sei wieder normal")
    assert character.current() == "normal" and character.prompt_line() == ""


@pytest.mark.parametrize("text", ["Sei nicht so frech", "Sprich Englisch", "Ist die Wäsche trocken?", "Sprich leiser", "Was heißt frech auf Englisch?", "Der Hund ist frech", "Sei still"])
def test_not_a_character(temp_db, text):
    assert character.command(text) is None


def test_character_steps_back_when_serious(temp_db):
    character.save("frech")
    assert character.prompt_line("Wie viele Einwohner hat Kiel?") == ""
    assert "frech" in character.prompt_line("Was hältst du von Montagen?") and character.prompt_line("Meine Oma ist gestorben") == ""


def test_character_reaches_prompt_and_smalltalk(temp_db, monkeypatch):
    from app.brain import no_llm
    character.save("norddeutsch")
    assert no_llm.smalltalk("Danke", "Alex") in character.CHARACTERS["norddeutsch"]["talk"]["danke"]
    assert no_llm.smalltalk("Hallo", "") in ("Moin!", "Moin, wat gibt dat?")


# ── Morgensendung ─────────────────────────────────────────────────────

FACTS = ["Das Wetter: Regen, 4 Grad, höchstens 7 Grad.", "Heute hast du 1 Termin: um 14:30 Uhr Zahnarzt."]


def _say(monkeypatch, text):
    from app.services import narration
    monkeypatch.setattr(narration, "generate", lambda *a, **k: text)


def test_moderation_never_loses_an_appointment(temp_db, monkeypatch):
    _say(monkeypatch, "Guten Morgen Alex, willkommen in diesem Tag! Draußen regnet es bei 4 Grad, also Jacke an und los geht es.")
    assert "um 14:30 Uhr Zahnarzt" in moderation.build("Alex", FACTS)


def test_moderation_rejects_wrong_owner(temp_db, monkeypatch):
    _say(monkeypatch, "Draußen regnet es bei 4 Grad und höchstens 7 Grad. Ich habe heute um 14:30 Uhr einen Termin beim Zahnarzt. Hab einen schönen Tag!")
    assert "Heute hast du 1 Termin" in moderation.build("Alex", FACTS)


def test_moderation_without_model(temp_db, monkeypatch):
    _say(monkeypatch, None)
    out = moderation.build("Alex", FACTS)
    assert all(f in out for f in FACTS) and "Alex" in out
    assert "nichts Besonderes" in moderation.build(None, [])


def test_moderation_replaces_briefing_only_if_wanted(temp_db, monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {"plus": {"moderation": False}})
    assert not moderation.enabled()
    monkeypatch.setattr(equipment, "config", lambda: {})
    assert moderation.enabled()


@pytest.mark.parametrize("text,yes", [("Mach deine Morgensendung", True), ("Moderier mir den Tag", True), ("Mach eine Morgenshow", True), ("Wann kommt die Morgenshow im Radio?", False), ("Guten Morgen", False)])
def test_moderation_words(text, yes):
    assert moderation.wanted(text) is yes


# ── Geschichten ───────────────────────────────────────────────────────

def test_story_with_names_and_robot(temp_db, monkeypatch):
    from app.services import household_people
    monkeypatch.setattr(household_people, "named", lambda text, names=None: ["Mika"] if "Mika" in text else [])
    monkeypatch.setattr(stories, "_robot", lambda: "Flitzi")
    text = stories.instruction("Erzähl eine Gutenachtgeschichte mit Mika und dem Roboter", "Alex")
    assert "Mika" in text and "Flitzi" in text and "Fortsetzung" not in text
    out = stories.fixed("Erzähl Mika eine Geschichte", "Alex")
    assert "Mika" in out and "Flitzi" in out and "{" not in out


def test_story_continues(temp_db):
    from app.database.db import get_connection
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        for role, msg in (("user", "Erzähl mir eine Gutenachtgeschichte"), ("assistant", "Der Fuchs lief los. " * 30 + "Er fand eine blaue Laterne.")):
            conn.execute("INSERT INTO conversation_messages(role, message, person_name, created_at) VALUES (?,?,?,?)", (role, msg, "Alex", now))
    assert "blaue Laterne" in stories.instruction("Wie geht die Geschichte weiter?", "Alex")
    assert "blaue Laterne" not in stories.instruction("Erzähl eine neue Geschichte", "Alex")
    assert stories.last_story("Robin") == ""


def test_story_words():
    assert not stories.wanted("Erzähl mir was über die Geschichte der Stadt Kiel") and not stories.wanted("Wie wird das Wetter?") and stories.wanted("Noch eine Geschichte bitte")


def test_long_answer_only_for_stories(temp_db):
    from app.brain import compact_prompt as C
    payload = {"context": {"known_person": "Alex"}, "messages": [{"role": "system", "content": "x"}, {"role": "user", "content": "Erzähl eine Gutenachtgeschichte"}], "llm_long": True, "llm_max_tokens": 300}
    out = C.adapt(payload)
    assert out["llm_max_tokens"] == stories.MAX_TOKENS and "GESCHICHTE:" in out["messages"][0]["content"]
    payload["messages"][1]["content"] = "Schreib ein Gedicht"
    assert C.adapt(payload)["llm_max_tokens"] == C.LONG_TOKENS


# ── Wochenrückblick ───────────────────────────────────────────────────

def test_week_period():
    tz = timezone.utc
    assert week_review.period(datetime(2026, 12, 27, 18, 30, tzinfo=tz))[2] == "diese"
    first, last, which = week_review.period(datetime(2026, 12, 23, 9, tzinfo=tz))
    assert (first.isoformat(), last.isoformat(), which) == ("2026-12-14", "2026-12-20", "letzte")


def test_week_review_in_empty_house(temp_db, monkeypatch):
    monkeypatch.setattr(week_review, "_outlook", lambda *a: [])
    monkeypatch.setattr(week_review, "SOURCES", tuple(f for f in week_review.SOURCES if f.__name__ != "_outlook"))
    assert week_review.build({}, datetime(2026, 12, 27, 18, 30, tzinfo=timezone.utc)) is None
    assert "zu wenig" in week_review.handle("Wie war unsere Woche?")


def test_week_energy_compares_with_week_before(temp_db, monkeypatch):
    from app.database.db import get_connection, write_state
    from app.modules.pv import today as T
    from app.services.homeassistant_service import HomeAssistantService as H
    monkeypatch.setattr(T, "energy_for_day", lambda cfg, d, *a, **k: {"house_kwh": 9.0, "pv_kwh": 20.0 if d.day == 22 else 5.0})
    monkeypatch.setattr(H, "__init__", lambda self: setattr(self, "provider", type("P", (), {"_get": lambda s, p: []})()))
    with get_connection() as conn:
        write_state(conn, week_review.KEY, {"mean": {"2026-12-14": 10.0}})
    cfg = {"pv": {"enabled": True, "sensors": {"power": "a", "grid": "b"}}}
    from datetime import date
    out = week_review._energy(cfg, date(2026, 12, 21), date(2026, 12, 27), timezone.utc)
    assert "10 Prozent weniger" in out[0] and "50 Kilowattstunden" in out[1] and "Dienstag" in out[1]


def test_week_review_once_on_sunday(temp_db, monkeypatch):
    monkeypatch.setattr(week_review, "build", lambda cfg, now: "Text")
    said: list = []
    sunday = datetime(2026, 12, 27, 18, 31, tzinfo=timezone.utc)
    week_review.tick({}, sunday - timedelta(minutes=5), said.append)
    week_review.tick({}, sunday, said.append)
    week_review.tick({}, sunday + timedelta(minutes=1), said.append)
    week_review.tick({}, sunday - timedelta(days=1), said.append)
    assert said == ["Text"]
    week_review.tick({"plus": {"week_review": False}}, sunday + timedelta(days=7), said.append)
    assert said == ["Text"]


def test_config_is_cleaned():
    from app.modules.plus import normalize_config
    assert normalize_config({"character": "böse", "week_review_time": "99:99"}) == {"character": "normal", "moderation": True, "week_review": True, "week_review_time": "18:30"}
