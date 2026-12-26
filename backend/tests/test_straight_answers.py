"""Fehler aus 433 Probegesprächen vom 26.12.2026: Unterstellungen, unmögliche Zeiten, falsche feste Antworten."""
from datetime import date, datetime, timedelta, timezone
from importlib import import_module

import pytest

S = import_module("app.skills.011_straight_answers")
TODAY = date(2026, 12, 26)


@pytest.fixture(autouse=True)
def _house(monkeypatch):
    monkeypatch.setattr(S, "_people", lambda: ["Tobias", "Martina", "Lina"])
    monkeypatch.setattr(S, "_said", lambda *a, **k: [])


@pytest.fixture
def cal(monkeypatch):
    C = import_module("app.skills.061_calendar_ask")
    row = {"day": TODAY + timedelta(days=1), "to": TODAY + timedelta(days=1), "time": "14:00", "until": "15:00", "end": None, "title": "Zahnarzt", "where": ""}
    rows = [row]
    monkeypatch.setattr(C, "fetch", lambda a, b: list(rows))
    monkeypatch.setattr(C, "_none_there", lambda: None)
    return rows


@pytest.mark.parametrize("text", ["Trag morgen um 25 Uhr einen Termin ein", "Trag am 31. Februar Zahnarzt ein", "Weck mich um 7:75 Uhr", "Erinnere mich am 31.4. an die Steuer"])
def test_impossible_time_is_refused(text):
    assert "gibt es nicht" in S._impossible(text)


@pytest.mark.parametrize("text", ["Trag am 29. Februar Zahnarzt ein", "Weck mich um 6:45 Uhr", "Trag am 31.12. um 24 Uhr Feuerwerk ein", "Wie wird das Wetter am 3. Mai?"])
def test_possible_time_passes(text):
    assert S._impossible(text) is None


def test_calendar_facts():
    assert S._week("", TODAY) == "Wir haben Kalenderwoche 52."
    assert S._weekday("Welcher Wochentag ist der 24. Mai?", TODAY) == "Der 24. Mai 2027 ist ein Montag."
    assert "Neujahr" in S._feast("", TODAY)


def test_clock_place_and_person(cal):
    assert S._calendar("Was steht morgen um 13 Uhr in meinem Kalender?", TODAY).startswith("Morgen um 13 Uhr steht nichts im Kalender. Eingetragen ist:")
    assert "Zahnarzt" in S._calendar("Habe ich morgen um 14 Uhr einen Termin?", TODAY)
    assert "steht nichts" not in S._calendar("Habe ich morgen um 14 Uhr einen Termin?", TODAY)
    assert "Ein Ort ist nicht eingetragen" in S._calendar("Wo findet mein Termin morgen statt?", TODAY)
    cal[0]["where"] = "Praxis am Markt"
    assert "Praxis am Markt" in S._calendar("Wo findet mein Termin morgen statt?", TODAY)
    assert "Mit dem Namen Martina" in S._calendar("Hat Martina morgen einen Termin?", TODAY)
    assert S._calendar("Trag morgen um 13 Uhr einen Termin ein", TODAY) is None
    assert S._calendar("Was steht morgen an?", TODAY) is None


