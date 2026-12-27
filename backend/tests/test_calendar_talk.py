"""Termine per Sprache: Serien, Erinnerung gleich beim Eintragen, Abfahrt, Termine einer Person, nur lesbarer Kalender."""
from __future__ import annotations

from datetime import datetime

import pytest

from app.modules.calendar import change, departure, events as ce, extras, speech, talk
from app.modules.calendar.service import CalendarWriteService
from tests.test_calendar_voice import NOW, TZ, cal, ev  # noqa: F401


def ask(text, person="Tobias"):
    return change.handle(text, person) or talk.handle(text, person)


@pytest.fixture()
def book(cal, monkeypatch):
    from app.services import time_parse_de
    monkeypatch.setattr(time_parse_de, "now_local", lambda now=None: now or NOW)
    monkeypatch.setattr(CalendarWriteService, "default_write_entity", lambda self: "calendar.google")
    made = []
    monkeypatch.setattr(CalendarWriteService, "create_event", lambda self, e, t, a, b, d="": made.append((e, t, a)) or cal.items.append(ev(f"m{len(made)}", t, a.isoformat(), b.isoformat(), e)) or True)
    change._carry.clear()
    cal.made, cal.rules = made, []
    send = cal.send
    monkeypatch.setattr(ce, "_send", lambda m: (cal.rules.append((m.get("event") or {}).get("rrule")), send(m))[1])
    return cal


@pytest.mark.parametrize("text, rule, start", [
    ("Trag jeden Montag um 18 Uhr Yoga ein", "FREQ=WEEKLY;BYDAY=MO", "2027-01-04T18:00:00"),
    ("Trag alle zwei Wochen am Freitag um 19 Uhr Stammtisch ein", "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR", "2027-01-08T19:00:00"),
    ("Trag jeden ersten Mittwoch im Monat um 20 Uhr Chor ein", "FREQ=MONTHLY;BYDAY=1WE", "2027-01-06T20:00:00"),
])
def test_series(book, text, rule, start):
    said = speech.create(text, "Tobias")
    assert "zum ersten Mal am" in said and book.rules[-1] == rule
    assert extras.start_of(book.items[-1]).startswith(start)


def test_series_without_time_asks_and_with_end_is_refused(book):
    assert speech.create("Trag jeden Montag Yoga ein", "Tobias") == speech.ASK_TIME
    assert "Ende" in speech.create("Trag jeden Montag um 18 Uhr Yoga bis Ende März ein", "Tobias")
    assert not book.rules


def test_reminder_with_the_event_and_stop(book):
    said = ask("Trag morgen um 14 Uhr Massage ein und erinnere mich eine Stunde vorher")
    assert said.endswith("Ich erinnere dich eine Stunde vorher.") and book.made[0][1] == "Massage"
    row = extras.lookup(book.items[-1], "calendar.google")
    assert (row["remind"], row["people"]) == (60, ["Tobias"])
    assert "Massage" in ask("Welche Termine haben eine Erinnerung?")
    assert "nicht mehr" in ask("Erinnere mich nicht mehr an die Massage")
    assert "keinem Termin" in ask("Welche Termine haben eine Erinnerung?")


def test_hour_before_needs_a_time_and_is_not_inherited(book):
    assert ask("Trag am Freitag Massage ein und erinnere mich eine Stunde vorher") == speech.ASK_TIME
    assert change.carried("Tobias") == 60
    ask("Trag morgen um 14 Uhr Steuer ein")
    assert change.carried("Tobias") == 0


def test_someone_else_is_reminded(book):
    assert "Ich erinnere Lina" in ask("Erinnere Lina zwei Stunden vor dem Zahnarzt")
    assert ask("Erinnere Bodo zwei Stunden vor dem Zahnarzt") is None


def test_events_of_a_person(book, monkeypatch):
    from importlib import import_module
    skill = import_module("app.skills.061_calendar_ask")
    rows = [{"ev": e, "title": e["summary"], "day": datetime.fromisoformat(extras.start_of(e)).date(), "start": datetime.fromisoformat(extras.start_of(e)).replace(tzinfo=None),
             "end": datetime.fromisoformat(e["end"]["dateTime"]).replace(tzinfo=None), "all_day": False} for e in book.items if "dateTime" in e["start"]]
    monkeypatch.setattr(skill, "fetch", lambda a, b, *_: [r for r in rows if a <= r["day"] <= b])
    monkeypatch.setattr(skill, "spoken", lambda rows, *a, **k: ", ".join(r["title"] for r in rows))
    assert "Friseur Lina" in ask("Was hat Lina in den nächsten 20 Tagen vor?")
    assert "nichts" in ask("Was hat Lina nächste Woche vor?")
    assert ask("Was hat Lina gesagt?") is None


def test_leave(book, monkeypatch):
    monkeypatch.setattr(departure, "enabled", lambda att: True)
    monkeypatch.setattr(departure, "plan", lambda place: {"travel_min": 20, "km": 15, "frost": False})
    assert "Ort steht nicht dabei" in ask("Wann muss ich zum Zahnarzt los?")
    book.items[0]["location"] = "Praxis, Neustadt"
    lead = departure.lead_minutes(20, False, 0)
    assert f"um {(9 * 60 - lead) // 60:02d}:{(9 * 60 - lead) % 60:02d} Uhr los" in ask("Wann muss ich zum Zahnarzt los?")
    assert "20 Minuten Fahrt" in ask("Wie lange brauche ich zum Zahnarzt?")
    assert ask("Wie weit ist es zum Mond?") is None


def test_read_only_calendar_falls_back_and_keeps_the_owner(book, monkeypatch):
    monkeypatch.setattr(CalendarWriteService, "write_entity_for_person", lambda self, p: "calendar.lesen" if p == "Martina" else None)
    assert CalendarWriteService().resolve_entity("Martina") == "calendar.google"
    speech.create("Trag morgen um 14 Uhr Steuer ein", "Martina")
    assert book.made[0][0] == "calendar.google" and extras.lookup(book.items[-1], "calendar.google")["people"] == ["Martina"]
    monkeypatch.setattr(ce, "features", lambda: {})
    assert CalendarWriteService().resolve_entity("Martina") == "calendar.lesen"
