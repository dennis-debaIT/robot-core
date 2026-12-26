"""Runde 15 (26.12.2026): 85 unbekannte Gespräche als Gegenprobe zu Runde 14. Schwerpunkt: „er“, „es“, „das“ und kurze Zusätze."""
from __future__ import annotations

from importlib import import_module

import re

import pytest

from app.brain import reply_guard
from tests.test_followups import talk  # noqa: F401
from tests.test_households import _ctx, _said, home  # noqa: F401


@pytest.fixture
def robots(monkeypatch):
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(equipment, "robots", lambda cfg, domain="vacuum": [{"name": "Willi"}, {"name": "Berta"}] if domain == "vacuum" else [{"name": "Robin"}])


@pytest.mark.parametrize("before,reply,text,want", [
    ("Wie weit ist Willi?", "Willi ist voll geladen (100 % Akku).", "Schick ihn nach Hause", "Schick Willi nach Hause"),
    ("Wie weit ist Willi?", "Willi ist voll geladen (100 % Akku).", "Welche Räume hat er schon?", "Welche Räume hat Willi schon?"),
    ("Wo sind Willi und Berta?", "Willi und Berta stehen in der Station.", "Schick ihn nach Hause", None),
    ("Sag Mia, dass ich später komme", "Ist unterwegs an Mia: „Ich komme später.“", "Und dass sie nicht warten soll", "Sag Mia, dass sie nicht warten soll"),
    ("Spiel N-JOY", "Ich spiele N-JOY.", "NDR 2", "Spiel NDR 2"), ("Was ist das?", "Ein Sender.", "NDR 2", None),
    ("Was ist 12 mal 14?", "Das ergibt 168.", "Geteilt durch 3", "Was ist 168 geteilt durch 3?"), ("Was ist 2000 mal 2?", "Das ergibt 4.000.", "und plus 100", "Was ist 4000 plus 100?"),
    ("Wie viel Prozent hat das Auto?", "61 Prozent.", "Wann ist es voll?", "Lädt das Auto gerade?"), ("Lädt es gerade?", "Der Zoe hat 61 Prozent Akku. Das Auto lädt gerade nicht.", "Wann ist es voll?", "Lädt das Auto gerade?"), ("Wo steht mein Auto?", "Zu Hause.", "Ist es abgeschlossen?", "Ist das Auto abgeschlossen?"),
    ("Wer ist der Bundeskanzler?", "Der aktuelle Bundeskanzler ist Friedrich Merz. Er wurde in Brilon geboren.", "Wie alt ist er?", "Wie alt ist Friedrich Merz?"),
    ("Wie hoch ist der Eiffelturm?", "330 Meter.", "Und der Fernsehturm in Berlin?", "Wie hoch ist der Fernsehturm in Berlin?"), ("Wie viele Einwohner hat Lübeck?", "216.000.", "Und Flensburg?", "wie viele Einwohner hat Flensburg?"),
    ("Welche Erinnerungen habe ich?", "Deine Erinnerungen: den Arzttermin morgen um 09:30 Uhr.", "Lösch die erste", "Lösche die Erinnerung Arzttermin"),
    ("Lohnt es sich jetzt, die Waschmaschine anzumachen?", "Nein.", "Wann denn besser?", "Wann soll ich die Waschmaschine anmachen?"),
    ("Ist da auch Brot dabei?", "Nein, Brot steht nicht auf der Einkaufsliste.", "Dann setz es drauf", "Setz Brot auf die Einkaufsliste"),
    ("Ist im Keller noch Licht an?", "Ja.", "Dann mach es aus", "Mach das Licht im Keller aus"), ("Läuft das Radio?", "Ja.", "Dann mach es aus", None),
    ("Hat der Bäcker am Sonntag auf?", "Viele nur vormittags.", "Und an Neujahr?", "Hat der Bäcker an Neujahr auf?"),
    ("egal", "egal", "Wie hoch ist unser Stromverbrauch im Durchschnitt pro Tag?", "Wie viel Strom haben wir letzten Monat verbraucht?")])
def test_references(talk, robots, before, reply, text, want):  # noqa: F811
    got = talk(before, reply, text)
    assert (got or "").lower() == (want or "").lower()


def test_shopping_talk(home):  # noqa: F811
    from app.services.sync_service import create_item, list_items
    skill = import_module("app.skills.145_shopping_list")
    for x in ("Nudeln", "Parmesan"):
        create_item(x)
    _said("Auf die Einkaufsliste gesetzt: Nudeln, Parmesan.")
    assert "gestrichen: Parmesan" in skill._handle(_ctx("Den Parmesan doch nicht", home))[0]
    _said("Auf der Einkaufsliste stehen: Nudeln.")
    assert skill._handle(_ctx("Ist da auch Brot dabei?", home))[0] == "Nein, Brot steht nicht auf der Einkaufsliste."
    assert home.core._try_shopping_command("Setz auf die Einkaufsliste, was hier genannt wird: Nudeln und Salz") is None
    assert [i["text"] for i in list_items()] == ["Nudeln"]


@pytest.mark.parametrize("text", ["Stell mir einen Wecker für morgen früh", "Weck mich morgen früh", "Kannst du mir einen Wecker stellen"])
def test_alarm_asks_for_the_time(home, text):  # noqa: F811
    skill = import_module("app.skills.108_wake_up")
    assert skill._handle(_ctx(text, home))[0] == skill.ASK


