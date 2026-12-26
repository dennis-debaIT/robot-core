"""Runde 14 (26.12.2026): 80 klein getippte Alltagsgespräche. Gemeinsames Muster: Kurze Nachfragen verloren den Bezug, und wo es
keine Daten gab, riet das Modell (Fernsehprogramm, Öffnungszeiten am Sonntag, Uhrzeit in Tokio)."""
from __future__ import annotations

from datetime import date, datetime
from importlib import import_module

import pytest

from app.services import followup, rephrase
from tests.test_followups import talk  # noqa: F401
from tests.test_households import _ctx, home  # noqa: F401

ev = import_module("app.skills.054_everyday")


@pytest.mark.parametrize("text,want", [
    ("wie spät ist es in new york", "wie spät ist es in New York"), ("und nach kiel", "und nach Kiel"), ("reicht das bis hamburg", "reicht das bis Hamburg"), ("wir wollen am samstag in den zoo", "wir wollen am Samstag in den zoo"),
    ("in zwei wochen", "in zwei wochen"), ("wie warm ist es in der küche", "wie warm ist es in der küche"), ("nach hause", "nach hause"), ("Fahr nach kiel", "Fahr nach Kiel"), ("Wann fahren wir nach Bad Segeberg", "Wann fahren wir nach Bad Segeberg"),
    ("haben wir noch fenster offen", "Welche Fenster sind offen?"), ("ist noch ein fenster auf", "Welche Fenster sind offen?"), ("mach das fenster auf", "mach das fenster auf"), ("Ist die Haustür zu?", "Ist die Haustür zu?")])
def test_smooth(text, want):
    assert rephrase.smooth(text) == want


@pytest.mark.parametrize("before,reply,text,want", [
    ("Was ist 15 Prozent von 240?", "Das ergibt 36.", "und 20 Prozent", "Was ist 20 Prozent von 240?"),
    ("Mach das Licht an", "Licht Flur an.", "20 Prozent", None),
    ("Was habe ich morgen vor?", "Morgen steht nichts im Kalender.", "und an silvester", "Was habe ich an Silvester vor?"),
    ("wir fahren morgen nach Hamburg", "Hamburg ist toll.", "wie lange brauchen wir da", "Wie lange fahre ich nach Hamburg?"),
    ("Wie heißt die Hauptstadt von Norwegen?", "In Oslo leben etwa 710.000 Menschen.", "und wie ist das wetter da", "Wie wird das Wetter heute in Oslo?"),
    ("Suche im Internet nach Zoo Hamburg Öffnungszeiten Samstag", "Der Zoo hat ab 9 Uhr auf.", "was kostet der eintritt", "Suche im Internet nach Eintrittspreise Zoo Hamburg"),
    ("Ich habe die Treppe gesaugt", "Eingetragen: Treppe saugen für Alex, 1 Punkt.", "was ist noch offen", "Welche Hausaufgaben sind fällig?"),
    ("Weck mich um 7", "Wecker morgen um 07:00 Uhr gestellt.", "nein nur unter der woche", "Weck mich unter der woche um 07:00 Uhr"),
    ("läuft die waschmaschine noch", "Das sehe ich nicht.", "wann ist sie fertig", "Wann ist die Waschmaschine fertig?"),
    ("Wer ist Tabellenführer in der Bundesliga?", "Hier ist die Tabelle der 1. Bundesliga. Vorne liegt Bayer.", "und wer ist letzter", "Wer steht auf dem letzten Platz der 1. Bundesliga?"),
    ("Wie spät ist es?", "Es ist 12 Uhr.", "wann ist sie fertig", None)])
def test_short_questions(talk, before, reply, text, want):  # noqa: F811
    assert talk(before, reply, text) == want


SAT = date(2026, 12, 26)


@pytest.mark.parametrize("text,before,part", [
    ("wann hat der rewe morgen auf", "", "Morgen ist Sonntag"), ("haben die geschäfte offen", "ist morgen feiertag", "Morgen ist Sonntag"), ("Hat Edeka heute auf?", "", "zweite Weihnachtstag"), ("Haben die Geschäfte am Montag offen?", "", "normal geöffnet"),
    ("Hat Aldi am Montag auf?", "", None), ("Mach den Laden zu", "", None)])
def test_shops(text, before, part):
    said = ev.shops(text, SAT, before)
    assert (part in said) if part else (said is None or "normal" in said)


def test_holidays():
    assert ev.holiday(date(2027, 3, 26)) == "Karfreitag" and ev.holiday(date(2027, 5, 6)) == "Christi Himmelfahrt" and ev.holiday(date(2027, 5, 17)) == "Pfingstmontag" and ev.holiday(date(2027, 1, 4)) is None
    assert "Heiligabend" in ev.shops("Haben die Geschäfte heute offen?", date(2026, 12, 24)) and "Silvester" in ev.shops("Haben die Geschäfte heute offen?", date(2026, 12, 31))


@pytest.mark.parametrize("text,yes", [("was kommt um 20:15 im ersten", True), ("gibt es heute noch was im fernsehen", True), ("Was läuft heute auf ZDF?", True), ("Was läuft auf NDR 2 im Radio?", False), ("Mach den Fernseher an", False), ("Was läuft gerade?", False), ("was kommt morgen", False)])
def test_tv_is_not_invented(text, yes):
    assert bool(ev._TV.search(text) and not ev._TV_NOT.search(text)) is yes


