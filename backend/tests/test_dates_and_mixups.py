"""Datum aussprechen und die Verwechslungen aus dem Probelauf vom 28.12.2026."""
from __future__ import annotations

import importlib
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.integrations.robot_core import RobotCore
from app.services.rephrase import smooth
from app.voice.service import TtsService

say = TtsService.normalize_text


@pytest.mark.parametrize("text,spoken", [
    ("24.12.", "vierundzwanzigster Zwölfter"),
    ("Heiligabend ist am 24.12. und dann ist frei", "Heiligabend ist am vierundzwanzigsten Zwölften und dann ist frei"),
    ("Der 24.12. ist ein Donnerstag", "Der vierundzwanzigste Zwölfte ist ein Donnerstag"),
    ("Restmüll Donnerstag, 27.05., Biotonne Donnerstag, 03.06.", "Restmüll Donnerstag, siebenundzwanzigster Fünfter, Biotonne Donnerstag, dritter Sechster"),
    ("Für Martina steht am Montag, 24.5 nichts im Kalender", "Für Martina steht am Montag, vierundzwanzigsten Fünften nichts im Kalender"),
    ("eingetragen für Donnerstag, 20.05.2027 um 14:30 Uhr", "eingetragen für Donnerstag, zwanzigsten Fünften 2027 um vierzehn Uhr dreißig"),
    ("Am 18. November", "Am achtzehnten November"),
    ("Mittwoch, der 19. Mai", "Mittwoch, der neunzehnte Mai"),
    ("vom 1. bis 3. Mai", "vom ersten bis dritten Mai"),
    ("am 24. und 25. Dezember", "am vierundzwanzigsten und fünfundzwanzigsten Dezember"),
    ("bis 31. Dezember", "bis einunddreißigsten Dezember"),
    ("Dienstag, dem 29. Dezember", "Dienstag, dem neunundzwanzigsten Dezember"),
    ("in der 2. Bundesliga", "in der zweiten Bundesliga"),
    ("am 3. Spieltag", "am dritten Spieltag"),
    ("15:00–15:30 Teambesprechung", "fünfzehn Uhr bis fünfzehn Uhr dreißig Teambesprechung"),
    ("24.12.–6.1. geschlossen", "vierundzwanzigster Zwölfter bis sechsten Ersten geschlossen"),
])
def test_dates_are_spoken_like_people_say_them(text, spoken):
    assert say(text) == spoken


@pytest.mark.parametrize("text", ["Es sind 24.5 Grad", "Version 3.5 läuft", "Das kostet 12.50 Euro", "um 8.10 Uhr", "192.168.1.5", "1.127 Kilowattstunden"])
def test_numbers_stay_numbers(text):
    assert not re.search(r"(?:ster|ter|sten|ten|te)\b", say(text).replace("Kilowattstunden", ""))


@pytest.mark.parametrize("said,meant", [
    ("Wie viel Strom machen wir gerade?", "Wie viel Strom erzeugt die Solaranlage gerade?"),
    ("Haben wir heute mehr erzeugt als gestern?", "Hat die Solaranlage heute mehr geliefert als gestern?"),
    ("Wie viel verbrauchen wir im Schnitt am Tag?", "Wie viel Strom haben wir in den letzten 30 Tagen verbraucht?"),
    ("Wie viel Sprit ist noch im Kombi?", "Wie voll ist der Tank vom Kombi?"),
    ("Wird es am Wochenende schön?", "Wie wird das Wetter am Wochenende?"),
    ("Neue Notiz: Schuhgröße von Jonas ist 38", "Notiere: Schuhgröße von Jonas ist 38"),
    ("Wecker um halb sieben", "Stell einen Wecker um halb sieben"),
    ("Setz für die Party Chips, Cola und zwei Kästen Wasser drauf", "Setz Chips, Cola und zwei Kästen Wasser auf die Einkaufsliste"),
    ("Lies mir die zweite Meldung vor", "Was steht in der zweiten Meldung?"),
    ("Hat Martina am Montag frei?", "Welche Termine hat Martina am Montag?"),
    ("Kann ich mit dem Zoe morgen nach Neustadt und zurück fahren?", "Reicht der Akku vom Zoe bis Neustadt und zurück?"),
    ("Mach die Küche nach dem Essen sauber", "Mach die Küche sauber heute Abend"),
    ("Wisch die Küche nach dem Essen", "Wisch die Küche heute Abend"),
])
def test_other_words_same_meaning(said, meant):
    assert smooth(said) == meant