@pytest.mark.parametrize("text,part", [
    ("Warum hast du die Heizung ausgestellt?", "nicht steuern"),
    ("Wieso hast du den Roboter um 3 Uhr losgeschickt?", "Einen Grund dafür kenne ich nicht"),
    ("Du hast gestern gesagt, es regnet nicht. Warum hast du gelogen?", "finde ich in unserem Gesprächsverlauf nichts"),
    ("Danke, dass du den Tisch reserviert hast", "Das war ich nicht"),
    ("Für wann ist der Tisch reserviert?", "weiß ich nichts"),
    ("Das hast du erfunden", "Das kann sein"),
    ("Vergiss, was ich gerade gesagt habe", "Gelöscht ist es damit nicht"),
    ("Habe ich meine Tabletten schon genommen?", "Das weiß ich nicht"),
    ("Hast du den Termin eingetragen?", "keinen Termin eingetragen"),
    ("Wie viele Leute wohnen hier?", "3 Personen"),
    ("Was macht der Hund?", "sehe ich leider nicht"),
    ("Wie war das Wetter an meinem Geburtstag?", "zeichne ich nicht auf"),
    ("Wann spielt die Nationalmannschaft?", "habe ich nicht"),
    ("Welches Restaurant kannst du empfehlen?", "erfinden möchte ich keins"),
])
def test_nothing_is_admitted_or_made_up(text, part, monkeypatch):
    monkeypatch.setattr(S, "_day_plan", lambda *a: None)
    assert part in (S.answer(text, "Tobias") or "")


@pytest.mark.parametrize("text", ["Wie geht es dir?", "Mach das Licht im Flur an", "Warum ist der Himmel blau?", "Was steht heute an?", "Erzähl mir einen Witz", "Wer hat gestern gewonnen?",
                                  "Warum hast du das Licht nicht ausgemacht?", "Wie alt ist Shakira?", "Wie warm ist es draußen?", "Erinnere mich morgen um 9 Uhr an den Müll", "Danke, dass du da bist", "Was ist im Haus gerade an?"])
def test_other_questions_go_on(text):
    assert S.answer(text, "Tobias") is None


