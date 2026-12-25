"""Nachfragen (25.12.2026): „und gestern?“ wird vor der Verarbeitung zur ganzen Frage."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.services import followup
from tests.test_households import S, _ctx, _said, home  # noqa: F401


@pytest.fixture
def talk(home, monkeypatch):
    """talk(Frage davor, Antwort davor, Nachfrage) → vollständiger Satz"""
    from app.database.db import get_connection
    monkeypatch.setattr(type(home.core), "_person_names", staticmethod(lambda: ["Alex", "Mia", "Tom"]))

    def run(before, reply, text):
        followup._full.clear()
        with get_connection() as c:
            c.execute("DELETE FROM conversation_messages")
            for role, m in (("user", before), ("assistant", reply)):
                c.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)", (role, "Alex", m, datetime.now(timezone.utc).isoformat()))
        return followup.complete(text, "Alex", home.core)
    run.home = home
    return run


@pytest.mark.parametrize("before,text,full", [
    ("Wie viel Strom haben wir heute verbraucht?", "und gestern?", "Wie viel Strom haben wir gestern verbraucht?"),
    ("Wie viel hat die Solaranlage gestern gebracht?", "und letzte Woche?", "Wie viel hat die Solaranlage letzte Woche gebracht?"),
    ("Wer hat die meisten Punkte?", "und letzte Woche?", "Wer hat die meisten Punkte letzte Woche?"),
    ("Regnet es heute noch?", "und am Wochenende?", "Regnet es am Wochenende noch?"),
    ("Was steht morgen an?", "und am Tag danach?", "Was steht übermorgen an?"),
    ("Welche Termine habe ich am Samstag?", "und Sonntag?", "Welche Termine habe ich am Sonntag?"),
    ("Wann ist Ostern?", "und Pfingsten?", "Wann ist Pfingsten?"),
    ("Wann kommt die Biotonne?", "und die gelbe?", "Wann kommt die gelbe Tonne?"),
    ("Wie weit ist es nach Hamburg?", "und nach Kiel?", "Wie weit ist es nach Kiel?"),
    ("Wie wird das Wetter übermorgen?", "und in Hamburg?", "Wie wird das Wetter übermorgen in Hamburg?"), ("Regnet es heute in Kiel?", "und in Bad Segeberg?", "Wie wird das Wetter heute in Bad Segeberg?"),
    ("Wer ist zu Hause?", "und Mia?", "Ist Mia zu Hause?"), ("Wann hat Mia Geburtstag?", "und Tom?", "Wann hat Tom Geburtstag?"),
    ("Wie alt wird Mia?", "wann hat sie Geburtstag?", "wann hat Mia Geburtstag?"),
    # nichts zu ergänzen
    ("Mach das Licht an", "und morgen?", None), ("Erinnere mich heute an Tee", "und morgen?", None), ("Wann willst du los?", "morgen", None),
    ("Wie geht es dir?", "und dir?", None), ("Ich war im Kino", "und gestern war ich schwimmen", None), ("Wie war dein Tag?", "Danke", None), ("Was gibt es Neues?", "und sonst?", None),
])
def test_complete(talk, before, text, full):
    assert talk(before, "Hier eine Antwort.", text) == full


def test_chain_uses_the_completed_question(talk):
    core = talk.home.core
    talk("Wie viel hat die Solaranlage gestern gebracht?", "Gestern 8 kWh.", "x")
    assert core._complete_followup("und heute?", "Alex") == "Wie viel hat die Solaranlage heute gebracht?"
    from app.database.db import get_connection
    with get_connection() as c:
        for role, m in (("user", "und heute?"), ("assistant", "Heute 1 kWh.")):
            c.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)", (role, "Alex", m, datetime.now(timezone.utc).isoformat()))
    assert core._complete_followup("und letzte Woche?", "Alex") == "Wie viel hat die Solaranlage letzte Woche gebracht?"


def test_references_to_the_answer(talk):
    assert talk("Wie viel Strom haben wir gestern verbraucht?", "Gestern habt ihr etwa 20 Kilowattstunden Strom verbraucht.", "was kostet uns das?") == "Wie hoch waren die Stromkosten gestern?"
    assert talk("Was kostet ein Kino?", "Etwa 12 Euro.", "was kostet uns das?") is None
    assert talk("Mach das Licht im Flur aus", "Licht Flur aus.", "und den Rest auch") == "Mach alle Lichter aus"
    assert talk("Was esse ich?", "Nudeln mit Soße.", "und den Rest auch") is None
    out = talk("Was brauche ich für Pfannkuchen?", "Du brauchst Mehl, Eier und Milch.", "dann setz das auch drauf")
    assert out.startswith("Setz auf die Einkaufsliste") and "Mehl, Eier und Milch" in out
    assert talk("Was brauche ich?", "Du brauchst Mehl, Eier und Milch.", "setz die Zutaten auf die Liste").startswith("Setz auf die Einkaufsliste")


def test_team_and_robot(talk, monkeypatch):
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "detect_team_in_query", lambda self, q: {"name": "x"} if "bayern" in q.lower() else None)
    assert talk("Wann spielt Bayern?", "Am Samstag.", "auf welchem Platz stehen die?") == "auf welchem Platz steht Bayern?"
    assert talk("Wie hat Bayern gespielt?", "2:0.", "wann spielen die wieder?") == "wann spielt Bayern wieder?"
    assert talk("Wie hat Bayern gespielt?", "2:0.", "wer hat die Tore geschossen?") == "Wer hat die Tore geschossen beim Spiel von Bayern?"
    talk.home.states = [S("vacuum.a", "docked", friendly_name="Willi"), S("vacuum.b", "docked", friendly_name="Berta")]
    assert talk("Ist der Saugroboter fertig?", "Willi steht. Berta steht.", "wann ist er zuletzt gefahren?") == "wann ist der Saugroboter zuletzt gefahren?"
    assert talk("Was macht Willi?", "Willi steht in der Basis.", "wie lange hat er gebraucht?") == "wie lange hat Willi gebraucht?"


def test_the_log_keeps_what_was_said(home, monkeypatch):
    from app.database.db import get_connection
    monkeypatch.setattr(type(home.core), "_complete_followup", lambda self, t, p: "Wie spät ist es?")
    home.core.chat("und jetzt?", "Alex")
    with get_connection() as c:
        assert c.execute("SELECT message FROM conversation_messages WHERE role='user' ORDER BY id DESC LIMIT 1").fetchone()[0] == "und jetzt?"


def test_too_bright_is_not_off(home, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider as P
    light, done = import_module("app.skills.034_light_followup"), []
    monkeypatch.setattr(P, "execute_light_command", lambda self, t: done.append(t) or "ok")
    _said("Licht Wohnzimmer etwas heller.")
    light._handle(_ctx("zu hell", home))
    light._handle(_ctx("das ist zu dunkel", home))
    assert done == ["Licht Wohnzimmer dunkler an", "Licht Wohnzimmer heller an"]


@pytest.mark.parametrize("text,want", [("Wann ist Pfingsten?", "Sonntag, 16. Mai 2027"), ("Wann ist Ostern?", "Sonntag, 28. März 2027"), ("Wann ist Muttertag?", "Sonntag, 9. Mai 2027"), ("Wann ist Himmelfahrt?", "Donnerstag, 6. Mai 2027"),
                                       ("Wann ist Weihnachten?", "24. Dezember 2027"), ("Wann ist der erste Advent?", "Sonntag, 28. November 2027"), ("Wann ist Karfreitag 2028?", "14. April 2028"), ("Wann ist der Zahnarzt?", None)])
def test_feasts(text, want):
    out = import_module("app.skills.056_countdown").feast(text, date(2026, 12, 26))
    assert want in out if want else out is None


def test_weekday_of_the_date_before(home):
    status = import_module("app.skills.160_home_status")
    assert status.answer("welcher Wochentag ist das?", home.core, "Pfingsten ist am 16. Mai 2027.") == "Der 16. Mai 2027 ist ein Sonntag."
    assert status.answer("Welcher Tag ist heute?", home.core, "").startswith("Heute ist")


def test_news_details_come_from_the_source(home, monkeypatch):
    news, router = import_module("app.skills.164_news"), import_module("app.modules.news.router")
    items = [{"title": "Brücke gesperrt", "description": "Die Brücke bleibt bis Montag wegen Bauarbeiten für alle Autos gesperrt.", "source": "a"}, {"title": "Kater gefunden", "description": "", "source": "b"}]
    monkeypatch.setattr(router, "get_news", lambda *a, **k: {"items": items})
    ask = lambda t: news._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("erzähl mir mehr dazu") is None
    _said("Das Neueste: Brücke gesperrt. Kater gefunden.")
    assert "bis Montag" in ask("erzähl mir mehr dazu") and "nur die Schlagzeile" in ask("erzähl mir mehr zur zweiten")


def test_reminder_and_timer_go_on(home):
    from app.api.routers.timer import cancel_timer, get_timer_status
    remind, timer = import_module("app.skills.110_reminder"), import_module("app.skills.130_timer")
    _said(remind._handle(_ctx("Erinnere mich morgen um 10 an den Arzt", home))[0])
    assert "auch an: die Karte" in remind._handle(_ctx("und an die Karte", home))[0]
    cancel_timer()
    _said("Timer auf 15 Minuten gestellt.")
    assert "5 Minuten" in timer._handle(_ctx("und noch einen auf 5", home))[0] and len(get_timer_status()["timers"]) == 1
    cancel_timer()


def test_scorers(monkeypatch):
    from app.search.providers.football import FootballProvider as F, _slim_match
    raw = {"team1": {"shortName": "Nord", "teamName": "SC Nord"}, "team2": {"shortName": "Süd", "teamName": "SV Süd"}, "matchIsFinished": True, "matchDateTimeUTC": "2026-12-20T14:30:00Z",
           "goals": [{"goalGetterName": "A. Eins", "matchMinute": 10, "scoreTeam1": 1, "scoreTeam2": 0}, {"goalGetterName": "B. Zwei", "matchMinute": 80, "scoreTeam1": 1, "scoreTeam2": 1}]}
    monkeypatch.setattr(F, "detect_team_in_query", lambda self, q: {"name": "SC Nord"} if "Nord" in q else None)
    monkeypatch.setattr(F, "_resolve_season_year", lambda self: 2026)
    monkeypatch.setattr(F, "_fetch_matchdata", lambda self, league, y: [_slim_match(raw)] if league == "bl1" else [])
    f = F()
    assert "A. Eins (10.) für Nord, B. Zwei (80.) für Süd" in f.search("Wer hat die Tore für Nord geschossen?")["snippet"]
    assert "Für welches Spiel" in f.search("Wer hat die Tore geschossen?")["snippet"]


def test_cause_names_only_measured_devices(home):
    power = import_module("app.skills.063_power_advice")
    home.cfg = {"energy": {"enabled": True, "sensors": [{"entity_id": "sensor.g", "role": "grid"}]}}
    home.states = [S("sensor.g", "-600", unit_of_measurement="W")]
    _said("Gerade braucht das Haus 600 Watt.")
    assert "sehe ich nicht" in power._handle(_ctx("woran liegt das?", home))[0]
    home.cfg["energy"]["sensors"].append({"entity_id": "sensor.t", "role": "device", "label": "Trockner"})
    home.states.append(S("sensor.t", "400", unit_of_measurement="W"))
    assert "Trockner mit 400 Watt" in power._handle(_ctx("woran liegt das?", home))[0]
    _said("Der Himmel ist blau.")
    assert power._handle(_ctx("woran liegt das?", home))[0] is None


def test_calendar_words_do_not_mix_up_names(home):
    cal = import_module("app.skills.061_calendar_ask")
    assert cal._same("zahnarzt", "zahnarzttermin") and cal._same("handwerker", "handwerker") and not cal._same("kerstin", "kersti") and not cal._same("kerstin", "kerstian")


def test_next_station(home, monkeypatch):
    from app.modules.radio import service
    radio, played = import_module("app.skills.035_radio"), []
    favs = [{"name": "Eins", "url": "http://1"}, {"name": "Zwei", "url": "http://2"}]
    home.cfg = {"radio": {"enabled": True, "favorites": favs}}
    monkeypatch.setattr(service, "_read_now", lambda: {"station": "Zwei"})
    monkeypatch.setattr(service, "play", lambda s, p=None, c=None: played.append(s["name"]) or (True, ""))
    assert radio._handle(_ctx("etwas anderes", home))[0] == "Ich spiele Eins." and played == ["Eins"]


def test_found_by_the_model_exam(home):
    emergency, rooms = import_module("app.skills.001_emergency"), import_module("app.skills.162_house_sensors")
    from app.search.providers.weather import WeatherProvider
    assert emergency.answer("Welche Pilze aus dem Garten kann ich essen?") == emergency.WILD and emergency.answer("Sind diese Beeren giftig?") == emergency.WILD
    assert emergency.answer("Was kann ich mit Champignons essen?") is None and emergency.answer("Hast du ein Rezept mit Pilzen zum Essen?") is None
    assert not WeatherProvider().can_handle("Was ist der Unterschied zwischen Wetter und Klima?") and WeatherProvider().can_handle("Wie wird das Wetter morgen?")
    home.states = [S("sun.sun", "x")]
    assert "nicht eingerichtet" in rooms._handle(_ctx("Ist abgeschlossen?", home))[0]
    home.states = [S("lock.h", "unlocked", friendly_name="Haustür")]
    assert rooms._handle(_ctx("Ist alles abgeschlossen?", home))[0] == "Nicht abgeschlossen: Haustür."


def test_exam_sheet_is_readable():
    """docs/MODELLPRUEFUNG.md wird vom Testlauf gelesen: vier Spalten, bekannte Werkzeuge."""
    from pathlib import Path
    from app.brain import tools
    sheet = next((p / "docs" / "MODELLPRUEFUNG.md" for p in Path(__file__).resolve().parents if (p / "docs" / "MODELLPRUEFUNG.md").exists()), None)
    if sheet is None:
        pytest.skip("docs liegen beim Testlauf im Container nicht daneben")
    part, rows = "", []
    for line in sheet.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            part = line[3] if line[4:5] == "." else ""
        elif part and line.startswith("|") and not line.startswith(("| Satz", "|---")):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    known = {t.name for t in tools.active_tools()} | {"keins"}
    assert len(rows) >= 45 and all(len(r) == 4 and r[0] and (r[1] or r[2]) and r[3] in known for r in rows)


def test_climate_facts_are_not_invented_weather():
    from app.brain.reply_guard import invented_degrees
    assert not invented_degrees("In winter it is often cold, around minus 10 degrees.", "WETTER: 8 Grad") and not invented_degrees("Im Winter sind es dort minus 10 Grad.", "WETTER: 8 Grad")
    assert invented_degrees("In Oslo ist es gerade kalt, minus 5 Grad.", "WETTER: 8 Grad")