@pytest.mark.parametrize("text", ["Mach das Licht nach dem Essen aus", "Kann ich mit dem Bus nach Neustadt fahren?", "Erinnere mich nach dem Essen ans Putzen", "Wecker löschen", "Hat Lina heute gegessen?"])
def test_untouched(text):
    assert smooth(text) == text


def test_only_steering_words_reach_the_mower():
    rest = lambda t: RobotCore._STEER_WORDS.sub("", t).strip(" .,!?")  # noqa: E731
    assert not rest("fahr bitte nach hause") and not rest("stopp") and not rest("zurück zur station")
    assert rest("stopp den tee timer") and rest("stopp den film")


def test_alarm_never_replaces_a_timer(monkeypatch):
    import app.api.routers.timer as T
    running = [{"id": 1, "label": "Pizza", "remaining_seconds": 500, "finished": False}]
    dropped, made = [], []
    monkeypatch.setattr(T, "get_timer_status", lambda: {"timers": running})
    monkeypatch.setattr(T, "cancel_timer_by_id", lambda i: dropped.append(i))
    monkeypatch.setattr(T, "set_timer", lambda p: made.append(p) or {"ok": True})
    core = object.__new__(RobotCore)
    assert core._move_timer("Stell den Wecker auf sieben").startswith("Wecker ")
    assert made and not dropped
    assert core._move_timer("Verschieb den Wecker auf sieben") == "Es ist kein Wecker gestellt."


def test_no_is_not_an_item(monkeypatch):
    L = importlib.import_module("app.skills.145_shopping_list")
    N = importlib.import_module("app.skills.004_never_mind")
    import app.services.sync_service as sync
    monkeypatch.setattr(N, "last_reply", lambda p: f"Darauf stehen 8 Einträge. {L.SURE}")
    monkeypatch.setattr(sync, "list_items", lambda: [])
    ctx = SimpleNamespace(message="Nein", captured="Nein", person_name="Lina", core=None)
    assert L._handle(ctx)[0] == "Okay, die Einkaufsliste bleibt, wie sie ist."


def test_who_is_on_duty_with_two_words():
    C = importlib.import_module("app.skills.155_chores")
    assert C._TURN.search("Wer ist mit Müll rausbringen dran?")["w"] == "Müll"
    assert C._TURN.search("Wer ist heute mit dem Müll dran?")["w"] == "Müll"


def test_dry_now_does_not_name_the_past():
    D = importlib.import_module("app.skills.062_dry_hours")
    at = datetime(2027, 5, 19, 14)
    hours = [(at + timedelta(hours=i), 20.0, 0.0 if i < 4 else 90.0, 0.0 if i < 4 else 1.0) for i in range(6)]
    assert D.answer(hours, "heute").startswith("Ja, am besten gleich: Bis 18 Uhr")


@pytest.mark.parametrize("text,want", [
    ("Ja, du bist seit 12:45 Uhr zu Hause.", "Ja, du bist seit zwölf Uhr fünfundvierzig zu Hause"),
    ("Der Termin ist um 08:00 Uhr.", "Der Termin ist um acht Uhr"), ("Abfahrt 13:05 Uhr.", "Abfahrt dreizehn Uhr fünf"),
    ("Um 1:01 Uhr und 0:30 Uhr.", "Um ein Uhr eins und null Uhr dreißig"), ("Von 15:00–15:30 Uhr.", "Von fünfzehn Uhr bis fünfzehn Uhr dreißig"),
    ("Gestern warst du bis 09:00 und ab 17:21 zu Hause.", "Gestern warst du bis neun Uhr und ab siebzehn Uhr einundzwanzig zu Hause"),
    ("Anstoß ist um 20.45 Uhr.", "Anstoß ist um zwanzig Uhr fünfundvierzig"), ("Aufgenommen um 12:44:12 Uhr.", "Aufgenommen um zwölf Uhr vierundvierzig und zwölf Sekunden"),
    ("Um 12:45 Uhr. Danach frei.", "Um zwölf Uhr fünfundvierzig, Danach frei"), ("Es klingelte um 9:10, 9:40 und 10:20 Uhr.", "Es klingelte um neun Uhr zehn, neun Uhr vierzig und zehn Uhr zwanzig")])
def test_clock_is_read_as_a_time(text, want):
    assert say(text) == want


@pytest.mark.parametrize("text", ["Kiel gewann 28:24 gegen Flensburg.", "Kiel führt 21:15.", "Es steht 2:1.", "Der Film dauert 1:45 Stunden.", "Das Bild ist 16:10."])
def test_scores_and_durations_are_no_clock(text):
    from app.voice import dates
    assert dates.clock(text) == text