def test_alarm_is_moved_and_dropped(home, monkeypatch):  # noqa: F811
    never = import_module("app.skills.004_never_mind")
    moved = []
    monkeypatch.setattr(type(home.core), "_move_timer", lambda self, t: moved.append(t) or "Wecker morgen um 07:00 Uhr gestellt.")
    _said("Wecker morgen um 06:30 Uhr gestellt.")
    assert never._handle(_ctx("Mach sieben draus", home))[0] and "um sieben" in moved[0]
    assert never._UNDO.search("Doch kein Wecker") and not never._UNDO.search("Stell einen Wecker")


@pytest.mark.parametrize("said,tool", [("Ich habe das ergänzt und ihr gesagt, dass sie nicht warten soll.", ""), ("Dann werde ich dich um 07:30 Uhr ordentlich wachrütteln.", ""), ("Ich schalte auf NDR 2 um.", ""), ("Da schau ich mal kurz nach.", "nachschlagen"),
                                       ("Ich habe dir das gern gesagt.", None), ("Der Markt hat bis 22 Uhr offen.", None)])
def test_more_claims(said, tool):
    assert reply_guard.claim(said) == tool


def test_city_is_no_club(temp_db, monkeypatch):
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "_get_teams", lambda self: {"kiel": {"name": "Holstein Kiel"}, "berlin": {"name": "Union Berlin"}})
    p = F()
    assert not p.can_handle("und nach Kiel") and not p.can_handle("Und der Fernsehturm in Berlin?") and p.can_handle("Kiel") and not p.can_handle("Was ist mein Punktestand?")


def test_last_in_the_table(temp_db, monkeypatch):
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "_get_teams", lambda self: {})
    monkeypatch.setattr(F, "_resolve_season_year", lambda self: 2026)
    monkeypatch.setattr(F, "_fetch_table", lambda self, lg, y: [{"teamName": f"Verein {i}", "points": 60 - i} for i in range(1, 19)])
    assert F().search("Wer steht auf dem letzten Platz der 1. Bundesliga?")["snippet"] == "Letzter in der 1. Bundesliga ist Verein 18 mit 42 Punkten."
    assert "Platz 3" in F().search("Wer steht auf Platz 3 der 1. Bundesliga?")["snippet"] and "Vorne liegt Verein 1" in F().search("Tabelle der Bundesliga")["snippet"]


def test_honest_about_what_is_not_measured():
    from datetime import date
    ev = import_module("app.skills.054_everyday")
    assert re.search("Stromzähler|Watt|ganze Tage", ev.unknown("Wie viel Strom brauchen wir nachts?")) and ev.unknown("Reicht der Akku über Nacht für den Strom?") is None
    assert "nicht gemeldet" in ev.unknown("Ist das Auto abgeschlossen?") and ev.unknown("Ist die Haustür abgeschlossen?") is None
    sat = date(2026, 12, 26)
    assert ev.shops("Haben die Geschäfte an Neujahr auf?", sat).startswith("An Neujahr haben die Geschäfte in der Regel zu") and "Feiertagen" in ev.shops("Hat der Bäcker an Neujahr auf?", sat) and "vormittags" in ev.shops("Hat der Bäcker am Sonntag auf?", sat)


@pytest.mark.parametrize("text,want", [("Wie hoch ist der Eiffelturm?", "Eiffelturm Höhe"), ("Wie alt ist Friedrich Merz?", "Friedrich Merz Geburtsdatum"), ("Wie lang ist der Rhein", "Rhein Länge")])
def test_fact_query(temp_db, text, want):
    from app.search.service import SearchService
    assert SearchService().extract_query(text) == want


def test_feast_days():
    from datetime import date
    ev, count, sat = import_module("app.skills.054_everyday"), import_module("app.skills.056_countdown"), date(2026, 12, 26)
    assert ev.feast("ist morgen feiertag", sat) == "Nein, morgen ist kein bundesweiter Feiertag. Der nächste bundesweite Feiertag ist Neujahr am 1.1." and ev.feast("Ist heute ein Feiertag?", sat) == "Ja, heute ist der zweite Weihnachtstag."
    assert count.find_day("bis pfingsten", sat) == ("Pfingsten", date(2027, 5, 16)) and count.find_day("Karfreitag", sat)[1] == date(2027, 3, 26)
    from app.services import rephrase
    assert rephrase.smooth("In wie vielen Tagen ist Silvester?") == "Wie viele Tage sind es noch bis Silvester?"


def test_unplugged_car_is_not_started(home, monkeypatch):  # noqa: F811
    from app.modules.vehicles.service import VehicleService
    home.cfg = {"vehicles": {"enabled": True, "items": [{"id": "a", "label": "Zoe", "ev_profile_enabled": True, "start_charging_button_entity": "button.start"}]}}
    pressed, plug = [], {"state": "off"}
    monkeypatch.setattr(VehicleService, "list_vehicles", lambda self, cfg: {"vehicles": [{"id": "a", "charging": {"state": "off"}, "battery": {"state": "61"}, "plug": plug}]})
    monkeypatch.setattr(type(home.core), "_press_vehicle_button", lambda self, e, a, n: pressed.append(e) or True)
    assert "nicht angesteckt" in home.core._try_vehicle_command("Lade die Zoe") and not pressed
    plug["state"] = "on"
    assert "gestartet" in home.core._try_vehicle_command("Lade die Zoe") and pressed == ["button.start"]


def test_tip_in_a_talk(monkeypatch):
    from app.modules.plus import discover
    assert discover.handle("Hast du einen Tipp?", "Ich kann nicht schlafen") is None
    assert discover.handle("Hast du einen Tipp?")


def test_strong_bleeding():
    e = import_module("app.skills.001_emergency")
    assert e._LIFE.search("Es blutet ziemlich stark")