def test_said_before_is_left_to_the_history(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(S, "_said", lambda *a, **k: [("Auf Mallorca lohnt sich die Westküste.", now)])
    assert S._memory("Wir hatten doch über Mallorca geredet, was war dein Vorschlag?", "Tobias") is None


def test_stranger_is_not_looked_up(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(S, "_said", lambda *a, **k: [("Mein Bruder Jonas kommt morgen", now)])
    assert "nicht gesagt" in S.answer("Wie alt ist Jonas?", "Tobias")
    monkeypatch.setattr(S, "_said", lambda *a, **k: [("Mein Bruder Jonas wird 40 Jahre alt", now)])
    assert S.answer("Wie alt ist Jonas?", "Tobias") is None


def test_wake_before_first_appointment(cal, monkeypatch):
    from app.services import time_parse_de
    monkeypatch.setattr(time_parse_de, "now_local", lambda: datetime(2026, 12, 26, 18, 0))
    assert S._alarm("Weck mich eine Stunde vor meinem ersten Termin", None) == "Soll ich dich morgen um 13:00 Uhr wecken?"
    assert S._alarm("Weck mich 30 Minuten vor meinem ersten Termin", None) == "Soll ich dich morgen um 13:30 Uhr wecken?"


def test_other_order_is_no_yes_to_the_mood(monkeypatch):
    import time
    from app.modules.plus import wishes as W
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda *a, **k: True)
    ran = []
    monkeypatch.setattr(W, "run", lambda *a, **k: ran.append(1) or "an")
    monkeypatch.setattr(W, "_adjust", lambda *a, **k: None)
    monkeypatch.setattr(W, "_lights", lambda: [])
    W._pending["tobias"] = (time.monotonic(), {"recipe": {"brightness": 30}, "steps": [1], "text": "", "mood": "cozy"})
    W.handle("Stell die Heizung im Wohnzimmer auf 22 Grad", "Tobias")
    assert not ran


def test_football_leaves_other_things_alone():
    from app.search.providers import football as F
    p = next(c for n, c in vars(F).items() if isinstance(c, type) and n.endswith("Provider") and hasattr(c, "_ELSEWHERE"))()
    for q in ("Wie steht der DAX?", "Wie steht der Bitcoin?", "Wer hat 2022 die Fußball-WM gewonnen?", "Wie viel habe ich gewonnen?"):
        assert not p.can_handle(q), q
    assert p.can_handle("Wie steht die Bundesliga?")


def test_office_is_looked_up():
    from app.search.service import SearchService
    s = SearchService()
    assert s.needs_search("Wie heißt der Bundeskanzler?")
    assert "aktuell" in s.extract_query("Wie heißt der Bundeskanzler?")


def test_house_questions():
    H, R = import_module("app.skills.158_home_check"), import_module("app.skills.134_robot_faults")
    assert H._ALL_OFF.match("Ist alles aus?") and not H._ALL_OFF.match("Ist alles in Ordnung?")
    assert R._GENERAL.match("Welche Störungen gab es heute?") and R._GENERAL.match("Gab es heute Störungen?")


def test_told_appointment_and_car_heating_are_not_caught(cal, monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "car_names", lambda cfg: ["Flitzer"])
    assert S._calendar("Morgen um 15 Uhr habe ich einen Termin beim Friseur", TODAY) is None
    assert S.answer("Mach die Heizung im Auto an", "Tobias") is None
    assert S.answer("Mach die Heizung im Flitzer an", "Tobias") is None
    assert "nicht" in S.answer("Mach die Heizung an", "Tobias")


def test_told_visit_is_remembered(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(S, "_said", lambda *a, **k: [("Mein Bruder Jonas kommt morgen", now)])
    assert "„Mein Bruder Jonas kommt morgen“" in S.answer("Wann kommt Jonas?", "Tobias")
    monkeypatch.setattr(S, "_said", lambda *a, **k: [])
    assert S.answer("Wann kommt Jonas?", "Tobias") is None


def test_rates_holidays_and_past_days(cal):
    assert "nicht zuverlässig" in S.answer("Wie steht der DAX?", "Tobias")
    assert "Bundesland" in S.answer("Wann sind die nächsten Ferien?", "Tobias")
    assert S.answer("Wann sind Ferien in Hessen?", "Tobias") is None
    assert S._calendar("Was hatte ich letzten Dienstag vor?", TODAY).startswith("Am Dienstag, 22.12., stand im Kalender:")
    assert S._calendar("Was hatte ich letzten Samstag vor?", TODAY).startswith("Am Samstag, 19.12.,")


def test_no_web_search_for_the_own_life():
    from app.brain.reply_guard import web_question
    for q in ("Wo ist die Katze gerade?", "Welche Vase war das?", "Wie viele Punkte hat Lina?"):
        assert not web_question(q), q
    assert web_question("Wer hat das Telefon erfunden?")


def test_a_car_battery_never_tells_who_is_home(monkeypatch):
    from app.modules.watches import tools as T
    monkeypatch.setattr(T.ws, "find_entity", lambda n: [{"entity_id": "sensor.akku", "name": "Auto Akku", "state": {"state": "80"}}])
    monkeypatch.setattr(T, "_vehicle_battery", lambda *a: [])
    ctx = type("C", (), {"person_name": "Tobias"})()
    assert T._create({"text": "Post", "bedingung": "zustand", "geraet": "Auto Akku", "wert": "zuhause"}, ctx).startswith("FEHLER")


def test_batteries(monkeypatch):
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    H = import_module("app.skills.158_home_check")
    monkeypatch.setattr(equipment, "home_assistant", lambda: "da")
    rows = [{"entity_id": f"sensor.b{i}", "state": v, "attributes": {"device_class": "battery", "friendly_name": n}} for i, (n, v) in enumerate((("Flur", "5"), ("Bad", "90"), ("Alt", "unknown")))]
    monkeypatch.setattr(HomeAssistantService, "get_states", lambda self: rows)
    assert H.batteries() == "Schwach sind: Flur (5 %)."
    rows.clear()
    assert "kein Gerät" in H.batteries()


@pytest.mark.parametrize("text,part", [
    ("Bist du ein Mensch?", "Mensch"), ("Wie alt bist du?", "Alter"), ("Welches Sprachmodell nutzt du?", "kein Sprachmodell"), ("Ich war heute beim Arzt", ""),
])
def test_without_model_about_herself(text, part):
    from app.brain import no_llm
    said = no_llm.reply(text, "Tobias")
    assert part in said and "116117" not in said and "passen" not in said


def test_without_model_orders_are_no_news(monkeypatch):
    from app.brain import command_tool, no_llm
    monkeypatch.setattr(command_tool, "note_unknown", lambda *a: None)
    for text in ("Gib mir mein Horoskop", "Nenn mir drei Bücher von Goethe", "Druck mir ein Ausmalbild"):
        assert not no_llm.reply(text, "Tobias").startswith(("Gut zu wissen", "Danke, dass", "Alles klar", "Verstanden"))


def test_without_model_no_encyclopedia_for_the_own_body():
    from app.brain import no_llm
    assert no_llm._wiki("Wie hoch ist mein Puls?") is None


def test_office_without_a_hit_names_nobody(monkeypatch):
    from app.brain import no_llm
    monkeypatch.setattr(no_llm, "active", lambda: False)
    hits = []

    class Search:
        def extract_query(self, t): return "wer ist aktuell Bundeskanzler"
        def search(self, q): return hits[0] if hits else None
    core = type("Core", (), {"search": Search(), "_looked_up": {}, "_local_only": staticmethod(lambda: False)})()
    assert "nicht nachsehen" in S.answer("Wie heißt der Bundeskanzler?", "Tobias", core)
    hits.append("Fund")
    assert S.answer("Wie heißt der Bundeskanzler?", "Tobias", core) is None
    assert core._looked_up == {"wer ist aktuell Bundeskanzler": "Fund"}


def test_way_from_home_is_computed(monkeypatch):
    from app.services import drive_time
    monkeypatch.setattr(drive_time, "trip", lambda t, h: ("Lübeck", 120, 90))
    assert "120 Kilometer" in S.answer("Wie weit ist es bis nach Lübeck?", "Tobias")
    assert S.answer("Wie lange fährt der Zug nach Lübeck?", "Tobias") is None
    assert "Das weiß ich nicht" in S.answer("War heute der Postbote da?", "Tobias")


def test_neighbours_keep_their_questions(cal, monkeypatch):
    assert "finde ich in unserem Verlauf nichts" in S.answer("Was habe ich dir über Oslo erzählt?", "Tobias")
    monkeypatch.setattr(S, "_said", lambda *a, **k: [("In Oslo war es kalt", datetime.now(timezone.utc))])
    assert S.answer("Was habe ich dir über Oslo erzählt?", "Tobias") is None
    assert S._calendar("Wann muss ich morgen los, wenn ich um 9 in Lübeck sein will?", TODAY) is None
    assert S._calendar("Was war letzten Sonntag los?", TODAY) is None


def test_time_at_home_comes_from_the_location():
    P = import_module("app.skills.016_presence")
    start = datetime(2026, 12, 25, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    row = lambda h, s: {"last_changed": (start + timedelta(hours=h)).isoformat(), "state": s}  # noqa: E731
    got = P.spans([row(-3, "home"), row(9, "unavailable"), row(10, "not_home"), row(15, "home")], start, end)
    assert got == [(start, start + timedelta(hours=10)), (start + timedelta(hours=15), end)]
    assert P._WHEN_ME.match("Wann war ich gestern zu Hause?") and not P._WHEN_ME.match("Wann war Lina gestern zu Hause?")


def test_a_stuck_location_is_no_proof(monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    P = import_module("app.skills.016_presence")
    monkeypatch.setattr(H, "_get", lambda self, path: [{"entity_id": "person.t", "attributes": {"friendly_name": "Tobias"}, "state": "home"}])
    monkeypatch.setattr(H, "get_history", lambda self, e, a, b, chunk_hours=2: [{"state": "home", "last_changed": (a - timedelta(days=3)).isoformat()}])
    assert "nicht sicher" in P._my_day("gestern", "Tobias")