@pytest.mark.parametrize("text,before,want", [("und zwei tassen zucker", "wie viele gramm sind eine tasse mehl", "Zwei Tassen Zucker wiegen etwa 440 Gramm"), ("wie viele gramm sind eine tasse mehl", "", "Eine Tasse Mehl wiegt etwa 150 Gramm"), ("Zwei Tassen Kaffee", "Was trinkst du?", None), ("zwei Tassen Zucker", "Was brauche ich?", None)])
def test_cups(text, before, want):
    said = ev.cups(text, before)
    assert said.startswith(want) if want else said is None


def test_wear(monkeypatch):
    dry = import_module("app.skills.062_dry_hours")
    now = datetime(2026, 12, 26, 10)
    monkeypatch.setattr(dry, "fetch", lambda day, n, *a: [(now, 5.0, 80, 0.6), (now, 8.0, 80, 0.8)])
    assert ev.wear("was soll ich heute anziehen", now) == "Heute sind es 5 bis 8 Grad, ich würde eine warme Jacke und einen Pullover nehmen. Nimm etwas Regenfestes, es soll nass werden."


def test_leave_in_time(monkeypatch):
    from app.search.providers import weather
    from app.services import drive_time, time_parse_de as T
    monkeypatch.setattr(weather, "_get_device_location", lambda: "Musterdorf")
    monkeypatch.setattr(drive_time, "trip", lambda t, h: ("Hamburg", 150, 110))
    monkeypatch.setattr(T, "now_local", lambda now=None: datetime(2026, 12, 26, 10).astimezone())
    said = ev.leave("wann muss ich los wenn ich um 15 uhr in Hamburg sein will")
    assert "1 Stunde 50 Minuten" in said and "gegen 13:00 Uhr" in said
    assert ev.leave("Wann muss ich zum Bus los?") is None


def test_items_that_ran_out(home):  # noqa: F811
    assert ev._handle(_ctx("wir haben kein klopapier mehr", home))[0] == "Auf die Einkaufsliste gesetzt: Klopapier."
    assert "schon auf" in ev._handle(_ctx("Das Klopapier ist alle", home))[0]


@pytest.mark.parametrize("text,yes", [("wir haben keine milch mehr", True), ("Die Butter ist alle", True), ("ich habe keine lust mehr", False), ("wir haben keinen strom mehr", False), ("Das ist alle", False)])
def test_ran_out(text, yes):
    m = ev._GONE.match(text)
    assert bool(m and not ev._NO_ITEM.match(m["x"] or m["y"])) is yes


@pytest.mark.parametrize("text,yes", [("läuft die waschmaschine noch", True), ("ist der trockner fertig", True), ("Wann ist die Spülmaschine fertig?", True), ("Ist die Waschmaschine kaputt?", False), ("Wann soll die Waschmaschine laufen?", False), ("Läuft die Waschmaschine mit Solarstrom?", False)])
def test_machines(monkeypatch, temp_db, text, yes):
    from app.modules.appliances import service
    from app.services import equipment
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(service, "live_status", lambda cfg: [])
    said = ev.machine(text)
    assert ("nicht eingerichtet" in said) if yes else said is None
    monkeypatch.setattr(service, "live_status", lambda cfg: [{"name": "Waschmaschine", "phase": "running"}])
    if "waschmaschine noch" in text:
        assert "läuft noch" in ev.machine(text)


def test_alarm_in_the_morning(home, monkeypatch):  # noqa: F811
    from app.services import time_parse_de as T
    got = []
    monkeypatch.setattr("app.api.routers.timer.set_timer", lambda p: got.append(p) or {"ok": True})
    noon = datetime(2026, 12, 26, 11, 40).astimezone()
    monkeypatch.setattr(T, "now_local", lambda now=None: noon)
    for text, label in (("Stell einen Wecker für 7 Uhr", "07:00"), ("Stell einen Wecker für 7:15 Uhr", "07:15"), ("Stell einen Wecker um 19 Uhr", "19:00"), ("Stell den Wecker heute um 7 Uhr abends", "19:00")):
        got.clear()
        home.core._set_alarm_at_clock(text)
        assert got[0]["label"] == f"Wecker {label}", text


def test_two_timers():
    t = import_module("app.skills.130_timer")
    assert len(t._TWO.split("stell einen timer für die nudeln auf 8 minuten und einen für die soße auf 20 minuten")) == 2
    assert len(t._TWO.split("Stell einen Timer auf 1 Stunde und 20 Minuten")) == 1


def test_note_sentence():
    assert import_module("app.skills.017_tell_person").main_clause("der schornsteinfeger am 12. kommt") == "Der Schornsteinfeger kommt am 12."


@pytest.mark.parametrize("text,yes", [("ist Willi unterwegs", True), ("Saugt Willi gerade?", True), ("Sind wir unterwegs?", False), ("Ist die Post unterwegs", True)])
def test_robot_out(text, yes):
    f = import_module("app.skills.137_robot_facts")
    assert bool(f._OUT.match(text)) or not yes
